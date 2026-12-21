from app import lifecycle
from app.services.scoring import scoring_routes
from app.services.inference import _analyze_loan
from app.services.inference import run_prediction_with_backpressure
from datetime import datetime
from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from typing import Optional
from app.core import auth
from app import database
from app import models
from app import schemas


router = scoring_routes(run_prediction_with_backpressure, _analyze_loan)


@router.get("/credit-score", response_model=schemas.CreditScoreDisplayResponse)
async def get_credit_score(
    current_user: Optional[models.User] = Depends(auth.get_optional_user),
    db: AsyncSession = Depends(database.get_db)
):
    """
    Get customer's credit score display - returns default if not logged in
    """
    if current_user is None:
        return schemas.CreditScoreDisplayResponse(
            score_band="Login Required",
            rating="Please Login",
            factors=[{"factor": "Session expired", "impact": "neutral", "description": "Please login to see your actual credit score"}],
            last_updated=datetime.now(),
            eligibility_amount=0,
            eligibility_products=[]
        )
    # Get latest prediction for user, with its application (eligibility follows the lifecycle status)
    query = select(models.LoanPrediction, models.LoanApplication).join(
        models.LoanApplication,
        models.LoanPrediction.application_id == models.LoanApplication.id
    ).where(
        models.LoanApplication.user_id == current_user.id
    ).order_by(models.LoanPrediction.created_at.desc())

    result = await db.execute(query)
    row = result.first()
    prediction, latest_application = row if row else (None, None)

    if not prediction:
        # No application yet - return default
        return schemas.CreditScoreDisplayResponse(
            score_band="Not Available",
            rating="No Data",
            factors=[{"factor": "No loan application", "impact": "neutral", "description": "Apply for a loan to see your credit assessment"}],
            last_updated=datetime.now(),
            eligibility_amount=0,
            eligibility_products=[]
        )

    is_approved = lifecycle.decision_for(latest_application.lifecycle_status) == lifecycle.APPROVED
    return schemas.CreditScoreDisplayResponse(
        score_band=prediction.credit_score_band or "700-750",
        rating=prediction.credit_rating or "Good",
        factors=prediction.shap_summary or [],
        last_updated=prediction.created_at,
        eligibility_amount=latest_application.loan_amount if is_approved else 0,
        eligibility_products=["Personal Loan", "Home Loan"] if is_approved else []
    )


@router.get("/eligibility", response_model=schemas.EligibilityResponse)
async def get_eligibility(
    current_user: Optional[models.User] = Depends(auth.get_optional_user),
    db: AsyncSession = Depends(database.get_db)
):
    """Get customer's loan eligibility - returns default if not logged in"""
    if current_user is None:
        return schemas.EligibilityResponse(
            has_application=False,
            pre_approved_amount=0,
            max_eligible_amount=0,
            eligible_products=[],
            approval_probability=0,
            recommendation="Please login to check eligibility",
            factors=[]
        )

    # Get latest application and prediction
    query = select(models.LoanApplication).where(
        models.LoanApplication.user_id == current_user.id
    ).order_by(models.LoanApplication.created_at.desc())

    result = await db.execute(query)
    application = result.scalars().first()

    if not application:
        return schemas.EligibilityResponse(
            has_application=False,
            pre_approved_amount=None,
            max_eligible_amount=500000,  # Default pre-approval estimate
            eligible_products=["Personal Loan"],
            approval_probability=None,
            credit_rating=None,
            income_to_emi_ratio=None
        )

    # Get prediction
    pred_query = select(models.LoanPrediction).where(
        models.LoanPrediction.application_id == application.id
    )
    pred_result = await db.execute(pred_query)
    prediction = pred_result.scalars().first()

    if not prediction:
        return schemas.EligibilityResponse(
            has_application=True,
            pre_approved_amount=None,
            max_eligible_amount=application.loan_amount,
            eligible_products=["Personal Loan"],
            approval_probability=None,
            credit_rating=None,
            income_to_emi_ratio=None
        )

    # Calculate income to EMI ratio
    income_to_emi = (prediction.emi / application.monthly_income * 100) if application.monthly_income > 0 else 0
    is_approved = lifecycle.decision_for(application.lifecycle_status) == lifecycle.APPROVED

    return schemas.EligibilityResponse(
        has_application=True,
        pre_approved_amount=application.loan_amount if is_approved else None,
        max_eligible_amount=application.loan_amount * 1.5 if is_approved else application.loan_amount,
        eligible_products=["Personal Loan", "Home Loan", "Vehicle Loan"] if is_approved else ["Personal Loan"],
        approval_probability=prediction.approval_probability,
        credit_rating=prediction.credit_rating,
        income_to_emi_ratio=round(income_to_emi, 2)
    )
