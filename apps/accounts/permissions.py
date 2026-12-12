from rest_framework.permissions import BasePermission


class IsEndUser(BasePermission):
    message = "Only user accounts may initiate wallet recharges."

    def has_permission(self, request, view):
        return bool(
            request.user
            and request.user.is_authenticated
            and request.user.role == "USER"
        )
