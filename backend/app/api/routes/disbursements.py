from app import disbursement as payout
from app import lifecycle
from app.core.errors import APIException
from app.core.idempotency import IDEMPOTENCY_KEY_HEADER
from app.core.idempotency import IDEMPOTENCY_KEY_MAX_LENGTH
from app.core.idempotency import IDEMPOTENT_REPLAYED_HEADER
from app.services.audit import log_audit
from datetime import datetime
from datetime import timezone
from fastapi import APIRouter
from fastapi import Depends
from fastapi import HTTPException
from fastapi import Header
from fastapi import Query
from fastapi import Response
from fastapi import status
from sqlalchemy.exc import IntegrityError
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
    return payout.check_response(evaluation)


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
    """
    Disburse an approved loan to the borrower's verified bank account (bugfix 2.35 to 2.40, 2.43).

    Unless every check of app/disbursement.py passes (the checks of
    GET /admin/applications/{id}/disbursement-check), answers 409
    DISBURSEMENT_PRECONDITIONS_UNMET with a readable ``detail`` and
    ``unmet_preconditions``, and changes nothing. Otherwise, in one transaction:
    a server-generated UTR; the COMPLETED disbursement (net amount = principal
    minus the agreement's processing fee, paid to the verified account,
    processed_by = the admin, transaction_ref = the admin's external
    reference); the move to DISBURSED; the EMI schedule dated from the
    disbursement date; the customer notification; the LOAN_DISBURSED audit
    event. Any failure rolls all of it back. A repeat with the same
    Idempotency-Key returns the stored disbursement with HTTP 200 (header
    Idempotent-Replayed: true); the same key with another request answers 409.
    """
    # current_admin lives in this session, and a rollback expires it; keep the id.
    admin_id = current_admin.id
    if idempotency_key is not None and not idempotency_key.strip():
        raise HTTPException(422, "Invalid Idempotency-Key")
    transaction_ref = (transaction_ref or "").strip() or None
    remarks = (remarks or "").strip() or None
    fingerprint = (
        payout.request_fingerprint(application_id, transaction_ref, remarks) if idempotency_key else None
    )

    async def replay():
        """The stored response for this Idempotency-Key, or None when no disbursement has it."""
        stored = await payout.find_by_idempotency_key(db, idempotency_key)
        if stored is None:
            return None
        if stored.application_id != application_id or stored.idempotency_fingerprint != fingerprint:
            raise APIException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    "This Idempotency-Key was already used for a different disbursement request. "
                    "Start a new disbursement attempt."
                ),
                error_code="IDEMPOTENCY_KEY_REUSED",
            )
        response.headers[IDEMPOTENT_REPLAYED_HEADER] = "true"
        return await payout.payout_response(db, stored)

    if idempotency_key is not None:
        replayed = await replay()
        if replayed is not None:
            return replayed

    application = await db.get(models.LoanApplication, application_id)
    if application is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Application not found")

    from app.core.runtime import settings
    if settings.environment not in ("development", "test"):
        raise HTTPException(403, "Simulated disbursement is disabled in production")

    # Lock the application row until the transaction ends, so payouts of one application run one at a time.
    await db.refresh(application, with_for_update=True)
    if idempotency_key is not None:
        # A request with the same key may have committed while this one waited for the lock.
        replayed = await replay()
        if replayed is not None:
            return replayed

    evaluation = await payout.evaluate(db, application, lock=True)
    if not evaluation.can_disburse:
        raise payout.DisbursementBlocked(evaluation)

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
    try:
        # uq_disbursements_one_active and uq_disbursements_idempotency_key reject a
        # second payout of the application or a reused key here.
        await db.flush()
    except IntegrityError:
        await db.rollback()
        if idempotency_key is not None:
            replayed = await replay()
            if replayed is not None:
                return replayed
        raise APIException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This loan already has a disbursement.",
            error_code="ALREADY_DISBURSED",
        )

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
            f"Your loan has been disbursed: {payout.rupees(terms.net_amount)} was sent to your "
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
    body = await payout.payout_response(db, record)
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
    return await reconcile(db, application_id)
