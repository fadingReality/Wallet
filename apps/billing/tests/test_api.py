from datetime import datetime, timedelta, timezone as datetime_timezone
from decimal import Decimal
from unittest.mock import patch

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.test import RequestFactory
from django.urls import reverse
from rest_framework.test import APITestCase

from apps.consultations.models import ConsultationSession
from apps.wallets.services import credit_wallet

from apps.billing.models import BillingTransaction


User = get_user_model()


class BillingApiTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            email="api-billing-user@example.com",
            password="secure-password-1",
        )
        self.provider = User.objects.create_user(
            email="api-billing-provider@example.com",
            password="secure-password-1",
            role=User.Role.PROVIDER,
        )
        self.other_user = User.objects.create_user(
            email="api-other-user@example.com",
            password="secure-password-1",
        )
        self.started_at = datetime(2026, 1, 1, tzinfo=datetime_timezone.utc)
        self.session = ConsultationSession.objects.create(
            user=self.user,
            provider=self.provider,
            status=ConsultationSession.Status.IN_PROGRESS,
            per_minute_cost=Decimal("10.00"),
            started_at=self.started_at,
        )
        credit_wallet(self.user.wallet, Decimal("100.00"), "api-billing-credit")
        self.url = reverse("session-bill", args=[self.session.pk])

    def test_authenticated_owner_can_trigger_billing_safely(self):
        self.client.force_authenticate(self.user)
        now = self.started_at + timedelta(minutes=2, seconds=20)

        with patch("apps.core.clock.now", return_value=now):
            response = self.client.post(self.url)
            repeated = self.client.post(self.url)

        self.user.wallet.refresh_from_db()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["session_id"], self.session.pk)
        self.assertEqual(response.data["billed_minutes"], 2)
        self.assertEqual(response.data["amount_charged"], "20.00")
        self.assertEqual(response.data["wallet_balance"], "80.00")
        self.assertEqual(repeated.status_code, 200)
        self.assertEqual(repeated.data["amount_charged"], "0.00")
        self.assertEqual(self.user.wallet.balance, Decimal("80.00"))
        self.assertEqual(BillingTransaction.objects.count(), 2)

    def test_assigned_provider_can_trigger_billing(self):
        self.client.force_authenticate(self.provider)

        with patch("apps.core.clock.now", return_value=self.started_at):
            response = self.client.post(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["amount_charged"], "0.00")

    def test_unrelated_user_cannot_trigger_billing(self):
        self.client.force_authenticate(self.other_user)

        response = self.client.post(self.url)

        self.assertEqual(response.status_code, 403)

    def test_unauthenticated_user_cannot_trigger_billing(self):
        response = self.client.post(self.url)

        self.assertEqual(response.status_code, 401)

    def test_billing_transactions_are_registered_read_only_in_admin(self):
        self.assertTrue(admin.site.is_registered(BillingTransaction))
        model_admin = admin.site._registry[BillingTransaction]
        request = RequestFactory().get("/admin/billing/billingtransaction/")

        self.assertFalse(model_admin.has_add_permission(request))
        self.assertEqual(
            set(model_admin.get_readonly_fields(request)),
            {field.name for field in BillingTransaction._meta.fields},
        )

    def test_recharge_session_billing_and_manual_end_workflow(self):
        workflow_user = User.objects.create_user(
            email="workflow-user@example.com",
            password="secure-password-1",
        )
        staff = User.objects.create_superuser(
            email="workflow-staff@example.com",
            password="secure-password-1",
        )
        self.client.force_authenticate(workflow_user)

        recharge_response = self.client.post(
            reverse("recharge-initiate"),
            {"amount": "100.00"},
            format="json",
        )
        self.assertEqual(recharge_response.status_code, 201)
        callback_response = self.client.post(
            reverse("recharge-callback"),
            {
                "reference": recharge_response.data["reference"],
                "amount": "100.00",
                "status": "SUCCESS",
            },
            format="json",
        )
        self.assertEqual(callback_response.status_code, 200)

        session_response = self.client.post(
            reverse("session-list"),
            {"per_minute_cost": "10.00"},
            format="json",
        )
        session_id = session_response.data["id"]
        self.assertEqual(session_response.status_code, 201)

        self.client.force_authenticate(staff)
        assignment_response = self.client.post(
            reverse("session-assign", args=[session_id]),
            {"provider": self.provider.pk},
            format="json",
        )
        self.assertEqual(assignment_response.status_code, 200)

        self.client.force_authenticate(self.provider)
        accept_response = self.client.post(reverse("session-accept", args=[session_id]))
        self.assertEqual(accept_response.status_code, 200)

        started_at = datetime(2026, 1, 1, tzinfo=datetime_timezone.utc)
        self.client.force_authenticate(workflow_user)
        with patch("apps.core.clock.now", return_value=started_at):
            start_response = self.client.post(reverse("session-start", args=[session_id]))
        self.assertEqual(start_response.status_code, 200)

        bill_time = started_at + timedelta(minutes=2)
        with patch("apps.core.clock.now", return_value=bill_time):
            bill_response = self.client.post(reverse("session-bill", args=[session_id]))
        self.assertEqual(bill_response.status_code, 200)
        self.assertEqual(bill_response.data["amount_charged"], "20.00")

        ended_at = started_at + timedelta(minutes=2, seconds=30)
        with patch("apps.core.clock.now", return_value=ended_at):
            end_response = self.client.post(reverse("session-end", args=[session_id]))
        self.assertEqual(end_response.status_code, 200)
        self.assertEqual(end_response.data["status"], ConsultationSession.Status.COMPLETED)
        self.assertEqual(end_response.data["billed_minutes"], 2)
        self.assertEqual(end_response.data["total_amount_billed"], "20.00")

        workflow_user.wallet.refresh_from_db()
        self.assertEqual(workflow_user.wallet.balance, Decimal("80.00"))
        self.assertEqual(
            BillingTransaction.objects.filter(
                consultation_session_id=session_id,
                status=BillingTransaction.Status.SUCCESS,
            ).count(),
            2,
        )
