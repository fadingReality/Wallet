from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError

from apps.wallets.models import Wallet

from .models import ConsultationSession


User = get_user_model()
MINIMUM_START_MINUTES = 5


def _get_locked_session(session_id):
    try:
        return ConsultationSession.objects.select_for_update().get(pk=session_id)
    except ConsultationSession.DoesNotExist as exc:
        raise NotFound("Consultation session was not found.") from exc


def _require_user(actor):
    if not actor.is_authenticated or actor.role != "USER":
        raise PermissionDenied("Only user accounts may perform this operation.")


def _require_provider(actor):
    if not actor.is_authenticated or actor.role != "PROVIDER":
        raise PermissionDenied("Only provider accounts may perform this operation.")


@transaction.atomic
def create_session(*, user, per_minute_cost):
    _require_user(user)
    return ConsultationSession.objects.create(
        user=user,
        per_minute_cost=per_minute_cost,
    )


@transaction.atomic
def assign_provider(*, actor, session_id, provider_id):
    if not actor.is_authenticated or not actor.is_staff:
        raise PermissionDenied("Only staff may assign a consultation provider.")

    try:
        provider = User.objects.select_for_update().get(pk=provider_id)
    except User.DoesNotExist as exc:
        raise ValidationError({"provider": "The selected provider does not exist."}) from exc

    if provider.role != "PROVIDER":
        raise ValidationError({"provider": "The selected account is not a provider."})

    session = _get_locked_session(session_id)
    if session.status != ConsultationSession.Status.UNASSIGNED:
        raise ValidationError({"status": "Only unassigned sessions can be assigned."})

    session.provider = provider
    session.status = ConsultationSession.Status.ASSIGNED
    session.save(update_fields=["provider", "status", "updated_at"])
    return session


@transaction.atomic
def accept_session(*, actor, session_id):
    _require_provider(actor)
    session = _get_locked_session(session_id)
    if session.provider_id != actor.pk:
        raise PermissionDenied("Only the assigned provider may accept this session.")
    if session.status != ConsultationSession.Status.ASSIGNED:
        raise ValidationError({"status": "Only assigned sessions can be accepted."})

    session.status = ConsultationSession.Status.ACCEPTED_BY_PROVIDER
    session.save(update_fields=["status", "updated_at"])
    return session


@transaction.atomic
def start_session(*, actor, session_id):
    _require_user(actor)
    session = _get_locked_session(session_id)
    if session.user_id != actor.pk:
        raise PermissionDenied("Only the session owner may start this session.")
    if session.status != ConsultationSession.Status.ACCEPTED_BY_PROVIDER:
        raise ValidationError(
            {"status": "The provider must accept the session before it can start."}
        )

    User.objects.select_for_update().get(pk=actor.pk)
    try:
        wallet = Wallet.objects.select_for_update().get(user_id=session.user_id)
    except Wallet.DoesNotExist as exc:
        raise ValidationError({"wallet": "The session owner does not have a wallet."}) from exc

    if ConsultationSession.objects.filter(
        user_id=session.user_id,
        status=ConsultationSession.Status.IN_PROGRESS,
    ).exists():
        raise ValidationError(
            {"status": "The user already has an active consultation session."}
        )

    minimum_balance = session.per_minute_cost * MINIMUM_START_MINUTES
    if wallet.balance < minimum_balance:
        raise ValidationError(
            {
                "wallet": (
                    "Insufficient wallet balance. At least "
                    f"{minimum_balance:.2f} is required to start this session."
                )
            }
        )

    session.started_at = timezone.now()
    session.status = ConsultationSession.Status.IN_PROGRESS
    try:
        with transaction.atomic():
            session.save(update_fields=["started_at", "status", "updated_at"])
    except IntegrityError as exc:
        raise ValidationError(
            {"status": "The user already has an active consultation session."}
        ) from exc
    return session


def _finish_session(session, *, ended_by, ending_reason):
    if session.started_at is None:
        raise ValidationError({"status": "The active session has no start time."})
    session.ended_at = timezone.now()
    session.ended_by = ended_by
    session.ending_reason = ending_reason
    session.status = ConsultationSession.Status.COMPLETED
    session.actual_duration_seconds = max(
        0,
        int((session.ended_at - session.started_at).total_seconds()),
    )
    session.save(
        update_fields=[
            "ended_at",
            "ended_by",
            "ending_reason",
            "status",
            "actual_duration_seconds",
            "updated_at",
        ]
    )
    return session


@transaction.atomic
def end_session(*, actor, session_id):
    if not actor.is_authenticated or actor.role not in ("USER", "PROVIDER"):
        raise PermissionDenied("Only the session owner or assigned provider may end it.")

    session = _get_locked_session(session_id)
    if actor.role == "USER":
        if session.user_id != actor.pk:
            raise PermissionDenied("Only the session owner may end this session.")
        ended_by = ConsultationSession.EndedBy.USER
        reason = ConsultationSession.EndingReason.USER_REQUEST
    else:
        if session.provider_id != actor.pk:
            raise PermissionDenied("Only the assigned provider may end this session.")
        ended_by = ConsultationSession.EndedBy.PROVIDER
        reason = ConsultationSession.EndingReason.PROVIDER_REQUEST

    if session.status != ConsultationSession.Status.IN_PROGRESS:
        raise ValidationError({"status": "Only active sessions can be ended."})
    return _finish_session(session, ended_by=ended_by, ending_reason=reason)


@transaction.atomic
def end_session_for_insufficient_balance(*, session_id):
    """Background task hook to end a session when its wallet can't cover another minute."""
    session = _get_locked_session(session_id)
    if session.status != ConsultationSession.Status.IN_PROGRESS:
        raise ValidationError({"status": "Only active sessions can be ended."})
    try:
        wallet = Wallet.objects.select_for_update().get(user_id=session.user_id)
    except Wallet.DoesNotExist as exc:
        raise ValidationError({"wallet": "The session owner does not have a wallet."}) from exc
    if wallet.balance >= session.per_minute_cost:
        raise ValidationError(
            {"wallet": "The wallet can cover the next billable minute."}
        )
    return _finish_session(
        session,
        ended_by=ConsultationSession.EndedBy.SYSTEM,
        ending_reason=ConsultationSession.EndingReason.INSUFFICIENT_BALANCE,
    )
