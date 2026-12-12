from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as DjangoUserAdmin
from django.contrib.auth.forms import UserChangeForm, UserCreationForm

from .models import Customer, User, UserProfile


class UserAdminCreationForm(UserCreationForm):
    class Meta(UserCreationForm.Meta):
        model = User
        fields = ("email", "role")


class UserAdminChangeForm(UserChangeForm):
    class Meta(UserChangeForm.Meta):
        model = User
        fields = "__all__"


class SoftDeleteAdmin(admin.ModelAdmin):
    list_filter = ("is_deleted",)
    readonly_fields = ("is_deleted", "deleted_at")

    def get_queryset(self, request):
        return self.model.all_objects.get_queryset()


@admin.register(User)
class UserAdmin(DjangoUserAdmin, SoftDeleteAdmin):
    add_form = UserAdminCreationForm
    form = UserAdminChangeForm
    list_display = ("email", "role", "is_staff", "is_active", "is_deleted")
    list_filter = ("role", "is_staff", "is_active", "is_deleted")
    search_fields = ("email",)
    ordering = ("email",)
    filter_horizontal = ("groups", "user_permissions")
    fieldsets = (
        (None, {"fields": ("email", "password")}),
        (
            "Permissions",
            {
                "fields": (
                    "role",
                    "is_active",
                    "is_staff",
                    "is_superuser",
                    "groups",
                    "user_permissions",
                )
            },
        ),
        ("Extra data", {"fields": ("extra_data", "is_deleted", "deleted_at")}),
        ("Dates", {"fields": ("last_login", "date_joined")}),
    )
    add_fieldsets = (
        (
            None,
            {
                "classes": ("wide",),
                "fields": (
                    "email",
                    "role",
                    "password1",
                    "password2",
                    "is_staff",
                    "is_superuser",
                ),
            },
        ),
    )
    readonly_fields = ("is_deleted", "deleted_at", "last_login", "date_joined")


@admin.register(Customer)
class CustomerAdmin(SoftDeleteAdmin):
    list_display = ("user", "created_at", "is_deleted")
    search_fields = ("user__email",)
    readonly_fields = ("created_at", "updated_at", "is_deleted", "deleted_at")


@admin.register(UserProfile)
class UserProfileAdmin(SoftDeleteAdmin):
    list_display = ("user", "created_at", "is_deleted")
    search_fields = ("user__email",)
    readonly_fields = ("created_at", "updated_at", "is_deleted", "deleted_at")
