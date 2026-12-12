from dataclasses import dataclass
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.db.models import Max, Sum
from django.utils import timezone
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError

from apps.consultations.models import ConsultationSession
from apps.core import clock
from apps.wallets.models import Wallet
from apps.wallets.services import debit_wallet

from .models import BillingTransaction


@dataclass(frozen=True)
class BillingResult:
    session_id: int
    billed_minutes: int
    amount_charged: Decimal
    wallet_balance: Decimal
    session_status: str
    ending_reason: str


def _lock_session(session_id):
    try:
        return ConsultationSession.objects.select_for_update().get(pk=session_id)
    except ConsultationSession.DoesNotExist as exc:
        raise NotFound("Consultation session was not found.") from exc


def _lock_wallet(session):
    try:
        return Wallet.objects.select_for_update().get(user_id=session.user_id)
    except Wallet.DoesNotExist as exc:
        raise ValidationError({"wallet": "The session owner does not have a wallet."}) from exc


def _get_now(now):
    current_time = clock.now() if now is None else now
    if timezone.is_naive(current_time):
        raise ValidationError({"time": "Billing requires a timezone-aware timestamp."})
    return current_time


def _elapsed_seconds(started_at, current_time):
    elapsed = current_time - started_at
    return max(0, elapsed.days * 86400 + elapsed.seconds)


def _sync_billing_totals(session):
    totals = BillingTransaction.all_objects.filter(
        consultation_session=session,
        status=BillingTransaction.Status.SUCCESS,
    ).aggregate(
        last_minute=Max("minute_number"),
        total=Sum("amount"),
    )
    session.billed_minutes = totals["last_minute"] or 0
    session.total_amount_billed = totals["total"] or Decimal("0.00")


def _finish_session(session, *, current_time, ended_by, ending_reason):
    if session.started_at is None:
        raise ValidationError({"status": "The active session has no start time."})
    session.status = ConsultationSession.Status.COMPLETED
    session.ended_at = current_time
    session.ended_by = ended_by
    session.ending_reason = ending_reason
    session.actual_duration_seconds = _elapsed_seconds(session.started_at, current_time)
    session.save(
        update_fields=[
            "status",
            "ended_at",
            "ended_by",
            "ending_reason",
            "actual_duration_seconds",
            "billed_minutes",
            "total_amount_billed",
            "updated_at",
        ]
    )


def _record_failed_minute(session, wallet, minute_number, current_time):
    try:
        with transaction.atomic():
            BillingTransaction.objects.create(
                consultation_session=session,
                wallet=wallet,
                minute_number=minute_number,
                amount=session.per_minute_cost,
                status=BillingTransaction.Status.FAILED,
            )
    except IntegrityError as exc:
        existing = BillingTransaction.all_objects.filter(
            consultation_session=session,
            minute_number=minute_number,
        ).first()
        if existing and existing.status == BillingTransaction.Status.SUCCESS:
            _sync_billing_totals(session)
            wallet.refresh_from_db()
            return False
        if existing is None:
            raise ValidationError(
                {"billing": "Could not record the failed billing minute."}
            ) from exc

    _finish_session(
        session,
        current_time=current_time,
        ended_by=ConsultationSession.EndedBy.SYSTEM,
        ending_reason=ConsultationSession.EndingReason.INSUFFICIENT_BALANCE,
    )
    return True


def _bill_elapsed_minutes(session, wallet, current_time):
    if session.started_at is None:
        raise ValidationError({"status": "The active session has no start time."})

    session.actual_duration_seconds = _elapsed_seconds(session.started_at, current_time)
    _sync_billing_totals(session)
    elapsed_minutes = session.actual_duration_seconds // 60
    amount_charged = Decimal("0.00")

    for minute_number in range(session.billed_minutes + 1, elapsed_minutes + 1):
        existing = BillingTransaction.all_objects.filter(
            consultation_session=session,
            minute_number=minute_number,
        ).first()
        if existing:
            if existing.status == BillingTransaction.Status.SUCCESS:
                _sync_billing_totals(session)
                wallet.refresh_from_db()
                continue
            _finish_session(
                session,
                current_time=current_time,
                ended_by=ConsultationSession.EndedBy.SYSTEM,
                ending_reason=ConsultationSession.EndingReason.INSUFFICIENT_BALANCE,
            )
            break

        if wallet.balance < session.per_minute_cost:
            ended = _record_failed_minute(
                session,
                wallet,
                minute_number,
                current_time,
            )
            if ended:
                break
            continue

        reference = f"consultation-{session.pk}-minute-{minute_number}"
        try:
            with transaction.atomic():
                BillingTransaction.objects.create(
                    consultation_session=session,
                    wallet=wallet,
                    minute_number=minute_number,
                    amount=session.per_minute_cost,
                    status=BillingTransaction.Status.SUCCESS,
                )
                wallet, _ = debit_wallet(
                    wallet,
                    session.per_minute_cost,
                    reference,
                    description=(
                        f"Consultation session {session.pk}, minute {minute_number}"
                    ),
                )
        except IntegrityError as exc:
            existing = BillingTransaction.all_objects.filter(
                consultation_session=session,
                minute_number=minute_number,
            ).first()
            if existing and existing.status == BillingTransaction.Status.SUCCESS:
                _sync_billing_totals(session)
                wallet.refresh_from_db()
                continue
            raise ValidationError(
                {"billing": "A billing record already exists for this minute."}
            ) from exc

        session.billed_minutes = minute_number
        session.total_amount_billed += session.per_minute_cost
        amount_charged += session.per_minute_cost

    if (
        session.status == ConsultationSession.Status.IN_PROGRESS
        and wallet.balance < session.per_minute_cost
    ):
        _finish_session(
            session,
            current_time=current_time,
            ended_by=ConsultationSession.EndedBy.SYSTEM,
            ending_reason=ConsultationSession.EndingReason.INSUFFICIENT_BALANCE,
        )
    elif session.status == ConsultationSession.Status.IN_PROGRESS:
        session.save(
            update_fields=[
                "billed_minutes",
                "total_amount_billed",
                "actual_duration_seconds",
                "updated_at",
            ]
        )
    return amount_charged


def _validate_billing_actor(actor, session):
    if not actor.is_authenticated:
        raise PermissionDenied("Authentication is required to trigger billing.")
    if actor.is_staff:
        return
    if actor.role == "USER" and session.user_id == actor.pk:
        return
    if actor.role == "PROVIDER" and session.provider_id == actor.pk:
        return
    raise PermissionDenied("Only the session owner, assigned provider, or staff may bill it.")


def _validate_termination_actor(actor, session):
    if not actor.is_authenticated:
        raise PermissionDenied("Authentication is required to end this session.")
    if actor.role == "USER" and session.user_id == actor.pk:
        return (
            ConsultationSession.EndedBy.USER,
            ConsultationSession.EndingReason.USER_REQUEST,
        )
    if actor.role == "PROVIDER" and session.provider_id == actor.pk:
        return (
            ConsultationSession.EndedBy.PROVIDER,
            ConsultationSession.EndingReason.PROVIDER_REQUEST,
        )
    raise PermissionDenied("Only the session owner or assigned provider may end it.")


@transaction.atomic
def bill_session(*, actor, session_id, now=None):
    session = _lock_session(session_id)
    _validate_billing_actor(actor, session)
    if session.status != ConsultationSession.Status.IN_PROGRESS:
        raise ValidationError({"status": "Only active sessions can be billed."})

    current_time = _get_now(now)
    wallet = _lock_wallet(session)
    amount_charged = _bill_elapsed_minutes(session, wallet, current_time)
    wallet.refresh_from_db()
    return BillingResult(
        session_id=session.pk,
        billed_minutes=session.billed_minutes,
        amount_charged=amount_charged,
        wallet_balance=wallet.balance,
        session_status=session.status,
        ending_reason=session.ending_reason,
    )


@transaction.atomic
def terminate_session(*, actor, session_id, now=None):
    session = _lock_session(session_id)
    ended_by, ending_reason = _validate_termination_actor(actor, session)
    if session.status != ConsultationSession.Status.IN_PROGRESS:
        raise ValidationError({"status": "Only active sessions can be ended."})

    current_time = _get_now(now)
    wallet = _lock_wallet(session)
    _bill_elapsed_minutes(session, wallet, current_time)
    if session.status == ConsultationSession.Status.IN_PROGRESS:
        _finish_session(
            session,
            current_time=current_time,
            ended_by=ended_by,
            ending_reason=ending_reason,
        )
    return session


@transaction.atomic
def end_session_for_insufficient_balance(*, session_id, now=None):
    session = _lock_session(session_id)
    if session.status != ConsultationSession.Status.IN_PROGRESS:
        raise ValidationError({"status": "Only active sessions can be ended."})

    current_time = _get_now(now)
    wallet = _lock_wallet(session)
    _bill_elapsed_minutes(session, wallet, current_time)
    if session.status == ConsultationSession.Status.IN_PROGRESS:
        raise ValidationError(
            {"wallet": "The wallet can cover the next billable minute."}
        )
    return session
