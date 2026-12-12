from auditlog.registry import auditlog
from django.db import models
from django.db.models import Q

from apps.consultations.models import ConsultationSession
from apps.core.models import SoftDeleteModel
from apps.wallets.models import Wallet


class BillingTransaction(SoftDeleteModel):
    class Status(models.TextChoices):
        SUCCESS = "SUCCESS", "Success"
        FAILED = "FAILED", "Failed"

    consultation_session = models.ForeignKey(
        ConsultationSession,
        on_delete=models.PROTECT,
        related_name="billing_transactions",
    )
    wallet = models.ForeignKey(
        Wallet,
        on_delete=models.PROTECT,
        related_name="billing_transactions",
    )
    minute_number = models.PositiveIntegerField()
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    status = models.CharField(max_length=7, choices=Status.choices)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["consultation_session_id", "minute_number"]
        constraints = [
            models.UniqueConstraint(
                fields=["consultation_session", "minute_number"],
                name="billing_session_minute_uniq",
            ),
            models.CheckConstraint(
                condition=Q(minute_number__gt=0),
                name="billing_minute_positive",
            ),
            models.CheckConstraint(
                condition=Q(amount__gt=0),
                name="billing_amount_positive",
            ),
        ]

    def __str__(self):
        return (
            f"Session {self.consultation_session.pk} minute "
            f"{self.minute_number} ({self.status})"
        )


auditlog.register(BillingTransaction)
