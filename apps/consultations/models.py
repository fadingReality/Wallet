from auditlog.registry import auditlog
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q

from apps.core.models import SoftDeleteModel


class ConsultationSession(SoftDeleteModel):
    class Status(models.TextChoices):
        UNASSIGNED = "UNASSIGNED", "Unassigned"
        ASSIGNED = "ASSIGNED", "Assigned"
        ACCEPTED_BY_PROVIDER = "ACCEPTED_BY_PROVIDER", "Accepted by provider"
        IN_PROGRESS = "IN_PROGRESS", "In progress"
        COMPLETED = "COMPLETED", "Completed"
        CANCELLED = "CANCELLED", "Cancelled"

    class EndedBy(models.TextChoices):
        USER = "USER", "User"
        PROVIDER = "PROVIDER", "Provider"
        SYSTEM = "SYSTEM", "System"

    class EndingReason(models.TextChoices):
        USER_REQUEST = "USER_REQUEST", "User request"
        PROVIDER_REQUEST = "PROVIDER_REQUEST", "Provider request"
        INSUFFICIENT_BALANCE = "INSUFFICIENT_BALANCE", "Insufficient balance"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="consultation_sessions",
    )
    provider = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="provided_consultation_sessions",
        null=True,
        blank=True,
    )
    status = models.CharField(
        max_length=24,
        choices=Status.choices,
        default=Status.UNASSIGNED,
        db_index=True,
    )
    per_minute_cost = models.DecimalField(max_digits=12, decimal_places=2)
    started_at = models.DateTimeField(null=True, blank=True)
    ended_at = models.DateTimeField(null=True, blank=True)
    ended_by = models.CharField(max_length=8, choices=EndedBy.choices, blank=True)
    ending_reason = models.CharField(
        max_length=24,
        choices=EndingReason.choices,
        blank=True,
    )
    actual_duration_seconds = models.PositiveIntegerField(default=0)
    billed_minutes = models.PositiveIntegerField(default=0)
    total_amount_billed = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(per_minute_cost__gt=0),
                name="consult_session_cost_positive",
            ),
            models.UniqueConstraint(
                fields=["user"],
                condition=Q(status="IN_PROGRESS"),
                name="consult_active_user_uniq",
            ),
        ]

    def save(self, *args, **kwargs):
        if self.pk:
            previous = (
                type(self).all_objects.filter(pk=self.pk)
                .values("started_at", "per_minute_cost")
                .first()
            )
            if (
                previous
                and previous["started_at"] is not None
                and previous["per_minute_cost"] != self.per_minute_cost
            ):
                raise ValidationError(
                    {"per_minute_cost": "Session pricing cannot change after it starts."}
                )
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"Consultation {self.pk} ({self.status})"


auditlog.register(ConsultationSession)
