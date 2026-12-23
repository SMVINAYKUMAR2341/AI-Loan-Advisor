"""Atomic simulated EMI settlement. The request session may already contain auth reads."""
import asyncio
import random
from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app import lifecycle, models
from app.services.audit import log_audit


async def settle(db, customer_id, payment, key=None):
    """Retry only transactions the database explicitly aborted."""
    for attempt in range(3):
        try:
            result = await _settle_once(db, customer_id, payment, key)
            await db.commit()
            return result
        except DBAPIError as exc:
            await db.rollback()
            state = getattr(exc.orig, "sqlstate", None) or getattr(exc.orig, "pgcode", None)
            if state not in {"40001", "40P01", "55P03"}:
                raise
            if attempt == 2:
                raise HTTPException(503, "Payment busy. Retry with the same key.",
                                    headers={"Retry-After": "1"}) from exc
            await asyncio.sleep(random.uniform(.02, .06) * 2**attempt)
        except Exception:
            await db.rollback()
            raise


async def _settle_once(db, customer_id, payment, key):
    method = payment.payment_method.strip()
    ref = payment.payment_reference.strip() if payment.payment_reference is not None else None
    if not method or len(method) > 50 or (ref is not None and (not ref.strip() or len(ref) > 100)):
        raise HTTPException(422, "Invalid payment method or reference")
    if key is not None and (not key.strip() or len(key) > 128):
        raise HTTPException(422, "Invalid Idempotency-Key")

    loan, emi = models.LoanApplication, models.Repayment
    by_id = hasattr(payment, "repayment_id")
    if by_id:
        loan_id = await db.scalar(select(emi.application_id).where(emi.id == payment.repayment_id))
        if loan_id is None:
            raise HTTPException(404, "Repayment not found")
        target = emi.id == payment.repayment_id
    else:
        loan_id = payment.application_id
        target = emi.emi_number == payment.emi_number

    # Serialize even different instalments so the final payment closes the loan once.
    application = await db.scalar(select(loan).where(loan.id == loan_id)
                                  .with_for_update().execution_options(populate_existing=True))
    if application is None or application.user_id != customer_id:
        if by_id:
            raise HTTPException(403, "Access denied")
        raise HTTPException(404, "Application not found or does not belong to you")
    rows = (await db.scalars(select(emi).where(emi.application_id == loan_id, target)
                             .with_for_update().execution_options(populate_existing=True))).all()
    if not rows:
        raise HTTPException(404, "EMI not found")
    if len(rows) != 1:
        raise HTTPException(409, "Ambiguous EMI schedule")
    row = rows[0]
    amount = Decimal(str(row.emi_amount))
    if (not amount.is_finite() or amount <= 0 or amount.as_tuple().exponent < -2
            or (not by_id and Decimal(str(payment.amount)) != amount)):
        raise HTTPException(409, "Invalid or mismatched scheduled EMI amount")

    request_key = f"key:{key}" if key else f"ref:{ref}" if ref else f"emi:{row.id}"
    params = dict(customer=str(customer_id), key=request_key, emi=str(row.id),
                  reference=ref or f"TXN{uuid4().hex.upper()}", supplied=ref)
    # Unique constraints arbitrate simultaneous key/reference use across loans.
    claimed = await db.scalar(text("""
        INSERT INTO repayment_receipts
            (customer_id, request_key, repayment_id, payment_reference, supplied_reference)
        VALUES (:customer, :key, :emi, :reference, :supplied)
        ON CONFLICT DO NOTHING RETURNING request_key
    """), params)
    if claimed is None:
        await db.refresh(row)
        receipt = (await db.execute(text("""
            SELECT repayment_id, supplied_reference, payment_reference FROM repayment_receipts
            WHERE customer_id = :customer AND request_key = :key
        """), params)).first()
        if (not receipt or str(receipt.repayment_id) != str(row.id)
                or receipt.supplied_reference != ref or row.payment_method != method
                or row.payment_status != "PAID" or row.payment_amount != row.emi_amount
                or row.payment_reference != receipt.payment_reference):
            raise HTTPException(409, "Conflicting payment key, reference or instalment")
    else:
        if (row.payment_status not in ("DUE", "OVERDUE") or row.payment_amount
                or row.payment_reference is not None or row.payment_date is not None):
            raise HTTPException(409, "EMI already paid or unavailable for full payment")
        lifecycle.require_status(application.lifecycle_status, lifecycle.REPAYMENT_STATUSES,
                                 action="pay an EMI")
        if not by_id and await db.scalar(select(models.LoanPrediction.id).where(
                models.LoanPrediction.application_id == loan_id)) is None:
            raise HTTPException(400, "Loan prediction missing")
        row.payment_status = "PAID"
        row.payment_amount = row.emi_amount
        row.payment_method = method
        row.payment_reference = params["reference"]
        row.payment_date = datetime.now(timezone.utc)
        await log_audit(db, customer_id, models.AuditAction.EMI_PAYMENT_SUCCESS,
                        "repayment", row.id, f"Paid EMI #{row.emi_number} of ₹{row.emi_amount}",
                        metadata={"amount": row.emi_amount, "emi_number": row.emi_number,
                                  "payment_method": method}, actor_type="customer")
        await lifecycle.sync_repayment(db, application, actor_type="customer", actor_id=customer_id,
                                       details={"repayment_id": str(row.id), "emi_number": row.emi_number})

    if by_id:
        return dict(success=True, message="Payment successful", payment_reference=row.payment_reference,
                    emi_number=row.emi_number, amount_paid=row.payment_amount, payment_date=row.payment_date)
    return dict(message=f"EMI #{row.emi_number} payment successful", repayment_id=str(row.id),
                amount=row.payment_amount, payment_reference=row.payment_reference)


async def reconcile(db, loan_id):
    """Single statement snapshot. Never infer bank settlement from local records."""
    rows = (await db.execute(text("""
        SELECT l.lifecycle_status, d.status AS payout_status, d.amount,
               d.user_id = l.user_id AS owns_payout, a.loan_amount, a.processing_fee,
               a.tenure_months, r.emi_number, r.principal_component, r.emi_amount,
               r.payment_status, r.payment_amount, c.repayment_id AS receipt,
               c.customer_id = l.user_id AND c.payment_reference = r.payment_reference AS matched
        FROM loan_applications l
        LEFT JOIN loan_agreements a ON a.application_id = l.id AND a.user_id = l.user_id
        LEFT JOIN disbursements d ON d.application_id = l.id AND d.status IS DISTINCT FROM 'FAILED'
        LEFT JOIN repayments r ON r.application_id = l.id
        LEFT JOIN repayment_receipts c ON c.repayment_id = r.id
        WHERE l.id = :loan_id ORDER BY r.emi_number
    """), {"loan_id": loan_id})).all()
    if not rows:
        raise HTTPException(404, "Application not found")
    first = rows[0]
    scheduled = [row for row in rows if row.emi_number is not None]
    issues = set()
    if first.payout_status != "COMPLETED" or not first.owns_payout:
        issues.add("PAYOUT_UNCONFIRMED")
    if first.loan_amount is None:
        issues.add("AGREEMENT_MISSING")
    else:
        from app.services.emi_schedule import money
        principal = money(first.loan_amount)
        if first.amount is None or money(first.amount) != principal - money(first.processing_fee or 0):
            issues.add("PAYOUT_AMOUNT")
        if (len(scheduled) != first.tenure_months
                or any(r.emi_number != i for i, r in enumerate(scheduled, 1))
                or sum(money(r.principal_component) for r in scheduled) != principal):
            issues.add("SCHEDULE_MISMATCH")
    paid = 0
    for row in scheduled:
        if row.payment_status == "PAID":
            paid += 1
            if not row.matched or row.payment_amount != row.emi_amount:
                issues.add("PAYMENT_MISMATCH")
        elif row.receipt is not None or row.payment_amount:
            issues.add("UNSETTLED_PAYMENT")
    expected = "CLOSED" if paid and paid == len(scheduled) else "REPAYING" if paid else "DISBURSED"
    if first.lifecycle_status != expected:
        issues.add("LIFECYCLE_MISMATCH")
    return {"application_id": str(loan_id), "scheduled": len(scheduled),
            "paid": paid, "issues": sorted(issues)}
