from app import disbursement as payout
from app import lifecycle
from app.services import payments
from app.core.idempotency import IDEMPOTENCY_KEY_HEADER
from app.core.idempotency import IDEMPOTENCY_KEY_MAX_LENGTH
from app.core.idempotency import IDEMPOTENT_REPLAYED_HEADER
from fastapi import APIRouter
from fastapi import Depends
from fastapi import HTTPException
from fastapi import Header
from fastapi import Query
from fastapi import Response
from fastapi import status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from typing import List
from typing import Optional
from uuid import UUID
from app.core import auth
from app import database
from app import models
from app import schemas


router = APIRouter()


@router.get("/disbursements/me")
async def get_my_disbursements(
    user: models.User = Depends(auth.get_current_user),
    db: AsyncSession = Depends(database.get_db)
):
    """Get all loan disbursements received by the user"""
    query = (
        select(models.Disbursement, models.LoanApplication)
        .join(models.LoanApplication, models.Disbursement.application_id == models.LoanApplication.id)
        .where(models.Disbursement.user_id == user.id, models.LoanApplication.user_id == user.id)
        .order_by(models.Disbursement.processed_at.desc())
    )
    result = await db.execute(query)
    rows = result.all()

    return [{
        "id": str(d.id),
        "application_id": str(d.application_id),
        "amount": d.amount,
        "transaction_ref": d.transaction_ref,
        "utr": d.utr,
        "status": d.status,
        "processed_at": d.processed_at.isoformat() if d.processed_at else None,
        "loan_purpose": app.loan_purpose,
        "bank_name": d.bank_name,
        "account_number_masked": d.account_number_masked
    } for d, app in rows]


@router.get("/admin/payout-candidates")
async def payout_candidates(
    offset: int = Query(0, ge=0),
    admin=Depends(auth.require_permission("finance.read")),
    db: AsyncSession = Depends(database.get_db),
):
    """Only approved cases and the fields needed by the payout desk."""
    from sqlalchemy import select
    loan, user = models.LoanApplication, models.User
    query = (select(loan.id, loan.loan_amount, loan.loan_purpose, loan.lifecycle_status,
                    loan.created_at, user.first_name, user.last_name, user.customer_id)
             .join(user, loan.user_id == user.id)
             .where(lifecycle.status_filter(loan.lifecycle_status, "APPROVED"))
             .order_by(loan.created_at.desc(), loan.id.desc()).limit(100).offset(offset))
    return [dict(id=r.id, loan_amount=r.loan_amount, loan_purpose=r.loan_purpose,
                 decision="APPROVED", lifecycle_status=r.lifecycle_status, created_at=r.created_at,
                 customer_name=f"{r.first_name or ''} {r.last_name or ''}".strip(),
                 customer_id=r.customer_id, mobile_number="", email="")
            for r in await db.execute(query)]


@router.get("/admin/applications/{application_id}/disbursement-check")
async def get_disbursement_check(
    application_id: UUID,
    current_admin: models.AdminUser = Depends(auth.require_permission("finance.read")),
    db: AsyncSession = Depends(database.get_db)
):
    """
    The disbursement preconditions of an application, exactly as
    POST /admin/disbursements/{application_id} applies them (app/disbursement.py):
    each check with ``passed`` and a readable ``message``, the payout account
    (masked number) or null, the principal, the processing fee, the net amount
    and ``can_disburse``. Writes nothing.
    """
    application = await db.get(models.LoanApplication, application_id)
    if application is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Application not found")
    evaluation = await payout.evaluate(db, application)
    result = payout.check_response(evaluation)
    if payments.enabled() and evaluation.can_disburse:
        attempt = await db.scalar(select(payments.Attempt).where(
            payments.Attempt.reservation == f"PAYOUT:{application_id}"))
        if attempt:
            check = payout.Check("NO_RESERVED_PAYOUT", "No existing payout instruction", False,
                                 f"Sandbox payout status is {attempt.status}.").as_dict()
            result["preconditions"].append(check)
            result["unmet_preconditions"].append(check)
            result["can_disburse"] = False
            result["sandbox"] = payments.describe(attempt)
    return result


@router.post("/admin/disbursements/{application_id}/authorize")
@router.post("/admin/disbursements/{application_id}")
async def process_disbursement(
    application_id: UUID,
    response: Response,
    transaction_ref: Optional[str] = Query(
        default=None,
        max_length=100,
        description="The admin's own reference for the transfer, stored as the external reference.",
    ),
    remarks: Optional[str] = Query(default=None, max_length=1000),
    idempotency_key: Optional[str] = Header(
        default=None,
        alias=IDEMPOTENCY_KEY_HEADER,
        min_length=1,
        max_length=IDEMPOTENCY_KEY_MAX_LENGTH,
        description="One key per payout attempt; a retry of the attempt sends the same key.",
    ),
    current_admin: models.AdminUser = Depends(auth.require_permission("finance.disburse", fresh=True)),
    db: AsyncSession = Depends(database.get_db)
):
    """Reserve a sandbox payout. Only a verified event can complete the transfer."""
    payments.sandbox_only()
    loan = await db.get(models.LoanApplication, application_id, with_for_update=True,
                        populate_existing=True)
    if loan is None:
        raise HTTPException(404, "Application not found")
    attempt, replay = await payments.reserve(
        db, loan, current_admin.id, idempotency_key,
        reference=(transaction_ref or "").strip() or None,
        remarks=(remarks or "").strip() or None,
    )
    if replay:
        response.headers[IDEMPOTENT_REPLAYED_HEADER] = "true"
    body = payments.describe(attempt)
    if attempt.status == "SUCCESS":
        record = await payout.find_by_idempotency_key(db, idempotency_key)
        if record:
            body.update(await payout.payout_response(db, record))
    elif attempt.status == "PENDING":
        response.status_code = 202
        body["message"] = "Awaiting signed sandbox payout confirmation"
    await db.commit()
    return body


@router.get("/admin/disbursements")
async def get_all_disbursements(
    current_admin = Depends(auth.require_permission("finance.read")),
    db: AsyncSession = Depends(database.get_db)
):
    """
    Get all disbursement records for admin view.
    Returns disbursements with customer info.
    """
    query = (
        select(models.Disbursement, models.LoanApplication, models.User)
        .join(models.LoanApplication, models.Disbursement.application_id == models.LoanApplication.id)
        .join(models.User, models.Disbursement.user_id == models.User.id)
        .order_by(models.Disbursement.processed_at.desc())
    )
    result = await db.execute(query)
    rows = result.all()

    return [{
        "id": str(d.id),
        "application_id": str(d.application_id),
        "amount": d.amount,
        "transaction_ref": d.transaction_ref,
        "utr": d.utr,
        "status": d.status,
        "customer_name": f"{u.first_name} {u.last_name}",
        "customer_id": u.customer_id,
        "loan_purpose": loan_app.loan_purpose,
        "bank_name": d.bank_name,
        "account_number_masked": d.account_number_masked,
        "processed_at": d.processed_at.isoformat() if d.processed_at else None,
        "remarks": d.remarks
    } for d, loan_app, u in rows]


@router.get("/admin/bank-details", response_model=List[schemas.AdminBankDetailsResponse])
async def get_admin_bank_details(
    db: AsyncSession = Depends(database.get_db),
    current_admin: models.AdminUser = Depends(auth.require_permission("finance.read"))
):
    """
    Get all active admin bank details. Admin only; customers use
    GET /lender/repayment-account.
    """
    query = select(models.AdminBankDetails).where(models.AdminBankDetails.is_active == True)
    result = await db.execute(query)
    return result.scalars().all()


@router.get("/lender/repayment-account", response_model=schemas.LenderRepaymentAccountResponse)
async def get_lender_repayment_account(
    db: AsyncSession = Depends(database.get_db),
    current_user: models.User = Depends(auth.get_current_user)
):
    """
    The lender bank account a customer repays into: the most recently created
    active admin_bank_details row, with only its bank fields. 404 when none is set.
    """
    query = (
        select(models.AdminBankDetails)
        .where(models.AdminBankDetails.is_active == True)
        .order_by(models.AdminBankDetails.created_at.desc())
        .limit(1)
    )
    result = await db.execute(query)
    bank = result.scalars().first()
    if bank is None:
        raise HTTPException(status_code=404, detail="No repayment account is configured")
    return bank


@router.post("/admin/bank-details", response_model=schemas.AdminBankDetailsResponse)
async def create_admin_bank_details(
    bank_data: schemas.AdminBankDetailsCreate,
    db: AsyncSession = Depends(database.get_db),
    current_admin: models.AdminUser = Depends(auth.require_permission("system.configure", fresh=True))
):
    """
    Create new admin bank details. Admin only.
    """
    new_bank = models.AdminBankDetails(**bank_data.model_dump())
    db.add(new_bank)
    await db.flush()  # assigns new_bank.id for the audit event

    await log_audit(
        db, current_admin.id,
        models.AuditAction.ADMIN_BANK_ADDED,
        entity_type="admin_bank",
        entity_id=new_bank.id,
        description=f"Added admin bank: {bank_data.bank_name}",
        metadata={"bank_name": bank_data.bank_name},
        actor_type="admin",
    )

    await db.commit()
    await db.refresh(new_bank)
    return new_bank


@router.patch("/admin/bank-details/{bank_id}", response_model=schemas.AdminBankDetailsResponse)
async def update_admin_bank_details(
    bank_id: str,
    bank_data: schemas.AdminBankDetailsCreate,
    db: AsyncSession = Depends(database.get_db),
    current_admin: models.AdminUser = Depends(auth.require_permission("system.configure", fresh=True))
):
    """
    Update admin bank details. Admin only.
    """
    query = select(models.AdminBankDetails).where(models.AdminBankDetails.id == bank_id)
    result = await db.execute(query)
    bank = result.scalars().first()

    if not bank:
        raise HTTPException(status_code=404, detail="Bank details not found")

    for field, value in bank_data.model_dump().items():
        setattr(bank, field, value)

    await log_audit(
        db, current_admin.id,
        models.AuditAction.ADMIN_BANK_UPDATED,
        entity_type="admin_bank",
        entity_id=bank.id,
        description=f"Updated admin bank: {bank.bank_name}",
        actor_type="admin",
    )

    await db.commit()
    await db.refresh(bank)
    return bank


@router.get("/admin/applications/{application_id}/reconciliation")
async def reconcile_application(
    application_id: UUID,
    admin=Depends(auth.require_permission("finance.reconcile")),
    db: AsyncSession = Depends(database.get_db),
):
    from app.services.repayment_settlement import reconcile
    result = await reconcile(db, application_id)
    if payments.enabled():
        result["sandbox"] = await payments.reconcile(db, application_id)
        issues = {issue for item in result["sandbox"] for issue in item["issues"]}
        result["issues"] = sorted(set(result["issues"]) | issues)
    return result
