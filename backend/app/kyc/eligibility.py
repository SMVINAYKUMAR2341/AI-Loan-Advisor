from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from app import lifecycle, models
from app.core.errors import APIException


async def verify_kyc_eligibility(application_id: str, user_id, db: AsyncSession, *, allow_collection: bool = False, allow_disbursed: bool = False):
    """
    Check if KYC is allowed for this loan application.
    Returns (application, prediction, kyc_tracking) or raises 403.

    Only document and bank routes opt into pre-approval collection. The KYC reads pass
    ``allow_disbursed=True`` so that the customer keeps them after the payout
    (DISBURSED, REPAYING and CLOSED; bugfix 2.31).
    """
    from uuid import UUID as PyUUID

    try:
        app_uuid = PyUUID(application_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid application ID")

    # Get application
    app_query = select(models.LoanApplication).where(
        models.LoanApplication.id == app_uuid,
        models.LoanApplication.user_id == user_id
    )
    app_result = await db.execute(app_query)
    application = app_result.scalars().first()

    if not application:
        raise APIException(status_code=404, detail="Loan application not found", error_code="APPLICATION_NOT_FOUND")

    # Get prediction
    pred_query = select(models.LoanPrediction).where(
        models.LoanPrediction.application_id == app_uuid
    )
    pred_result = await db.execute(pred_query)
    prediction = pred_result.scalars().first()

    if not prediction:
        raise HTTPException(status_code=400, detail="No decision found for this application")

    # Check if APPROVED: an approved stage of the lifecycle status, up to AGREEMENT_SIGNED,
    # and for the reads also a disbursed one (DISBURSED, REPAYING, CLOSED)
    loan_status = lifecycle.decision_for(application.lifecycle_status, application.lifecycle_status)
    allowed = (lifecycle.APPROVED, lifecycle.DISBURSED) if allow_disbursed else (lifecycle.APPROVED,)
    from app.services.review_scope import collecting
    if loan_status not in allowed and not (allow_collection and collecting(application)):
        raise HTTPException(
            status_code=403,
            detail=f"KYC not available. Loan status: {loan_status}. Only APPROVED loans can proceed to KYC."
        )

    # Get or create KYC tracking
    kyc_query = select(models.KYCStatusTracking).where(
        models.KYCStatusTracking.application_id == app_uuid
    )
    kyc_result = await db.execute(kyc_query)
    kyc_tracking = kyc_result.scalars().first()

    if not kyc_tracking:
        kyc_tracking = models.KYCStatusTracking(
            application_id=app_uuid,
            user_id=user_id,
            overall_status="NOT_STARTED"
        )
        db.add(kyc_tracking)
        await db.commit()
        await db.refresh(kyc_tracking)

    return application, prediction, kyc_tracking
