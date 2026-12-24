from app.services.assessment_view import current_prediction
from app.services.audit import log_audit
from app import lifecycle
from app.services import underwriting
from app.services.security_policy import Intake
from app.core.idempotency import IDEMPOTENCY_KEY_HEADER
from app.core.idempotency import IDEMPOTENCY_KEY_MAX_LENGTH
from app.core.idempotency import IDEMPOTENT_REPLAYED_HEADER
from app.core.idempotency import request_fingerprint
from app.services.inference import _analyze_loan
from app.services.inference import run_prediction_with_backpressure
from fastapi import APIRouter, Query
from sqlalchemy import delete, exists, tuple_
from typing import Annotated
from fastapi import Depends
from fastapi import HTTPException
from fastapi import Header
from fastapi import Request
from fastapi import Response
from fastapi import status
from sqlalchemy.exc import IntegrityError, OperationalError, TimeoutError as PoolTimeout
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from typing import List
from typing import Optional
from sqlalchemy import text
from uuid import UUID
from app.core import auth
from app import database
from app import models
from app import schemas
from pydantic import BaseModel
import uuid


router = APIRouter()


@router.get("/loan-applications")
async def get_my_loan_applications(
    summary_only: bool = False,
    user: models.User = Depends(auth.get_current_user),
    db: AsyncSession = Depends(database.get_db)
):
    """Get all loan applications for the current user.

    ``decision`` and ``status`` are derived from ``lifecycle_status``.
    """
    # Use raw SQL without tracking_id column reference
    from sqlalchemy import text
    query = text("""
        SELECT
            la.id, la.loan_amount, la.loan_purpose, la.created_at, la.loan_duration,
            la.features_json -> 'joint_requested' AS joint_requested,
            la.features_json -> 'underwriting' AS underwriting,
            la.features_json -> 'review_submitted' AS review_submitted,
            (la.lifecycle_status = 'PENDING_REVIEW'
             AND la.features_json @> '{"underwriting": true}'
             AND NOT (la.features_json ? 'review_submitted')
             AND NOT EXISTS (SELECT 1 FROM officer_reviews r WHERE r.application_id = la.id)) AS can_delete,
            la.features_json -> 'coapplicant_income' AS coapplicant_income,
            la.lifecycle_status,
            COALESCE((la.features_json #>> '{revision_prediction,approval_probability}')::float, lp.approval_probability) as approval_probability,
            COALESCE((la.features_json #>> '{revision_prediction,interest_rate,annual}')::float, lp.interest_rate) as interest_rate,
            COALESCE((la.features_json #>> '{revision_prediction,emi,monthly}')::float, lp.emi) as emi,
            COALESCE(kyc.overall_status, 'NOT_STARTED') as kyc_status
        FROM loan_applications la
        LEFT OUTER JOIN loan_predictions lp ON la.id = lp.application_id
        LEFT OUTER JOIN kyc_status_tracking kyc ON la.id = kyc.application_id
        WHERE la.user_id = :user_id
        ORDER BY la.created_at DESC
    """)
    result = await db.execute(query, {"user_id": user.id})
    rows = result.fetchall()

    return [{
        "id": str(row.id),
        "loan_amount": float(row.loan_amount) if row.loan_amount else 0,
        "loan_purpose": row.loan_purpose,
        "underwriting": bool(row.underwriting),
        "review_submitted": bool(row.review_submitted),
        "can_delete": bool(row.can_delete),
        "joint_requested": lifecycle.joint_requested({
            "joint_requested": row.joint_requested,
            "coapplicant_income": row.coapplicant_income,
        }),
        "created_at": row.created_at.isoformat(),
        "tracking_id": str(row.id)[:8].upper(),  # Generate from UUID
        "decision": lifecycle.decision_for(row.lifecycle_status, "PENDING"),
        "status": lifecycle.decision_for(row.lifecycle_status, "PENDING"),
        "lifecycle_status": row.lifecycle_status,
        **({"interest_rate": row.interest_rate} if summary_only and lifecycle.decision_for(row.lifecycle_status) in (lifecycle.APPROVED, lifecycle.DISBURSED) else {}),
        **({} if summary_only else {
            "approval_probability": float(row.approval_probability) if row.approval_probability else 0,
            "interest_rate": float(row.interest_rate) if row.interest_rate else 0,
            "emi": float(row.emi) if row.emi else 0,
        }),
        "tenure": int(row.loan_duration) if row.loan_duration else 0,
        "kyc_status": row.kyc_status
    } for row in rows]


@router.delete("/loan-applications/{application_id}")
async def delete_assessment(application_id: UUID, user=Depends(auth.get_current_user),
                            db: AsyncSession = Depends(database.get_db)):
    """Discard a private assessment; serialize against submission and review."""
    from app.services.participant_otp import Challenge
    loan = await db.scalar(select(models.LoanApplication).where(
        models.LoanApplication.id == application_id, models.LoanApplication.user_id == user.id
    ).with_for_update())
    if not loan:
        raise HTTPException(404, "Assessment unavailable")
    # A false marker means a previously submitted file was returned for corrections.
    if (loan.lifecycle_status != lifecycle.PENDING_REVIEW or not underwriting.enabled(loan)
            or "review_submitted" in (loan.features_json or {}) or await db.scalar(
                select(exists().where(models.OfficerReview.application_id == application_id)))):
        raise HTTPException(409, "Only assessments that have never entered review can be deleted.")
    try:
        from app.models.joint import JointInvitation
        from app.utils import storage
        from starlette.concurrency import run_in_threadpool
        paths = (await db.scalars(select(models.KYCDocument.file_path).where(
            models.KYCDocument.application_id == application_id,
            models.KYCDocument.user_id == user.id))).all()
        keys = set()
        for path in paths:
            key = storage.borrower_upload_key(path, user.id)
            if key and key.startswith(f"uploads/{user.id}/{application_id}/") and not await db.scalar(
                select(exists().where(models.KYCDocument.application_id != application_id,
                                      models.KYCDocument.file_path.in_([key, path])))):
                keys.add(key)
        # Retire obsolete deletion requests only for this owner's never-submitted draft.
        await db.execute(delete(models.DeletionRequest).where(
            models.DeletionRequest.application_id == application_id,
            models.DeletionRequest.user_id == user.id))
        for model in (models.OCRResult, models.KYCDocument, models.KYCStatusTracking,
                      models.BankAccountDetails, models.ReportQrToken, models.Notification,
                      Challenge, underwriting.Recipient, underwriting.Evidence, underwriting.Record,
                      underwriting.Case, JointInvitation):
            await db.execute(delete(model).where(model.application_id == application_id))
        await db.execute(text("SELECT set_config('loan.discard_scope', :scope, true)"),
                         {"scope": f"{user.id}/{application_id}"})
        await db.execute(delete(models.LoanPrediction).where(models.LoanPrediction.application_id == application_id))
        await db.execute(delete(models.LoanApplication).where(
            models.LoanApplication.id == application_id, models.LoanApplication.user_id == user.id))
        await log_audit(db, user.id, "ASSESSMENT_DELETED", "loan_application", application_id,
                        "Customer deleted an unsubmitted assessment", actor_type="customer")
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(409, "A linked record prevents deletion. Your application has been kept.") from None
    cleanup_pending = False
    for key in keys:
        try:
            await run_in_threadpool(storage.delete_upload, key)
        except Exception:
            cleanup_pending = True
    return {"deleted": True, "cleanup_pending": cleanup_pending}


@router.get("/loan-applications/{application_id}/timeline")
async def get_my_application_timeline(
    application_id: UUID,
    user: models.User = Depends(auth.get_current_user),
    db: AsyncSession = Depends(database.get_db)
):
    """Lifecycle history of one of the customer's own applications, oldest first.

    Answers 404 for an application of another customer.
    """
    application = await db.scalar(
        select(models.LoanApplication).where(
            models.LoanApplication.id == application_id,
            models.LoanApplication.user_id == user.id,
        )
    )
    if application is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Application not found")
    events = await lifecycle.timeline_events(db, application.id)
    return lifecycle.timeline_response(application, events, for_admin=False)


async def _replay_loan_application(
    db: AsyncSession,
    user_id,
    idempotency_key: str,
    fingerprint: str,
) -> Optional[schemas.LoanApplicationResponse]:
    """Return the response for the application this customer created with ``idempotency_key``.

    Returns None when no application has the key, and answers 409 when the key
    was used with a different request body. The response is rebuilt from the
    stored application and prediction, with the fields of the original response.
    """
    result = await db.execute(
        select(models.LoanApplication, models.LoanPrediction)
        .outerjoin(
            models.LoanPrediction,
            models.LoanPrediction.application_id == models.LoanApplication.id,
        )
        .where(
            models.LoanApplication.user_id == user_id,
            models.LoanApplication.idempotency_key == idempotency_key,
        )
    )
    row = result.first()
    if row is None:
        return None
    stored_application, stored_prediction = row

    if stored_application.idempotency_fingerprint != fingerprint:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "This Idempotency-Key was already used for a loan application with different "
                "details. Please submit the application again."
            ),
        )
    if stored_prediction is None:
        # The application and its prediction commit together, so this means a
        # prediction row was removed outside the application.
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The loan application for this Idempotency-Key has no prediction.",
        )

    from app.ml.loan_advisor import LoanAdvisor

    # The decision comes from the lifecycle status, as in every other response.
    lifecycle_status = stored_application.lifecycle_status
    decision = lifecycle.decision_for(lifecycle_status, stored_prediction.decision)
    credit_decision = lifecycle.credit_decision(lifecycle_status) or decision
    return schemas.LoanApplicationResponse(
        id=stored_application.id,
        created_at=stored_application.created_at,
        decision=decision,
        lifecycle_status=lifecycle_status,
        decision_reason=stored_prediction.decision_reason or "",
        approval_probability=stored_prediction.approval_probability,
        interest_rate=stored_prediction.interest_rate,
        emi=stored_prediction.emi,
        total_repayment=stored_prediction.total_repayment,
        total_interest=stored_prediction.total_interest,
        credit_score_band=stored_prediction.credit_score_band or "",
        credit_rating=stored_prediction.credit_rating or "",
        shap_summary=stored_prediction.shap_summary or [],
        # The advisor derives both from the credit decision (loan_advisor.LoanAdvisor.analyze).
        next_steps=LoanAdvisor._get_next_steps(credit_decision),
        kyc_required=decision == lifecycle.APPROVED,
    )


class ApplicationReceipt(BaseModel):
    id: UUID
    tracking_id: Optional[str] = None
    decision: str
    lifecycle_status: Optional[str] = None


def _submission_view(record, receipt_only: bool):
    if receipt_only:
        return ApplicationReceipt.model_validate(record, from_attributes=True)
    return record


@router.post("/loan-application", response_model=schemas.LoanApplicationResponse | ApplicationReceipt)
async def submit_loan_application(
    application: schemas.LoanApplicationCreate,
    request: Request,
    response: Response,
    idempotency_key: Optional[str] = Header(
        default=None,
        alias=IDEMPOTENCY_KEY_HEADER,
        min_length=1,
        max_length=IDEMPOTENCY_KEY_MAX_LENGTH,
        description="One key per submission attempt; a retry of the attempt sends the same key.",
    ),
    db: AsyncSession = Depends(database.get_db),
    current_user: Optional[models.User] = Depends(auth.get_optional_user),
    receipt_only: bool = False,
):
    """
    Submit a loan application - ML-First Flow with Database Persistence

    1. Store ML input features in loan_applications table
    2. Run ML inference
    3. Store ML outputs in loan_predictions table
    4. Return comprehensive response

    The application, prediction, LOAN_APPLIED audit entry and the lifecycle
    status (SUBMITTED, then the ML decision, each with its docs.lifecycle_events
    row) commit in one transaction. With an Idempotency-Key header, a repeat of the same request
    returns the original application with HTTP 200 (header Idempotent-Replayed:
    true) and creates nothing; the same key with a different body answers 409.

    Role: Authentication required for personalized reports
    """
    # Require authentication for loan applications
    if current_user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Please log in to submit a loan application. Your session may have expired.",
            headers={"WWW-Authenticate": "Bearer"}
        )

    # current_user lives in this session, and a rollback expires it; keep the id.
    user_id = current_user.id
    fingerprint = None
    if idempotency_key is not None:
        fingerprint = request_fingerprint(application)
        replay = await _replay_loan_application(db, user_id, idempotency_key, fingerprint)
        if replay is not None:
            response.headers[IDEMPOTENT_REPLAYED_HEADER] = "true"
            return _submission_view(replay, receipt_only)

    try:

        # Build features dict for ML model
        features = {
            'gender': application.gender,
            'age': application.age,
            'employment_status': application.employment_status,
            'education_level': application.education_level,
            'experience': application.experience,
            'job_tenure': application.job_tenure,
            'monthly_income': application.monthly_income,
            'monthly_debt_payments': application.monthly_debt_payments,
            'loan_amount': application.loan_amount,
            'loan_duration': application.loan_duration,
            'loan_purpose': application.loan_purpose,
            'marital_status': application.marital_status,
            'number_of_dependents': application.number_of_dependents,
            'home_ownership_status': application.home_ownership_status,
            'property_area': application.property_area,
            'coapplicant_income': application.coapplicant_income,
            'joint_requested': application.joint_requested,
            'cibil_score': application.cibil_score,  # Manual CIBIL score entry
            'previous_loan_defaults': application.previous_loan_defaults,  # Yes/No
        }

        # Do not hold an inserted row or a checked-out DB connection during CPU work.
        await db.commit()
        result = await run_prediction_with_backpressure(_analyze_loan, features)
        features["approval_inference"] = {k: v for k, v in (result.get("inference_metadata") or {}).items()
                                          if k in {"fallback_reason", "score_validation", "validated_approval_probability"}}
        features["underwriting"] = True
        features["participant_workflow"] = application.intake is not None

        # 1. Store ML input features (loan_applications table)
        db_application = models.LoanApplication(
            user_id=current_user.id,
            features_json=features,
            gender=application.gender,
            age=application.age,
            employment_status=application.employment_status,
            education_level=application.education_level,
            experience=application.experience,
            job_tenure=application.job_tenure,
            monthly_income=application.monthly_income,
            monthly_debt_payments=application.monthly_debt_payments,
            loan_amount=application.loan_amount,
            loan_duration=application.loan_duration,
            loan_purpose=application.loan_purpose,
            marital_status=application.marital_status,
            number_of_dependents=application.number_of_dependents,
            home_ownership_status=application.home_ownership_status,
            property_area=application.property_area,
            coapplicant_income=application.coapplicant_income,
            idempotency_key=idempotency_key,
            idempotency_fingerprint=fingerprint,
            lifecycle_status=lifecycle.SUBMITTED,
        )
        db.add(db_application)
        # Get the ID without committing. A concurrent request with the same
        # Idempotency-Key waits here on the unique index, then fails.
        await db.flush()


        # 3. Store ML outputs (loan_predictions table) - IMMUTABLE
        db_prediction = models.LoanPrediction(
            application_id=db_application.id,
            approval_probability=result['approval_probability'],
            ml_probability=result.get('ml_probability', result['approval_probability'] / 100),
            decision=result['decision'],
            decision_reason=result['decision_reason'],
            interest_rate=result['interest_rate']['annual'],
            emi=result['emi']['monthly'],
            total_repayment=result['emi']['total_repayment'],
            total_interest=result['emi']['total_interest'],
            credit_score_band=result['credit_score']['display'],
            credit_rating=result['credit_score']['rating'],
            shap_summary=result['explanations'],
            model_version=result.get('model_version') or 'unknown'
        )
        db.add(db_prediction)
        intake = application.intake or Intake(role="co-applicant" if application.joint_requested else "individual")
        underwriting.create(db, db_application, intake, result)
        if application.intake:
            draft = await db.get(underwriting.Draft, user_id)
            if draft:
                await db.delete(draft)

        # 4. Audit event in the same transaction
        await log_audit(
            db=db,
            user_id=current_user.id,
            action="LOAN_APPLIED",
            entity_type="LOAN_APPLICATION",
            entity_id=str(db_application.id),
            description=f"Applied for {application.loan_purpose} loan of ₹{application.loan_amount:,}",
            metadata={"amount": application.loan_amount, "purpose": application.loan_purpose},
            request=request,
            session_id=None,
            actor_type="customer",
        )

        # 5. Lifecycle: SUBMITTED, then the ML decision (APPROVED, PENDING_REVIEW
        #    or REJECTED) with its AI_DECISION_GENERATED audit event, so a
        #    committed application is never left SUBMITTED.
        await lifecycle.record_submitted(
            db, db_application, actor_type="customer", actor_id=user_id
        )
        await lifecycle.transition(
            db,
            db_application,
            lifecycle.PENDING_REVIEW,
            actor_type="system",
            event_type="ML_DECISION",
            reason=result['decision_reason'],
            details={
                "ml_decision": result['decision'],
                "approval_probability": result['approval_probability'],
                "ml_probability": db_prediction.ml_probability,
                "model_version": db_prediction.model_version,
                "inference": {key: value for key, value in (result.get("inference_metadata") or {}).items()
                              if key in {"artifact_id", "feature_schema_version", "predicted_at",
                                         "inference_ms", "decision_source", "fallback_reason",
                                         "explanation_method", "explanation_count", "model_name"}},
            },
            audit_action=models.AuditAction.AI_DECISION_GENERATED,
        )

        # 6. Commit the application, prediction, lifecycle status and events, and audit entries together
        await db.commit()
        await db.refresh(db_application)
        await db.refresh(db_prediction)

        # 7. Return response
        response_model = schemas.LoanApplicationResponse(
            id=db_application.id,
            created_at=db_application.created_at,
            decision=lifecycle.decision_for(db_application.lifecycle_status, result['decision']),
            lifecycle_status=db_application.lifecycle_status,
            decision_reason=result['decision_reason'],
            approval_probability=result['approval_probability'],
            interest_rate=result['interest_rate']['annual'],
            emi=result['emi']['monthly'],
            total_repayment=result['emi']['total_repayment'],
            total_interest=result['emi']['total_interest'],
            credit_score_band=result['credit_score']['display'],
            credit_rating=result['credit_score']['rating'],
            shap_summary=result['explanations'],
            next_steps=result['next_steps'],
            kyc_required=result['kyc_required']
        )

        return _submission_view(response_model, receipt_only)

    except HTTPException:
        await db.rollback()
        raise
    except (PoolTimeout, OperationalError, TimeoutError):
        await db.rollback()
        raise HTTPException(503, "Submission unconfirmed. Retry with the same idempotency key.",
                            headers={"Retry-After": "5"}) from None
    except IntegrityError as e:
        await db.rollback()
        # A concurrent request with the same Idempotency-Key committed first:
        # return the application it created.
        if idempotency_key is not None:
            replay = await _replay_loan_application(db, user_id, idempotency_key, fingerprint)
            if replay is not None:
                response.headers[IDEMPOTENT_REPLAYED_HEADER] = "true"
                return _submission_view(replay, receipt_only)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Could not confirm submission. Retry with the same idempotency key."
        )
    except Exception as e:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Could not confirm submission. Retry with the same idempotency key."
        )


async def _application_page(db, customer, limit, offset, cursor, officer_id=None):
    app = models.LoanApplication
    prediction = models.LoanPrediction
    user = models.User
    # application_id is unique on predictions. Reviews are append-only and
    # may have multiple rows, so only check existence to avoid multiplying rows.
    reviewed = exists().where(models.OfficerReview.application_id == app.id)
    query = select(
        app.id, app.user_id, app.loan_amount, app.loan_purpose, app.lifecycle_status,
        app.created_at, prediction.approval_probability, reviewed.label("reviewed"),
    ).outerjoin(prediction, prediction.application_id == app.id)
    if customer is None:
        from app.services.review_scope import visible_case
        query = query.where(visible_case(officer_id))
        query = query.add_columns(user.first_name, user.last_name, user.customer_id).outerjoin(
            user, user.id == app.user_id
        )
    else:
        query = query.where(app.user_id == customer.id)

    if cursor is not None:
        if offset:
            raise HTTPException(422, "Use either cursor or offset")
        anchor = app.__table__.alias("anchor")
        boundary = select(anchor.c.created_at, anchor.c.id).where(anchor.c.id == cursor)
        if customer is not None:
            boundary = boundary.where(anchor.c.user_id == customer.id)
        query = query.where(tuple_(app.created_at, app.id) < boundary.scalar_subquery())

    query = query.order_by(app.created_at.desc(), app.id.desc()).limit(limit).offset(offset)
    rows = await db.execute(query)
    response = []
    for row in rows:
        owner = customer if customer is not None else row
        name = f"{owner.first_name or ''} {owner.last_name or ''}".strip()
        response.append(schemas.ApplicationListItem(
            id=row.id, user_id=row.user_id,
            customer_name=(name or None) if customer is not None else name,
            customer_id=owner.customer_id, loan_amount=row.loan_amount,
            loan_purpose=row.loan_purpose,
            decision=lifecycle.decision_for(row.lifecycle_status, "PENDING"),
            lifecycle_status=row.lifecycle_status,
            approval_probability=row.approval_probability or 0,
            created_at=row.created_at, reviewed=row.reviewed,
        ))
    return response


@router.get("/my-applications", response_model=List[schemas.ApplicationListItem])
async def get_my_applications(
    current_user: Optional[models.User] = Depends(auth.get_optional_user),
    db: AsyncSession = Depends(database.get_db),
    limit: Annotated[int, Query(ge=1, le=100)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
    cursor: Optional[UUID] = None,
):
    """Customer applications, newest first. Pass the last id as cursor to continue."""
    if current_user is None:
        return []
    if current_user.role != "customer":
        raise HTTPException(403, "Only customers can view their applications")
    return await _application_page(db, current_user, limit, offset, cursor)


@router.get("/applications", response_model=List[schemas.ApplicationListItem])
async def get_all_applications(
    current_admin: models.AdminUser = Depends(auth.get_current_admin),
    db: AsyncSession = Depends(database.get_db),
    limit: Annotated[int, Query(ge=1, le=100)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
    cursor: Optional[UUID] = None,
):
    """Officer applications, newest first. Pass the last id as cursor to continue."""
    return await _application_page(db, None, limit, offset, cursor, current_admin.id)


@router.get("/application/{application_id}", response_model=schemas.ApplicationDetailResponse)
async def get_application_detail(
    application_id: str,
    current_user: models.User = Depends(auth.get_current_user),
    db: AsyncSession = Depends(database.get_db)
):
    """
    Get detailed application view.
    Role: customer (own only) or bank_officer (any)
    """
    from uuid import UUID as PyUUID

    try:
        app_uuid = PyUUID(application_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid application ID")

    query = select(models.LoanApplication).where(models.LoanApplication.id == app_uuid)
    result = await db.execute(query)
    application = result.scalars().first()

    if not application:
        raise HTTPException(status_code=404, detail="Application not found")

    # Access control: every users row is a customer; admins use /admin endpoints.
    if application.user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You can only view your own applications"
        )

    # Get user info
    user_query = select(models.User).where(models.User.id == application.user_id)
    user_result = await db.execute(user_query)
    user = user_result.scalars().first()

    # Get prediction
    pred_query = select(models.LoanPrediction).where(
        models.LoanPrediction.application_id == application.id
    )
    pred_result = await db.execute(pred_query)
    prediction = current_prediction(application, pred_result.scalars().first())

    if not prediction:
        raise HTTPException(status_code=404, detail="Prediction not found")

    # Get the latest officer review, if any
    review_query = (
        select(models.OfficerReview)
        .where(models.OfficerReview.application_id == application.id)
        .order_by(models.OfficerReview.reviewed_at.desc(), models.OfficerReview.id.desc())
    )
    review_result = await db.execute(review_query)
    review = review_result.scalars().first()

    return schemas.ApplicationDetailResponse(
        id=application.id,
        user_id=application.user_id,
        customer_name=f"{user.first_name or ''} {user.last_name or ''}".strip() if user else None,
        customer_id=user.customer_id if user else None,
        features=application.features_json,
        decision=lifecycle.decision_for(application.lifecycle_status, prediction.decision),
        lifecycle_status=application.lifecycle_status,
        decision_reason=prediction.decision_reason,
        approval_probability=prediction.approval_probability,
        ml_probability=prediction.ml_probability,
        interest_rate=prediction.interest_rate,
        emi=prediction.emi,
        total_repayment=prediction.total_repayment,
        total_interest=prediction.total_interest,
        credit_score_band=prediction.credit_score_band,
        credit_rating=prediction.credit_rating,
        shap_summary=prediction.shap_summary or [],
        model_version=prediction.model_version,
        created_at=application.created_at,
        reviewed=review is not None,
        officer_review={
            "final_decision": review.final_decision,
            "justification": review.justification,
            "reviewed_at": review.reviewed_at.isoformat()
        } if review else None
    )
