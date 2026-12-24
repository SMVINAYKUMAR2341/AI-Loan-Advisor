"""Owner-scoped sandbox servicing. Every posting shares the EMI transaction."""
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import database, lifecycle, models
from app.core import auth
from app.disbursement import business_date, COMPLETED
from app.services import mandates, payments, repayment_settlement
from app.services.emi_schedule import agreement_terms, build_emi_schedule, money
from app.services.prepayment import Revision, quote, snapshot, version

router = APIRouter(prefix="/servicing", dependencies=[Depends(payments.sandbox_only)])
customer = Depends(auth.get_current_user)
session = Depends(database.get_db)


class Confirmation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    quote_id: str = Field(pattern=r"^[a-f0-9]{64}$")
    mode: Literal["lower_emi", "shorter_term", "foreclosure"]
    amount: Decimal | None = Field(None, gt=0, max_digits=15, decimal_places=2)
    simulate: Literal[True]


async def history(db, loan):
    return (await db.scalars(select(Revision).where(
        Revision.application_id == loan.id).order_by(Revision.id))).all()


async def reconcile(db, loan, revisions):
    ledger = await payments.reconcile(db, loan.id)
    if any(a["status"] not in ("SUCCESS", "FAILED") or
           set(a["issues"]) - ({"FAILED"} if a["status"] == "FAILED" else set())
           for a in ledger):
        raise HTTPException(409, "Resolve pending payments or ledger discrepancies first")
    report = await repayment_settlement.reconcile(db, loan.id)
    if report["issues"]:
        raise HTTPException(409, "Reconcile the loan and payment receipts first")
    settled = {str(a["attempt_id"]): a["amount_paise"] for a in ledger
               if a["kind"] == "COLLECTION" and a["status"] == "SUCCESS"}
    for rev in revisions:
        if settled.get(rev.receipt["attempt_id"]) != rev.receipt["amount_paise"]:
            raise HTTPException(409, "Missing settlement posting")


async def current(db, loan, revisions, amount):
    agreement, payout, emi = models.LoanAgreement, models.Disbursement, models.Repayment
    records = (await db.execute(
        select(agreement, payout, emi).select_from(agreement)
        .join(payout, payout.application_id == agreement.application_id)
        .join(emi, emi.application_id == agreement.application_id)
        .where(agreement.application_id == loan.id, agreement.user_id == loan.user_id,
               agreement.signed_at.is_not(None), agreement.consent_given.is_(True),
               payout.user_id == loan.user_id, payout.status == COMPLETED,
               payout.processed_at.is_not(None)).order_by(emi.emi_number).with_for_update())).all()
    if not records or loan.lifecycle_status not in lifecycle.DISBURSED_STAGES:
        raise HTTPException(404, "No eligible loan schedule found")
    signed, paid, _ = records[0]
    rows = [r[2] for r in records]
    await reconcile(db, loan, revisions)
    try:
        terms = agreement_terms(signed)
        archived = revisions[-1].after if revisions else None
        if (money(paid.amount) != terms.net_amount or
                sum(money(r.principal_component) for r in rows) != terms.principal):
            raise ValueError("Principal or payout mismatch")
        original = revisions[0].before if revisions else snapshot(rows)
        signed_schedule = build_emi_schedule(terms, business_date(paid.processed_at))
        if (len(original) != len(signed_schedule) or any(
                saved[1:] != [r.number, r.due_date.isoformat(), str(money(r.principal)),
                              str(money(r.interest)), str(money(r.outstanding)), str(money(r.emi))]
                for saved, r in zip(original, signed_schedule))):
            raise ValueError("Original schedule differs from signed terms")
        if loan.lifecycle_status == lifecycle.CLOSED:
            if (any(r.payment_status != "PAID" or not r.payment_date or not r.payment_reference or r.late_fee for r in rows)
                    or rows[-1].outstanding_principal != 0
                    or (archived and snapshot(rows) != archived) or await mandates.active(db, loan)):
                raise ValueError("Closure requires reconciliation or AutoPay cancellation")
            return dict(closed=True, application_id=str(loan.id)), rows
        return quote(loan.id, terms, rows, business_date(paid.processed_at),
                     business_date(datetime.now(timezone.utc)), amount, revised=archived,
                     settlements={v.receipt["row_id"] for v in revisions}), rows
    except (InvalidOperation, ValueError) as exc:
        raise HTTPException(409, str(exc) if isinstance(exc, ValueError) else "Invalid schedule amounts") from exc


@router.get("/{application_id}/prepayment")
async def prepayment(application_id: UUID, response: Response,
                     amount: Decimal | None = Query(None, gt=0, max_digits=15, decimal_places=2),
                     user: models.User = customer, db: AsyncSession = session):
    response.headers["Cache-Control"] = "no-store"
    loan = await mandates.owned(db, application_id, user.id)
    result, _ = await current(db, loan, await history(db, loan), amount)
    return result


@router.post("/{application_id}/prepayment")
async def confirm(application_id: UUID, body: Confirmation, response: Response,
                  user: models.User = customer, db: AsyncSession = session):
    response.headers["Cache-Control"] = "no-store"
    loan = await mandates.owned(db, application_id, user.id)
    revisions = list(await history(db, loan))
    fingerprint = version([body.mode, money(body.amount or 0)])
    for rev in revisions:
        if rev.quote_id == body.quote_id:
            if rev.receipt["selection"] != fingerprint:
                raise HTTPException(409, "Quote already used for another selection")
            response.headers["Idempotent-Replayed"] = "true"
            return rev.receipt

    q, rows = await current(db, loan, revisions, body.amount)
    if q.get("quote_id") != body.quote_id:
        raise HTTPException(409, "Quote expired. Refresh the schedule.")
    closing = body.mode == "foreclosure"
    option = next((o for o in q["options"] if o["mode"] == body.mode), None)
    if closing != (body.amount is None) or (not closing and not option):
        raise HTTPException(409, "Request a fresh quote for this selection")
    before = snapshot(rows)
    paid = rows[:-q["remaining_months"]]
    for row in rows[len(paid):]:
        await db.delete(row)
    await db.flush()
    principal = q["principal"] if closing else q["prepayment"]
    settlement = models.Repayment(application_id=loan.id, emi_number=len(paid)+1,
        due_date=date.fromisoformat(q["as_of"]), principal_component=float(principal),
        interest_component=float(q["accrued_interest"]), emi_amount=float(principal+q["accrued_interest"]),
        outstanding_principal=float(q["principal"]-principal))
    future = [models.Repayment(application_id=loan.id, emi_number=r["number"],
        due_date=date.fromisoformat(r["due_date"]), emi_amount=float(r["emi"]),
        principal_component=float(r["principal"]), interest_component=float(r["interest"]),
        outstanding_principal=float(r["outstanding"])) for r in (option["schedule"] if option else [])]
    db.add_all([settlement, *future])
    await db.flush()
    mandate = await mandates.active(db, loan)
    if mandate:
        await mandates.revoke(db, loan, mandate.id)
    attempt, replay = await payments.reserve(db, loan, user.id, "revision:"+body.quote_id, emi=settlement)
    if replay or attempt.amount_paise != payments.paise(principal+q["accrued_interest"]):
        raise HTTPException(409, "Settlement conflict")
    # Local simulator only. The client cannot supply an event, reference or cleared amount.
    event = payments.Event(event_id=f"simulation-{attempt.id}", attempt_id=attempt.id,
        status="SUCCESS", amount_paise=attempt.amount_paise, digest=version([attempt.id, body.quote_id]))
    db.add(event)
    await db.flush()
    if await payments.apply_event(db, loan, attempt, event):
        raise HTTPException(409, "Sandbox settlement failed")
    await db.flush()
    await db.refresh(loan)
    if (loan.lifecycle_status == lifecycle.CLOSED) != closing:
        raise HTTPException(409, "Unexpected settlement state")
    receipt = dict(quote_id=body.quote_id, selection=fingerprint, mode=body.mode,
        previous_version=q["schedule_version"], version=option["version"] if option else version([body.quote_id, "closed"]),
        row_id=str(settlement.id), attempt_id=str(attempt.id), amount_paise=attempt.amount_paise,
        as_of=q["as_of"], closed=closing, autopay_revoked=bool(mandate))
    revision = Revision(application_id=loan.id, quote_id=body.quote_id, before=before,
                        after=snapshot([*paid, settlement, *future]), receipt=receipt)
    db.add(revision)
    await db.flush()
    await current(db, loan, [*revisions, revision], None)
    await db.commit()
    return receipt


@router.get("/{application_id}/closure-certificate")
async def certificate(application_id: UUID, user: models.User = customer, db: AsyncSession = session):
    loan = await mandates.owned(db, application_id, user.id)
    state, rows = await current(db, loan, await history(db, loan), None)
    if not state.get("closed"):
        raise HTTPException(409, "Loan is still active")
    lines = ["SANDBOX ONLY - Loan closure certificate and final statement",
             f"Application {application_id}", "Status CLOSED | Balance INR 0.00",
             "Paid on | Principal INR | Interest INR | Total INR | Reference"]
    for r in rows:
        lines.append(f"{business_date(r.payment_date)} | {r.principal_component:.2f} | "
                     f"{r.interest_component:.2f} | {r.payment_amount:.2f} | {r.payment_reference}")
    return Response("\n".join(lines), media_type="text/plain", headers={
        "Cache-Control": "no-store", "Content-Disposition": f'attachment; filename="closure-{application_id}.txt"'})
