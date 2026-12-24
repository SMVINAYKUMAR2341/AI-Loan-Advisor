from uuid import UUID
from datetime import datetime, timezone
from sqlalchemy import func
from app.disbursement import business_date
from app.services.emi_schedule import money
from fastapi import Query
from app import lifecycle
from app.services.repayment_settlement import settle
from typing import Annotated
from fastapi import APIRouter
from fastapi import Depends
from fastapi import HTTPException
from fastapi import Header
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from typing import List
from typing import Optional
from app.core import auth
from app import database
from app import models
from app import schemas


router = APIRouter()


def _today():
    return business_date(datetime.now(timezone.utc))


def _status(row, today):
    if row.payment_status in ("DUE", "OVERDUE") and row.due_date:
        return "OVERDUE" if row.due_date < today else "DUE"
    return row.payment_status


def _simulation_enabled():
    from app.core.runtime import settings
    return settings.environment in ("development", "test")


def _require_simulation():
    if not _simulation_enabled():
        raise HTTPException(403, "Simulated settlement is disabled in production")



@router.get("/repayments/me")
async def get_my_repayments(
    user: models.User = Depends(auth.get_current_user),
    db: AsyncSession = Depends(database.get_db)
):
    """Get all EMI repayments for the current user across all loans"""
    # Join with LoanApplication to ensure we get repayments for this user's loans
    query = (
        select(models.Repayment)
        .join(models.LoanApplication)
        .where(models.LoanApplication.user_id == user.id,
               models.LoanApplication.lifecycle_status.in_(lifecycle.DISBURSED_STAGES))
        .order_by(models.Repayment.due_date.desc())
    )
    result = await db.execute(query)
    repayments = result.scalars().all()

    from app.services.payments import enabled
    sandbox_servicing = enabled()
    today = _today()
    return [{
        "id": str(r.id),
        "application_id": str(r.application_id),
        "emi_number": r.emi_number,
        "due_date": r.due_date.isoformat(),
        "emi_amount": r.emi_amount,
        "payment_status": _status(r, today),
        "simulation_enabled": _simulation_enabled(),
        "sandbox_servicing": sandbox_servicing,
        "payment_date": r.payment_date.isoformat() if r.payment_date else None,
        "payment_amount": r.payment_amount,
        "payment_reference": r.payment_reference,
        "payment_method": r.payment_method
    } for r in repayments]


@router.post("/repayments")
async def make_emi_payment(
    repayment_data: schemas.RepaymentCreate,
    user: models.User = Depends(auth.get_current_user),
    db: AsyncSession = Depends(database.get_db),
    idempotency_key: Annotated[Optional[str], Header(alias="Idempotency-Key")] = None,
):
    _require_simulation()
    return await settle(db, user.id, repayment_data, idempotency_key)


@router.get("/admin/repayments")
async def get_all_repayments(
    current_admin = Depends(auth.require_permission("finance.read")),
    db: AsyncSession = Depends(database.get_db),
    page_size: Optional[int] = Query(None, ge=1, le=500),
    after_id: Optional[UUID] = None,
):
    """
    Admin view of all EMI repayments across all customers: the instalments of
    the EMI schedules that disbursements store, paid ones first (latest payment
    first), then the unpaid ones by due date. Supply page_size for stable ID pagination.
    """
    query = (
        select(models.Repayment, models.User.first_name, models.User.last_name,
               models.User.customer_id, models.User.mobile_number, models.User.id.label("user_id"))
        .join(models.LoanApplication, models.Repayment.application_id == models.LoanApplication.id)
        .join(models.User, models.LoanApplication.user_id == models.User.id)
    )
    if page_size is not None:
        # Payment status and due dates may change while an officer pages.
        # Use only the immutable primary key for the cursor.
        if after_id is not None:
            query = query.where(models.Repayment.id > after_id)
        query = query.order_by(models.Repayment.id).limit(page_size)
    else:
        query = query.order_by(
            models.Repayment.payment_date.desc().nulls_last(),
            models.Repayment.due_date,
            models.Repayment.emi_number,
        ).limit(100)
    result = await db.execute(query)
    rows = result.all()

    today = _today()
    return [{
        "id": str(r.id),
        "application_id": str(r.application_id),
        "user_id": str(user_id),
        "customer_name": f"{first_name} {last_name}",
        "customer_id": customer_id,
        "mobile_number": mobile_number,
        "emi_number": r.emi_number,
        "emi_amount": r.emi_amount,
        "payment_amount": r.payment_amount,
        "payment_status": _status(r, today),
        "payment_method": r.payment_method,
        "payment_reference": r.payment_reference,
        "payment_date": r.payment_date.isoformat() if r.payment_date else None,
        "due_date": r.due_date.isoformat() if r.due_date else None,
        # The names the admin portal's EMI tracking page reads (src/lib/api.ts getRepayments).
        "amount": r.payment_amount if r.payment_status == "PAID" and r.payment_amount is not None else r.emi_amount,
        "status": _status(r, today),
        "paid_at": r.payment_date.isoformat() if r.payment_date else None,
    } for r, first_name, last_name, customer_id, mobile_number, user_id in rows]


@router.get("/repayments/upcoming", response_model=List[schemas.UpcomingEMIResponse])
async def get_upcoming_emis(
    current_user: Optional[models.User] = Depends(auth.get_optional_user),
    db: AsyncSession = Depends(database.get_db)
):
    """Get upcoming EMIs for current user - returns empty if not logged in"""
    if current_user is None:
        return []
    loan, emi = models.LoanApplication, models.Repayment
    ranked = (
        select(loan.id.label("loan_id"), loan.loan_purpose, emi.emi_number,
               emi.due_date, emi.emi_amount,
               func.row_number().over(
                   partition_by=emi.application_id,
                   order_by=(emi.due_date, emi.emi_number, emi.id),
               ).label("position"))
        .join(emi, emi.application_id == loan.id)
        .where(loan.user_id == current_user.id, emi.payment_status.in_(("DUE", "OVERDUE")))
        .subquery()
    )
    rows = await db.execute(select(ranked).where(ranked.c.position == 1)
                            .order_by(ranked.c.due_date, ranked.c.loan_id))
    today = _today()
    return [schemas.UpcomingEMIResponse(
        application_id=row.loan_id,
        loan_type=row.loan_purpose or "Personal Loan",
        emi_number=row.emi_number,
        due_date=row.due_date,
        emi_amount=row.emi_amount,
        days_until_due=(row.due_date - today).days,
        is_overdue=row.due_date < today,
    ) for row in rows]


@router.get("/repayments/{application_id}", response_model=schemas.EMIScheduleResponse)
async def get_emi_schedule(
    application_id: str,
    current_user: Optional[models.User] = Depends(auth.get_optional_user),
    db: AsyncSession = Depends(database.get_db)
):
    """Get EMI schedule for a loan application - returns empty if not logged in.

    The disbursement builds and stores the schedule, dated from the disbursement
    date (app/disbursement.py); this endpoint only reads it and never writes. It
    answers for approved loans and, after disbursement, for DISBURSED, REPAYING
    and CLOSED ones; an approved loan that is not disbursed yet has no instalments.
    """
    if current_user is None:
        return {"application_id": application_id, "amount": 0, "interest_rate": 0, "tenure_months": 0, "schedule": []}
    from uuid import UUID as PyUUID

    try:
        app_uuid = PyUUID(application_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid application ID")

    # Get application
    query = select(models.LoanApplication).where(models.LoanApplication.id == app_uuid)
    result = await db.execute(query)
    application = result.scalars().first()

    if not application:
        raise HTTPException(status_code=404, detail="Application not found")

    # Access control: every users row is a customer; admins use /admin endpoints.
    if application.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Access denied")

    # Get prediction
    pred_query = select(models.LoanPrediction).where(
        models.LoanPrediction.application_id == app_uuid
    )
    pred_result = await db.execute(pred_query)
    prediction = pred_result.scalars().first()

    decision = lifecycle.decision_for(application.lifecycle_status)
    if not prediction or decision not in (lifecycle.APPROVED, lifecycle.DISBURSED):
        raise HTTPException(status_code=400, detail="EMI schedule only available for approved loans")

    # The schedule that the disbursement stored
    rep_query = select(models.Repayment).where(
        models.Repayment.application_id == app_uuid
    ).order_by(models.Repayment.emi_number)

    rep_result = await db.execute(rep_query)
    repayments = rep_result.scalars().all()

    # Build response
    paid_count = sum(1 for r in repayments if r.payment_status == "PAID")
    today = _today()
    overdue_count = sum(1 for r in repayments if _status(r, today) == "OVERDUE")
    pending_count = len(repayments) - paid_count

    # Find next due EMI
    next_emi = next((r for r in repayments if r.payment_status in ["DUE", "OVERDUE"]), None)

    # The stored instalments' figures once there is a schedule, the prediction's before.
    if repayments:
        monthly_emi = repayments[0].emi_amount
        total_interest = sum(money(r.interest_component) for r in repayments)
        total_repayment = sum(money(r.emi_amount) for r in repayments)
    else:
        monthly_emi = prediction.emi
        total_interest = prediction.total_interest
        total_repayment = prediction.total_repayment

    return schemas.EMIScheduleResponse(
        application_id=app_uuid,
        loan_amount=application.loan_amount,
        interest_rate=prediction.interest_rate,
        tenure_months=application.loan_duration,
        monthly_emi=monthly_emi,
        total_interest=total_interest,
        total_repayment=total_repayment,
        schedule=[schemas.RepaymentResponse.model_validate(r).model_copy(
            update={"payment_status": _status(r, today)}) for r in repayments],
        paid_emis=paid_count,
        pending_emis=pending_count,
        overdue_emis=overdue_count,
        next_emi_date=next_emi.due_date if next_emi else None,
        next_emi_amount=next_emi.emi_amount if next_emi else None
    )


@router.post("/repayments/pay", response_model=schemas.PaymentResponse)
async def make_payment(
    payment: schemas.PaymentRequest,
    current_user: models.User = Depends(auth.get_current_user),
    db: AsyncSession = Depends(database.get_db),
    idempotency_key: Annotated[Optional[str], Header(alias="Idempotency-Key")] = None,
):
    _require_simulation()
    return await settle(db, current_user.id, payment, idempotency_key)


@router.post("/api/initiate-payment")
async def initiate_payment(
    application_id: str,
    payment_method: str = "razorpay",
    admin = Depends(auth.require_permission("finance.disburse", fresh=True)),
    db: AsyncSession = Depends(database.get_db)
):
    """
    Real Payment Gateway Test Mode (Unlimited free):
    - Razorpay: https://razorpay.com (Test Mode)
    - Stripe: https://stripe.com (Test Mode)
    """
    from app.core.runtime import settings
    if settings.environment == "production":
        raise HTTPException(403, "Payment gateway test mode is disabled in production")
    from uuid import UUID as PyUUID
    from app.services.external_services import initiate_payment_razorpay, initiate_payment_stripe
    from app import disbursement as payout
    from app.services.audit import log_audit

    try:
        app_uuid = PyUUID(application_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid application ID")

    app_query = select(models.LoanApplication, models.User).join(
        models.User, models.LoanApplication.user_id == models.User.id
    ).where(models.LoanApplication.id == app_uuid)

    result = await db.execute(app_query)
    row = result.first()

    if not row:
        raise HTTPException(status_code=404, detail="Application not found")

    application, user = row
    await db.refresh(application, with_for_update=True)
    if application.user_id != user.id:
        raise HTTPException(409, "Application owner changed")
    from app.services.offers import unreserved
    await unreserved(db, application)
    evaluation = await payout.evaluate(db, application, lock=True)
    if not evaluation.can_disburse:
        raise payout.DisbursementBlocked(evaluation)
    method = payment_method.lower()
    if method not in ("razorpay", "stripe"):
        raise HTTPException(400, "Method must be 'razorpay' or 'stripe'")
    if method == "razorpay":
        configured = (settings.razorpay_key_id or "").startswith("rzp_test_") and settings.razorpay_key_secret
    else:
        configured = (settings.stripe_secret_key or "").startswith("sk_test_")
    if not configured:
        raise HTTPException(503, "Configure sandbox credentials before reserving a test payment")
    amount = evaluation.terms.net_amount
    customer_name = f"{user.first_name or ''} {user.last_name or ''}".strip() or "Customer"
    email, phone = user.email or "test@example.com", user.mobile_number or "9999999999"
    # Commit a unique reservation before external I/O. An uncertain response
    # must block another attempt until reconciled, even after a process crash.
    record = models.Disbursement(application_id=app_uuid, user_id=user.id, amount=float(amount),
                                 processed_by=admin.id, status="PROCESSING")
    db.add(record)
    await db.flush()
    record_id, admin_id = record.id, admin.id
    order_id = f"LOAN_{record_id.hex}"
    await log_audit(db, admin_id, "TEST_PAYMENT_RESERVED", "disbursement", record_id,
                    "Test gateway attempt reserved", metadata={"method": method}, actor_type="admin")
    await db.commit()

    if method == "razorpay":
        payment_result = await initiate_payment_razorpay(amount, customer_name, email, phone, order_id)
    else:
        payment_result = await initiate_payment_stripe(amount, email, f"Loan - {order_id}")

    if (payment_result.get("success") and payment_result.get("payment_id")
            and payment_result.get("service") != "Mock Payment Gateway"):
        record = await db.get(models.Disbursement, record_id, with_for_update=True, populate_existing=True)
        if record is None or record.status != "PROCESSING":
            raise HTTPException(409, "Reconcile the gateway attempt before proceeding")
        record.transaction_ref = payment_result["payment_id"]
        record.status = "INITIATED"
        await log_audit(db, admin_id, "TEST_PAYMENT_INITIATED", "disbursement", record_id,
                        "Test gateway acknowledged attempt", actor_type="admin")
        await db.commit()
        payment_result["disbursement_id"] = str(record_id)
        return payment_result
    raise HTTPException(502, f"Gateway outcome unconfirmed. Reconcile attempt {record_id} before retrying.")
