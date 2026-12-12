from decimal import Decimal

from django.contrib.auth import get_user_model
from rest_framework import serializers

from .models import ConsultationSession
from .services import create_session


User = get_user_model()


class ConsultationSessionSerializer(serializers.ModelSerializer):
    class Meta:
        model = ConsultationSession
        fields = (
            "id",
            "user",
            "provider",
            "status",
            "per_minute_cost",
            "started_at",
            "ended_at",
            "ended_by",
            "ending_reason",
            "actual_duration_seconds",
            "billed_minutes",
            "total_amount_billed",
            "created_at",
            "updated_at",
        )
        read_only_fields = fields


class ConsultationSessionCreateSerializer(serializers.Serializer):
    per_minute_cost = serializers.DecimalField(
        max_digits=12,
        decimal_places=2,
        min_value=Decimal("0.01"),
    )

    def create(self, validated_data):
        return create_session(
            user=self.context["request"].user,
            per_minute_cost=validated_data["per_minute_cost"],
        )

    def validate(self, attrs):
        unexpected_fields = set(self.initial_data) - {"per_minute_cost"}
        if unexpected_fields:
            errors = {
                field: (
                    "A provider can only be assigned by staff."
                    if field == "provider"
                    else "This field cannot be set when creating a session."
                )
                for field in unexpected_fields
            }
            raise serializers.ValidationError(errors)
        return attrs

    def to_representation(self, instance):
        return ConsultationSessionSerializer(instance).data


class AssignProviderSerializer(serializers.Serializer):
    provider = serializers.PrimaryKeyRelatedField(queryset=User.objects.all())
