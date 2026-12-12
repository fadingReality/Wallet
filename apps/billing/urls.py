from django.urls import path

from .views import BillConsultationSessionView

urlpatterns = [
    path("bill/", BillConsultationSessionView.as_view(), name="session-bill"),
]
