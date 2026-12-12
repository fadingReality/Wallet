from django.contrib import admin

from .models import ConsultationSession


@admin.register(ConsultationSession)
class ConsultationSessionAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "user",
        "provider",
        "status",
        "per_minute_cost",
        "started_at",
        "ended_at",
        "is_deleted",
    )
    list_filter = ("status", "is_deleted")
    search_fields = ("user__email", "provider__email")

    def get_queryset(self, request):
        return self.model.all_objects.select_related("user", "provider")

    def get_readonly_fields(self, request, obj=None):
        return tuple(field.name for field in self.model._meta.fields)

    def has_add_permission(self, request):
        return False
