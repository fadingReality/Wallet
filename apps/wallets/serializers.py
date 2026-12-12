from decimal import Decimal

from rest_framework import serializers

from .models import Recharge, WalletTransaction
from .services import initiate_recharge, process_recharge_callback


class WalletTransactionSerializer(serializers.ModelSerializer):
    class Meta:
        model = WalletTransaction
        fields = (
            "id",
            "transaction_type",
            "amount",
            "reference",
            "status",
            "description",
            "created_at",
        )
        read_only_fields = fields


class RechargeSerializer(serializers.ModelSerializer):
    class Meta:
        model = Recharge
        fields = ("id", "amount", "reference", "status", "created_at", "updated_at")
        read_only_fields = fields


class RechargeInitiationSerializer(serializers.Serializer):
    amount = serializers.DecimalField(
        max_digits=12,
        decimal_places=2,
        min_value=Decimal("0.01"),
    )
    reference = serializers.CharField(max_length=36, required=False, allow_blank=False)

    def create(self, validated_data):
        return initiate_recharge(user=validated_data.pop("user"), **validated_data)


class RechargeCallbackSerializer(serializers.Serializer):
    reference = serializers.CharField(max_length=36)
    amount = serializers.DecimalField(
        max_digits=12,
        decimal_places=2,
        min_value=Decimal("0.01"),
    )
    status = serializers.ChoiceField(choices=(Recharge.Status.SUCCESS, Recharge.Status.FAILED))

    def save(self, **kwargs):
        return process_recharge_callback(
            reference=self.validated_data["reference"],
            amount=self.validated_data["amount"],
            result=self.validated_data["status"],
        )
