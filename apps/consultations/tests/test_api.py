from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from django.test import RequestFactory
from django.urls import reverse
from django.utils import timezone
from rest_framework.exceptions import ValidationError
from rest_framework.test import APITestCase

from apps.consultations.models import ConsultationSession
from apps.consultations.services import end_session_for_insufficient_balance
from apps.wallets.services import credit_wallet, debit_wallet


User = get_user_model()


class ConsultationSessionApiTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            email="user@example.com",
            password="secure-password-1",
        )
        self.provider = User.objects.create_user(
            email="provider@example.com",
            password="secure-password-1",
            role=User.Role.PROVIDER,
        )
        self.other_provider = User.objects.create_user(
            email="other-provider@example.com",
            password="secure-password-1",
            role=User.Role.PROVIDER,
        )
        self.other_user = User.objects.create_user(
            email="other-user@example.com",
            password="secure-password-1",
        )
        self.staff = User.objects.create_superuser(
            email="staff@example.com",
            password="secure-password-1",
        )

    def create_session(self, *, user=None, cost=Decimal("2.00")):
        return ConsultationSession.objects.create(
            user=user or self.user,
            per_minute_cost=cost,
        )

    def assign(self, session, provider=None):
        self.client.force_authenticate(self.staff)
        return self.client.post(
            reverse("session-assign", args=[session.pk]),
            {"provider": (provider or self.provider).pk},
            format="json",
        )

    def accept(self, session, provider=None):
        self.client.force_authenticate(provider or self.provider)
        return self.client.post(reverse("session-accept", args=[session.pk]))

    def make_accepted(self, *, user=None, cost=Decimal("2.00")):
        session = self.create_session(user=user, cost=cost)
        self.assign(session)
        self.accept(session)
        session.refresh_from_db()
        return session

    def fund_wallet(self, *, user=None, amount=Decimal("100.00")):
        user = user or self.user
        credit_wallet(user.wallet, amount, f"consultation-credit-{user.pk}")

    def test_user_successfully_creates_session(self):
        self.client.force_authenticate(self.user)

        response = self.client.post(
            reverse("session-list"),
            {"per_minute_cost": "2.50"},
            format="json",
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["user"], self.user.pk)
        self.assertEqual(response.data["status"], ConsultationSession.Status.UNASSIGNED)
        self.assertEqual(response.data["per_minute_cost"], "2.50")

    def test_provider_cannot_create_a_consultation(self):
        self.client.force_authenticate(self.provider)

        response = self.client.post(
            reverse("session-list"),
            {"per_minute_cost": "2.50"},
            format="json",
        )

        self.assertEqual(response.status_code, 403)
        self.assertFalse(ConsultationSession.objects.exists())

    def test_user_cannot_choose_a_provider_when_creating_session(self):
        self.client.force_authenticate(self.user)

        response = self.client.post(
            reverse("session-list"),
            {"per_minute_cost": "2.50", "provider": self.provider.pk},
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(ConsultationSession.objects.exists())

    def test_user_cannot_set_session_status_when_creating(self):
        self.client.force_authenticate(self.user)

        response = self.client.post(
            reverse("session-list"),
            {"per_minute_cost": "2.50", "status": "IN_PROGRESS"},
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(ConsultationSession.objects.exists())

    def test_user_account_cannot_be_used_as_provider(self):
        session = self.create_session()

        response = self.assign(session, self.other_user)

        self.assertEqual(response.status_code, 400)
        session.refresh_from_db()
        self.assertEqual(session.status, ConsultationSession.Status.UNASSIGNED)
        self.assertIsNone(session.provider)

    def test_only_staff_can_assign_a_provider(self):
        session = self.create_session()
        self.client.force_authenticate(self.user)

        response = self.client.post(
            reverse("session-assign", args=[session.pk]),
            {"provider": self.provider.pk},
            format="json",
        )

        self.assertEqual(response.status_code, 403)

    def test_valid_provider_assignment(self):
        session = self.create_session()

        response = self.assign(session)

        self.assertEqual(response.status_code, 200)
        session.refresh_from_db()
        self.assertEqual(session.provider, self.provider)
        self.assertEqual(session.status, ConsultationSession.Status.ASSIGNED)

    def test_assigned_session_cannot_be_assigned_again(self):
        session = self.create_session()
        self.assign(session)

        response = self.assign(session, self.other_provider)

        self.assertEqual(response.status_code, 400)
        session.refresh_from_db()
        self.assertEqual(session.provider, self.provider)

    def test_assigned_provider_successfully_accepts(self):
        session = self.create_session()
        self.assign(session)

        response = self.accept(session)

        self.assertEqual(response.status_code, 200)
        session.refresh_from_db()
        self.assertEqual(session.status, ConsultationSession.Status.ACCEPTED_BY_PROVIDER)

    def test_different_provider_cannot_accept_session(self):
        session = self.create_session()
        self.assign(session)

        response = self.accept(session, self.other_provider)

        self.assertEqual(response.status_code, 403)

    def test_accepted_session_cannot_be_accepted_again(self):
        session = self.make_accepted()

        response = self.accept(session)

        self.assertEqual(response.status_code, 400)

    def test_user_successfully_starts_accepted_session(self):
        session = self.make_accepted()
        self.fund_wallet()
        now = timezone.now()
        self.client.force_authenticate(self.user)

        with patch("apps.consultations.services.timezone.now", return_value=now):
            response = self.client.post(reverse("session-start", args=[session.pk]))

        self.assertEqual(response.status_code, 200)
        session.refresh_from_db()
        self.assertEqual(session.status, ConsultationSession.Status.IN_PROGRESS)
        self.assertEqual(session.started_at, now)
        self.user.wallet.refresh_from_db()
        self.assertEqual(self.user.wallet.balance, Decimal("100.00"))

    def test_session_cannot_start_without_provider_acceptance(self):
        session = self.create_session()
        self.fund_wallet()
        self.client.force_authenticate(self.user)

        response = self.client.post(reverse("session-start", args=[session.pk]))

        self.assertEqual(response.status_code, 400)
        session.refresh_from_db()
        self.assertIsNone(session.started_at)

    def test_session_cannot_start_with_insufficient_balance(self):
        session = self.make_accepted(cost=Decimal("10.00"))
        self.fund_wallet(amount=Decimal("49.99"))
        self.client.force_authenticate(self.user)

        response = self.client.post(reverse("session-start", args=[session.pk]))

        self.assertEqual(response.status_code, 400)
        self.assertIn("50.00", str(response.data))
        session.refresh_from_db()
        self.user.wallet.refresh_from_db()
        self.assertEqual(session.status, ConsultationSession.Status.ACCEPTED_BY_PROVIDER)
        self.assertIsNone(session.started_at)
        self.assertEqual(self.user.wallet.balance, Decimal("49.99"))

    def test_user_cannot_start_a_second_active_session(self):
        first = self.make_accepted()
        second = self.make_accepted()
        self.fund_wallet()
        self.client.force_authenticate(self.user)
        self.assertEqual(
            self.client.post(reverse("session-start", args=[first.pk])).status_code,
            200,
        )

        response = self.client.post(reverse("session-start", args=[second.pk]))

        self.assertEqual(response.status_code, 400)
        second.refresh_from_db()
        self.assertEqual(second.status, ConsultationSession.Status.ACCEPTED_BY_PROVIDER)

    def test_database_prevents_a_second_active_session(self):
        first = self.create_session()
        first.status = ConsultationSession.Status.IN_PROGRESS
        first.started_at = timezone.now()
        first.save(update_fields=["status", "started_at", "updated_at"])
        duplicate = self.create_session()

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                duplicate.status = ConsultationSession.Status.IN_PROGRESS
                duplicate.started_at = timezone.now()
                duplicate.save(update_fields=["status", "started_at", "updated_at"])

    def test_session_cannot_be_ended_before_starting(self):
        session = self.create_session()
        self.client.force_authenticate(self.user)

        response = self.client.post(reverse("session-end", args=[session.pk]))

        self.assertEqual(response.status_code, 400)

    def test_user_can_end_active_session(self):
        session = self.make_accepted()
        self.fund_wallet()
        started_at = timezone.now()
        ended_at = started_at + timedelta(seconds=95)
        self.client.force_authenticate(self.user)
        with patch("apps.consultations.services.timezone.now", return_value=started_at):
            self.client.post(reverse("session-start", args=[session.pk]))

        with patch("apps.consultations.services.timezone.now", return_value=ended_at):
            response = self.client.post(reverse("session-end", args=[session.pk]))

        self.assertEqual(response.status_code, 200)
        session.refresh_from_db()
        self.assertEqual(session.status, ConsultationSession.Status.COMPLETED)
        self.assertEqual(session.ended_by, ConsultationSession.EndedBy.USER)
        self.assertEqual(session.ending_reason, ConsultationSession.EndingReason.USER_REQUEST)
        self.assertEqual(session.actual_duration_seconds, 95)

    def test_assigned_provider_can_end_active_session(self):
        session = self.make_accepted()
        self.fund_wallet()
        self.client.force_authenticate(self.user)
        self.client.post(reverse("session-start", args=[session.pk]))
        self.client.force_authenticate(self.provider)

        response = self.client.post(reverse("session-end", args=[session.pk]))

        self.assertEqual(response.status_code, 200)
        session.refresh_from_db()
        self.assertEqual(session.status, ConsultationSession.Status.COMPLETED)
        self.assertEqual(session.ended_by, ConsultationSession.EndedBy.PROVIDER)

    def test_unrelated_user_cannot_transition_session(self):
        session = self.create_session()
        self.client.force_authenticate(self.other_user)

        response = self.client.post(reverse("session-start", args=[session.pk]))

        self.assertEqual(response.status_code, 403)

    def test_completed_session_cannot_be_restarted(self):
        session = self.make_accepted()
        self.fund_wallet()
        self.client.force_authenticate(self.user)
        self.client.post(reverse("session-start", args=[session.pk]))
        self.client.post(reverse("session-end", args=[session.pk]))

        response = self.client.post(reverse("session-start", args=[session.pk]))

        self.assertEqual(response.status_code, 400)

    def test_session_price_cannot_change_after_start(self):
        session = self.make_accepted()
        self.fund_wallet()
        self.client.force_authenticate(self.user)
        response = self.client.post(reverse("session-start", args=[session.pk]))
        self.assertEqual(response.status_code, 200)
        session.refresh_from_db()
        session.per_minute_cost = Decimal("3.00")

        with self.assertRaises(DjangoValidationError):
            session.save()

        session.refresh_from_db()
        self.assertEqual(session.per_minute_cost, Decimal("2.00"))

    def test_system_can_end_session_for_insufficient_balance(self):
        session = self.make_accepted()
        self.fund_wallet()
        self.client.force_authenticate(self.user)
        self.client.post(reverse("session-start", args=[session.pk]))
        debit_wallet(self.user.wallet, Decimal("99.00"), "reduce-for-system-end")

        ended = end_session_for_insufficient_balance(session_id=session.pk)

        self.assertEqual(ended.status, ConsultationSession.Status.COMPLETED)
        self.assertEqual(ended.ended_by, ConsultationSession.EndedBy.SYSTEM)
        self.assertEqual(
            ended.ending_reason,
            ConsultationSession.EndingReason.INSUFFICIENT_BALANCE,
        )

    def test_system_cannot_end_session_when_wallet_covers_next_minute(self):
        session = self.make_accepted()
        self.fund_wallet()
        self.client.force_authenticate(self.user)
        self.client.post(reverse("session-start", args=[session.pk]))

        with self.assertRaisesMessage(
            ValidationError,
            "The wallet can cover the next billable minute.",
        ):
            end_session_for_insufficient_balance(session_id=session.pk)

    def test_users_and_providers_only_list_visible_sessions(self):
        own_session = self.create_session()
        assigned_session = self.create_session(user=self.other_user)
        self.assign(assigned_session)
        self.client.force_authenticate(self.user)

        user_response = self.client.get(reverse("session-list"))

        self.assertEqual(user_response.status_code, 200)
        self.assertEqual([item["id"] for item in user_response.data], [own_session.pk])
        self.client.force_authenticate(self.provider)

        provider_response = self.client.get(reverse("session-list"))

        self.assertEqual(
            [item["id"] for item in provider_response.data],
            [assigned_session.pk],
        )

    def test_domain_session_is_registered_read_only_in_admin(self):
        self.assertTrue(admin.site.is_registered(ConsultationSession))
        model_admin = admin.site._registry[ConsultationSession]
        request = RequestFactory().get("/admin/consultations/consultationsession/")

        self.assertFalse(model_admin.has_add_permission(request))
        self.assertEqual(
            set(model_admin.get_readonly_fields(request)),
            {field.name for field in ConsultationSession._meta.fields},
        )
