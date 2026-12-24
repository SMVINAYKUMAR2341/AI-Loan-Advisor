"""Loan analysis report: one builder for the customer, shared (QR) and admin endpoints.

``build_report_data`` maps an application, its customer and its ML prediction
to the two arguments of ``report_generator.generate_loan_report_pdf``, and
``render_report_pdf`` renders them, with a redacted projection for QR shares. The decision shown comes
from ``loan_applications.lifecycle_status``.

A report QR code links to ``GET /shared-report/{token}``. The token is random
and only its SHA-256 is stored, in ``report_qr_tokens``, with the application,
the customer who issued it and an expiry ``REPORT_QR_TTL_MINUTES`` later
(bugfix 2.7), so a link works across restarts and worker processes until it
expires or is revoked.
"""

from __future__ import annotations

from app.services.assessment_view import assessed_terms, current_prediction
from app.services import pdf_client
import hashlib
import secrets
import json
import re
from collections import OrderedDict
from dataclasses import asdict, replace
from threading import Lock
from time import monotonic
from app.services.affordability import obligations
from app.services.report_math import rupees
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import joinedload

from app import models
from app.services import report_generator
from app import lifecycle
from app.core.settings import get_settings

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


async def load_application(db, application_id, *, user_id=None, include_terms=True):
    """The application with its customer and prediction loaded, or None.

    With ``user_id``, an application of another customer is None as well.
    """
    query = (
        select(models.LoanApplication)
        .options(
            joinedload(models.LoanApplication.user),
            joinedload(models.LoanApplication.prediction),
        )
        .where(models.LoanApplication.id == application_id)
    )
    if user_id is not None:
        query = query.where(models.LoanApplication.user_id == user_id)
    if not include_terms:
        return (await db.execute(query)).scalars().first()

    # Fetch only structured terms, never signed documents or narrative.
    a, g = models.LoanApplication, models.LoanAgreement
    query = query.outerjoin(g, (g.application_id == a.id) & (g.user_id == a.user_id)).add_columns(
        g.agreement_version, g.loan_amount, g.interest_rate, g.tenure_months,
        g.emi_amount, g.processing_fee, g.total_payable, g.consent_given,
    )
    row = (await db.execute(query)).first()
    if row is None:
        return None
    application = row[0]
    application._report_terms = _terms(*row[1:])
    return application


def _terms(version, amount, rate, months, emi, fee, total, consent):
    if not version:
        return {}
    values = {"Agreement version": version, "Borrower consent": "Recorded" if consent else "Pending"}
    for label, value in (("Loan amount", amount), ("Monthly EMI", emi),
                         ("Processing fee", fee), ("Total payable", total)):
        if value is not None:
            values[label] = rupees(value)
    if rate is not None:
        values["Annual interest"] = f"{rate:g}%"
    if months:
        values["Tenure"] = f"{months} months"
    return values


def _masked(value):
    if not value:
        return None
    return "****" + (str(value)[-4:] if len(str(value)) > 4 else "")


def _applicant(application) -> ReportApplicant:
    amount, months = assessed_terms(application)
    user = application.user
    address = ", ".join(filter(None, [user.city, user.state]))
    return ReportApplicant(
        id=str(application.id),
        full_name=" ".join(filter(None, [user.first_name, user.last_name])) or "Not available",
        email=user.email[:1] + "***@***" if user.email else None,
        mobile_number=_masked(user.mobile_number),
        customer_id=_masked(user.customer_id),
        date_of_birth=None,
        gender=user.gender or application.gender,
        age=application.age,
        address=address or None,
        pan_number=None,
        kyc_verified=user.kyc_verified,
        loan_amount=amount,
        monthly_income=application.monthly_income,
        loan_purpose=application.loan_purpose,
        employment_status=application.employment_status,
        loan_duration=months,
    )


def _analysis(application) -> dict:
    amount, months = assessed_terms(application)
    prediction = current_prediction(application, application.prediction)
    monthly_income = application.monthly_income
    monthly_debt = application.monthly_debt_payments
    emi = prediction.emi
    emi_to_income = debt_to_income = None
    if monthly_income and monthly_income > 0 and emi is not None and emi >= 0:
        emi_to_income = round(100 * emi / monthly_income, 2)
        if monthly_debt is not None and monthly_debt >= 0:
            debt_to_income = obligations(monthly_income, monthly_debt, emi)["foir"]

    # Do not re-run estimation or substitute profile defaults for missing inputs.
    band = re.fullmatch(r"(\d{3})\s*[-–]\s*(\d{3})", (prediction.credit_score_band or "").strip())
    score = None
    if band:
        low, high = map(int, band.groups())
        if 300 <= low <= high <= 900:
            score = (low + high) // 2
    rules_only = prediction.model_version == "rules_only"
    probability = prediction.approval_probability
    if rules_only or probability is None or not 0 <= probability <= 100:
        probability = None

    # Existing radar scale. Income level is only a proxy for stability.
    risk = {
        "credit": (score - 300) / 6 if score is not None else None,
        "income": monthly_income / 1000 if monthly_income is not None and monthly_income >= 0 else None,
        "debt": 100 - debt_to_income if debt_to_income is not None else None,
        "emi": 100 - emi_to_income if emi_to_income is not None else None,
        "overall": probability,
    }
    basis = {
        "credit": "Estimated band midpoint, 300–900",
        "income": "Income level per ₹1,000 (proxy)",
        "debt": "100 minus debt payments / income (%)",
        "emi": "100 minus EMI / income (%)",
        "overall": "Model approval score (%)",
    }
    return {
        "created_at": application.created_at.date().isoformat() if application.created_at else None,
        "debt": monthly_debt,
        "terms": getattr(application, "_report_terms", {}),
        "rules_only": rules_only,
        "risk": {k: round(min(100, max(0, v)), 2) if v is not None else None for k, v in risk.items()},
        "risk_basis": {k: basis[k] if v is not None else "Not available" for k, v in risk.items()},
        "decision": lifecycle.decision_for(application.lifecycle_status, prediction.decision),
        "lifecycle_status": application.lifecycle_status,
        "decision_reason": prediction.decision_reason,
        "approval_probability": probability,
        "loan_details": {
            "amount": amount,
            "duration_months": months,
            "duration_years": months / 12 if months else None,
        },
        "loan_purpose": application.loan_purpose,
        "interest_rate": {"annual": prediction.interest_rate},
        "emi": {
            "monthly": emi,
            "total_repayment": prediction.total_repayment,
            "total_interest": prediction.total_interest,
        },
        "income_analysis": {
            "monthly_income": monthly_income,
            "emi_to_income_ratio": emi_to_income,
            "debt_to_income_ratio": debt_to_income,
        },
        "credit_score": {
            "score": score,
            "rating": prediction.credit_rating,
        },
        "explanations": prediction.shap_summary if prediction.shap_summary else [],
    }


def build_report_data(application) -> tuple[ReportApplicant, dict]:
    """(applicant, analysis_result) for ``report_generator.generate_loan_report_pdf``.

    ``application`` must have a prediction, with ``user`` and ``prediction``
    loaded (``load_application``).
    """
    return _applicant(application), _analysis(application)


# Private process cache. Serialize misses for the legacy plotter with global state.
_cache = OrderedDict()
_cache_lock = Lock()
_render_locks = [Lock() for _ in range(64)]


def _lookup(key):
    with _cache_lock:
        now = monotonic()
        for old in list(_cache):
            if _cache[old][0] <= now:
                del _cache[old]
        if key in _cache:
            _cache.move_to_end(key)
            return _cache[key][1]


def render_report_pdf(application, *, audience="owner", actor_id=None) -> bytes:
    """Call only after authorization. Fingerprint all visible inputs on each request."""
    applicant, analysis = build_report_data(application)
    if audience == "share":
        applicant = replace(applicant, full_name="Withheld", customer_id=None, email=None,
                            mobile_number=None, gender=None, age=None, address=None,
                            employment_status=None, kyc_verified=None)
        analysis.update(decision_reason=None, explanations=[], terms={})
    payload = json.dumps([audience, str(actor_id), str(application.user_id), asdict(applicant), analysis],
                         sort_keys=True, allow_nan=False, default=str)
    key = hashlib.sha256(payload.encode()).digest()
    cached = _lookup(key)
    if cached is not None:
        return cached
    with _render_locks[key[0] % len(_render_locks) if pdf_client.enabled() else 0]:
        cached = _lookup(key)
        if cached is not None:
            return cached
        pdf = (pdf_client.request_pdf("report", applicant=asdict(applicant), analysis=analysis)
               if pdf_client.enabled() else bytes(report_generator.generate_loan_report_pdf(applicant, analysis)))
        if pdf.startswith(b"%PDF-") and len(pdf) <= 2 * 1024 * 1024:
            with _cache_lock:
                _cache[key] = (monotonic() + 180, pdf)
                while len(_cache) > 16:
                    _cache.popitem(last=False)
        return pdf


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
