from decimal import Decimal

from rest_framework import serializers

from apps.consultations.models import ConsultationSession


class BillingResultSerializer(serializers.Serializer):
    session_id = serializers.IntegerField()
    billed_minutes = serializers.IntegerField()
    amount_charged = serializers.DecimalField(max_digits=12, decimal_places=2)
    wallet_balance = serializers.DecimalField(max_digits=12, decimal_places=2)
    session_status = serializers.ChoiceField(choices=ConsultationSession.Status.choices)
    ending_reason = serializers.CharField(allow_blank=True)

    def to_representation(self, instance):
        return super().to_representation(
            {
                "session_id": instance.session_id,
                "billed_minutes": instance.billed_minutes,
                "amount_charged": instance.amount_charged or Decimal("0.00"),
                "wallet_balance": instance.wallet_balance,
                "session_status": instance.session_status,
                "ending_reason": instance.ending_reason,
            }
        )
