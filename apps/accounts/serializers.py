from django.contrib.auth import get_user_model
from rest_framework import serializers


class RegistrationSerializer(serializers.ModelSerializer):
    password = serializers.CharField(write_only=True, min_length=8)

    class Meta:
        model = get_user_model()
        fields = ("id", "email", "password", "role")
        read_only_fields = ("id",)

    def create(self, validated_data):
        user_model = get_user_model()
        return user_model.objects.create_user(**validated_data)
