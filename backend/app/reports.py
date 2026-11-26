"""Loan analysis report: one builder for the customer, shared (QR) and admin endpoints.

``build_report_data`` maps an application, its customer and its ML prediction
to the two arguments of ``report_generator.generate_loan_report_pdf``, and
``render_report_pdf`` renders them, so every report endpoint produces the same
PDF content for the same application (bugfix 2.9). The decision shown comes
from ``loan_applications.lifecycle_status``.

A report QR code links to ``GET /shared-report/{token}``. The token is random
and only its SHA-256 is stored, in ``report_qr_tokens``, with the application,
the customer who issued it and an expiry ``REPORT_QR_TTL_MINUTES`` later
(bugfix 2.7), so a link works across restarts and worker processes until it
expires or is revoked.
"""

from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import selectinload

import models
import report_generator
from app import lifecycle
from app.core.settings import get_settings

# Monthly income used for the ratios and the credit score when the application has none.
DEFAULT_MONTHLY_INCOME = 50000

# Longest token that find_qr_token looks up; issued tokens have 43 characters.
MAX_QR_TOKEN_LENGTH = 128


@dataclass(frozen=True)
class ReportApplicant:
    """The applicant fields that ``report_generator`` reads from its ``application`` argument."""

    id: str
    full_name: str
    email: Optional[str]
    mobile_number: Optional[str]
    customer_id: Optional[str]
    date_of_birth: Optional[date]
    gender: Optional[str]
    age: Optional[int]
    address: Optional[str]
    pan_number: Optional[str]
    kyc_verified: Optional[bool]
    loan_amount: Optional[float]
    monthly_income: Optional[float]
    loan_purpose: Optional[str]
    employment_status: Optional[str]
    loan_duration: Optional[int]


async def load_application(db, application_id, *, user_id=None):
    """The application with its customer and prediction loaded, or None.

    With ``user_id``, an application of another customer is None as well.
    """
    query = (
        select(models.LoanApplication)
        .options(
            selectinload(models.LoanApplication.user),
            selectinload(models.LoanApplication.prediction),
        )
        .where(models.LoanApplication.id == application_id)
    )
    if user_id is not None:
        query = query.where(models.LoanApplication.user_id == user_id)
    return (await db.execute(query)).scalars().first()


def _applicant(application) -> ReportApplicant:
    user = application.user
    address = None
    if user.address_line1:
        address = f"{user.address_line1 or ''}, {user.city or ''}, {user.state or ''} - {user.pincode or ''}"
    return ReportApplicant(
        id=str(application.id),
        full_name=f"{user.first_name} {user.last_name}" if user.first_name else "Valued Customer",
        email=user.email,
        mobile_number=user.mobile_number,
        customer_id=user.customer_id,
        date_of_birth=user.date_of_birth,
        gender=user.gender or application.gender,
        age=application.age,
        address=address,
        pan_number=user.pan_number,
        kyc_verified=user.kyc_verified,
        loan_amount=application.loan_amount,
        monthly_income=application.monthly_income,
        loan_purpose=application.loan_purpose,
        employment_status=application.employment_status,
        loan_duration=application.loan_duration,
    )


def _analysis(application) -> dict:
    # Imported on first use, as before: loan_advisor loads the ML model.
    from loan_advisor import CreditScoreEstimator  # noqa: PLC0415

    prediction = application.prediction
    monthly_income = application.monthly_income or DEFAULT_MONTHLY_INCOME
    monthly_debt = application.monthly_debt_payments or 0
    emi = prediction.emi
    emi_to_income = (emi / monthly_income * 100) if monthly_income > 0 and emi else 0
    debt_to_income = ((monthly_debt + (emi or 0)) / monthly_income * 100) if monthly_income > 0 else 0

    # CIBIL-style weighted estimate from the application's profile.
    credit_min, credit_max, credit_rating = CreditScoreEstimator.estimate({
        "monthly_income": monthly_income,
        "debt_to_income_ratio": monthly_debt / monthly_income if monthly_income > 0 else 0.5,
        "employment_status": application.employment_status or "Employed",
        "job_tenure": application.job_tenure or 2,
        "experience": application.experience or 5,
        "age": application.age or 30,
        "home_ownership_status": application.home_ownership_status or "Rent",
        "education_level": application.education_level or "Bachelor",
    })

    return {
        "decision": lifecycle.decision_for(application.lifecycle_status, prediction.decision),
        "lifecycle_status": application.lifecycle_status,
        "decision_reason": prediction.decision_reason,
        "approval_probability": prediction.approval_probability,
        "loan_details": {
            "amount": application.loan_amount,
            "duration_years": application.loan_duration // 12 if application.loan_duration else 0,
        },
        "loan_purpose": application.loan_purpose,
        "interest_rate": {"annual": prediction.interest_rate},
        "emi": {
            "monthly": emi,
            "total_repayment": prediction.total_repayment,
            "total_interest": (prediction.total_repayment or 0) - (application.loan_amount or 0),
        },
        "income_analysis": {
            "monthly_income": monthly_income,
            "emi_to_income_ratio": emi_to_income,
            "debt_to_income_ratio": debt_to_income,
        },
        "credit_score": {
            "score": (credit_min + credit_max) // 2,  # midpoint of the estimated range
            "rating": credit_rating,
        },
        "explanations": prediction.shap_summary if prediction.shap_summary else [],
    }


def build_report_data(application) -> tuple[ReportApplicant, dict]:
    """(applicant, analysis_result) for ``report_generator.generate_loan_report_pdf``.

    ``application`` must have a prediction, with ``user`` and ``prediction``
    loaded (``load_application``).
    """
    return _applicant(application), _analysis(application)


def render_report_pdf(application) -> bytes:
    """The loan analysis report PDF of an application (see ``build_report_data``)."""
    applicant, analysis = build_report_data(application)
    return bytes(report_generator.generate_loan_report_pdf(applicant, analysis))


def qr_token_hash(token: str) -> str:
    """SHA-256 (hex) of a report QR token: the key of ``report_qr_tokens``."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


async def issue_qr_token(db, application, *, user_id) -> tuple[str, datetime]:
    """Store a new random share token for the application's report; returns (token, expires_at).

    Only the token's hash is stored, so the token cannot be shown again. The caller commits.
    """
    token = secrets.token_urlsafe(32)
    issued_at = datetime.now(timezone.utc)
    expires_at = issued_at + timedelta(minutes=get_settings().report_qr_ttl_minutes)
    db.add(models.ReportQrToken(
        token_hash=qr_token_hash(token),
        application_id=application.id,
        user_id=user_id,
        created_at=issued_at,
        expires_at=expires_at,
    ))
    await db.flush()
    return token, expires_at


async def find_qr_token(db, token: str):
    """The ``report_qr_tokens`` row of a token, expired or revoked ones included, or None."""
    if not token or len(token) > MAX_QR_TOKEN_LENGTH:
        return None
    return await db.get(models.ReportQrToken, qr_token_hash(token))
