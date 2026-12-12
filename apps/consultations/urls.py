from django.urls import include, path

from .views import (
    AcceptConsultationSessionView,
    AssignConsultationProviderView,
    ConsultationSessionDetailView,
    ConsultationSessionListCreateView,
    EndConsultationSessionView,
    StartConsultationSessionView,
)

urlpatterns = [
    path("", ConsultationSessionListCreateView.as_view(), name="session-list"),
    path("<int:session_id>/", include("apps.billing.urls")),
    path("<int:pk>/", ConsultationSessionDetailView.as_view(), name="session-detail"),
    path(
        "<int:pk>/assign/",
        AssignConsultationProviderView.as_view(),
        name="session-assign",
    ),
    path(
        "<int:pk>/accept/",
        AcceptConsultationSessionView.as_view(),
        name="session-accept",
    ),
    path(
        "<int:pk>/start/",
        StartConsultationSessionView.as_view(),
        name="session-start",
    ),
    path(
        "<int:pk>/end/",
        EndConsultationSessionView.as_view(),
        name="session-end",
    ),
]
