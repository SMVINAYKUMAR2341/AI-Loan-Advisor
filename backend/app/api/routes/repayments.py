from uuid import UUID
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
        .where(models.LoanApplication.user_id == user.id)
        .order_by(models.Repayment.due_date.desc())
    )
    result = await db.execute(query)
    repayments = result.scalars().all()

    return [{
        "id": str(r.id),
        "application_id": str(r.application_id),
        "emi_number": r.emi_number,
        "due_date": r.due_date.isoformat(),
        "emi_amount": r.emi_amount,
        "payment_status": r.payment_status,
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
    return await settle(db, user.id, repayment_data, idempotency_key)


@router.get("/admin/repayments")
async def get_all_repayments(
    current_admin = Depends(auth.get_current_admin),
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
        select(models.Repayment, models.LoanApplication, models.User)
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

    return [{
        "id": str(r.id),
        "application_id": str(r.application_id),
        "user_id": str(u.id),
        "customer_name": f"{u.first_name} {u.last_name}",
        "customer_id": u.customer_id,
        "mobile_number": u.mobile_number,
        "emi_number": r.emi_number,
        "emi_amount": r.emi_amount,
        "payment_amount": r.payment_amount,
        "payment_status": r.payment_status,
        "payment_method": r.payment_method,
        "payment_reference": r.payment_reference,
        "payment_date": r.payment_date.isoformat() if r.payment_date else None,
        "due_date": r.due_date.isoformat() if r.due_date else None,
        # The names the admin portal's EMI tracking page reads (src/lib/api.ts getRepayments).
        "amount": r.payment_amount if r.payment_status == "PAID" and r.payment_amount is not None else r.emi_amount,
        "status": r.payment_status,
        "paid_at": r.payment_date.isoformat() if r.payment_date else None,
    } for r, app, u in rows]


@router.get("/repayments/upcoming", response_model=List[schemas.UpcomingEMIResponse])
async def get_upcoming_emis(
    current_user: Optional[models.User] = Depends(auth.get_optional_user),
    db: AsyncSession = Depends(database.get_db)
):
    """Get upcoming EMIs for current user - returns empty if not logged in"""
    if current_user is None:
        return []
    from datetime import date as date_type

    # Get all applications for user
    app_query = select(models.LoanApplication).where(
        models.LoanApplication.user_id == current_user.id
    )
    app_result = await db.execute(app_query)
    applications = app_result.scalars().all()

    upcoming = []
    today = date_type.today()

    for app in applications:
        # Get next due EMI
        rep_query = select(models.Repayment).where(
            models.Repayment.application_id == app.id,
            models.Repayment.payment_status.in_(["DUE", "OVERDUE"])
        ).order_by(models.Repayment.due_date).limit(1)

        rep_result = await db.execute(rep_query)
        next_emi = rep_result.scalars().first()

        if next_emi:
            days_until = (next_emi.due_date - today).days
            upcoming.append(schemas.UpcomingEMIResponse(
                application_id=app.id,
                loan_type=app.loan_purpose or "Personal Loan",
                emi_number=next_emi.emi_number,
                due_date=next_emi.due_date,
                emi_amount=next_emi.emi_amount,
                days_until_due=days_until,
                is_overdue=days_until < 0
            ))

    return upcoming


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
    overdue_count = sum(1 for r in repayments if r.payment_status == "OVERDUE")
    pending_count = len(repayments) - paid_count

    # Find next due EMI
    next_emi = next((r for r in repayments if r.payment_status in ["DUE", "OVERDUE"]), None)

    # The stored instalments' figures once there is a schedule, the prediction's before.
    if repayments:
        monthly_emi = repayments[0].emi_amount
        total_interest = round(sum(r.interest_component for r in repayments), 2)
        total_repayment = round(sum(r.emi_amount for r in repayments), 2)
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
        schedule=[schemas.RepaymentResponse.model_validate(r) for r in repayments],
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
    return await settle(db, current_user.id, payment, idempotency_key)


@router.post("/api/initiate-payment")
async def initiate_payment(
    application_id: str,
    payment_method: str = "razorpay",
    admin = Depends(auth.require_admin()),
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
    import random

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
    await lifecycle.lock_status(db, application)
    prior = await db.scalar(select(models.Disbursement.id).where(
        models.Disbursement.application_id == app_uuid, models.Disbursement.status != "FAILED"))
    if prior is not None:
        raise HTTPException(409, "A payment has already been initiated for this application.")
    amount = application.loan_amount or 100000
    customer_name = f"{user.first_name or ''} {user.last_name or ''}".strip() or "Customer"
    order_id = f"LOAN_{str(app_uuid)[:8].upper()}"

    if payment_method.lower() == "razorpay":
        payment_result = await initiate_payment_razorpay(
            amount, customer_name, user.email or "test@example.com",
            user.mobile_number or "9999999999", order_id
        )
    elif payment_method.lower() == "stripe":
        payment_result = await initiate_payment_stripe(
            amount, user.email or "test@example.com", f"Loan - {order_id}"
        )
    else:
        raise HTTPException(status_code=400, detail="Method must be 'razorpay' or 'stripe'")

    if payment_result.get("success"):
        disbursement = models.Disbursement(
            application_id=app_uuid,
            user_id=user.id,
            amount=amount,
            transaction_ref=payment_result.get("payment_id"),
            payment_method=payment_method,
            status="INITIATED"
        )
        db.add(disbursement)
        await db.commit()
        payment_result["disbursement_id"] = str(disbursement.id)

    return payment_result
