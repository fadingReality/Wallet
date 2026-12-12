from django.urls import path

from .views import (
    RechargeCallbackView,
    RechargeInitiationView,
    WalletDetailView,
    WalletTransactionListView,
)

urlpatterns = [
    path("", WalletDetailView.as_view(), name="wallet-detail"),
    path("transactions/", WalletTransactionListView.as_view(), name="wallet-transactions"),
    path("recharges/", RechargeInitiationView.as_view(), name="recharge-initiate"),
    path("recharges/callback/", RechargeCallbackView.as_view(), name="recharge-callback"),
]
