import logging
from decimal import Decimal, InvalidOperation
from uuid import uuid4

from django.db import IntegrityError, transaction
from rest_framework.exceptions import ValidationError

from .models import Recharge, Wallet, WalletTransaction

CURRENCY_UNIT = Decimal("0.01")
logger = logging.getLogger(__name__)


def _validate_amount(amount):
    if isinstance(amount, float):
        raise ValidationError({"amount": "Use a decimal value, not a floating-point number."})
    try:
        amount = Decimal(str(amount))
    except (TypeError, ValueError, ArithmeticError) as exc:
        raise ValidationError({"amount": "Enter a valid monetary amount."}) from exc
    if not amount.is_finite() or amount <= 0:
        raise ValidationError({"amount": "Amount must be positive with at most 2 decimals."})
    if amount >= Decimal("10000000000"):
        raise ValidationError({"amount": "Amount exceeds the supported wallet limit."})
    try:
        has_currency_precision = amount.quantize(CURRENCY_UNIT) == amount
    except InvalidOperation as exc:
        raise ValidationError(
            {"amount": "Amount must be positive with at most 2 decimals."}
        ) from exc
    if not has_currency_precision:
        raise ValidationError({"amount": "Amount must be positive with at most 2 decimals."})
    return amount


@transaction.atomic
def credit_wallet(wallet, amount, reference, description=""):
    amount = _validate_amount(amount)
    if WalletTransaction.objects.filter(reference=reference).exists():
        raise ValidationError({"reference": "This transaction reference already exists."})

    locked_wallet = Wallet.objects.select_for_update().get(pk=wallet.pk)
    try:
        ledger_entry = WalletTransaction.objects.create(
            wallet=locked_wallet,
            transaction_type=WalletTransaction.TransactionType.CREDIT,
            amount=amount,
            reference=reference,
            status=WalletTransaction.Status.SUCCESS,
            description=description,
        )
    except IntegrityError as exc:
        raise ValidationError({"reference": "This transaction reference already exists."}) from exc
    locked_wallet.balance += amount
    locked_wallet.save(update_fields=["balance", "updated_at"])
    logger.info("Wallet credited wallet_id=%s reference=%s", locked_wallet.pk, reference)
    return locked_wallet, ledger_entry


@transaction.atomic
def debit_wallet(wallet, amount, reference, description=""):
    amount = _validate_amount(amount)
    if WalletTransaction.objects.filter(reference=reference).exists():
        raise ValidationError({"reference": "This transaction reference already exists."})

    locked_wallet = Wallet.objects.select_for_update().get(pk=wallet.pk)
    if locked_wallet.balance < amount:
        raise ValidationError({"amount": "Insufficient wallet balance."})

    try:
        ledger_entry = WalletTransaction.objects.create(
            wallet=locked_wallet,
            transaction_type=WalletTransaction.TransactionType.DEBIT,
            amount=amount,
            reference=reference,
            status=WalletTransaction.Status.SUCCESS,
            description=description,
        )
    except IntegrityError as exc:
        raise ValidationError({"reference": "This transaction reference already exists."}) from exc
    locked_wallet.balance -= amount
    locked_wallet.save(update_fields=["balance", "updated_at"])
    logger.info("Wallet debited wallet_id=%s reference=%s", locked_wallet.pk, reference)
    return locked_wallet, ledger_entry


@transaction.atomic
def initiate_recharge(user, amount, reference=None):
    amount = _validate_amount(amount)
    reference = reference or str(uuid4())
    try:
        recharge = Recharge.objects.create(user=user, amount=amount, reference=reference)
    except IntegrityError as exc:
        raise ValidationError({"reference": "This recharge reference already exists."}) from exc
    logger.info("Recharge initiated recharge_id=%s user_id=%s", recharge.pk, user.pk)
    return recharge


@transaction.atomic
def process_recharge_callback(reference, amount, result):
    amount = _validate_amount(amount)
    try:
        recharge = Recharge.objects.select_for_update().get(reference=reference)
    except Recharge.DoesNotExist as exc:
        raise ValidationError({"reference": "Recharge reference was not found."}) from exc

    if recharge.amount != amount:
        raise ValidationError({"amount": "Callback amount does not match the recharge."})

    if recharge.status != Recharge.Status.PENDING:
        logger.info(
            "Recharge callback ignored recharge_id=%s status=%s",
            recharge.pk,
            recharge.status,
        )
        return recharge

    if result == Recharge.Status.SUCCESS:
        credit_wallet(
            recharge.user.wallet,
            recharge.amount,
            recharge.reference,
            description="Wallet recharge",
        )
    elif result != Recharge.Status.FAILED:
        raise ValidationError({"status": "Status must be SUCCESS or FAILED."})

    recharge.status = result
    recharge.save(update_fields=["status", "updated_at"])
    logger.info("Recharge completed recharge_id=%s status=%s", recharge.pk, result)
    return recharge
