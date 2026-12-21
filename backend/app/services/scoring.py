"""Shared handlers for the main API and the stateless prediction service."""
from fastapi import APIRouter, HTTPException, Response
import logging
from app.schemas.requests import (LoanApplicationRequest, LoanPredictionResponse,
                                 LoanAdvisorRequest, LoanAdvisorResponse)
from app.services.capacity import unavailable

log = logging.getLogger(__name__)


def legacy_features(request):
    # Legacy clients send thousands of rupees. A missing credit history is
    # not a confirmed default. Do not create a default from that field.
    return dict(monthly_income=request.applicant_income, loan_amount=request.loan_amount * 1000,
                loan_duration=request.loan_term, coapplicant_income=request.coapplicant_income,
                education_level="Bachelor" if request.education == "Graduate" else "High School",
                employment_status=request.employment, number_of_dependents=request.dependents,
                property_area=request.property_area, loan_purpose="PERSONAL")


def scoring_routes(run, analyze):
    router = APIRouter()

    async def score(data):
        try:
            result = await run(analyze, data)
            if result["model_version"] == "rules_only":
                raise unavailable()
            return LoanAdvisorResponse.model_validate(result)
        except HTTPException:
            raise
        except Exception as exc:
            log.error("Inference failed (%s)", type(exc).__name__)
            raise unavailable() from None

    @router.post("/predict-loan")
    async def predict_loan_eligibility(application: LoanApplicationRequest, response: Response) -> LoanPredictionResponse:
        """Legacy planning estimate. Amount in thousands of INR. No sanction or rejection."""
        response.headers["Cache-Control"] = "no-store"
        result = await score(legacy_features(application))
        return LoanPredictionResponse(status="PENDING_REVIEW", confidence=result.approval_probability,
            decision_factors=[{k: str(f[k]) for k in ("factor", "impact", "description") if k in f}
                              for f in result.explanations],
            recommendation="Illustrative model and rules score only. Requires independent lender assessment.")

    @router.post("/loan-advisor")
    async def comprehensive_loan_analysis(request: LoanAdvisorRequest, response: Response) -> LoanAdvisorResponse:
        """Illustrative financial analysis. Amount in INR. Scores are uncalibrated."""
        response.headers["Cache-Control"] = "no-store"
        return await score(request.model_dump())

    return router
