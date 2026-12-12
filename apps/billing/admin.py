from django.contrib import admin

from .models import BillingTransaction


@admin.register(BillingTransaction)
class BillingTransactionAdmin(admin.ModelAdmin):
    list_display = (
        "consultation_session",
        "wallet",
        "minute_number",
        "amount",
        "status",
        "created_at",
        "is_deleted",
    )
    list_filter = ("status", "is_deleted")
    search_fields = (
        "consultation_session__user__email",
        "consultation_session__provider__email",
    )

    def get_queryset(self, request):
        return self.model.all_objects.select_related(
            "consultation_session",
            "wallet",
        )

    def get_readonly_fields(self, request, obj=None):
        return tuple(field.name for field in self.model._meta.fields)

    def has_add_permission(self, request):
        return False
