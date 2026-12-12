from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError

from apps.core import clock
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

    session.started_at = clock.now()
    session.status = ConsultationSession.Status.IN_PROGRESS
    try:
        with transaction.atomic():
            session.save(update_fields=["started_at", "status", "updated_at"])
    except IntegrityError as exc:
        raise ValidationError(
            {"status": "The user already has an active consultation session."}
        ) from exc
    return session


def end_session(*, actor, session_id):
    from apps.billing.services import terminate_session

    return terminate_session(actor=actor, session_id=session_id)


def end_session_for_insufficient_balance(*, session_id):
    """Background task hook to end a session when its wallet can't cover another minute."""
    from apps.billing.services import end_session_for_insufficient_balance as end_for_balance

    return end_for_balance(session_id=session_id)
