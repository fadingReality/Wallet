from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .serializers import BillingResultSerializer
from .services import bill_session


class BillConsultationSessionView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, session_id):
        result = bill_session(actor=request.user, session_id=session_id)
        return Response(BillingResultSerializer(result).data)
