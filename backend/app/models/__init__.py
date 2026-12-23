import uuid
from sqlalchemy import (
    CHAR, BigInteger, CheckConstraint, Column, String, Boolean, DateTime, Date, Text, Float, Integer,
    ForeignKey, Identity, Index, LargeBinary, MetaData, UniqueConstraint, func, text,
)
from sqlalchemy.dialects.postgresql import UUID, JSONB
from sqlalchemy.orm import declarative_base, relationship
from sqlalchemy.types import TypeDecorator
from app.database import Base
from app.lifecycle import SUBMITTED as LIFECYCLE_SUBMITTED, sql_state_list


class User(Base):
    """Customer Users - For loan applicants"""
    __tablename__ = "users"

    @property
    def full_name(self) -> str:
        """Profile name used to match the bank account holder."""
        return " ".join(part.strip() for part in (self.first_name, self.middle_name, self.last_name) if part and part.strip())

    # Primary Key
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, index=True)
    customer_id = Column(String(20), unique=True, index=True, nullable=True)  # Generated on successful signup
    
    # Role - customer only (admins are in separate table)
    role = Column(String(20), default="customer", nullable=False)
    
    # Account Credentials
    mobile_number = Column(String(15), unique=True, index=True, nullable=False)
    email = Column(String(255), unique=True, index=True, nullable=True)
    password_hash = Column(String(255), nullable=False)
    pin_hash = Column(String(255), nullable=True)  # 6-digit PIN hashed
    security_hint = Column(String(50), nullable=True)
    
    # Personal Details
    title = Column(String(10), nullable=True)  # Mr, Ms, Mrs, Other
    first_name = Column(String(100), nullable=True)
    middle_name = Column(String(100), nullable=True)
    last_name = Column(String(100), nullable=True)
    date_of_birth = Column(Date, nullable=True)
    gender = Column(String(10), nullable=True)  # Male, Female, Other
    nationality = Column(String(50), default="Indian")
    
    # Address Information
    address_line1 = Column(String(255), nullable=True)
    address_line2 = Column(String(255), nullable=True)
    city = Column(String(100), nullable=True)
    state = Column(String(100), nullable=True)
    pincode = Column(String(6), nullable=True)
    same_as_permanent = Column(Boolean, default=False)
    
    # KYC Details
    pan_number = Column(String(10), nullable=True)  # Encrypted/hashed in production
    aadhaar_last4 = Column(String(4), nullable=True)  # Only last 4 digits
    kyc_verified = Column(Boolean, default=False)
    kyc_skipped = Column(Boolean, default=False)
    aadhaar_consent = Column(Boolean, default=False)
    
    # Consent & Preferences
    terms_consent = Column(Boolean, default=False)
    privacy_consent = Column(Boolean, default=False)
    data_consent = Column(Boolean, default=False)
    remember_device = Column(Boolean, default=False)
    enable_passkey = Column(Boolean, default=False)
    final_consent = Column(Boolean, default=False)
    has_signature = Column(Boolean, default=False)
    signature_data = Column(Text, nullable=True)  # Base64 encoded signature image
    
    # Status & Timestamps
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())
    
    # Relationships
    loan_applications = relationship("LoanApplication", back_populates="user")


class AdminUser(Base):
    """
    Admin/Bank Officer Users - Separate from customer users
    For bank officers who manage loan applications
    """
    __tablename__ = "admin_users"
    
    # Primary Key
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, index=True)
    admin_id = Column(String(20), unique=True, index=True, nullable=False)  # LAAD202501 format
    
    # Account Credentials
    email = Column(String(255), unique=True, index=True, nullable=False)
    password_hash = Column(String(255), nullable=False)
    pin_hash = Column(String(255), nullable=True)  # 6-digit PIN hashed
    
    # Personal Details
    first_name = Column(String(100), nullable=True)
    last_name = Column(String(100), nullable=True)
    department = Column(String(100), default="Loan Operations")
    designation = Column(String(100), default="Bank Officer")
    
    # Permissions
    can_approve_loans = Column(Boolean, default=True)
    can_disburse = Column(Boolean, default=True)
    can_verify_kyc = Column(Boolean, default=True)
    can_send_notifications = Column(Boolean, default=True)
    
    # Status & Timestamps
    is_active = Column(Boolean, default=True)
    last_login = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    # Bank officers own human review records. This relationship intentionally
    # points to admin_users, not the customer users table.
    officer_reviews = relationship(
        "OfficerReview",
        back_populates="officer",
        foreign_keys="OfficerReview.officer_id",
    )



class LoanApplication(Base):
    """
    ML Input Snapshot - Stores exact features sent to the model.
    Purpose: audit, retraining, explainability
    """
    __tablename__ = "loan_applications"
    __table_args__ = (
        # One application per customer and Idempotency-Key; rows without a key
        # are not constrained. Existing databases get it from app.core.schema_patches.
        Index(
            "uq_loan_applications_user_idempotency_key",
            "user_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
        # The states of app/lifecycle.py. Existing databases get the lifecycle
        # columns, their backfill, this CHECK and the index from app.core.schema_patches.
        CheckConstraint(
            f"lifecycle_status IN ({sql_state_list()})", name="ck_loan_applications_lifecycle_status"
        ),
        Index("ix_loan_applications_user_created_id", "user_id", "created_at", "id"),
        Index("ix_loan_applications_created_id", "created_at", "id"),
        Index("ix_loan_applications_lifecycle_status", "lifecycle_status"),
    )
    
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, index=True)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True)
    
    # Idempotency-Key of the submission attempt that created the application, and
    # the SHA-256 of its request body (app.core.idempotency.request_fingerprint).
    idempotency_key = Column(String(100), nullable=True)
    idempotency_fingerprint = Column(String(64), nullable=True)
    
    # The application's stage (bugfix 2.1), changed only through app/lifecycle.py,
    # which also appends each change to docs.lifecycle_events (LifecycleEvent).
    lifecycle_status = Column(
        String(20), nullable=False, default=LIFECYCLE_SUBMITTED, server_default=text("'SUBMITTED'")
    )
    lifecycle_updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    
    # ML Features - JSONB for exact model input preservation
    features_json = Column(JSONB, nullable=False)
    
    # Individual columns for querying/indexing (mirrors features_json)
    gender = Column(String(10))
    age = Column(Integer)
    employment_status = Column(String(30))
    education_level = Column(String(30))
    experience = Column(Integer)
    job_tenure = Column(Integer)
    monthly_income = Column(Float)
    monthly_debt_payments = Column(Float)
    loan_amount = Column(Float, index=True)
    loan_duration = Column(Integer)
    loan_purpose = Column(String(30))
    marital_status = Column(String(20))
    number_of_dependents = Column(Integer)
    home_ownership_status = Column(String(30))
    property_area = Column(String(20))
    coapplicant_income = Column(Float, default=0)
    
    # Metadata
    created_at = Column(DateTime(timezone=True), server_default=func.now(), index=True)
    
    # Relationships
    user = relationship("User", back_populates="loan_applications")
    prediction = relationship("LoanPrediction", back_populates="application", uselist=False)
    # Append-only review history, oldest first (bugfix 2.4).
    officer_reviews = relationship(
        "OfficerReview", back_populates="application", order_by="OfficerReview.reviewed_at"
    )


class LoanPrediction(Base):
    """
    ML Output Snapshot - Stores exact model outputs.
    IMMUTABLE after creation: a trigger (app.core.schema_patches) rejects UPDATE,
    DELETE and TRUNCATE. The application's stage is LoanApplication.lifecycle_status.
    """
    __tablename__ = "loan_predictions"
    
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, index=True)
    application_id = Column(UUID(as_uuid=True), ForeignKey("loan_applications.id"), unique=True, nullable=False)
    
    # ML Outputs - IMMUTABLE after creation
    approval_probability = Column(Float, nullable=False)  # 0-100 (display scaled)
    ml_probability = Column(Float, nullable=False)  # 0-1 (raw model output)
    decision = Column(String(20), nullable=False, index=True)  # APPROVED, REJECTED, PENDING_REVIEW
    decision_reason = Column(Text)
    
    # Calculated outputs
    interest_rate = Column(Float, nullable=False)  # Annual %
    emi = Column(Float, nullable=False)  # Monthly EMI
    total_repayment = Column(Float, nullable=False)
    total_interest = Column(Float, nullable=False)
    credit_score_band = Column(String(20))  # "750-800" (estimated, not raw)
    credit_rating = Column(String(20))  # Excellent, Good, Fair, Poor
    
    # SHAP Explanations - JSONB for flexibility
    shap_summary = Column(JSONB)  # Top contributing features
    
    # Model versioning for reproducibility
    model_version = Column(String(50), default="unknown")
    
    # Immutability timestamp
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    
    # Relationships
    application = relationship("LoanApplication", back_populates="prediction")


class OfficerReview(Base):
    """
    Human Decision Log - Only for PENDING_REVIEW and DOCUMENTS_REQUIRED cases.
    Stored separately from ML decisions for audit compliance. Append-only: each
    decision or document request adds a row, and a trigger (app.core.schema_patches)
    rejects UPDATE, DELETE and TRUNCATE. The latest row is the current review.
    """
    __tablename__ = "officer_reviews"
    
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, index=True)
    application_id = Column(UUID(as_uuid=True), ForeignKey("loan_applications.id"), nullable=False, index=True)
    officer_id = Column(UUID(as_uuid=True), ForeignKey("admin_users.id"), nullable=False, index=True)
    
    # Human decision (only for PENDING_REVIEW and DOCUMENTS_REQUIRED cases)
    final_decision = Column(String(20), nullable=False)  # APPROVED, REJECTED, DOCUMENTS_REQUIRED
    justification = Column(Text, nullable=False)  # Required explanation for audit
    
    # Audit timestamp
    reviewed_at = Column(DateTime(timezone=True), server_default=func.now())
    
    # Relationships
    application = relationship("LoanApplication", back_populates="officer_reviews")
    officer = relationship("AdminUser", back_populates="officer_reviews", foreign_keys=[officer_id])


class KYCDocument(Base):
    """
    KYC Document Storage - For loan application document verification.
    Documents are uploaded after loan approval.
    """
    __tablename__ = "kyc_documents"
    
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, index=True)
    application_id = Column(UUID(as_uuid=True), ForeignKey("loan_applications.id"), nullable=False, index=True)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True)
    
    # Document details
    document_type = Column(String(50), nullable=False)  # PAN, AADHAAR, ADDRESS_PROOF, INCOME_PROOF, BANK_STATEMENT
    file_name = Column(String(255), nullable=False)
    file_path = Column(String(500), nullable=False)  # Stored path
    file_size = Column(Integer)  # bytes
    mime_type = Column(String(100))
    
    # Verification
    verification_status = Column(String(20), default="PENDING")  # PENDING, VERIFIED, REJECTED
    verification_notes = Column(Text, nullable=True)
    verification_details = Column(JSONB, nullable=True) # Stores results from image validation
    # The admin officer who verified or rejected the document (admin_users, not users).
    verified_by = Column(UUID(as_uuid=True), ForeignKey("admin_users.id"), nullable=True)
    
    # Timestamps
    uploaded_at = Column(DateTime(timezone=True), server_default=func.now())
    verified_at = Column(DateTime(timezone=True), nullable=True)
    
    # Relationships
    application = relationship("LoanApplication", backref="documents")
    user = relationship("User", foreign_keys=[user_id])
    verifier = relationship("AdminUser", foreign_keys=[verified_by])


class Repayment(Base):
    """
    EMI Repayment Schedule - Generated after loan approval.
    Tracks each EMI payment status.
    """
    __tablename__ = "repayments"
    
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, index=True)
    application_id = Column(UUID(as_uuid=True), ForeignKey("loan_applications.id"), nullable=False, index=True)
    
    # EMI details
    emi_number = Column(Integer, nullable=False)  # 1, 2, 3, ...
    due_date = Column(Date, nullable=False, index=True)
    emi_amount = Column(Float, nullable=False)
    principal_component = Column(Float, nullable=False)
    interest_component = Column(Float, nullable=False)
    outstanding_principal = Column(Float, nullable=False)  # After this EMI
    
    # Payment status
    payment_status = Column(String(20), default="DUE")  # DUE, PAID, OVERDUE, PARTIALLY_PAID
    payment_date = Column(DateTime(timezone=True), nullable=True)
    payment_amount = Column(Float, nullable=True)
    payment_reference = Column(String(100), nullable=True)  # Transaction ID
    payment_method = Column(String(50), nullable=True)  # UPI, CARD, NETBANKING
    
    # Late fee if overdue
    late_fee = Column(Float, default=0)
    
    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())
    
    # Relationships
    application = relationship("LoanApplication", backref="repayments")


# =====================================================
# KYC WORKFLOW TABLES - POST-APPROVAL
# =====================================================

class BankAccountDetails(Base):
    """
    Bank Account for Disbursement & Repayment.
    Created during KYC Step 2 after loan approval.
    Account number is encrypted at rest.
    """
    __tablename__ = "bank_account_details"
    
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, index=True)
    application_id = Column(UUID(as_uuid=True), ForeignKey("loan_applications.id"), nullable=False, unique=True, index=True)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True)
    
    # Bank details
    account_holder_name = Column(String(255), nullable=False)
    bank_name = Column(String(255), nullable=False)
    account_number_encrypted = Column(String(500), nullable=False)  # AES encrypted
    account_number_masked = Column(String(20), nullable=False)  # ****1234
    ifsc_code = Column(String(11), nullable=False)  # Format: ^[A-Z]{4}0[A-Z0-9]{6}$
    account_type = Column(String(20), default="SAVINGS")  # SAVINGS, CURRENT
    
    # Verification
    is_verified = Column(Boolean, default=False)
    verification_method = Column(String(50), nullable=True)  # PENNY_DROP, DETERMINISTIC, MANUAL
    verification_ref = Column(String(100), nullable=True)
    requires_reentry = Column(Boolean, default=False)
    verified_at = Column(DateTime(timezone=True), nullable=True)
    
    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())
    
    # Relationships
    application = relationship("LoanApplication", backref="bank_account")
    user = relationship("User")


class AgreementText(TypeDecorator):
    """Seal new snapshots containing participant data. Old plain text stays readable."""
    impl = Text
    cache_ok = True
    prefix = "sealed-agreement:"

    def process_bind_param(self, value, dialect):
        from app.core.crypto import encrypt_text
        return self.prefix + encrypt_text(value) if value else value

    def process_result_value(self, value, dialect):
        from app.core.crypto import decrypt_text
        if value and value.startswith(self.prefix):
            return decrypt_text(value[len(self.prefix):])
        return value


class LoanAgreement(Base):
    """
    Loan Agreement Signing Record.
    Created during KYC Step 3.
    Records consent, timestamp, and IP for legal compliance.
    """
    __tablename__ = "loan_agreements"
    
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, index=True)
    application_id = Column(UUID(as_uuid=True), ForeignKey("loan_applications.id"), nullable=False, unique=True, index=True)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True)
    
    # Agreement details
    agreement_version = Column(String(20), default="v1.0", nullable=False)
    loan_amount = Column(Float, nullable=False)
    interest_rate = Column(Float, nullable=False)  # Annual %
    tenure_months = Column(Integer, nullable=False)
    emi_amount = Column(Float, nullable=False)
    processing_fee = Column(Float, default=0)
    total_payable = Column(Float, nullable=False)
    
    # Agreement text (stored for legal record)
    agreement_summary = Column(AgreementText(), nullable=False)  # Key terms summary
    
    # Consent & Signing
    consent_given = Column(Boolean, default=False)
    consent_checkbox_text = Column(String(500), nullable=True)  # Exact checkbox text shown
    signed_at = Column(DateTime(timezone=True), nullable=True)
    ip_address_hash = Column(String(64), nullable=True)  # SHA256 hashed
    user_agent = Column(String(500), nullable=True)
    
    # Status
    status = Column(String(20), default="PENDING")  # PENDING, SIGNED, VOID
    
    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    
    # Relationships
    application = relationship("LoanApplication", backref="agreement")
    user = relationship("User")


class CountersignedAgreement(Base):
    """Immutable final copy. The borrower-only original remains on file."""
    __tablename__ = "countersigned_agreements"
    agreement_id = Column(UUID(as_uuid=True), ForeignKey("loan_agreements.id"), primary_key=True)
    officer_id = Column(UUID(as_uuid=True), ForeignKey("admin_users.id"), nullable=False)
    signed_at = Column(DateTime(timezone=True), nullable=False)
    borrower_sha256 = Column(String(64), nullable=False)
    pdf_bytes = Column(LargeBinary, nullable=False)
    pdf_sha256 = Column(String(64), nullable=False)


class InstrumentPlan(Base):
    """Encrypted, application-locked execution manifest for a signed agreement."""
    __tablename__ = "instrument_plans"
    agreement_id = Column(UUID(as_uuid=True), ForeignKey("loan_agreements.id"), primary_key=True)
    payload = Column(Text, nullable=False)


class InstrumentArtifact(Base):
    """Each signing attempt is immutable, including returned attempts."""
    __tablename__ = "instrument_artifacts"
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    agreement_id = Column(UUID(as_uuid=True), ForeignKey("loan_agreements.id"), nullable=False, index=True)
    kind = Column(String(24), nullable=False)
    revision = Column(Integer, nullable=False)
    signer_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    payload = Column(Text, nullable=False)
    pdf_sha256 = Column(String(64), nullable=False)
    __table_args__ = (UniqueConstraint("agreement_id", "kind", "revision"),)


class AgreementArtifact(Base):
    """Frozen signed agreement PDF and signature PNG stored at signing."""

    __tablename__ = "agreement_artifacts"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    agreement_id = Column(UUID(as_uuid=True), ForeignKey("loan_agreements.id"), nullable=False, unique=True, index=True)
    application_id = Column(UUID(as_uuid=True), ForeignKey("loan_applications.id"), nullable=False, index=True)
    signature_png = Column(LargeBinary, nullable=True)
    pdf_bytes = Column(LargeBinary, nullable=False)
    pdf_sha256 = Column(String(64), nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

class AdminBankDetails(Base):
    """
    Bank details for the lending institution / admin.
    Used for showing where customers should send payments or receiving disbursements from.
    """
    __tablename__ = "admin_bank_details"
    
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, index=True)
    bank_name = Column(String(100), nullable=False)
    account_holder_name = Column(String(100), nullable=False)
    account_number = Column(String(50), nullable=False)
    ifsc_code = Column(String(20), nullable=False)
    branch_name = Column(String(100), nullable=True)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())


class KYCStatusTracking(Base):
    """
    KYC Workflow Progress Tracker.
    One record per loan application.
    Tracks completion of each KYC step.
    """
    __tablename__ = "kyc_status_tracking"
    
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, index=True)
    application_id = Column(UUID(as_uuid=True), ForeignKey("loan_applications.id"), nullable=False, unique=True, index=True)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True)
    
    # Step Status: NOT_STARTED, IN_PROGRESS, COMPLETED, BLOCKED
    step_1_documents = Column(String(20), default="NOT_STARTED")
    step_1_docs_required = Column(Integer, default=4)  # ID + Address + Extra Documentation
    step_1_docs_uploaded = Column(Integer, default=0)
    step_1_docs_verified = Column(Integer, default=0)
    
    step_2_bank_details = Column(String(20), default="NOT_STARTED")
    
    step_3_agreement = Column(String(20), default="NOT_STARTED")
    
    # Overall Status
    overall_status = Column(String(20), default="NOT_STARTED")  # NOT_STARTED, IN_PROGRESS, COMPLETED, BLOCKED
    can_proceed_to_disbursement = Column(Boolean, default=False)
    
    # Timestamps
    started_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())
    
    # Relationships
    application = relationship("LoanApplication", backref="kyc_status")
    user = relationship("User")


class DeletionRequest(Base):
    """
    Application Deletion Requests - User requests to delete their loan application.
    Admin must review and approve deletion requests.
    """
    __tablename__ = "deletion_requests"
    
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, index=True)
    application_id = Column(UUID(as_uuid=True), ForeignKey("loan_applications.id"), nullable=False, index=True)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True)
    
    # Request Details
    reason = Column(Text, nullable=True)
    status = Column(String(20), default="PENDING")  # PENDING, APPROVED, REJECTED
    
    # Admin Review (the reviewing officer is an admin_users row)
    reviewed_by = Column(UUID(as_uuid=True), ForeignKey("admin_users.id"), nullable=True)
    review_notes = Column(Text, nullable=True)
    reviewed_at = Column(DateTime(timezone=True), nullable=True)
    
    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())
    
    # Relationships
    application = relationship("LoanApplication", backref="deletion_requests")
    user = relationship("User", foreign_keys=[user_id])
    reviewer = relationship("AdminUser", foreign_keys=[reviewed_by])


class ReportQrToken(Base):
    """
    Share link of a loan analysis report, issued by the report QR endpoint (bugfix 2.7).
    Only the SHA-256 of the random token is stored. ``GET /shared-report/{token}``
    accepts the token until ``expires_at`` (REPORT_QR_TTL_MINUTES after issue)
    unless ``revoked_at`` is set. app/core/schema_patches.py has the same DDL.
    """
    __tablename__ = "report_qr_tokens"
    __table_args__ = (
        CheckConstraint("token_hash ~ '^[0-9a-f]{64}$'", name="ck_report_qr_tokens_token_hash"),
        Index("ix_report_qr_tokens_application", "application_id"),
    )

    token_hash = Column(CHAR(64), primary_key=True)
    application_id = Column(
        UUID(as_uuid=True), ForeignKey("loan_applications.id", ondelete="CASCADE"), nullable=False
    )
    # The customer who issued the link (the application's owner).
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    expires_at = Column(DateTime(timezone=True), nullable=False)
    revoked_at = Column(DateTime(timezone=True), nullable=True)


class AuditLog(Base):
    """
    Legacy audit trail, kept with its rows. The application no longer writes
    here: ``log_audit`` appends to the hash-chained ``docs.audit_events``
    (``AuditEvent`` below), and startup copies these rows there once.
    """
    __tablename__ = "audit_logs"
    
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, index=True)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True)
    
    # Event Classification
    action = Column(String(100), nullable=False, index=True)
    event_category = Column(String(50), nullable=False, index=True)  # SECURITY, LOAN, KYC, PAYMENT, PROFILE
    severity = Column(String(20), default="INFO")  # INFO, WARNING, CRITICAL
    
    # Entity Reference
    entity_type = Column(String(50), nullable=True)  # loan_application, kyc_document, repayment, session
    entity_id = Column(UUID(as_uuid=True), nullable=True)
    
    # Human-readable context
    description = Column(Text, nullable=True)
    extra_data = Column(JSONB, nullable=True)
    
    # Device & Session Tracking
    session_id = Column(UUID(as_uuid=True), nullable=True, index=True)
    device_type = Column(String(50), nullable=True)  # Desktop, Mobile, Tablet
    browser = Column(String(100), nullable=True)
    os = Column(String(100), nullable=True)
    ip_hash = Column(String(64), nullable=True)  # SHA256 hashed for privacy
    location_city = Column(String(100), nullable=True)
    location_country = Column(String(100), nullable=True)
    
    # Legacy fields for compatibility
    ip_address = Column(String(50), nullable=True)  # Masked IP for display
    user_agent = Column(String(500), nullable=True)
    
    # Immutable timestamp
    created_at = Column(DateTime(timezone=True), server_default=func.now(), index=True)
    
    # Relationships
    user = relationship("User", backref="audit_logs")


# =============================================================================
# DOCS SCHEMA - JSONB documents and append-only event stores
# =============================================================================
# Tables in the PostgreSQL schema ``docs`` use their own MetaData, so the
# startup ``Base.metadata.create_all`` never touches them. The DDL, indexes and
# append-only triggers are applied by app/core/schema_patches.py and must match
# these declarations. Keys to public rows are plain UUID columns without
# foreign keys.
DocsBase = declarative_base(metadata=MetaData(schema="docs"))


class AuditEvent(DocsBase):
    """
    Tamper-evident audit trail (``docs.audit_events``), written only through
    ``app.core.audit.append_audit_event`` (``log_audit`` in main.py).
    Each row stores the previous row's hash and
    ``hash = sha256(prev_hash + canonical JSON of the row)``; see
    app/core/audit_chain.py. A trigger rejects UPDATE, DELETE and TRUNCATE.
    """
    __tablename__ = "audit_events"
    __table_args__ = (
        UniqueConstraint("id", name="uq_audit_events_id"),
        UniqueConstraint("hash", name="uq_audit_events_hash"),
        CheckConstraint(
            "actor_type IN ('customer', 'admin', 'system')", name="ck_audit_events_actor_type"
        ),
        CheckConstraint(
            "prev_hash ~ '^[0-9a-f]{64}$' AND hash ~ '^[0-9a-f]{64}$'", name="ck_audit_events_hashes"
        ),
        CheckConstraint("jsonb_typeof(payload) = 'object'", name="ck_audit_events_payload_object"),
        Index("ix_audit_events_actor", "actor_type", "actor_id", "occurred_at"),
        Index("ix_audit_events_entity", "entity_id", "occurred_at"),
        Index("ix_audit_events_action", "action"),
        # One copy per legacy audit_logs row.
        Index(
            "uq_audit_events_legacy_audit_log_id",
            text("(payload ->> 'legacy_audit_log_id')"),
            unique=True,
            postgresql_where=text("(payload ->> 'legacy_audit_log_id') IS NOT NULL"),
        ),
    )

    # Chain order. The hash chain links rows in seq order.
    seq = Column(BigInteger, Identity(always=True), primary_key=True)
    id = Column(UUID(as_uuid=True), nullable=False)
    occurred_at = Column(DateTime(timezone=True), nullable=False)

    # Who: a users id for "customer", an admin_users id for "admin", none for "system".
    actor_type = Column(String(10), nullable=False)
    actor_id = Column(UUID(as_uuid=True), nullable=True)

    # What
    action = Column(String(100), nullable=False)
    category = Column(String(50), nullable=True)  # SECURITY, LOAN, KYC, PAYMENT, PROFILE, ADMIN_BANK
    severity = Column(String(20), nullable=True)  # INFO, WARNING, CRITICAL
    entity_type = Column(String(50), nullable=True)
    entity_id = Column(UUID(as_uuid=True), nullable=True)
    description = Column(Text, nullable=True)

    # Request fields (device and coarse location, as in the legacy audit_logs)
    session_id = Column(UUID(as_uuid=True), nullable=True)
    ip_hash = Column(String(64), nullable=True)
    ip_address = Column(String(50), nullable=True)  # masked
    user_agent = Column(String(500), nullable=True)
    device_type = Column(String(50), nullable=True)
    browser = Column(String(100), nullable=True)
    os = Column(String(100), nullable=True)
    location_city = Column(String(100), nullable=True)
    location_country = Column(String(100), nullable=True)

    # {"metadata": <caller metadata>} for new events; copies of audit_logs rows
    # add "source": "audit_logs", "legacy_audit_log_id", "legacy_user_id" and "copied_at".
    payload = Column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))

    prev_hash = Column(CHAR(64), nullable=False)
    hash = Column(CHAR(64), nullable=False)


class LifecycleEvent(DocsBase):
    """
    History of ``loan_applications.lifecycle_status`` (``docs.lifecycle_events``),
    written only by app/lifecycle.py in the transaction that changes the status:
    one row per accepted move, the SUBMITTED row of each new application, and one
    BACKFILL row per application that existed before the column. The timeline
    endpoints read it. A trigger rejects UPDATE, DELETE and TRUNCATE.
    """
    __tablename__ = "lifecycle_events"
    __table_args__ = (
        UniqueConstraint("id", name="uq_lifecycle_events_id"),
        CheckConstraint(
            "actor_type IN ('customer', 'admin', 'system')", name="ck_lifecycle_events_actor_type"
        ),
        CheckConstraint("jsonb_typeof(payload) = 'object'", name="ck_lifecycle_events_payload_object"),
        Index("ix_lifecycle_events_application", "application_id", "occurred_at", "seq"),
    )

    seq = Column(BigInteger, Identity(always=True), primary_key=True)
    id = Column(UUID(as_uuid=True), nullable=False)
    application_id = Column(UUID(as_uuid=True), nullable=False)
    event_type = Column(String(40), nullable=False)  # OFFICER_DECISION, KYC_VERIFIED, BACKFILL, ...

    # The move; from_status is null for the first event of an application.
    from_status = Column(String(20), nullable=True)
    to_status = Column(String(20), nullable=False)

    # Who: a users id for "customer", an admin_users id for "admin", none for "system".
    actor_type = Column(String(10), nullable=False)
    actor_id = Column(UUID(as_uuid=True), nullable=True)
    reason = Column(Text, nullable=True)
    occurred_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())

    # Details of the move, for example {"review_id": ..., "trigger": "document_verified"}.
    payload = Column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))


class UserSession(Base):
    """
    Active Session Tracking - For security monitoring.
    Allows users to see and manage their active sessions.
    """
    __tablename__ = "user_sessions"
    
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, index=True)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True)
    
    # Device Info
    device_type = Column(String(50))  # Desktop, Mobile, Tablet
    browser = Column(String(100))
    os = Column(String(100))
    device_hash = Column(String(64))  # Hash of device fingerprint for detection
    
    # Location (coarse, city-level only)
    ip_hash = Column(String(64))
    location_city = Column(String(100))
    location_country = Column(String(100))
    
    # Session State
    is_active = Column(Boolean, default=True, index=True)
    is_new_device = Column(Boolean, default=False)
    is_new_location = Column(Boolean, default=False)
    
    # Timestamps
    started_at = Column(DateTime(timezone=True), server_default=func.now())
    last_activity = Column(DateTime(timezone=True), server_default=func.now())
    ended_at = Column(DateTime(timezone=True), nullable=True)
    
    # JWT Token reference (hashed)
    token_hash = Column(String(64), nullable=True)
    
    # Relationships
    user = relationship("User", backref="sessions")


# =============================================================================
# EVENT CATEGORIES
# =============================================================================

class EventCategory:
    SECURITY = "SECURITY"
    LOAN = "LOAN"
    KYC = "KYC"
    PAYMENT = "PAYMENT"
    PROFILE = "PROFILE"
    ADMIN_BANK = "ADMIN_BANK"


# =============================================================================
# COMPREHENSIVE AUDIT ACTIONS - Grouped by Category
# =============================================================================

class AuditAction:
    # =========================================================================
    # SECURITY EVENTS
    # =========================================================================
    LOGIN_SUCCESS = "LOGIN_SUCCESS"
    LOGIN_FAILED = "LOGIN_FAILED"
    LOGOUT = "LOGOUT"
    PASSWORD_CHANGED = "PASSWORD_CHANGED"
    SESSION_EXPIRED = "SESSION_EXPIRED"
    SESSION_TERMINATED = "SESSION_TERMINATED"
    NEW_DEVICE_LOGIN = "NEW_DEVICE_LOGIN"
    NEW_LOCATION_LOGIN = "NEW_LOCATION_LOGIN"
    SIGNUP = "SIGNUP"
    
    # =========================================================================
    # LOAN APPLICATION EVENTS
    # =========================================================================
    LOAN_APPLIED = "LOAN_APPLIED"
    AI_DECISION_GENERATED = "AI_DECISION_GENERATED"
    LOAN_APPROVED = "LOAN_APPROVED"
    LOAN_REJECTED = "LOAN_REJECTED"
    LOAN_PENDING_REVIEW = "LOAN_PENDING_REVIEW"
    OFFICER_REVIEW_STARTED = "OFFICER_REVIEW_STARTED"
    OFFICER_REVIEW_COMPLETED = "OFFICER_REVIEW_COMPLETED"
    LOAN_STATUS_CHANGED = "LOAN_STATUS_CHANGED"  # a lifecycle_status move (app/lifecycle.py)
    LOAN_DISBURSED = "LOAN_DISBURSED"  # the payout, its UTR and EMI schedule (app/disbursement.py)
    
    # =========================================================================
    # KYC & DOCUMENT EVENTS
    # =========================================================================
    KYC_INITIATED = "KYC_INITIATED"
    DOCUMENT_UPLOADED = "DOCUMENT_UPLOADED"
    DOCUMENT_VERIFIED = "DOCUMENT_VERIFIED"
    DOCUMENT_REJECTED = "DOCUMENT_REJECTED"
    DOCUMENT_DELETED = "DOCUMENT_DELETED"
    KYC_COMPLETED = "KYC_COMPLETED"
    
    # =========================================================================
    # PAYMENT & EMI EVENTS
    # =========================================================================
    EMI_SCHEDULE_GENERATED = "EMI_SCHEDULE_GENERATED"
    EMI_PAYMENT_ATTEMPTED = "EMI_PAYMENT_ATTEMPTED"
    EMI_PAYMENT_SUCCESS = "EMI_PAYMENT_SUCCESS"
    EMI_PAYMENT_FAILED = "EMI_PAYMENT_FAILED"
    EMI_OVERDUE = "EMI_OVERDUE"
    AUTO_DEBIT_ENABLED = "AUTO_DEBIT_ENABLED"
    AUTO_DEBIT_DISABLED = "AUTO_DEBIT_DISABLED"
    
    # =========================================================================
    # PROFILE & CONSENT EVENTS
    # =========================================================================
    PROFILE_UPDATED = "PROFILE_UPDATED"
    CONSENT_ACCEPTED = "CONSENT_ACCEPTED"
    CONSENT_REVOKED = "CONSENT_REVOKED"
    PREFERENCES_UPDATED = "PREFERENCES_UPDATED"
    
    # =========================================================================
    # ADMIN BANK EVENTS
    # =========================================================================
    ADMIN_BANK_ADDED = "ADMIN_BANK_ADDED"
    ADMIN_BANK_UPDATED = "ADMIN_BANK_UPDATED"
    ADMIN_BANK_DELETED = "ADMIN_BANK_DELETED"
    
    # Category mapping
    @staticmethod
    def get_category(action: str) -> str:
        security_actions = [
            "LOGIN_SUCCESS", "LOGIN_FAILED", "LOGOUT", "PASSWORD_CHANGED",
            "SESSION_EXPIRED", "SESSION_TERMINATED", "NEW_DEVICE_LOGIN",
            "NEW_LOCATION_LOGIN", "SIGNUP"
        ]
        loan_actions = [
            "LOAN_APPLIED", "AI_DECISION_GENERATED", "LOAN_APPROVED",
            "LOAN_REJECTED", "LOAN_PENDING_REVIEW", "OFFICER_REVIEW_STARTED",
            "OFFICER_REVIEW_COMPLETED", "LOAN_STATUS_CHANGED", "LIFECYCLE_BACKFILL_REPORT",
            "LOAN_DISBURSED"
        ]
        kyc_actions = [
            "KYC_INITIATED", "DOCUMENT_UPLOADED", "DOCUMENT_VERIFIED",
            "DOCUMENT_REJECTED", "DOCUMENT_DELETED", "KYC_COMPLETED"
        ]
        payment_actions = [
            "EMI_SCHEDULE_GENERATED", "EMI_PAYMENT_ATTEMPTED", "EMI_PAYMENT_SUCCESS",
            "EMI_PAYMENT_FAILED", "EMI_OVERDUE", "AUTO_DEBIT_ENABLED", "AUTO_DEBIT_DISABLED"
        ]
        
        if action in security_actions:
            return EventCategory.SECURITY
        elif action in loan_actions:
            return EventCategory.LOAN
        elif action in kyc_actions:
            return EventCategory.KYC
        elif action in payment_actions:
            return EventCategory.PAYMENT
        elif action.startswith("ADMIN_BANK"):
            return EventCategory.ADMIN_BANK
        else:
            return EventCategory.PROFILE
    
    @staticmethod
    def get_severity(action: str) -> str:
        critical_actions = ["LOGIN_FAILED", "PASSWORD_CHANGED", "NEW_DEVICE_LOGIN", "SESSION_TERMINATED"]
        warning_actions = ["LOAN_REJECTED", "DOCUMENT_REJECTED", "EMI_PAYMENT_FAILED", "EMI_OVERDUE"]
        
        if action in critical_actions:
            return "CRITICAL"
        elif action in warning_actions:
            return "WARNING"
        else:
            return "INFO"


class Disbursement(Base):
    """
    Loan Disbursement/Transfer Record - Tracks actual fund transfers from bank to customer.
    Created when admin initiates disbursement for an approved loan.
    """
    __tablename__ = "disbursements"
    __table_args__ = (
        # At most one disbursement that is not FAILED per application (bugfix 2.39), the
        # server-generated UTR and one disbursement per Idempotency-Key. Existing databases
        # get the columns, these indexes and the UTR sequence from app.core.schema_patches.
        Index(
            "uq_disbursements_one_active",
            "application_id",
            unique=True,
            postgresql_where=text("status IS DISTINCT FROM 'FAILED'"),
        ),
        Index("uq_disbursements_utr", "utr", unique=True),
        Index(
            "uq_disbursements_idempotency_key",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
    )
    
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, index=True)
    application_id = Column(UUID(as_uuid=True), ForeignKey("loan_applications.id"), nullable=False, index=True)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True)
    
    # Transfer Details. amount is the amount paid out: the agreement's principal
    # minus its processing fee (app/disbursement.py).
    amount = Column(Float, nullable=False)
    transaction_ref = Column(String(100), nullable=True)  # The admin's own reference for the transfer (external reference)
    utr = Column(String(22), nullable=True)  # Server-generated UTR of the payout (app/disbursement.py)
    status = Column(String(30), default="PENDING", index=True)  # PENDING, PROCESSING, COMPLETED, FAILED
    
    # Bank Details (snapshot at time of disbursement)
    bank_name = Column(String(100), nullable=True)
    account_number_masked = Column(String(20), nullable=True)  # Last 4 digits only
    ifsc_code = Column(String(15), nullable=True)
    
    # Receipt (optional)
    receipt_path = Column(String(500), nullable=True)
    
    # Admin who processed (admin_users, not users)
    processed_by = Column(UUID(as_uuid=True), ForeignKey("admin_users.id"), nullable=True)
    remarks = Column(Text, nullable=True)
    
    # Idempotency-Key of the payout request and the SHA-256 of the request
    # (app.disbursement.request_fingerprint); a repeat returns this disbursement.
    idempotency_key = Column(String(100), nullable=True)
    idempotency_fingerprint = Column(String(64), nullable=True)
    
    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    processed_at = Column(DateTime(timezone=True), nullable=True)


class Notification(Base):
    """
    Bank Notification/Reminder - Tracks SMS/Email notifications sent to customers.
    Used for EMI reminders, disbursement confirmations, etc.
    """
    __tablename__ = "notifications"
    
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, index=True)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True)
    
    # Notification Details
    type = Column(String(20), nullable=False)  # sms, email
    trigger = Column(String(50), nullable=False)  # emi_reminder, emi_due, emi_overdue, disbursement_confirmation
    message = Column(Text, nullable=False)
    status = Column(String(20), default="sent", index=True)  # sent, delivered, failed
    
    # Reference (optional link to loan application)
    application_id = Column(UUID(as_uuid=True), ForeignKey("loan_applications.id"), nullable=True)
    
    # Timestamps
    sent_at = Column(DateTime(timezone=True), server_default=func.now())
    delivered_at = Column(DateTime(timezone=True), nullable=True)


class SupportTicket(Base):
    """
    Customer Support Ticket - For tracking customer issues.
    """
    __tablename__ = "support_tickets"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, index=True)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True)
    
    ticket_id = Column(String(20), unique=True, index=True, nullable=False) # e.g. TKT-123456
    subject = Column(String(200), nullable=False)
    category = Column(String(50), nullable=False) # Technical, Billing, Loan, General
    priority = Column(String(20), default="Medium") # Low, Medium, High
    status = Column(String(20), default="OPEN", index=True) # OPEN, IN_PROGRESS, RESOLVED, CLOSED
    
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())
    
    # Relationships
    user = relationship("User", backref="tickets")
    messages = relationship("TicketMessage", order_by="(TicketMessage.created_at, TicketMessage.id)", back_populates="ticket", cascade="all, delete-orphan")


class TicketMessage(Base):
    """
    Message in a support ticket thread.
    Can be from Customer or Admin.
    """
    __tablename__ = "ticket_messages"
    __table_args__ = (Index("ix_ticket_messages_ticket_created_id", "ticket_id", "created_at", "id"),)
    
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, index=True)
    ticket_id = Column(UUID(as_uuid=True), ForeignKey("support_tickets.id"), nullable=False, index=True)
    
    sender_id = Column(UUID(as_uuid=True), nullable=False) # ID of User or AdminUser
    sender_type = Column(String(20), nullable=False) # 'CUSTOMER' or 'ADMIN'
    message = Column(Text, nullable=False)
    
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    
    # Relationships
    ticket = relationship("SupportTicket", back_populates="messages")


class NotificationTemplate(Base):
    """
    Custom Notification Templates - Editable SMS/Email templates for admin.
    Supports variable placeholders: {name}, {amount}, {date}, {loanId}, {txnRef}
    """
    __tablename__ = "notification_templates"
    
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, index=True)
    
    # Template identification
    trigger_type = Column(String(50), nullable=False, index=True)  # emi_reminder, emi_due, emi_overdue, disbursement_confirmation
    channel = Column(String(20), nullable=False)  # sms, email
    
    # Template content
    template_text = Column(Text, nullable=False)
    
    # Status
    is_active = Column(Boolean, default=True)
    
    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())
    
    # Unique constraint: one template per trigger+channel combination
    __table_args__ = (
        # This ensures only one active template per trigger+channel
        {},
    )


class OCRResult(Base):
    """Local Tesseract OCR results stored in docs.ocr_results."""

    __tablename__ = "ocr_results"
    __table_args__ = {"schema": "docs"}

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    document_id = Column(UUID(as_uuid=True), ForeignKey("kyc_documents.id"), nullable=False, unique=True, index=True)
    application_id = Column(UUID(as_uuid=True), ForeignKey("loan_applications.id"), nullable=False, index=True)
    engine = Column(String(50), nullable=False, default="tesseract")
    engine_version = Column(String(100), nullable=True)
    status = Column(String(30), nullable=False)
    confidence = Column(Float, nullable=True)
    extracted_fields = Column(JSONB, nullable=False, default=dict)
    masked_raw_text = Column(Text, nullable=True)
    error_message = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
