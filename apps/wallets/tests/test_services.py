from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.exceptions import ValidationError

from apps.wallets.models import WalletTransaction
from apps.wallets.services import credit_wallet, debit_wallet


class WalletServiceTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            email="person@example.com",
            password="secure-password-1",
        )

    def test_debit_cannot_make_balance_negative(self):
        credit_wallet(self.user.wallet, Decimal("10.00"), "opening-credit")

        with self.assertRaises(ValidationError):
            debit_wallet(self.user.wallet, Decimal("10.01"), "overspend")

        self.user.wallet.refresh_from_db()
        self.assertEqual(self.user.wallet.balance, Decimal("10.00"))
        self.assertEqual(WalletTransaction.objects.count(), 1)

    def test_debit_updates_balance_and_ledger(self):
        credit_wallet(self.user.wallet, Decimal("10.00"), "fund-wallet")

        wallet, entry = debit_wallet(
            self.user.wallet,
            Decimal("3.25"),
            "purchase",
            description="Consultation",
        )

        self.assertEqual(wallet.balance, Decimal("6.75"))
        self.assertEqual(entry.transaction_type, WalletTransaction.TransactionType.DEBIT)
        self.assertEqual(entry.status, WalletTransaction.Status.SUCCESS)

    def test_amount_must_use_currency_precision(self):
        with self.assertRaises(ValidationError):
            credit_wallet(self.user.wallet, Decimal("1.001"), "too-precise")

        self.user.wallet.refresh_from_db()
        self.assertEqual(self.user.wallet.balance, Decimal("0.00"))
        self.assertFalse(WalletTransaction.objects.exists())

