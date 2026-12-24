"""Local INR sandbox. All writes participate in the caller's transaction."""
from datetime import datetime, timezone
from decimal import Decimal
from hashlib import sha256
import hmac
import os
from types import SimpleNamespace
from typing import Literal
from uuid import UUID, uuid4

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import BigInteger, Column, DateTime, ForeignKey, String, Uuid, func, select
from sqlalchemy.exc import IntegrityError

from app import disbursement as payout, lifecycle, models
from app.core.runtime import settings
from app.services.audit import log_audit
from app.services.repayment_settlement import _settle_once


RAZORPAY_TEST = "razorpay_test"
RAZORPAY_EVENT_PREFIX = "rzp_test."


def is_external(attempt):
    return (attempt is not None and attempt.kind == "COLLECTION"
            and attempt.remarks == RAZORPAY_TEST)


class Attempt(models.Base):
    __tablename__ = "sandbox_payment_attempts"
    id = Column(Uuid, primary_key=True, default=uuid4)
    application_id = Column(ForeignKey("loan_applications.id"), nullable=False, index=True)
    actor_id = Column(Uuid, nullable=False)
    customer_id = Column(Uuid, nullable=False)
    kind = Column(String(12), nullable=False)
    target = Column(Uuid, nullable=False, index=True)
    # Cleared only on confirmed failure. One in-flight or settled attempt per target.
    reservation = Column(String(64), unique=True)
    request_key = Column(String(100), unique=True, nullable=False)
    fingerprint = Column(String(64), nullable=False)
    snapshot = Column(String(64))
    reference = Column(String(100))
    remarks = Column(String(1000))
    amount_paise = Column(BigInteger, nullable=False)
    status = Column(String(16), nullable=False, default="PENDING")
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class Event(models.Base):
    """Keep unmatched events too. A non-null issue is a reconciliation case."""
    __tablename__ = "sandbox_payment_events"
    event_id = Column(String(100), primary_key=True)
    attempt_id = Column(Uuid, index=True, nullable=False)
    digest = Column(String(64), nullable=False)
    status = Column(String(16), nullable=False)
    amount_paise = Column(BigInteger, nullable=False)
    issue = Column(String(64), index=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class Entry(models.Base):
    """One balanced debit/credit pair per settlement or compensating reversal."""
    __tablename__ = "sandbox_ledger_entries"
    event_id = Column(ForeignKey(Event.event_id), primary_key=True)
    attempt_id = Column(ForeignKey(Attempt.id), nullable=False, index=True)
    posting_key = Column(String(64), unique=True, nullable=False)
    debit = Column(String(32), nullable=False)
    credit = Column(String(32), nullable=False)
    amount_paise = Column(BigInteger, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class Notice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    event_id: str = Field(pattern=r"^[A-Za-z0-9_.-]{1,100}$")
    attempt_id: UUID
    currency: Literal["INR"]
    amount_paise: int = Field(strict=True, gt=0, le=2**63 - 1)
    status: Literal["PENDING", "SUCCESS", "FAILED", "REVERSED"]


def enabled():
    return (settings.environment in ("development", "test")
            and os.getenv("PAYMENT_MODE", "sandbox").strip().lower() == "sandbox")


def sandbox_only():
    if not enabled():
        raise HTTPException(403, "Sandbox payments disabled")


def verify(raw, signature):
    sandbox_only()
    secret = os.getenv("SANDBOX_PAYMENT_WEBHOOK_SECRET")
    if not secret or not secret.strip():
        raise HTTPException(503, "Sandbox signing secret unavailable")
    expected = hmac.digest(secret.encode(), raw, "sha256").hex()
    if not signature or not signature.isascii() or not hmac.compare_digest(expected, signature):
        raise HTTPException(401, "Invalid sandbox signature")
    try:
        return Notice.model_validate_json(raw)
    except ValidationError as exc:
        raise HTTPException(422, "Invalid sandbox event") from exc


def paise(value):
    amount = Decimal(str(value)) * 100
    if not amount.is_finite() or not 0 < amount < 2**63 or amount != int(amount):
        raise HTTPException(409, "Invalid scheduled amount")
    return int(amount)


def snapshot(evaluation):
    account = evaluation.bank_account
    fields = (evaluation.agreement.id, evaluation.terms, account.id, account.ifsc_code,
              account.account_number_encrypted, account.account_holder_name)
    return sha256(repr(fields).encode()).hexdigest()


def describe(attempt):
    return dict(provider=RAZORPAY_TEST if is_external(attempt) else "sandbox", attempt_id=attempt.id, application_id=attempt.application_id,
                kind=attempt.kind, status=attempt.status, amount_paise=attempt.amount_paise,
                currency="INR", created_at=attempt.created_at)


async def check_payout_hold(db, loan_id):
    if await db.scalar(select(Attempt.id).where(
            Attempt.application_id == loan_id, Attempt.kind == "PAYOUT",
            Attempt.status.in_(("REVIEW", "REVERSED")))):
        raise HTTPException(409, "Payout under review")


async def reserve(db, loan, actor, key, *, emi=None, reference=None, remarks=None):
    """Caller holds the application lock."""
    sandbox_only()
    if not key or not key.strip() or len(key) > 100:
        raise HTTPException(422, "Idempotency-Key required")
    kind = "COLLECTION" if emi else "PAYOUT"
    target = emi.id if emi else loan.id
    fingerprint = payout.request_fingerprint(target, reference, remarks)
    old = await db.scalar(select(Attempt).where(Attempt.request_key == key))
    if old:
        if (old.actor_id, old.kind, old.application_id, old.fingerprint) != (
                actor, kind, loan.id, fingerprint):
            raise HTTPException(409, "Idempotency-Key already used")
        return old, True
    reservation = f"{kind}:{target}"
    if await db.scalar(select(Attempt.id).where(Attempt.reservation == reservation)):
        raise HTTPException(409, "Payment already reserved or settled")
    if emi:
        await check_payout_hold(db, loan.id)
        lifecycle.require_status(loan.lifecycle_status, lifecycle.REPAYMENT_STATUSES, action="pay an EMI")
        if (emi.payment_status not in ("DUE", "OVERDUE") or emi.payment_amount
                or emi.payment_date or emi.payment_reference is not None):
            raise HTTPException(409, "EMI unavailable")
        amount = paise(emi.emi_amount)
        frozen = None
    else:
        if await payout.find_by_idempotency_key(db, key):
            raise HTTPException(409, "Existing disbursement key")
        evaluation = await payout.evaluate(db, loan, lock=True)
        if not evaluation.can_disburse:
            raise payout.DisbursementBlocked(evaluation)
        amount = paise(evaluation.terms.net_amount)
        frozen = snapshot(evaluation)
    attempt = Attempt(application_id=loan.id, actor_id=actor, customer_id=loan.user_id,
                      kind=kind, target=target, reservation=reservation, request_key=key,
                      fingerprint=fingerprint, snapshot=frozen, amount_paise=amount,
                      reference=reference, remarks=remarks)
    db.add(attempt)
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(409, "Payment reservation conflict") from exc
    return attempt, False


async def confirm_payout(db, application, attempt):
    evaluation = await payout.evaluate(db, application, lock=True)
    if (not evaluation.can_disburse or snapshot(evaluation) != attempt.snapshot
            or paise(evaluation.terms.net_amount) != attempt.amount_paise):
        raise HTTPException(409, "Payout conditions changed")
    admin_id = attempt.actor_id
    transaction_ref, remarks = attempt.reference, attempt.remarks
    idempotency_key, fingerprint = attempt.request_key, attempt.fingerprint
    terms = evaluation.terms
    account = evaluation.bank_account  # the verified bank account: the only payout target
    processed_at = datetime.now(timezone.utc)
    disbursed_on = payout.business_date(processed_at)
    schedule = payout.build_emi_schedule(terms, disbursed_on)
    utr = await payout.next_utr(db, disbursed_on)

    record = payout.new_disbursement(
        application, account, terms,
        admin_id=admin_id, utr=utr, processed_at=processed_at,
        transaction_ref=transaction_ref, remarks=remarks,
        idempotency_key=idempotency_key, fingerprint=fingerprint,
    )
    db.add(record)
    await db.flush()
    summary = payout.schedule_summary(schedule)
    # AGREEMENT_SIGNED -> DISBURSED; the prediction is not changed
    await lifecycle.transition(
        db,
        application,
        lifecycle.DISBURSED,
        actor_type="admin",
        actor_id=admin_id,
        event_type="DISBURSED",
        reason=f"Loan disbursed, UTR {utr}",
        details={
            "disbursement_id": record.id,
            "utr": utr,
            "net_amount": float(terms.net_amount),
            "first_due_date": summary["first_due_date"],
        },
        action="disburse the loan",
    )
    db.add_all(payout.schedule_rows(application.id, schedule))
    db.add(models.Notification(
        user_id=application.user_id,
        application_id=application.id,
        type="LOAN_DISBURSED",
        trigger="DISBURSEMENT_COMPLETED",
        message=(
            f"Sandbox payout confirmed: {payout.rupees(terms.net_amount)} was sent to your "
            f"{account.bank_name} account {account.account_number_masked} (UTR {utr}). Your first EMI "
            f"of {payout.rupees(schedule[0].emi)} is due on {schedule[0].due_date:%d %b %Y}."
        ),
    ))
    await log_audit(
        db, admin_id,
        models.AuditAction.LOAN_DISBURSED,
        entity_type="disbursement",
        entity_id=record.id,
        description=(
            f"Loan {lifecycle.tracking_ref(application.id)} disbursed: {payout.rupees(terms.net_amount)} "
            f"to {record.bank_name} account {record.account_number_masked}, UTR {utr}"
        ),
        metadata={
            "application_id": str(application.id),
            "utr": utr,
            "payout_mode": payout.PAYOUT_MODE,
            "principal_amount": float(terms.principal),
            "processing_fee": float(terms.processing_fee),
            "net_amount": float(terms.net_amount),
            "interest_rate": float(terms.annual_rate),
            "tenure_months": terms.tenure_months,
            "bank_account_id": str(account.id),
            "bank_name": record.bank_name,
            "account_number_masked": record.account_number_masked,
            "ifsc_code": record.ifsc_code,
            "emi_schedule": summary,
        },
        actor_type="admin",
    )
    await db.flush()


async def settle_success(db, loan, attempt):
    if loan.user_id != attempt.customer_id:
        raise HTTPException(409, "Customer changed")
    if attempt.kind == "PAYOUT":
        await confirm_payout(db, loan, attempt)
        return
    await check_payout_hold(db, loan.id)
    emi = await db.get(models.Repayment, attempt.target, with_for_update=True, populate_existing=True)
    if not emi or emi.application_id != loan.id or paise(emi.emi_amount) != attempt.amount_paise:
        raise HTTPException(409, "Schedule changed")
    payment = SimpleNamespace(repayment_id=emi.id, payment_method="SANDBOX",
                              payment_reference=f"SBX-{attempt.id}")
    await _settle_once(db, loan.user_id, payment, f"sandbox:{attempt.id}", attempt_id=attempt.id)


def post(db, attempt, event):
    debit, credit = "loan_receivable", "sandbox_cash"
    if (attempt.kind == "COLLECTION") != (event.status == "REVERSED"):
        debit, credit = credit, debit
    db.add(Entry(event_id=event.event_id, attempt_id=attempt.id,
                 posting_key=f"{attempt.id}:{event.status}", debit=debit, credit=credit,
                 amount_paise=attempt.amount_paise))
    attempt.status = event.status


async def apply_event(db, loan, attempt, event):
    if attempt is None:
        return "UNMATCHED"
    if attempt.amount_paise != event.amount_paise:
        return "AMOUNT_MISMATCH"
    if event.status == "REVERSED" and attempt.status == "SUCCESS":
        post(db, attempt, event)
        # Receipts are immutable. An officer must review corrections to the loan.
        return "REVERSAL_REVIEW"
    if attempt.status != "PENDING":
        return "DUPLICATE" if event.status == attempt.status else "OUT_OF_ORDER"
    if event.status == "FAILED":
        attempt.status = "FAILED"
        attempt.reservation = None
        return "FAILED"
    if event.status == "REVERSED":
        attempt.status = "REVIEW"
        return "EARLY_REVERSAL"
    if event.status == "SUCCESS":
        try:
            async with db.begin_nested():
                await settle_success(db, loan, attempt)
                await db.flush()
        except HTTPException as exc:
            if exc.status_code >= 500:
                raise
            attempt.status = "REVIEW"
            return "SETTLEMENT_CONFLICT"
        post(db, attempt, event)
    return None


async def receive(db, notice, raw, *, verified_order_id=None):
    sandbox_only()
    loan_id = await db.scalar(select(Attempt.application_id).where(Attempt.id == notice.attempt_id))
    loan = attempt = None
    if loan_id:
        loan = await db.get(models.LoanApplication, loan_id, with_for_update=True, populate_existing=True)
        attempt = await db.get(Attempt, notice.attempt_id, with_for_update=True, populate_existing=True)
    # Enforce provenance under the attempt lock, before inserting even a duplicate.
    if verified_order_id is None:
        if is_external(attempt) or notice.event_id.startswith(RAZORPAY_EVENT_PREFIX):
            raise HTTPException(409, "External test orders require provider verification")
    elif (not is_external(attempt) or not verified_order_id
          or attempt.reference != verified_order_id or notice.status != "SUCCESS"
          or notice.event_id != RAZORPAY_EVENT_PREFIX + verified_order_id):
        raise HTTPException(409, "Provider event does not match test order")
    event = Event(event_id=notice.event_id, attempt_id=notice.attempt_id, status=notice.status,
                  amount_paise=notice.amount_paise, digest=sha256(raw).hexdigest())
    try:
        async with db.begin_nested():
            db.add(event)
            await db.flush()
    except IntegrityError:
        old = await db.get(Event, notice.event_id)
        if not old or old.digest != event.digest:
            raise HTTPException(409, "Conflicting sandbox event ID")
        return dict(event_id=old.event_id, duplicate=True, issue=old.issue)
    event.issue = await apply_event(db, loan, attempt, event)
    await db.flush()
    return dict(event_id=event.event_id, duplicate=False, issue=event.issue)


async def reconcile(db, application_id):
    """Compare each instruction with its signed events and corresponding postings."""
    rows = (await db.execute(
        select(Attempt, Event, Entry)
        .outerjoin(Event, Event.attempt_id == Attempt.id)
        .outerjoin(Entry, Entry.event_id == Event.event_id)
        .where(Attempt.application_id == application_id)
        .order_by(Attempt.created_at, Event.created_at)
    )).all()
    report = {}
    for attempt, event, entry in rows:
        item = report.setdefault(attempt.id, dict(**describe(attempt), issues=[], net_paise=0,
                                                  postings=[]))
        if event and event.issue:
            item["issues"].append(event.issue)
        if entry:
            if (entry.attempt_id != attempt.id or entry.amount_paise != event.amount_paise
                    or entry.amount_paise != attempt.amount_paise
                    or {entry.debit, entry.credit} != {"sandbox_cash", "loan_receivable"}):
                item["issues"].append("LEDGER_MISMATCH")
            item["net_paise"] += entry.amount_paise * (1 if entry.debit == "sandbox_cash" else -1)
            item["postings"].append(dict(event_id=event.event_id, status=event.status,
                                         debit=entry.debit, credit=entry.credit,
                                         amount_paise=entry.amount_paise))
    for item in report.values():
        expected = {"SUCCESS": ["SUCCESS"], "REVERSED": ["SUCCESS", "REVERSED"]}.get(item["status"], [])
        net = item["amount_paise"] if item["status"] == "SUCCESS" else 0
        if item["kind"] == "PAYOUT":
            net = -net
        if (net != item["net_paise"]
                or sorted(p["status"] for p in item["postings"]) != sorted(expected)):
            item["issues"].append("LEDGER_MISMATCH")
        if item["status"] == "PENDING":
            item["issues"].append("PENDING")
    return list(report.values())
