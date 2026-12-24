from app.services.assessment_view import current_prediction
from app.kyc.bank_review import BankDecision, admin_bank, bank_state, bank_verified
from app import aggregates
from app.services.review_scope import visible_case, require_submitted, reopen, in_queue
from app.services.affordability import obligations
from app import lifecycle
from app.core.runtime import logger
from datetime import datetime
from datetime import timezone
from fastapi import APIRouter
from fastapi import Depends
from fastapi import HTTPException
from fastapi import status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from typing import Annotated, Optional
from fastapi import Query
from uuid import UUID
from app.core import auth
from app import database
from app import models, schemas
from app.services.audit import log_audit
from fastapi import Body, Request


router = APIRouter()


async def review_token(db, loan):
    """Identify the entire officer snapshot, including evidence changed in another tab."""
    import json
    from hashlib import sha256
    from app.services.underwriting import Case
    from app.kyc.bank_review import revision
    ident = loan.id
    doc = models.KYCDocument
    documents = await db.execute(select(doc.id, doc.verification_status, doc.verified_at,
        doc.uploaded_at, doc.file_path).where(doc.application_id == ident).order_by(doc.id))
    bank = await db.scalar(select(models.BankAccountDetails).where(
        models.BankAccountDetails.application_id == ident))
    snapshot = [ident, loan.lifecycle_status, loan.lifecycle_updated_at, loan.features_json,
                loan.loan_amount, loan.loan_duration, loan.loan_purpose,
                [tuple(row) for row in documents],
                (revision(bank), bank.is_verified, bank.verification_ref, bank.requires_reentry,
                 bank.verification_method) if bank else None,
                await db.scalar(select(Case.version).where(Case.application_id == ident)),
                await db.scalar(select(models.OfficerReview.id).where(
                    models.OfficerReview.application_id == ident).order_by(
                    models.OfficerReview.reviewed_at.desc(), models.OfficerReview.id.desc()).limit(1))]
    return sha256(json.dumps(snapshot, sort_keys=True, default=str).encode()).hexdigest()


async def require_current_review(db, loan, expected):
    if (loan.features_json or {}).get("review_paused") or await review_token(db, loan) != expected:
        raise HTTPException(409, "This application changed. Review the latest details before continuing.")


def _review_metrics(application, prediction):
    income = application.monthly_income
    debt = application.monthly_debt_payments
    emi = prediction.emi if prediction else None
    foir = None
    if income and income > 0 and debt is not None and debt >= 0 and emi is not None and emi >= 0:
        foir = obligations(float(income), float(debt), float(emi))["foir"]
    return {
        "joint_requested": lifecycle.joint_requested(application.features_json),
        "underwriting": bool((application.features_json or {}).get("underwriting")),
        "foir": foir,
        "model_version": prediction.model_version if prediction else None,
    }


@router.get("/admin/profile")
async def get_admin_profile(
    current_user: models.AdminUser = Depends(auth.authenticated_staff)
):
    """
    Get current admin user's profile information.
    """
    return {
        "id": str(current_user.id),
        "customer_id": current_user.admin_id,
        "email": current_user.email,
        "mobile_number": None,  # AdminUser model doesn't have mobile_number
        "first_name": current_user.first_name,
        "last_name": current_user.last_name,
        "department": current_user.department,
        "designation": current_user.designation,
        "permissions": sorted(p for p in auth.ROLE_PERMISSIONS[auth.staff_role(current_user)]
                              if auth.has_permission(current_user, p)),
        "role": "bank_officer",
        "created_at": current_user.created_at.isoformat() if current_user.created_at else None
    }


@router.put("/admin/profile")
async def update_admin_profile(
    body: schemas.AdminProfileUpdate,
    current_user: models.AdminUser = Depends(auth.staff_self_write),
    db: AsyncSession = Depends(database.get_db)
):
    for field, value in body.model_dump(exclude_none=True).items():
        setattr(current_user, field, value)
    try:
        await db.flush()
        await log_audit(db, current_user.id, models.AuditAction.PROFILE_UPDATED, actor_type="admin")
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(409, "Profile update conflicts with an existing account") from None
    return {"message": "Profile updated successfully"}


@router.put("/admin/change-password")
async def change_admin_password(
    current_password: Annotated[str, Body()],
    new_password: Annotated[str, Body(min_length=8)],
    current_user: models.AdminUser = Depends(auth.staff_self_write),
    db: AsyncSession = Depends(database.get_db),
    request: Request = None
):
    """
    Change admin user's password. Requires current password verification.
    """
    # Verify current password
    if not await auth.credential_work(auth.verify_password, current_password, current_user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Current password is incorrect"
        )

    # Hash and set new password
    current_user.password_hash = await auth.credential_work(auth.get_password_hash, new_password)
    if request is not None:
        await log_audit(db, current_user.id, "PASSWORD_CHANGED", request=request, actor_type="admin")
    await db.commit()

    return {"message": "Password changed successfully. Sign in again."}


@router.put("/admin/change-pin")
async def change_admin_pin(
    current_pin: Annotated[str, Body()],
    new_pin: Annotated[str, Body(pattern=r"^[0-9]{6}$")],
    current_user: models.AdminUser = Depends(auth.staff_self_write),
    db: AsyncSession = Depends(database.get_db),
    request: Request = None
):
    """
    Change admin user's 6-digit PIN. Requires current PIN verification.
    """
    # Verify current PIN
    if not current_user.pin_hash:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No PIN set for this account"
        )

    if not await auth.credential_work(auth.verify_password, current_pin, current_user.pin_hash):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Current PIN is incorrect"
        )

    # Validate new PIN
    if len(new_pin) != 6 or not new_pin.isdigit():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="PIN must be exactly 6 digits"
        )

    # Hash and set new PIN
    current_user.pin_hash = await auth.credential_work(auth.get_password_hash, new_pin)
    if request is not None:
        await log_audit(db, current_user.id, "PIN_CHANGED", request=request, actor_type="admin")
    await db.commit()

    return {"message": "PIN changed successfully. Sign in again."}


@router.put("/admin/applications/{application_id}/decision")
async def update_application_decision(
    application_id: UUID,
    decision: str,  # APPROVED, REJECTED, DOCUMENTS_REQUIRED
    justification: str,
    expected_revision: str,
    current_admin: models.AdminUser = Depends(auth.get_current_review_officer),
    db: AsyncSession = Depends(database.get_db)
):
    """Record an authenticated bank officer's decision and move the lifecycle status.

    Allowed only while the application is PENDING_REVIEW or DOCUMENTS_REQUIRED;
    otherwise 409 INVALID_STATE_TRANSITION with the current ``lifecycle_status``,
    and nothing changes. Each decision appends an officer_reviews row (earlier
    reviews are never changed) and moves lifecycle_status to the decision;
    loan_predictions keeps the ML result. The review, the status, its lifecycle
    event, the OFFICER_REVIEW_COMPLETED audit event (officer id, decision,
    justification, time) and the customer notification commit together.
    """
    normalized_decision = decision.strip().upper()
    if normalized_decision not in lifecycle.OFFICER_DECISIONS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid decision. Choose APPROVED, REJECTED, or DOCUMENTS_REQUIRED.",
        )

    normalized_justification = (justification or "").strip()
    if len(normalized_justification) < 10:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Justification is required and must be at least 10 characters.",
        )

    # A rollback expires current_admin, which shares this request's session.
    officer_id = current_admin.id
    try:
        application = await db.scalar(
            select(models.LoanApplication)
            .where(models.LoanApplication.id == application_id)
            .with_for_update()
        )
        if application is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Application not found.",
            )

        prediction_id = await db.scalar(
            select(models.LoanPrediction.id).where(
                models.LoanPrediction.application_id == application_id
            )
        )
        if prediction_id is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This application has no eligibility decision to review.",
            )
        lifecycle.check_transition(
            application.lifecycle_status,
            normalized_decision,
            allowed_from=lifecycle.OFFICER_REVIEW_STATUSES,
            action="record an officer decision",
        )

        from app.services import underwriting
        await require_current_review(db, application, expected_revision)
        require_submitted(application)
        if normalized_decision == lifecycle.APPROVED:
            bank = await db.scalar(select(models.BankAccountDetails).where(models.BankAccountDetails.application_id == application.id))
            underwriting.require(await bank_verified(db, bank), "Verified payout account required")
        if normalized_decision == lifecycle.APPROVED and underwriting.enabled(application):
            _, case = await underwriting.fetch(db, application)
            evidence = await lifecycle.load_kyc_evidence(db, application.id)
            underwriting.require(evidence.required_verified, "Verify the required KYC documents before approval")
            missing = underwriting.assess(application, case)["missing"]
            underwriting.require(not missing, "Complete review: " + ", ".join(missing))
        elif normalized_decision == lifecycle.APPROVED and lifecycle.joint_requested(application.features_json):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Joint approval is unavailable until both borrowers independently consent and complete verification.",
            )

        review = models.OfficerReview(
            application_id=application_id,
            officer_id=officer_id,
            final_decision=normalized_decision,
            justification=normalized_justification,
            reviewed_at=datetime.now(timezone.utc),
        )
        db.add(review)
        await db.flush()
        await lifecycle.transition(
            db,
            application,
            normalized_decision,
            actor_type="admin",
            actor_id=officer_id,
            event_type="OFFICER_DECISION",
            reason=normalized_justification,
            details={
                "review_id": review.id,
                "decision": normalized_decision,
                "justification": normalized_justification,
                "reviewed_at": review.reviewed_at,
            },
            audit_action=models.AuditAction.OFFICER_REVIEW_COMPLETED,
            allowed_from=lifecycle.OFFICER_REVIEW_STATUSES,
            action="record an officer decision",
        )
        if normalized_decision == lifecycle.APPROVED and underwriting.enabled(application):
            await lifecycle.sync_kyc(db, application, actor_type="admin", actor_id=officer_id, trigger="preliminary_approval")
        new_status = application.lifecycle_status
        review_id = review.id

        customer = await db.scalar(
            select(models.User).where(models.User.id == application.user_id)
        )
        if customer is not None:
            db.add(models.Notification(
                user_id=customer.id,
                application_id=application.id,
                type="LOAN_DECISION",
                trigger=f"LOAN_{normalized_decision}",
                message=(
                    f"Application {lifecycle.tracking_ref(application.id)}: {normalized_decision.replace('_', ' ').lower()}. "
                    f"Reason: {normalized_justification}"
                ),
            ))

        await db.commit()
    except HTTPException:
        await db.rollback()
        raise
    except IntegrityError:
        await db.rollback()
        logger.warning("Officer review failed a database constraint")
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The officer review could not be saved because its related records are invalid.",
        )
    except Exception:
        await db.rollback()
        logger.error("Unexpected error while saving officer review")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="The officer review could not be saved. Please try again.",
        )

    return {
        "message": f"Application {normalized_decision} successfully.",
        "decision": lifecycle.decision_for(new_status),
        "lifecycle_status": new_status,
        "application_id": str(application_id),
        "officer_id": str(officer_id),
        "review_id": str(review_id),
    }


@router.post("/admin/applications/{application_id}/request-documents")
async def request_documents(
    application_id: UUID,
    document_types: str,  # Comma-separated list
    message: str,
    expected_revision: str,
    require_office_visit: bool = False,
    current_admin = Depends(auth.get_current_admin),
    db: AsyncSession = Depends(database.get_db)
):
    """
    Request additional documents from customer. Optionally require office visit.

    Allowed only while the application is PENDING_REVIEW or DOCUMENTS_REQUIRED;
    otherwise 409 INVALID_STATE_TRANSITION with the current ``lifecycle_status``.
    Appends an officer_reviews row with final_decision DOCUMENTS_REQUIRED and
    moves lifecycle_status to DOCUMENTS_REQUIRED (a repeated request keeps it
    there and adds a timeline event); loan_predictions is not changed. The
    review, the status, its events and the notification commit together.
    """
    officer_id = current_admin.id

    # Fetch the application
    app_query = (
        select(models.LoanApplication)
        .where(models.LoanApplication.id == application_id)
        .with_for_update()
    )
    result = await db.execute(app_query)
    application = result.scalars().first()

    if not application:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Application not found"
        )
    lifecycle.check_transition(
        application.lifecycle_status,
        lifecycle.DOCUMENTS_REQUIRED,
        allowed_from=lifecycle.OFFICER_REVIEW_STATUSES,
        action="request documents",
    )

    doc_list = [d.strip() for d in document_types.split(",") if d.strip()]
    if not doc_list:
        raise HTTPException(status_code=422, detail="Select at least one document.")

    await require_current_review(db, application, expected_revision)
    require_submitted(application)
    reopen(application)
    # The request is a review outcome: append it to the review history.
    justification = "Documents requested: " + ", ".join(d for d in doc_list if d)
    if require_office_visit:
        justification += ". Branch visit with the original documents required"
    if message:
        justification += f". Notes: {message}"
    review = models.OfficerReview(
        application_id=application.id,
        officer_id=officer_id,
        final_decision=lifecycle.DOCUMENTS_REQUIRED,
        justification=justification,
        reviewed_at=datetime.now(timezone.utc),
    )
    db.add(review)
    await db.flush()
    await lifecycle.transition(
        db,
        application,
        lifecycle.DOCUMENTS_REQUIRED,
        actor_type="admin",
        actor_id=officer_id,
        event_type="DOCUMENTS_REQUESTED",
        reason=justification,
        details={
            "review_id": review.id,
            "documents_requested": doc_list,
            "office_visit_required": require_office_visit,
        },
        audit_action=models.AuditAction.OFFICER_REVIEW_COMPLETED,
        allowed_from=lifecycle.OFFICER_REVIEW_STATUSES,
        action="request documents",
    )
    new_status = application.lifecycle_status
    review_id = review.id

    if require_office_visit:
        from app.services import custody, underwriting
        if underwriting.enabled(application):
            row, case = await underwriting.fetch(db,application)
            if case.get("custody_version"):
                c=custody.ledger(case)
                for label in doc_list:
                    c.setdefault("originals",{}).setdefault(label,{"instructions":message,"requested":underwriting.now()})
                underwriting.save(db,row,case,officer_id,"Originals requested",str(review.id))

    # Build notification message
    doc_message = f"Additional documents required for application {lifecycle.tracking_ref(application.id)}:\n"
    for doc in doc_list:
        doc_message += f"• {doc}\n"

    if require_office_visit:
        doc_message += "\n⚠️ IMPORTANT: You are required to visit our branch office with the original hard copy documents for verification."

    if message:
        doc_message += f"\n\nAdditional Notes: {message}"

    # Create notification
    notification = models.Notification(
        user_id=application.user_id,
        application_id=application.id,
        type="DOCUMENT_REQUEST",
        trigger="DOCUMENTS_REQUIRED",
        message=doc_message
    )
    db.add(notification)
    await db.commit()

    return {
        "message": "Document request sent to customer",
        "application_id": str(application_id),
        "documents_requested": doc_list,
        "office_visit_required": require_office_visit,
        "decision": lifecycle.decision_for(new_status),
        "lifecycle_status": new_status,
        "review_id": str(review_id),
    }


@router.get("/admin/applications/{application_id}/details")
async def get_application_full_details(
    application_id: UUID,
    current_admin = Depends(auth.get_current_admin),
    db: AsyncSession = Depends(database.get_db)
):
    """
    Get comprehensive application details including customer info, loan data,\x20
    KYC documents, and prediction details.

    ``prediction.decision`` is derived from ``lifecycle_status``; the stored ML
    decision is ``prediction.ml_decision``. ``officer_review`` is the latest
    review and ``officer_reviews`` the full history, oldest first.
    """
    # Fetch application
    app_query = select(models.LoanApplication).where(models.LoanApplication.id == application_id).with_for_update(read=True)
    result = await db.execute(app_query)
    application = result.scalars().first()

    if not application:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Application not found"
        )

    require_submitted(application)
    # Fetch customer details
    user_query = select(models.User).where(models.User.id == application.user_id)
    result = await db.execute(user_query)
    customer = result.scalars().first()

    # Fetch prediction
    pred_query = select(models.LoanPrediction).where(models.LoanPrediction.application_id == application_id)
    result = await db.execute(pred_query)
    prediction = current_prediction(application, result.scalars().first())

    # Fetch KYC documents
    docs_query = select(models.KYCDocument).where(models.KYCDocument.application_id == application_id)
    result = await db.execute(docs_query)
    documents = result.scalars().all()

    # Officer review history, oldest first; the last one is the current review
    review_query = (
        select(models.OfficerReview)
        .where(models.OfficerReview.application_id == application_id)
        .order_by(models.OfficerReview.reviewed_at, models.OfficerReview.id)
    )
    result = await db.execute(review_query)
    officer_reviews = result.scalars().all()
    officer_review = officer_reviews[-1] if officer_reviews else None

    # Fetch agreement if exists
    agree_query = select(models.LoanAgreement).where(models.LoanAgreement.application_id == application_id)
    result = await db.execute(agree_query)
    agreement = result.scalars().first()

    return {
        "review_revision": await review_token(db, application),
        "bank_details": await admin_bank(db, application.id),
        "application": {
            "id": str(application.id),
            "tracking_id": str(application.id)[:8].upper(),
            "loan_amount": application.loan_amount,
            "loan_purpose": application.loan_purpose,
            "loan_duration": application.loan_duration,
            **_review_metrics(application, prediction),
            "created_at": application.created_at.isoformat() if application.created_at else None,
            "lifecycle_status": application.lifecycle_status,
            "lifecycle_updated_at": (
                application.lifecycle_updated_at.isoformat() if application.lifecycle_updated_at else None
            ),
            "decision": lifecycle.decision_for(application.lifecycle_status),
        },
        "customer": {
            "id": str(customer.id) if customer else None,
            "customer_id": customer.customer_id if customer else None,
            "first_name": customer.first_name if customer else None,
            "last_name": customer.last_name if customer else None,
            "email": customer.email if customer else None,
            "mobile_number": customer.mobile_number if customer else None,
            "created_at": customer.created_at.isoformat() if customer and customer.created_at else None,
        } if customer else None,
        "prediction": {
            "approval_probability": prediction.approval_probability if prediction else None,
            "ml_probability": prediction.ml_probability if prediction else None,
            "decision": lifecycle.decision_for(application.lifecycle_status, prediction.decision),
            "ml_decision": prediction.decision,
            "lifecycle_status": application.lifecycle_status,
            "decision_reason": prediction.decision_reason if prediction else None,
            "interest_rate": prediction.interest_rate if prediction else None,
            "emi": prediction.emi if prediction else None,
            "total_repayment": prediction.total_repayment if prediction else None,
            "total_interest": prediction.total_interest if prediction else None,
            "credit_rating": prediction.credit_rating if prediction else None,
            "shap_summary": prediction.shap_summary if prediction else None,
        } if prediction else None,
        "documents": [
            {
                "id": str(doc.id),
                "document_type": doc.document_type,
                "file_name": doc.file_name,
                "verification_status": doc.verification_status,
                "uploaded_at": doc.uploaded_at.isoformat() if doc.uploaded_at else None,
            }
            for doc in documents
        ],
        "officer_review": {
            "final_decision": officer_review.final_decision if officer_review else None,
            "justification": officer_review.justification if officer_review else None,
            "reviewed_at": officer_review.reviewed_at.isoformat() if officer_review and officer_review.reviewed_at else None,
        } if officer_review else None,
        "officer_reviews": [
            {
                "id": str(review.id),
                "officer_id": str(review.officer_id),
                "final_decision": review.final_decision,
                "justification": review.justification,
                "reviewed_at": review.reviewed_at.isoformat() if review.reviewed_at else None,
            }
            for review in officer_reviews
        ],
        "agreement": {
            "agreement_version": agreement.agreement_version,
            "agreement_summary": agreement.agreement_summary,
            "id": str(agreement.id),
            "status": agreement.status,
            "loan_amount": agreement.loan_amount,
            "interest_rate": agreement.interest_rate,
            "tenure_months": agreement.tenure_months,
            "emi_amount": agreement.emi_amount,
            "total_payable": agreement.total_payable,
            "consent_given": agreement.consent_given,
            "signed_at": agreement.signed_at.isoformat() if agreement.signed_at else None,
        } if agreement else None
    }


@router.get("/admin/applications/{application_id}/timeline")
async def get_application_timeline_admin(
    application_id: UUID,
    current_admin: models.AdminUser = Depends(auth.get_current_admin),
    db: AsyncSession = Depends(database.get_db)
):
    """Lifecycle history of any application, oldest first, with actor ids and event details."""
    application = await db.scalar(
        select(models.LoanApplication).where(models.LoanApplication.id == application_id)
    )
    if application is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Application not found")
    events = await lifecycle.timeline_events(db, application.id)
    return lifecycle.timeline_response(application, events, for_admin=True)


@router.get("/admin/applications/tracking/{tracking_id}")
async def get_application_by_tracking_id(
    tracking_id: str,
    current_admin = Depends(auth.get_current_admin),
    db: AsyncSession = Depends(database.get_db)
):
    """
    Get application details by tracking ID (first 8 characters of UUID).
    Returns full application details including documents and KYC status.
    """
    # The public reference is the first eight UUID digits. Do not select an
    # arbitrary borrower if two full IDs share the same reference.
    reference = tracking_id.upper()
    if len(reference) != 8 or any(c not in "0123456789ABCDEF" for c in reference):
        raise HTTPException(status_code=400, detail="Expected an eight-character application reference.")
    matches = (await db.execute(
        select(models.LoanApplication).where(
            in_queue(), models.LoanApplication.id.between(UUID(reference + "0" * 24), UUID(reference + "f" * 24))
        ).limit(2)
    )).scalars().all()
    if len(matches) > 1:
        raise HTTPException(status_code=409, detail="Ambiguous reference. Use the full application ID.")
    matching_app = matches[0] if matches else None

    if not matching_app:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No application found with tracking ID: {tracking_id}"
        )

    # Get user details
    user_query = select(models.User).where(models.User.id == matching_app.user_id)
    user_result = await db.execute(user_query)
    user = user_result.scalars().first()

    # Get prediction
    pred_query = select(models.LoanPrediction).where(
        models.LoanPrediction.application_id == matching_app.id
    )
    pred_result = await db.execute(pred_query)
    prediction = current_prediction(matching_app, pred_result.scalars().first())

    # Get KYC documents for this application
    docs_query = select(models.KYCDocument).where(
        models.KYCDocument.application_id == matching_app.id
    )
    docs_result = await db.execute(docs_query)
    documents = docs_result.scalars().all()

    # Get ALL user documents across all applications (for admin context)
    all_user_docs_query = select(models.KYCDocument).where(
        models.KYCDocument.user_id == matching_app.user_id,
        models.KYCDocument.verification_status == "VERIFIED"
    ).order_by(models.KYCDocument.uploaded_at.desc())
    all_docs_result = await db.execute(all_user_docs_query)
    all_user_documents = all_docs_result.scalars().all()

    # Get KYC status
    kyc_query = select(models.KYCStatusTracking).where(
        models.KYCStatusTracking.application_id == matching_app.id
    )
    kyc_result = await db.execute(kyc_query)
    kyc_status = kyc_result.scalars().first()

    bank_details = await admin_bank(db, matching_app.id)

    # Check if already disbursed
    disb_query = select(models.Disbursement).where(
        models.Disbursement.application_id == matching_app.id
    )
    disb_result = await db.execute(disb_query)
    disbursement = disb_result.scalars().first()

    return {
        "application": {
            "id": str(matching_app.id),
            "lifecycle_status": matching_app.lifecycle_status,
            **_review_metrics(matching_app, prediction),
            "tracking_id": tracking_id.upper(),
            "user_id": str(matching_app.user_id),
            "customer_name": f"{user.first_name} {user.last_name}" if user else "N/A",
            "customer_id": user.customer_id if user else None,
            "email": user.email if user else None,
            "phone": user.mobile_number if user else None,
            "loan_amount": matching_app.loan_amount,
            "loan_purpose": matching_app.loan_purpose,
            "tenure_months": matching_app.loan_duration,
            "employment_type": matching_app.employment_status,
            "monthly_income": matching_app.monthly_income,
            "created_at": matching_app.created_at.isoformat(),
        },
        "prediction": {
            "decision": lifecycle.decision_for(matching_app.lifecycle_status, "PENDING"),
            "lifecycle_status": matching_app.lifecycle_status,
            "approval_probability": prediction.approval_probability if prediction else None,
            "risk_score": None,
            "credit_score": None,
            "suggested_interest_rate": prediction.interest_rate,
        } if prediction else None,
        "kyc_status": {
            "overall_status": kyc_status.overall_status if kyc_status else "NOT_STARTED",
            "step_1_documents": kyc_status.step_1_documents if kyc_status else "NOT_STARTED",
            "step_2_bank_details": kyc_status.step_2_bank_details if kyc_status else "NOT_STARTED",
            "step_3_agreement": kyc_status.step_3_agreement if kyc_status else "NOT_STARTED",
            "can_proceed_to_disbursement": bool(kyc_status and kyc_status.can_proceed_to_disbursement and bank_details and bank_details["is_verified"]),
            "documents_count": len(documents),
        },
        "documents": [
            {
                "id": str(doc.id),
                "type": doc.document_type,
                "file_name": doc.file_name,
                "file_path": doc.file_path,
                "verification_status": doc.verification_status,
                "uploaded_at": doc.uploaded_at.isoformat(),
                "application_id": str(doc.application_id),
            }
            for doc in documents
        ],
        "all_user_documents": [
            {
                "id": str(doc.id),
                "type": doc.document_type,
                "file_name": doc.file_name,
                "file_path": doc.file_path,
                "verification_status": doc.verification_status,
                "uploaded_at": doc.uploaded_at.isoformat(),
                "application_id": str(doc.application_id),
                "is_current_application": doc.application_id == matching_app.id,
            }
            for doc in all_user_documents
        ],
        "bank_details": bank_details,
        "disbursement": {
            "status": disbursement.status if disbursement else "NOT_DISBURSED",
            "amount": disbursement.amount if disbursement else None,
            "transaction_ref": disbursement.transaction_ref if disbursement else None,
            "processed_at": disbursement.processed_at.isoformat() if disbursement and disbursement.processed_at else None,
        } if disbursement else None,
    }


@router.get("/admin/dashboard/stats")
async def get_admin_dashboard_stats(
    admin = Depends(auth.require_admin()),
    db: AsyncSession = Depends(database.get_db)
):
    """Admin dashboard figures and charts, computed from stored rows (app/aggregates.py).

    Counts are by the decision derived from lifecycle_status; ``approval_rate``
    includes the disbursed loans. ``total_disbursed`` sums the disbursements that
    are not FAILED and ``total_collected`` the EMIs paid. ``monthly_trends`` has
    the items of /admin/reports/stats ``monthlyTrends`` and ``status_distribution``
    its pie slices (both empty without data).
    """
    counts = await aggregates.decision_counts(db)
    total_loans = sum(counts.values())
    return {
        "total_loans": total_loans,
        "pending_review": counts.get(lifecycle.PENDING_REVIEW, 0),
        "approved": counts.get(lifecycle.APPROVED, 0),
        "rejected": counts.get(lifecycle.REJECTED, 0),
        "total_disbursed": await aggregates.disbursed_total(db),
        "approval_rate": aggregates.approval_rate(counts, total_loans),
        "total_collected": await aggregates.collected_total(db),
        "monthly_trends": await aggregates.monthly_trends(db),
        "status_distribution": aggregates.status_distribution(counts),
    }


@router.get("/admin/applications")
async def get_all_applications(
    status: str = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 100,
    cursor: UUID | None = None,
    admin = Depends(auth.require_permission("loans.read")),
    db: AsyncSession = Depends(database.get_db)
):
    """Get all loan applications with optional status filter.

    ``status`` is a decision (APPROVED matches every approved stage up to
    AGREEMENT_SIGNED, DISBURSED also matches REPAYING and CLOSED) or an exact
    lifecycle status. ``decision`` is derived from ``lifecycle_status``.
    """
    query = (
        select(models.LoanApplication, models.LoanPrediction, models.User)
        .outerjoin(models.LoanPrediction, models.LoanApplication.id == models.LoanPrediction.application_id)
        .join(models.User, models.LoanApplication.user_id == models.User.id)
        .order_by(models.LoanApplication.created_at.desc(), models.LoanApplication.id.desc())
        .limit(limit)
    )

    if cursor is not None:
        from sqlalchemy import tuple_
        from sqlalchemy.orm import aliased
        app = models.LoanApplication
        anchor = aliased(app)
        boundary = select(anchor.created_at, anchor.id).where(anchor.id == cursor)
        query = query.where(tuple_(app.created_at, app.id) < boundary.scalar_subquery())

    query = query.where(visible_case(admin.id))
    if status:
        query = query.where(lifecycle.status_filter(models.LoanApplication.lifecycle_status, status))

    result = await db.execute(query)
    rows = result.all()

    applications = []
    for app, pred, user in rows:
        applications.append({
            **_review_metrics(app, pred),
            "tracking_id": lifecycle.tracking_ref(app.id),
            "id": str(app.id),
            "customer_name": f"{user.first_name or ''} {user.last_name or ''}".strip() or "N/A",
            "customer_id": user.customer_id,
            "mobile_number": user.mobile_number,
            "email": user.email,
            "loan_amount": app.loan_amount,
            "loan_purpose": app.loan_purpose,
            "decision": lifecycle.decision_for(app.lifecycle_status, "PROCESSING"),
            "lifecycle_status": app.lifecycle_status,
            "decision_reason": pred.decision_reason if pred else None,
            "approval_probability": pred.approval_probability if pred else 0,
            "interest_rate": pred.interest_rate if pred else 0,
            "emi": pred.emi if pred else 0,
            "created_at": app.created_at.isoformat()
        })

    return applications


@router.get("/admin/applications/{app_id}")
async def get_application_details(
    app_id: str,
    admin = Depends(auth.require_admin()),
    db: AsyncSession = Depends(database.get_db)
):
    """Get detailed application info including features"""
    query = (
        select(models.LoanApplication, models.LoanPrediction, models.User)
        .outerjoin(models.LoanPrediction, models.LoanApplication.id == models.LoanPrediction.application_id)
        .join(models.User, models.LoanApplication.user_id == models.User.id)
        .where(models.LoanApplication.id == app_id, in_queue())
    )

    result = await db.execute(query)
    row = result.first()

    if not row:
        raise HTTPException(status_code=404, detail="Application not found")

    app, pred, user = row

    return {
        "id": str(app.id),
        "customer": {
            "id": str(user.id),
            "customer_id": user.customer_id,
            "name": f"{user.first_name or ''} {user.last_name or ''}".strip(),
            "mobile": user.mobile_number,
            "email": user.email,
            "pan": user.pan_number,
            "kyc_verified": user.kyc_verified
        },
        "features": app.features_json,
        **_review_metrics(app, pred),
        "loan_amount": app.loan_amount,
        "loan_purpose": app.loan_purpose,
        "loan_duration": app.loan_duration,
        "lifecycle_status": app.lifecycle_status,
        "prediction": {
            "decision": lifecycle.decision_for(app.lifecycle_status, "PROCESSING"),
            "ml_decision": pred.decision if pred else None,
            "decision_reason": pred.decision_reason if pred else None,
            "approval_probability": pred.approval_probability if pred else 0,
            "interest_rate": pred.interest_rate if pred else 0,
            "emi": pred.emi if pred else 0,
            "total_repayment": pred.total_repayment if pred else 0,
            "credit_rating": pred.credit_rating if pred else "N/A"
        },
        "created_at": app.created_at.isoformat()
    }


@router.get("/admin/customers")
async def get_all_customers(
    admin = Depends(auth.require_permission("loans.read")),
    db: AsyncSession = Depends(database.get_db),
    limit: Annotated[Optional[int], Query(ge=1, le=250)] = None,
    offset: Annotated[int, Query(ge=0)] = 0,
):
    """Legacy clients consume the full directory. New clients can request pages."""
    user = models.User
    query = (
        select(user.id, user.customer_id, user.first_name, user.last_name,
               user.mobile_number, user.email, user.kyc_verified, user.created_at)
        .where(user.role == "customer", user.id.in_(
            select(models.LoanApplication.user_id).where(visible_case(admin.id))))
        .order_by(user.created_at.desc(), user.id.desc())
        .offset(offset)
        .limit(limit)
    )
    users = await db.execute(query)

    return [{
        "id": str(u.id),
        "customer_id": u.customer_id,
        "name": f"{u.first_name or ''} {u.last_name or ''}".strip() or "N/A",
        "mobile": u.mobile_number,
        "email": u.email,
        "kyc_verified": u.kyc_verified,
        "created_at": u.created_at.isoformat() if u.created_at else None
    } for u in users]


@router.post("/admin/applications/{application_id}/verify-bank")
async def review_bank_account(
    application_id: UUID, body: BankDecision,
    officer=Depends(auth.require_permission("kyc.review")),
    db: AsyncSession = Depends(database.get_db),
):
    from app.core.crypto import decrypt_text
    from app.kyc.status import recompute_kyc_status

    loan = await db.scalar(select(models.LoanApplication).where(
        models.LoanApplication.id == application_id, visible_case(officer.id)
    ).with_for_update())
    if not loan:
        raise HTTPException(404, "Application unavailable for review")
    require_submitted(loan)
    if (loan.lifecycle_status not in lifecycle.OFFICER_REVIEW_STATUSES
            and loan.lifecycle_status not in (lifecycle.APPROVED, lifecycle.KYC_PENDING,
                                              lifecycle.KYC_SUBMITTED, lifecycle.KYC_VERIFIED)):
        raise HTTPException(409, "Bank review is closed")
    bank = await db.scalar(select(models.BankAccountDetails).where(
        models.BankAccountDetails.application_id == application_id,
        models.BankAccountDetails.user_id == loan.user_id,
        models.BankAccountDetails.id == body.bank_details_id).with_for_update())
    state = await bank_state(db, bank)
    if (state.get("verification_status") != "PRELIMINARY"
            or state["bank_revision"] != body.bank_revision
            or state["proof_document_id"] != str(body.proof_document_id)):
        raise HTTPException(409, "Refresh bank details and review the current proof")
    if body.approved and state.get("name_review_required") and (
            not state.get("profile_name") or not body.ownership_confirmed):
        raise HTTPException(422, "Verify the applicant’s identity and account ownership before approval.")
    if body.approved and decrypt_text(bank.account_number_encrypted) != body.account_number.strip():
        raise HTTPException(422, "Enter the matching account number from the proof")
    if not body.approved and not body.reason.strip():
        raise HTTPException(422, "Provide a reason for rejection")
    bank.is_verified = body.approved
    bank.requires_reentry = not body.approved
    bank.verification_method = "OFFICER_DOCUMENT" if body.approved else "DOCUMENT_REJECTED"
    bank.verification_ref = f"{body.bank_revision}:{body.proof_document_id}"
    bank.verified_at = datetime.now(timezone.utc) if body.approved else None
    if not body.approved:
        reopen(loan)
    await log_audit(db, officer.id, "BANK_VERIFIED" if body.approved else "BANK_REJECTED",
                    "bank_account", bank.id, "Officer reviewed bank proof",
                    metadata={"reference": bank.verification_ref, "reason": body.reason.strip(),
                              "name_review_required": state.get("name_review_required"),
                              "ownership_confirmed": body.approved and body.ownership_confirmed},
                    actor_type="admin")
    await recompute_kyc_status(db, application_id)
    if body.approved:
        from app.services.hybrid import evaluate
        await evaluate(db, loan)
    result = await bank_state(db, bank)
    await db.commit()
    return result
