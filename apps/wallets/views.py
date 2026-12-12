from rest_framework import generics
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.permissions import IsEndUser

from .models import WalletTransaction
from .serializers import (
    RechargeCallbackSerializer,
    RechargeInitiationSerializer,
    RechargeSerializer,
    WalletTransactionSerializer,
)


class WalletDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        wallet = request.user.wallet
        return Response({"id": wallet.pk, "balance": wallet.balance})


class WalletTransactionListView(generics.ListAPIView):
    serializer_class = WalletTransactionSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return WalletTransaction.objects.filter(wallet__user=self.request.user)


class RechargeInitiationView(APIView):
    permission_classes = [IsAuthenticated, IsEndUser]

    def post(self, request):
        serializer = RechargeInitiationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        recharge = serializer.save(user=request.user)
        return Response(RechargeSerializer(recharge).data, status=201)


class RechargeCallbackView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        serializer = RechargeCallbackSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        recharge = serializer.save()
        return Response(RechargeSerializer(recharge).data)
