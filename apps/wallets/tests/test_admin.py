from django.contrib import admin
from django.test import RequestFactory, TestCase
from django.urls import reverse

from apps.accounts.models import Customer, User, UserProfile
from apps.wallets.models import Recharge, Wallet, WalletTransaction


class AdminRegistrationTests(TestCase):
    def test_domain_models_are_registered(self):
        for model in (
            User,
            Customer,
            UserProfile,
            Wallet,
            WalletTransaction,
            Recharge,
        ):
            with self.subTest(model=model.__name__):
                self.assertTrue(admin.site.is_registered(model))

    def test_custom_user_add_form_is_available(self):
        admin_user = User.objects.create_superuser(
            email="admin@example.com",
            password="secure-password-1",
        )
        self.client.force_login(admin_user)

        response = self.client.get(reverse("admin:accounts_user_add"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "password1")

    def test_wallet_admin_is_read_only_and_includes_soft_deleted_rows(self):
        model_admin = admin.site._registry[Wallet]
        request = RequestFactory().get("/admin/wallets/wallet/")
        user = User.objects.create_user(
            email="wallet-owner@example.com",
            password="secure-password-1",
        )
        wallet = user.wallet
        wallet.delete()

        self.assertFalse(model_admin.has_add_permission(request))
        self.assertEqual(
            set(model_admin.get_readonly_fields(request)),
            {field.name for field in Wallet._meta.fields},
        )
        self.assertTrue(model_admin.get_queryset(request).filter(pk=wallet.pk).exists())
