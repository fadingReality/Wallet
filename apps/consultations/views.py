from rest_framework import generics
from rest_framework.permissions import IsAdminUser, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import ConsultationSession
from .serializers import (
    AssignProviderSerializer,
    ConsultationSessionCreateSerializer,
    ConsultationSessionSerializer,
)
from .services import accept_session, assign_provider, end_session, start_session


def _visible_sessions(user):
    queryset = ConsultationSession.objects.select_related("user", "provider")
    if user.is_staff:
        return queryset
    if user.role == "USER":
        return queryset.filter(user=user)
    if user.role == "PROVIDER":
        return queryset.filter(provider=user)
    return queryset.none()


class ConsultationSessionListCreateView(generics.ListCreateAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = ConsultationSessionSerializer

    def get_serializer_class(self):
        if self.request.method == "POST":
            return ConsultationSessionCreateSerializer
        return ConsultationSessionSerializer

    def get_queryset(self):
        return _visible_sessions(self.request.user)


class ConsultationSessionDetailView(generics.RetrieveAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = ConsultationSessionSerializer

    def get_queryset(self):
        return _visible_sessions(self.request.user)


class AssignConsultationProviderView(APIView):
    permission_classes = [IsAdminUser]

    def post(self, request, pk):
        serializer = AssignProviderSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        session = assign_provider(
            actor=request.user,
            session_id=pk,
            provider_id=serializer.validated_data["provider"].pk,
        )
        return Response(ConsultationSessionSerializer(session).data)


class ConsultationSessionTransitionView(APIView):
    permission_classes = [IsAuthenticated]
    transition = None

    def post(self, request, pk):
        session = self.transition(actor=request.user, session_id=pk)
        return Response(ConsultationSessionSerializer(session).data)


class AcceptConsultationSessionView(ConsultationSessionTransitionView):
    transition = staticmethod(accept_session)


class StartConsultationSessionView(ConsultationSessionTransitionView):
    transition = staticmethod(start_session)


class EndConsultationSessionView(ConsultationSessionTransitionView):
    transition = staticmethod(end_session)
