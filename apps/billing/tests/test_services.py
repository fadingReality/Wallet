from datetime import datetime, timedelta, timezone as datetime_timezone
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import TestCase
from rest_framework.exceptions import PermissionDenied, ValidationError

from apps.consultations.models import ConsultationSession
from apps.wallets.models import WalletTransaction
from apps.wallets.services import credit_wallet

from apps.billing.models import BillingTransaction
from apps.billing.services import bill_session, terminate_session


User = get_user_model()


class BillingServiceTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            email="billing-user@example.com",
            password="secure-password-1",
        )
        self.provider = User.objects.create_user(
            email="billing-provider@example.com",
            password="secure-password-1",
            role=User.Role.PROVIDER,
        )
        self.started_at = datetime(2026, 1, 1, tzinfo=datetime_timezone.utc)
        self.session = ConsultationSession.objects.create(
            user=self.user,
            provider=self.provider,
            status=ConsultationSession.Status.IN_PROGRESS,
            per_minute_cost=Decimal("50.00"),
            started_at=self.started_at,
        )

    def fund_wallet(self, amount):
        credit_wallet(
            self.user.wallet,
            Decimal(amount),
            "billing-wallet-funding",
        )

    def bill_at(self, *, minutes=0, seconds=0):
        return bill_session(
            actor=self.user,
            session_id=self.session.pk,
            now=self.started_at + timedelta(minutes=minutes, seconds=seconds),
        )

    def test_bills_multiple_elapsed_minutes_and_repeated_call_is_idempotent(self):
        self.fund_wallet("500.00")

        first = self.bill_at(minutes=2, seconds=30)
        repeated = self.bill_at(minutes=2, seconds=30)

        self.user.wallet.refresh_from_db()
        self.session.refresh_from_db()
        self.assertEqual(first.amount_charged, Decimal("100.00"))
        self.assertEqual(repeated.amount_charged, Decimal("0.00"))
        self.assertEqual(first.billed_minutes, 2)
        self.assertEqual(self.user.wallet.balance, Decimal("400.00"))
        self.assertEqual(self.session.total_amount_billed, Decimal("100.00"))
        self.assertEqual(self.session.actual_duration_seconds, 150)
        self.assertEqual(
            BillingTransaction.objects.filter(
                consultation_session=self.session,
                status=BillingTransaction.Status.SUCCESS,
            ).count(),
            2,
        )
        self.assertEqual(
            WalletTransaction.objects.filter(
                wallet=self.user.wallet,
                transaction_type=WalletTransaction.TransactionType.DEBIT,
            ).count(),
            2,
        )

    def test_zero_and_partial_minutes_are_not_charged(self):
        self.fund_wallet("100.00")

        result = self.bill_at(seconds=59)

        self.user.wallet.refresh_from_db()
        self.assertEqual(result.amount_charged, Decimal("0.00"))
        self.assertEqual(result.billed_minutes, 0)
        self.assertEqual(self.user.wallet.balance, Decimal("100.00"))
        self.assertFalse(BillingTransaction.objects.exists())

    def test_no_new_minutes_due_returns_zero_charge(self):
        self.fund_wallet("100.00")
        self.bill_at(minutes=1)

        result = self.bill_at(minutes=1)

        self.assertEqual(result.amount_charged, Decimal("0.00"))
        self.assertEqual(result.billed_minutes, 1)

    def test_exact_balance_pays_minute_then_ends_when_next_minute_is_unaffordable(self):
        self.fund_wallet("50.00")

        result = self.bill_at(minutes=1)

        self.user.wallet.refresh_from_db()
        self.session.refresh_from_db()
        self.assertEqual(result.amount_charged, Decimal("50.00"))
        self.assertEqual(self.user.wallet.balance, Decimal("0.00"))
        self.assertEqual(self.session.status, ConsultationSession.Status.COMPLETED)
        self.assertEqual(self.session.ended_by, ConsultationSession.EndedBy.SYSTEM)

    def test_one_cent_below_rate_ends_session_without_deduction(self):
        self.fund_wallet("49.99")

        result = self.bill_at(minutes=1)

        self.user.wallet.refresh_from_db()
        self.session.refresh_from_db()
        self.assertEqual(result.amount_charged, Decimal("0.00"))
        self.assertEqual(self.user.wallet.balance, Decimal("49.99"))
        self.assertEqual(self.session.status, ConsultationSession.Status.COMPLETED)
        self.assertEqual(self.session.ended_by, ConsultationSession.EndedBy.SYSTEM)
        self.assertEqual(
            self.session.ending_reason,
            ConsultationSession.EndingReason.INSUFFICIENT_BALANCE,
        )
        self.assertEqual(self.session.actual_duration_seconds, 60)
        self.assertEqual(
            BillingTransaction.objects.get().status,
            BillingTransaction.Status.FAILED,
        )

    def test_preserves_paid_minutes_when_balance_runs_out(self):
        self.fund_wallet("80.00")

        result = self.bill_at(minutes=2)

        self.user.wallet.refresh_from_db()
        self.session.refresh_from_db()
        self.assertEqual(result.amount_charged, Decimal("50.00"))
        self.assertEqual(self.user.wallet.balance, Decimal("30.00"))
        self.assertEqual(self.session.billed_minutes, 1)
        self.assertEqual(self.session.total_amount_billed, Decimal("50.00"))
        self.assertEqual(self.session.status, ConsultationSession.Status.COMPLETED)
        self.assertEqual(self.session.ended_by, ConsultationSession.EndedBy.SYSTEM)
        transactions = list(
            BillingTransaction.objects.order_by("minute_number").values_list(
                "minute_number", "status"
            )
        )
        self.assertEqual(
            transactions,
            [
                (1, BillingTransaction.Status.SUCCESS),
                (2, BillingTransaction.Status.FAILED),
            ],
        )

    def test_completed_session_cannot_be_billed(self):
        self.session.status = ConsultationSession.Status.COMPLETED
        self.session.ended_at = self.started_at
        self.session.save(update_fields=["status", "ended_at", "updated_at"])

        with self.assertRaisesMessage(ValidationError, "Only active sessions can be billed."):
            self.bill_at(minutes=1)

    def test_non_owner_and_non_assigned_provider_cannot_trigger_billing(self):
        other_user = User.objects.create_user(
            email="other-billing-user@example.com",
            password="secure-password-1",
        )

        with self.assertRaises(PermissionDenied):
            bill_session(actor=other_user, session_id=self.session.pk, now=self.started_at)

    def test_manual_user_termination_bills_final_completed_minutes(self):
        self.fund_wallet("300.00")

        ended = terminate_session(
            actor=self.user,
            session_id=self.session.pk,
            now=self.started_at + timedelta(minutes=2, seconds=30),
        )

        self.user.wallet.refresh_from_db()
        self.assertEqual(ended.status, ConsultationSession.Status.COMPLETED)
        self.assertEqual(ended.ended_by, ConsultationSession.EndedBy.USER)
        self.assertEqual(ended.billed_minutes, 2)
        self.assertEqual(ended.total_amount_billed, Decimal("100.00"))
        self.assertEqual(ended.actual_duration_seconds, 150)
        self.assertEqual(self.user.wallet.balance, Decimal("200.00"))

    def test_manual_provider_termination_bills_final_completed_minutes(self):
        self.fund_wallet("300.00")

        ended = terminate_session(
            actor=self.provider,
            session_id=self.session.pk,
            now=self.started_at + timedelta(minutes=1),
        )

        self.assertEqual(ended.ended_by, ConsultationSession.EndedBy.PROVIDER)
        self.assertEqual(ended.billed_minutes, 1)
        self.assertEqual(ended.total_amount_billed, Decimal("50.00"))

    def test_manual_termination_becomes_system_end_if_final_minute_is_unaffordable(self):
        self.fund_wallet("80.00")

        ended = terminate_session(
            actor=self.user,
            session_id=self.session.pk,
            now=self.started_at + timedelta(minutes=2),
        )

        self.assertEqual(ended.status, ConsultationSession.Status.COMPLETED)
        self.assertEqual(ended.ended_by, ConsultationSession.EndedBy.SYSTEM)
        self.assertEqual(
            ended.ending_reason,
            ConsultationSession.EndingReason.INSUFFICIENT_BALANCE,
        )
        self.assertEqual(ended.billed_minutes, 1)

    def test_unique_constraint_prevents_duplicate_session_minute(self):
        BillingTransaction.objects.create(
            consultation_session=self.session,
            wallet=self.user.wallet,
            minute_number=1,
            amount=Decimal("50.00"),
            status=BillingTransaction.Status.SUCCESS,
        )

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                BillingTransaction.objects.create(
                    consultation_session=self.session,
                    wallet=self.user.wallet,
                    minute_number=1,
                    amount=Decimal("50.00"),
                    status=BillingTransaction.Status.SUCCESS,
                )
