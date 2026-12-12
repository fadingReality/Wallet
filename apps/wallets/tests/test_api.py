from decimal import Decimal

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.urls import reverse
from rest_framework.test import APITestCase

from auditlog.models import LogEntry
from apps.accounts.models import Customer, UserProfile
from apps.wallets.models import Recharge, WalletTransaction
from apps.wallets.services import credit_wallet


User = get_user_model()


class AuthenticationAndWalletApiTests(APITestCase):
    def test_user_registration_creates_wallet(self):
        response = self.client.post(
            reverse("register"),
            {"email": "person@example.com", "password": "secure-password-1"},
            format="json",
        )

        self.assertEqual(response.status_code, 201)
        user = User.objects.get(email="person@example.com")
        self.assertEqual(user.role, User.Role.USER)
        self.assertTrue(hasattr(user, "wallet"))
        self.assertEqual(user.wallet.balance, Decimal("0.00"))
        self.assertTrue(Customer.objects.filter(user=user).exists())
        self.assertFalse(UserProfile.objects.filter(user=user).exists())

    def test_provider_registration(self):
        response = self.client.post(
            reverse("register"),
            {
                "email": "provider@example.com",
                "password": "secure-password-1",
                "role": User.Role.PROVIDER,
            },
            format="json",
        )

        self.assertEqual(response.status_code, 201)
        provider = User.objects.get()
        self.assertEqual(provider.role, User.Role.PROVIDER)
        self.assertTrue(hasattr(provider, "wallet"))
        self.assertFalse(Customer.objects.filter(user=provider).exists())

    def test_user_profile_is_an_optional_one_to_one_extension(self):
        user = User.objects.create_user(
            email="profile@example.com",
            password="secure-password-1",
        )

        profile = UserProfile.objects.create(user=user)

        self.assertEqual(user.profile, profile)
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                UserProfile.objects.create(user=user)

    def test_soft_deleting_user_preserves_related_records_and_audit_history(self):
        user = User.objects.create_user(
            email="soft-delete@example.com",
            password="secure-password-1",
        )

        deleted_count, _ = user.delete()

        self.assertEqual(deleted_count, 1)
        self.assertFalse(User.objects.filter(pk=user.pk).exists())
        deleted_user = User.all_objects.get(pk=user.pk)
        self.assertTrue(deleted_user.is_deleted)
        self.assertFalse(deleted_user.is_active)
        self.assertTrue(Customer.all_objects.filter(user=deleted_user).exists())
        self.assertTrue(deleted_user.wallet.pk)
        audit_entries = LogEntry.objects.get_for_object(deleted_user)
        self.assertTrue(audit_entries.exists())
        self.assertTrue(
            all("password" not in entry.changes_dict for entry in audit_entries)
        )

    def test_queryset_delete_soft_deletes_without_removing_rows(self):
        user = User.objects.create_user(
            email="query-delete@example.com",
            password="secure-password-1",
        )

        deleted_count, _ = User.objects.filter(pk=user.pk).delete()

        self.assertEqual(deleted_count, 1)
        self.assertTrue(User.all_objects.filter(pk=user.pk, is_deleted=True).exists())

    def test_domain_models_have_independent_extra_data_defaults(self):
        first = User.objects.create_user(
            email="extra-one@example.com",
            password="secure-password-1",
        )
        second = User.objects.create_user(
            email="extra-two@example.com",
            password="secure-password-1",
        )

        first.extra_data["key"] = "value"

        self.assertEqual(second.extra_data, {})
        self.assertEqual(first.customer.extra_data, {})
        self.assertEqual(first.wallet.extra_data, {})

    def test_login_returns_jwt(self):
        user = User.objects.create_user(
            email="person@example.com",
            password="secure-password-1",
        )

        response = self.client.post(
            reverse("token_obtain_pair"),
            {"email": user.email, "password": "secure-password-1"},
            format="json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn("access", response.data)
        self.assertIn("refresh", response.data)

    def test_wallet_requires_authentication(self):
        response = self.client.get(reverse("wallet-detail"))

        self.assertEqual(response.status_code, 401)

    def test_wallet_and_transactions_are_scoped_to_authenticated_user(self):
        own_user = User.objects.create_user(
            email="own@example.com",
            password="secure-password-1",
        )
        other_user = User.objects.create_user(
            email="other@example.com",
            password="secure-password-1",
        )
        credit_wallet(other_user.wallet, Decimal("23.50"), "other-credit")
        self.client.force_authenticate(own_user)

        wallet_response = self.client.get(reverse("wallet-detail"))
        history_response = self.client.get(reverse("wallet-transactions"))

        self.assertEqual(wallet_response.status_code, 200)
        self.assertEqual(wallet_response.data["id"], own_user.wallet.pk)
        self.assertEqual(wallet_response.data["balance"], Decimal("0.00"))
        self.assertEqual(history_response.data, [])


class RechargeApiTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            email="person@example.com",
            password="secure-password-1",
        )
        self.client.force_authenticate(self.user)

    def test_recharge_initiation_creates_pending_recharge(self):
        response = self.client.post(
            reverse("recharge-initiate"),
            {"amount": "25.75"},
            format="json",
        )

        self.assertEqual(response.status_code, 201)
        recharge = Recharge.objects.get()
        self.assertEqual(recharge.status, Recharge.Status.PENDING)
        self.assertEqual(recharge.amount, Decimal("25.75"))
        self.assertEqual(response.data["reference"], recharge.reference)
        self.assertEqual(self.user.wallet.balance, Decimal("0.00"))

    def test_invalid_recharge_amount_is_rejected(self):
        response = self.client.post(
            reverse("recharge-initiate"),
            {"amount": "-1.00"},
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(Recharge.objects.exists())

    def test_provider_cannot_initiate_recharge(self):
        provider = User.objects.create_user(
            email="provider@example.com",
            password="secure-password-1",
            role=User.Role.PROVIDER,
        )
        self.client.force_authenticate(provider)

        response = self.client.post(
            reverse("recharge-initiate"),
            {"amount": "10.00"},
            format="json",
        )

        self.assertEqual(response.status_code, 403)
        self.assertFalse(Recharge.objects.exists())

    def test_successful_callback_credits_wallet_and_records_ledger(self):
        recharge = Recharge.objects.create(
            user=self.user,
            amount=Decimal("25.00"),
            reference="test-success",
        )

        response = self.client.post(
            reverse("recharge-callback"),
            {
                "reference": recharge.reference,
                "amount": "25.00",
                "status": "SUCCESS",
            },
            format="json",
        )

        self.assertEqual(response.status_code, 200)
        recharge.refresh_from_db()
        self.user.wallet.refresh_from_db()
        self.assertEqual(recharge.status, Recharge.Status.SUCCESS)
        self.assertEqual(self.user.wallet.balance, Decimal("25.00"))
        self.assertEqual(WalletTransaction.objects.count(), 1)
        self.assertEqual(WalletTransaction.objects.get().reference, recharge.reference)

    def test_failed_callback_does_not_credit_wallet(self):
        recharge = Recharge.objects.create(
            user=self.user,
            amount=Decimal("25.00"),
            reference="test-failure",
        )

        response = self.client.post(
            reverse("recharge-callback"),
            {
                "reference": recharge.reference,
                "amount": "25.00",
                "status": "FAILED",
            },
            format="json",
        )

        self.assertEqual(response.status_code, 200)
        recharge.refresh_from_db()
        self.assertEqual(recharge.status, Recharge.Status.FAILED)
        self.assertEqual(self.user.wallet.balance, Decimal("0.00"))
        self.assertFalse(WalletTransaction.objects.exists())

    def test_repeated_failed_callback_does_not_create_ledger_entries(self):
        recharge = Recharge.objects.create(
            user=self.user,
            amount=Decimal("25.00"),
            reference="test-duplicate-failure",
        )
        callback = {
            "reference": recharge.reference,
            "amount": "25.00",
            "status": "FAILED",
        }

        first_response = self.client.post(
            reverse("recharge-callback"), callback, format="json"
        )
        second_response = self.client.post(
            reverse("recharge-callback"), callback, format="json"
        )

        self.assertEqual(first_response.status_code, 200)
        self.assertEqual(second_response.status_code, 200)
        recharge.refresh_from_db()
        self.assertEqual(recharge.status, Recharge.Status.FAILED)
        self.assertEqual(self.user.wallet.balance, Decimal("0.00"))
        self.assertFalse(WalletTransaction.objects.exists())

    def test_duplicate_success_callback_credits_once(self):
        recharge = Recharge.objects.create(
            user=self.user,
            amount=Decimal("25.00"),
            reference="test-duplicate",
        )
        callback = {
            "reference": recharge.reference,
            "amount": "25.00",
            "status": "SUCCESS",
        }

        first_response = self.client.post(
            reverse("recharge-callback"), callback, format="json"
        )
        second_response = self.client.post(
            reverse("recharge-callback"), callback, format="json"
        )

        self.assertEqual(first_response.status_code, 200)
        self.assertEqual(second_response.status_code, 200)
        self.user.wallet.refresh_from_db()
        self.assertEqual(self.user.wallet.balance, Decimal("25.00"))
        self.assertEqual(WalletTransaction.objects.count(), 1)

    def test_completed_recharge_cannot_be_transitioned_again(self):
        recharge = Recharge.objects.create(
            user=self.user,
            amount=Decimal("25.00"),
            reference="test-terminal",
            status=Recharge.Status.SUCCESS,
        )

        response = self.client.post(
            reverse("recharge-callback"),
            {
                "reference": recharge.reference,
                "amount": "25.00",
                "status": "FAILED",
            },
            format="json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["status"], Recharge.Status.SUCCESS)
        self.assertEqual(self.user.wallet.balance, Decimal("0.00"))

    def test_callback_rejects_mismatched_amount(self):
        recharge = Recharge.objects.create(
            user=self.user,
            amount=Decimal("25.00"),
            reference="test-amount-mismatch",
        )

        response = self.client.post(
            reverse("recharge-callback"),
            {
                "reference": recharge.reference,
                "amount": "24.99",
                "status": "SUCCESS",
            },
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.user.wallet.balance, Decimal("0.00"))
        recharge.refresh_from_db()
        self.assertEqual(recharge.status, Recharge.Status.PENDING)

    def test_callback_does_not_require_user_authentication(self):
        self.client.force_authenticate(user=None)
        recharge = Recharge.objects.create(
            user=self.user,
            amount=Decimal("5.00"),
            reference="anonymous-callback",
        )

        response = self.client.post(
            reverse("recharge-callback"),
            {
                "reference": recharge.reference,
                "amount": "5.00",
                "status": "SUCCESS",
            },
            format="json",
        )

        self.assertEqual(response.status_code, 200)

