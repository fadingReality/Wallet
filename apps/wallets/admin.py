from django.contrib import admin

from .models import Recharge, Wallet, WalletTransaction


class ReadOnlySoftDeleteAdmin(admin.ModelAdmin):
    list_filter = ("is_deleted",)
    readonly_fields = ()

    def get_queryset(self, request):
        return self.model.all_objects.get_queryset()

    def get_readonly_fields(self, request, obj=None):
        return tuple(field.name for field in self.model._meta.fields)

    def has_add_permission(self, request):
        return False


@admin.register(Wallet)
class WalletAdmin(ReadOnlySoftDeleteAdmin):
    list_display = ("user", "balance", "updated_at", "is_deleted")
    search_fields = ("user__email",)


@admin.register(WalletTransaction)
class WalletTransactionAdmin(ReadOnlySoftDeleteAdmin):
    list_display = (
        "reference",
        "wallet",
        "transaction_type",
        "amount",
        "status",
        "created_at",
    )
    search_fields = ("reference", "wallet__user__email")
    list_filter = ("transaction_type", "status", "is_deleted")


@admin.register(Recharge)
class RechargeAdmin(ReadOnlySoftDeleteAdmin):
    list_display = ("reference", "user", "amount", "status", "created_at", "is_deleted")
    search_fields = ("reference", "user__email")
    list_filter = ("status", "is_deleted")
