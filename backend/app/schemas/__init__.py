from app.services.affordability import LoanPurpose
from app.services.security_policy import Intake
from pydantic import model_validator, field_serializer
from pydantic import BaseModel, EmailStr, Field
from typing import Optional, List, Dict, Any
from datetime import datetime, date
from uuid import UUID


# =============================================================================
# USER SCHEMAS
# =============================================================================

class UserCreate(BaseModel):
    """Complete user registration data from signup form"""
    # Account Credentials (Step 1)
    mobile_number: str = Field(..., min_length=10, max_length=15, description="Mobile number")
    email: Optional[EmailStr] = None
    password: str = Field(..., min_length=8, repr=False)
    pin: Optional[str] = Field(None, pattern=r"^[0-9]{6}$", repr=False)
    security_hint: Optional[str] = Field(None, max_length=50)
    role: str = "customer"  # customer or bank_officer
    
    # Consent (Step 1)
    terms_consent: bool = False
    privacy_consent: bool = False
    data_consent: bool = False
    remember_device: bool = False
    enable_passkey: bool = False
    
    # Personal Details (Step 2)
    title: Optional[str] = None
    first_name: Optional[str] = None
    middle_name: Optional[str] = None
    last_name: Optional[str] = None
    date_of_birth: Optional[date] = None
    gender: Optional[str] = None
    nationality: str = "Indian"
    
    # Address (Step 3)
    address_line1: Optional[str] = None
    address_line2: Optional[str] = None
    city: Optional[str] = None
    state: Optional[str] = None
    pincode: Optional[str] = Field(None, max_length=6)
    same_as_permanent: bool = False
    
    # KYC (Step 4)
    pan_number: Optional[str] = Field(None, max_length=10)
    aadhaar_last4: Optional[str] = Field(None, max_length=4)
    aadhaar_consent: bool = False
    kyc_skipped: bool = False
    
    # Final Consent (Step 5)
    final_consent: bool = False
    has_signature: bool = False
    signature_data: Optional[str] = None  # Base64 encoded


class UserLogin(BaseModel):
    mobile_number: str
    password: str = Field(repr=False)
    customer_id: Optional[str] = None
    email: Optional[str] = None
    pin: Optional[str] = Field(None, repr=False)


class AdminLogin(BaseModel):
    """Admin login credentials - Uses separate admin_users table"""
    admin_id: str
    email: str
    password: str = Field(repr=False)
    pin: str = Field(repr=False)
    otp: Optional[str] = Field(None, pattern=r"^[0-9]{6}$", repr=False)


class ResetPassword(BaseModel):
    token: str = Field(max_length=2048, repr=False)
    new_password: str = Field(min_length=8, repr=False)

class PasswordRecoveryRequest(BaseModel):
    email: EmailStr



class AdminProfileUpdate(BaseModel, extra="forbid"):
    first_name: Optional[str] = Field(None, min_length=1, max_length=100)
    last_name: Optional[str] = Field(None, min_length=1, max_length=100)
    email: Optional[EmailStr] = None


class PasswordChange(BaseModel):
    """Request to change password"""
    current_password: str = Field(repr=False)
    new_password: str = Field(min_length=8, repr=False)


class PinChange(BaseModel):
    """Request to change PIN"""
    current_pin: str = Field(repr=False)
    new_pin: str = Field(pattern=r"^[0-9]{6}$", repr=False)


class UserResponse(BaseModel):
    """Response after successful signup - Full account details"""
    id: UUID
    customer_id: Optional[str] = None
    mobile_number: str
    email: Optional[str] = None
    # Personal
    title: Optional[str] = None
    first_name: Optional[str] = None
    middle_name: Optional[str] = None
    last_name: Optional[str] = None
    date_of_birth: Optional[date] = None
    gender: Optional[str] = None
    nationality: Optional[str] = None
    # Address
    address_line1: Optional[str] = None
    address_line2: Optional[str] = None
    city: Optional[str] = None
    state: Optional[str] = None
    pincode: Optional[str] = None
    # KYC
    pan_number: Optional[str] = None
    @staticmethod
    def _masked_pan(value):
        return ("******" + value[-4:]) if value and len(value) > 4 else None

    @__import__("pydantic").field_serializer("pan_number")
    def serialize_pan(self, value):
        return ("******" + value[-4:]) if value and len(value) > 4 else None
    kyc_verified: bool = False
    kyc_skipped: bool = False
    # Account status
    role: str = "customer"
    is_active: bool = True
    created_at: datetime
    
    # Consents
    terms_consent: bool = False
    privacy_consent: bool = False
    data_consent: bool = False

    class Config:
        from_attributes = True


class LoginResponse(BaseModel):
    message: str
    user_id: str
    customer_id: Optional[str] = None
    first_name: Optional[str] = None
    role: str
    access_token: str
    token_type: str = "bearer"


# =============================================================================
# JWT TOKEN SCHEMAS
# =============================================================================

class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"


class TokenData(BaseModel):
    user_id: Optional[str] = None
    role: Optional[str] = None


# =============================================================================
# LOAN APPLICATION SCHEMAS (ML INPUTS)
# =============================================================================

class LoanApplicationCreate(BaseModel):
    """ML Model Input Features - exactly what is sent to the trained model"""
    gender: str = "Male"
    age: int = Field(..., ge=18, le=100)
    employment_status: str  # Employed, Self-Employed, Unemployed
    education_level: str  # High School, Associate, Bachelor, Master, PhD
    experience: int = Field(..., ge=0)
    job_tenure: int = Field(..., ge=0)
    monthly_income: float = Field(..., gt=0, le=1e12, allow_inf_nan=False)
    monthly_debt_payments: float = Field(..., ge=0, le=1e12, allow_inf_nan=False)
    loan_amount: float = Field(..., gt=0, le=1e12, allow_inf_nan=False)
    loan_duration: int = Field(..., ge=6, le=360)  # 6 months to 30 years
    loan_purpose: LoanPurpose
    marital_status: str  # Single, Married, Divorced, Widowed
    number_of_dependents: int = Field(..., ge=0)
    home_ownership_status: str  # Own, Rent, Mortgage, Other
    property_area: str = "Urban"  # Urban, Semi-Urban, Rural
    coapplicant_income: float = Field(0, ge=0, allow_inf_nan=False)
    joint_requested: bool = Field(False, exclude_if=lambda value: not value)
    intake: Optional[Intake] = Field(None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def validate_intake(self):
        if self.coapplicant_income:
            raise ValueError("Only verified participant income can be counted")
        if self.intake:
            self.intake.check(self.loan_purpose, self.marital_status == "Married", self.loan_amount, self.monthly_debt_payments)
            self.joint_requested = self.intake.role == "co-applicant"
        return self
    cibil_score: int = Field(..., ge=300, le=900)  # Mandatory CIBIL score entry
    previous_loan_defaults: str = "No"  # Yes/No - Whether applicant has previous loan defaults


class LoanApplicationResponse(BaseModel):
    """Response after loan application submission - for customer view"""
    id: UUID
    tracking_id: Optional[str] = None
    created_at: datetime
    
    # Decision derived from lifecycle_status (app/lifecycle.py decision_for)
    decision: str  # APPROVED, REJECTED, PENDING_REVIEW (DOCUMENTS_REQUIRED, DISBURSED later)
    lifecycle_status: Optional[str] = None
    decision_reason: str
    approval_probability: float  # 0-100 (display scaled)
    
    # Financial Details
    interest_rate: float
    emi: float
    total_repayment: float
    total_interest: float
    
    # Credit Assessment
    credit_score_band: str  # "750-800"
    credit_rating: str  # Excellent, Good, Fair, Poor
    
    # AI Explanation
    shap_summary: List[Dict[str, Any]]
    
    # Next Steps
    next_steps: List[str]
    kyc_required: bool

    class Config:
        from_attributes = True


class ApplicationListItem(BaseModel):
    """Summary view for listing applications"""
    id: UUID
    user_id: UUID
    tracking_id: Optional[str] = None
    customer_name: Optional[str] = None
    customer_id: Optional[str] = None
    loan_amount: float
    loan_purpose: str
    decision: str  # derived from lifecycle_status
    lifecycle_status: Optional[str] = None
    approval_probability: float
    created_at: datetime
    reviewed: bool = False
    bank_details: Optional['BankDetailsResponse'] = None

    class Config:
        from_attributes = True


class ApplicationDetailResponse(BaseModel):
    """Detailed application view - includes features for officer review"""
    id: UUID
    tracking_id: Optional[str] = None
    user_id: UUID
    customer_name: Optional[str] = None
    customer_id: Optional[str] = None
    
    # ML Input Features
    features: Dict[str, Any]
    
    # ML Outputs (decision derived from lifecycle_status)
    decision: str
    lifecycle_status: Optional[str] = None
    decision_reason: str
    approval_probability: float
    ml_probability: float
    
    # Financial
    interest_rate: float
    emi: float
    total_repayment: float
    total_interest: float
    credit_score_band: str
    credit_rating: str
    
    # AI Explanation
    shap_summary: List[Dict[str, Any]]
    model_version: str
    
    # Status
    created_at: datetime
    reviewed: bool = False
    officer_review: Optional[Dict[str, Any]] = None

    class Config:
        from_attributes = True


# =============================================================================
# OFFICER REVIEW SCHEMAS
# =============================================================================

class OfficerReviewCreate(BaseModel):
    """Officer review submission - only for PENDING_REVIEW cases"""
    application_id: UUID
    final_decision: str = Field(..., pattern="^(APPROVED|REJECTED)$")
    justification: str = Field(..., min_length=20)  # Require meaningful justification


class OfficerReviewResponse(BaseModel):
    """Officer review response"""
    id: UUID
    application_id: UUID
    officer_id: UUID
    final_decision: str
    justification: str
    reviewed_at: datetime

    class Config:
        from_attributes = True


# =============================================================================
# KYC DOCUMENT SCHEMAS
# =============================================================================

class KYCDocumentCreate(BaseModel):
    """Create KYC document upload"""
    application_id: UUID
    document_type: str  # PAN, AADHAAR, ADDRESS_PROOF, INCOME_PROOF, BANK_STATEMENT


class KYCDocumentResponse(BaseModel):
    """KYC document response"""
    id: UUID
    application_id: UUID
    document_type: str
    file_name: str
    file_size: Optional[int] = None
    verification_status: str  # PENDING, VERIFIED, REJECTED
    verification_notes: Optional[str] = None
    uploaded_at: datetime
    verified_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class KYCVerifyRequest(BaseModel):
    """Officer verification of document"""
    status: str = Field(..., pattern="^(VERIFIED|REJECTED)$")
    notes: Optional[str] = None


# =============================================================================
# REPAYMENT & EMI SCHEMAS
# =============================================================================

class RepaymentResponse(BaseModel):
    """Single EMI/repayment record"""
    id: UUID
    emi_number: int
    due_date: date
    emi_amount: float
    principal_component: float
    interest_component: float
    outstanding_principal: float
    payment_status: str  # DUE, PAID, OVERDUE
    payment_date: Optional[datetime] = None
    payment_reference: Optional[str] = None
    late_fee: float = 0

    class Config:
        from_attributes = True


class EMIScheduleResponse(BaseModel):
    """Complete EMI schedule for a loan"""
    application_id: UUID
    loan_amount: float
    interest_rate: float
    tenure_months: int
    monthly_emi: float
    total_interest: float
    total_repayment: float
    schedule: List[RepaymentResponse]
    
    # Summary
    paid_emis: int
    pending_emis: int
    overdue_emis: int
    next_emi_date: Optional[date] = None
    next_emi_amount: Optional[float] = None


class PaymentRequest(BaseModel):
    """Payment submission"""
    repayment_id: UUID
    payment_method: str  # UPI, CARD, NETBANKING
    payment_reference: Optional[str] = None  # Auto-generated if not provided


class PaymentResponse(BaseModel):
    """Payment confirmation"""
    success: bool
    message: str
    payment_reference: str
    emi_number: int
    amount_paid: float
    payment_date: datetime


class UpcomingEMIResponse(BaseModel):
    """Upcoming EMI summary"""
    application_id: UUID
    loan_type: str
    emi_number: int
    due_date: date
    emi_amount: float
    days_until_due: int
    is_overdue: bool


# =============================================================================
# CREDIT SCORE & ELIGIBILITY SCHEMAS
# =============================================================================

class CreditScoreDisplayResponse(BaseModel):
    """Credit score display for customer"""
    score_band: str  # "750-800"
    rating: str  # Excellent, Good, Fair, Poor
    factors: List[Dict[str, str]]  # Contributing factors
    last_updated: datetime
    eligibility_amount: Optional[float] = None
    eligibility_products: List[str] = []


class EligibilityResponse(BaseModel):
    """Pre-approved eligibility"""
    has_application: bool
    pre_approved_amount: Optional[float] = None
    max_eligible_amount: float
    eligible_products: List[str]
    approval_probability: Optional[float] = None
    credit_rating: Optional[str] = None
    income_to_emi_ratio: Optional[float] = None


# =============================================================================
# SECURITY & PROFILE SCHEMAS
# =============================================================================

class PasswordChangeRequest(BaseModel):
    """Change password"""
    current_password: str = Field(repr=False)
    new_password: str = Field(..., min_length=8, repr=False)


class ProfileUpdateRequest(BaseModel):
    """Update user profile"""
    first_name: Optional[str] = None
    last_name: Optional[str] = None
    email: Optional[str] = None
    address_line1: Optional[str] = None
    address_line2: Optional[str] = None
    city: Optional[str] = None
    state: Optional[str] = None
    pincode: Optional[str] = None


class PreferencesUpdateRequest(BaseModel):
    """Update user preferences"""
    enable_passkey: Optional[bool] = None
    remember_device: Optional[bool] = None


# =============================================================================
# AUDIT LOG SCHEMAS
# =============================================================================

class AuditLogResponse(BaseModel):
    """Audit log entry"""
    id: UUID
    action: str
    entity_type: Optional[str] = None
    description: Optional[str] = None
    created_at: datetime
    extra_data: Optional[Dict[str, Any]] = None

    class Config:
        from_attributes = True


class ActivityTimelineResponse(BaseModel):
    """User activity timeline"""
    total_events: int
    events: List[AuditLogResponse]


# =============================================================================
# KYC WORKFLOW SCHEMAS
# =============================================================================

class BankDetailsSubmit(BaseModel):
    """Submit bank account for KYC Step 2"""
    account_holder_name: str
    bank_name: str
    account_number: str  # Will be encrypted
    confirm_account_number: str
    ifsc_code: str
    account_type: str = "SAVINGS"


class BankDetailsResponse(BaseModel):
    """Bank details response (masked)"""
    id: UUID
    account_holder_name: str
    bank_name: str
    account_number_masked: str  # ****1234
    ifsc_code: str
    account_type: str
    is_verified: bool
    created_at: datetime

    class Config:
        from_attributes = True


class AgreementSignRequest(BaseModel):
    """Sign loan agreement"""
    consent_checkbox: bool  # Must be true
    consent_text_acknowledged: str  # The text they agreed to
    signature_png: Optional[str] = None
    digital_signature: Optional[str] = None
    signature_timestamp: Optional[str] = None


class LoanAgreementResponse(BaseModel):
    """Loan agreement details"""
    id: UUID
    agreement_version: str
    loan_amount: float
    interest_rate: float
    tenure_months: int
    emi_amount: float
    processing_fee: float
    total_payable: float
    agreement_summary: str
    consent_given: bool
    signed_at: Optional[datetime] = None
    status: str

    class Config:
        from_attributes = True


class KYCStatusResponse(BaseModel):
    """KYC progress status"""
    application_id: UUID
    loan_status: str
    kyc_eligible: bool
    step_1_documents: str
    step_1_docs_required: int
    step_1_docs_uploaded: int
    step_1_docs_verified: int
    step_2_bank_details: str
    step_3_agreement: str
    overall_status: str
    can_proceed_to_disbursement: bool


class DocumentUploadResponse(BaseModel):
    """Document upload response"""
    id: UUID
    document_type: str
    file_name: str
    mime_type: str
    verification_status: str
    uploaded_at: datetime

    class Config:
        from_attributes = True


# =============================================================================
# CHATBOT SCHEMAS
# =============================================================================

class ChatMessage(BaseModel):
    role: str  # user or bot
    content: str
    timestamp: Optional[str] = None

class ChatRequest(BaseModel):
    message: str
    history: List[ChatMessage] = []

class ChatResponse(BaseModel):
    response: str
    timestamp: datetime


# =============================================================================
# TICKET SYSTEM SCHEMAS
# =============================================================================

class TicketMessageCreate(BaseModel):
    message: str

class TicketMessageResponse(BaseModel):
    id: UUID
    ticket_id: UUID
    sender_id: UUID
    sender_type: str
    message: str
    created_at: datetime
    
    class Config:
        from_attributes = True

class TicketCreate(BaseModel):
    """Customer creating a ticket"""
    subject: str
    category: str
    priority: str = "Medium"
    initial_message: str

class TicketStatusUpdate(BaseModel):
    """Admin updating status"""
    status: str 

class TicketResponse(BaseModel):
    id: UUID
    user_id: UUID
    ticket_id: str
    subject: str
    category: str
    priority: str
    status: str
    created_at: datetime
    updated_at: Optional[datetime] = None
    messages: List[TicketMessageResponse] = []
    
    class Config:
        from_attributes = True


# =============================================================================
# ADMIN REPORT SCHEMAS
# =============================================================================

class StatusDist(BaseModel):
    name: str
    value: int
    color: str

class MonthlyTrend(BaseModel):
    """One month of the admin charts (app/stats.py): counts and rupee amounts."""
    month: str
    applications: int
    disbursements: float  # Amount paid out by disbursements that are not FAILED
    emiCollected: float  # Amount of the EMIs paid
    disbursementCount: int = 0  # Number of disbursements that are not FAILED

class ReportStats(BaseModel):
    totalLoans: int
    approvalRate: float
    totalDisbursed: float
    activeUsers: int
    totalCollected: float = 0.0  # Amount of every EMI paid

class EMISummary(BaseModel):
    """EMIs of the stored schedules: counts by state and rupee amounts."""
    paid: int = 0
    due: int = 0  # Unpaid and not yet past the due date
    overdue: int = 0  # Unpaid and OVERDUE, or past the due date
    collected: float = 0.0
    outstanding: float = 0.0  # EMI amount of the unpaid EMIs

class NotificationCreate(BaseModel):
    user_id: str
    notification_type: str
    trigger: str
    message: str

class AdminDashboardStats(BaseModel):
    stats: ReportStats
    monthlyTrends: List[MonthlyTrend]
    statusDistribution: List[StatusDist]
    emiSummary: EMISummary = Field(default_factory=EMISummary)

    class Config:
        from_attributes = True


# =============================================================================
# PUBLIC SITE SCHEMAS (landing page and customer portal, no login)
# =============================================================================

class SiteLender(BaseModel):
    name: Optional[str] = None
    cin: Optional[str] = None
    rbi_registration: Optional[str] = None
    address: Optional[str] = None

class SiteGrievanceOfficer(BaseModel):
    name: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None

class SiteTimeEstimates(BaseModel):
    """Free text such as "24-48 hours"; null when not configured (the portal then shows none)."""
    review: Optional[str] = None
    disbursement: Optional[str] = None

class SiteRateRange(BaseModel):
    """Lowest and highest interest rate of the prediction pricing, percent per annum."""
    min: float
    max: float

class SiteConfig(BaseModel):
    lender: SiteLender
    grievance_officer: SiteGrievanceOfficer
    time_estimates: SiteTimeEstimates
    rate_range: SiteRateRange
    processing_fee_percent: float

class SiteStats(BaseModel):
    """Landing page figures computed from stored applications and disbursements."""
    applications_processed: int
    amount_disbursed: float
    as_of: datetime

# =============================================================================
# ADMIN BANK DETAILS SCHEMAS
# =============================================================================

class AdminBankDetailsCreate(BaseModel):
    bank_name: str
    account_holder_name: str
    account_number: str
    ifsc_code: str
    branch_name: Optional[str] = None
    is_active: bool = True

class AdminBankDetailsResponse(BaseModel):
    id: UUID
    bank_name: str
    account_holder_name: str
    account_number: str
    ifsc_code: str
    branch_name: Optional[str] = None
    is_active: bool
    created_at: datetime
    updated_at: Optional[datetime] = None

    class Config:
        from_attributes = True

class LenderRepaymentAccountResponse(BaseModel):
    """The lender account a customer repays into; no admin bookkeeping fields."""
    bank_name: str
    account_holder_name: str
    account_number: str
    ifsc_code: str
    branch_name: Optional[str] = None

    class Config:
        from_attributes = True

# =============================================================================
# REPAYMENT SCHEMAS
# =============================================================================

class RepaymentCreate(BaseModel):
    application_id: UUID
    emi_number: int = Field(ge=1)
    amount: float = Field(gt=0, allow_inf_nan=False)
    payment_method: str = "UPI"
    payment_reference: Optional[str] = None

# =============================================================================
# PAYMENT & DISBURSEMENT SCHEMAS
# =============================================================================

class BankVerificationRequest(BaseModel):
    """Request to verify bank account details"""
    application_id: str
    account_number: str
    ifsc_code: str
    account_holder_name: str

class DisbursementRequest(BaseModel):
    """Request to initiate loan disbursement"""
    application_id: str
    payment_method: str = "razorpay"  # razorpay or stripe
