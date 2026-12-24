"""Sandbox authorization history. Callers commit while holding the loan lock."""
from datetime import datetime, timezone
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import BigInteger, Column, DateTime, ForeignKey, String, Uuid, select

from app import lifecycle, models
from app.disbursement import business_date
from app.services import payments


class Mandate(models.Base):
    __tablename__ = "sandbox_payment_mandates"
    id = Column(Uuid, primary_key=True, default=uuid4)
    application_id = Column(ForeignKey("loan_applications.id"), nullable=False, index=True)
    customer_id = Column(Uuid, nullable=False)
    # NULL on revocation so a fresh authorization can be recorded.
    active_loan = Column(Uuid, unique=True)
    method = Column(String(8), nullable=False)
    limit_paise = Column(BigInteger, nullable=False)
    authorized_at = Column(DateTime(timezone=True), nullable=False)
    revoked_at = Column(DateTime(timezone=True))


async def owned(db, application_id, actor, *, lock=True):
    payments.sandbox_only()
    loan = models.LoanApplication
    query = select(loan).where(loan.id == application_id, loan.user_id == actor)
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    row = await db.scalar(query)
    if row is None:
        raise HTTPException(404, "Loan not found")
    return row


async def active(db, loan):
    return await db.scalar(select(Mandate).where(
        Mandate.active_loan == loan.id, Mandate.customer_id == loan.user_id))


async def next_emi(db, loan, *, lock=False):
    emi = models.Repayment
    query = select(emi).where(
        emi.application_id == loan.id, emi.payment_status.in_(("DUE", "OVERDUE"))
    ).order_by(emi.due_date, emi.emi_number).limit(1)
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    return await db.scalar(query)


def today():
    return business_date(datetime.now(timezone.utc))


async def state(db, loan):
    mandate = await active(db, loan)
    eligible = loan.lifecycle_status in lifecycle.REPAYMENT_STATUSES
    emi = await next_emi(db, loan) if eligible else None
    reserved = await db.scalar(select(payments.Attempt.status).where(
        payments.Attempt.reservation == f"COLLECTION:{emi.id}")) if emi else None
    return dict(provider="sandbox", application_id=loan.id, eligible=eligible,
                mandate=mandate and dict(id=mandate.id, method=mandate.method,
                                         limit_paise=mandate.limit_paise, status="ACTIVE"),
                next_emi=emi and dict(id=emi.id, due_date=emi.due_date,
                                      amount_paise=payments.paise(emi.emi_amount),
                                      reservation=reserved, due=emi.due_date <= today()))


async def authorize(db, loan, method, limit):
    lifecycle.require_status(loan.lifecycle_status, lifecycle.REPAYMENT_STATUSES, action="enable AutoPay")
    await payments.check_payout_hold(db, loan.id)
    current = await active(db, loan)
    if current:
        if (current.method, current.limit_paise) != (method, limit):
            raise HTTPException(409, "Cancel the current mandate before changing it.")
        return
    emi = await next_emi(db, loan, lock=True)
    if not emi or payments.paise(emi.emi_amount) > limit:
        raise HTTPException(409, "The limit must cover the next scheduled EMI.")
    db.add(Mandate(application_id=loan.id, active_loan=loan.id, customer_id=loan.user_id,
                   method=method, limit_paise=limit, authorized_at=datetime.now(timezone.utc)))
    await db.flush()


async def require_active(db, loan, mandate_id):
    row = await active(db, loan)
    if not row or row.id != mandate_id:
        raise HTTPException(409, "Mandate inactive or changed. Refresh AutoPay.")
    return row


async def revoke(db, loan, mandate_id):
    row = await require_active(db, loan, mandate_id)
    row.active_loan = None
    row.revoked_at = datetime.now(timezone.utc)
    await db.flush()


async def reserve_due(db, loan, mandate_id, repayment_id, request_id):
    row = await require_active(db, loan, mandate_id)
    lifecycle.require_status(loan.lifecycle_status, lifecycle.REPAYMENT_STATUSES, action="run AutoPay")
    emi = await next_emi(db, loan, lock=True)
    if not emi or emi.id != repayment_id or emi.due_date > today():
        raise HTTPException(409, "This EMI is no longer next or is not due yet.")
    if payments.paise(emi.emi_amount) > row.limit_paise:
        raise HTTPException(409, "EMI exceeds the authorized limit.")
    return await payments.reserve(db, loan, loan.user_id, f"autopay:{row.id}:{request_id}",
                                  emi=emi, remarks=f"Sandbox AutoPay {row.id}")
