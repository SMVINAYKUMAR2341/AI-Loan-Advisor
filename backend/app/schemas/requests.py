from app.services.affordability import LoanPurpose
from pydantic import BaseModel, Field, field_validator
from typing import Literal
from typing import Any
from typing import Dict
from typing import List
from typing import Optional


class LoanApplicationRequest(BaseModel):
    applicant_income: float = Field(gt=0, le=1e12, allow_inf_nan=False)  # Monthly income in INR
    coapplicant_income: float = Field(0, ge=0, le=1e12, allow_inf_nan=False)  # Co-applicant income
    loan_amount: float = Field(gt=0, le=1e9, allow_inf_nan=False)  # Loan amount in thousands (e.g., 150 = ₹1,50,000)
    loan_term: int = Field(360, ge=1, le=360)  # Loan term in months
    credit_history: int = Field(1, ge=0, le=1)  # 1 = Good, 0 = Bad/No history
    gender: str = "Male"  # Male or Female
    married: str = "Yes"  # Yes or No
    dependents: int = 0  # 0, 1, 2, or 3+
    education: str = "Graduate"  # Graduate or Not Graduate
    employment: str = "Salaried"  # Salaried or Self-Employed
    property_area: str = "Semi-Urban"  # Urban, Semi-Urban, or Rural


class DecisionFactor(BaseModel):
    factor: str
    impact: str  # positive or negative
    description: str


class LoanPredictionResponse(BaseModel):
    status: str  # APPROVED, REJECTED, or PENDING_REVIEW
    confidence: float  # 0-100
    decision_factors: List[Dict[str, str]]
    recommendation: str


class LoanAdvisorRequest(BaseModel):
    """User inputs only - no credit score, no payment history, no KYC"""
    # Personal & Employment
    gender: str = "Male"  # Male, Female - Required for ML model
    age: int
    employment_status: str  # Employed, Self-Employed, Unemployed
    education_level: str  # High School, Associate, Bachelor, Master, PhD
    experience: int  # Years of experience
    job_tenure: int  # Years at current job

    # Financial
    monthly_income: float = Field(gt=0, le=1e12, allow_inf_nan=False)
    monthly_debt_payments: float = Field(ge=0, le=1e12, allow_inf_nan=False)

    # Loan Details
    loan_amount: float = Field(gt=0, le=1e12, allow_inf_nan=False)
    loan_duration: int = Field(ge=1, le=360)
    loan_purpose: LoanPurpose

    # Household
    marital_status: str  # Single, Married, Divorced, Widowed
    number_of_dependents: int
    home_ownership_status: str  # Own, Rent, Mortgage, Other
    property_area: str = "Urban"  # Urban, Semi-Urban, Rural - Required for ML model

    # Optional Co-applicant (NOT mandatory)
    coapplicant_income: Optional[float] = Field(0, ge=0, allow_inf_nan=False)
    coapplicant_employment: Optional[str] = None
    coapplicant_relationship: Optional[str] = None


class CreditScoreResponse(BaseModel):
    min: int
    max: int
    rating: str
    display: str


class InterestRateResponse(BaseModel):
    annual: float
    monthly: float


class EMIResponse(BaseModel):
    monthly: float
    total_interest: float
    total_repayment: float


class LoanDetailsResponse(BaseModel):
    amount: float
    duration_months: int
    duration_years: float


class IncomeAnalysisResponse(BaseModel):
    monthly_income: float
    annual_income: float
    debt_to_income_ratio: float
    emi_to_income_ratio: float
    foir: Optional[float] = None
    remaining: Optional[float] = None


class CoApplicantResponse(BaseModel):
    suggested: bool
    reason: str
    provided: bool


class ExplanationFactor(BaseModel):
    factor: str
    impact: str
    description: str


class LoanAdvisorResponse(BaseModel):
    """Comprehensive loan analysis response"""
    application_date: str
    decision: str  # APPROVED, REJECTED, PENDING_REVIEW
    decision_reason: str
    approval_probability: float  # 0-100
    credit_score: CreditScoreResponse
    interest_rate: InterestRateResponse
    emi: EMIResponse
    loan_details: LoanDetailsResponse
    income_analysis: IncomeAnalysisResponse
    coapplicant: CoApplicantResponse
    explanations: List[Dict[str, str | float]]
    kyc_required: bool
    next_steps: List[str]


class PANValidationRequest(BaseModel):
    pan_number: str


class AadhaarValidationRequest(BaseModel):
    aadhaar_number: str


class BankAccountValidationRequest(BaseModel):
    account_number: str
    ifsc_code: str


class CIBILCheckRequest(BaseModel):
    pan_number: str


class StatementAnalysisRequest(BaseModel):
    transactions: List[Dict[str, Any]]
    requested_loan_amount: Optional[int] = 500000
    loan_tenure_months: Optional[int] = 60


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=1200)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=1000)
    conversation_history: List[ChatMessage] = Field(default_factory=list, max_length=8)

    @field_validator("message")
    @classmethod
    def clean_message(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Message is required")
        return value
