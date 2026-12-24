"""Local and external sandbox instructions and signed provider events."""
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import database, models
from app.core import auth
from app.services import payments, razorpay_provider

router = APIRouter(dependencies=[Depends(payments.sandbox_only)])


class Order(BaseModel):
    model_config = ConfigDict(extra="forbid")
    repayment_id: UUID
    provider: Literal['sandbox', 'razorpay_test'] = 'sandbox'


@router.post("/payments/orders")
async def order(
    body: Order, response: Response,
    idempotency_key: str = Header(min_length=1, max_length=100),
    user=Depends(auth.get_current_user),
    db: AsyncSession = Depends(database.get_db),
):
    loan = await db.scalar(
        select(models.LoanApplication)
        .join(models.Repayment, models.Repayment.application_id == models.LoanApplication.id)
        .where(models.Repayment.id == body.repayment_id, models.LoanApplication.user_id == user.id)
        .with_for_update(of=models.LoanApplication).execution_options(populate_existing=True)
    )
    if loan is None:
        raise HTTPException(404, "Repayment not found")
    emi = await db.get(models.Repayment, body.repayment_id, with_for_update=True, populate_existing=True)
    if not emi or emi.application_id != loan.id:
        raise HTTPException(409, "Schedule changed")
    external = body.provider == razorpay_provider.PROVIDER
    if external:
        razorpay_provider.credentials()
    attempt, replay = await payments.reserve(
        db, loan, user.id, idempotency_key, emi=emi,
        remarks=razorpay_provider.PROVIDER if external else None,
    )
    if replay:
        response.headers["Idempotent-Replayed"] = "true"
    if attempt.status == "PENDING":
        response.status_code = 202
    if external:
        return await razorpay_provider.create(db, attempt, replay)
    result = payments.describe(attempt)
    await db.commit()
    return result


@router.post("/payments/webhooks/{provider}")
async def webhook(
    provider: str, request: Request,
    signature: str | None = Header(None, alias="X-Sandbox-Signature"),
    db: AsyncSession = Depends(database.get_db),
):
    if provider not in ("sandbox", razorpay_provider.PROVIDER):
        raise HTTPException(404, "Unknown provider")
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > 16384:
            raise HTTPException(413, "Event too large")
        raw.extend(chunk)
    if provider == razorpay_provider.PROVIDER:
        order_id = razorpay_provider.verify(bytes(raw), request.headers.get("X-Razorpay-Signature"))
        if order_id is None:
            return {"ignored": True}
        return await razorpay_provider.reconcile(db, order_id)
    notice = payments.verify(bytes(raw), signature)
    result = await payments.receive(db, notice, raw)
    await db.commit()
    return result


@router.get("/admin/payments/reconciliation")
async def cases(
    offset: int = Query(0, ge=0),
    admin=Depends(auth.require_permission("finance.reconcile")),
    db: AsyncSession = Depends(database.get_db),
):
    event = payments.Event
    rows = await db.execute(
        select(event, payments.Attempt.application_id)
        .outerjoin(payments.Attempt, payments.Attempt.id == event.attempt_id)
        .where(event.issue.is_not(None))
        .order_by(event.created_at.desc(), event.event_id).offset(offset).limit(100)
    )
    return [dict(event_id=e.event_id, attempt_id=e.attempt_id, application_id=loan_id,
                 amount_paise=e.amount_paise, status=e.status, issue=e.issue, created_at=e.created_at)
            for e, loan_id in rows]


@router.post("/admin/payments/reconciliation/razorpay_test/{order_id}")
async def reconcile_test_order(
    order_id: str,
    admin=Depends(auth.require_permission("finance.reconcile")),
    db: AsyncSession = Depends(database.get_db),
):
    return await razorpay_provider.reconcile(db, order_id)
