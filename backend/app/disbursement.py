"""Loan disbursement: payout preconditions, the server-generated UTR and the EMI schedule.

``POST /admin/disbursements/{application_id}`` and
``GET /admin/applications/{application_id}/disbursement-check`` (main.py) both
call ``evaluate``, so the admin sees exactly the checks that the payout applies
(bugfix 2.38). A loan is paid out only when every check passes:

* ``LIFECYCLE_AGREEMENT_SIGNED``: the lifecycle status is AGREEMENT_SIGNED (approved,
  KYC verified, agreement signed; never PENDING_REVIEW).
* ``AGREEMENT_SIGNED``: the signed loan agreement is on file, and its EMI matches its
  principal, rate and tenure. Its processing fee and EMI are used for the payout.
* ``KYC_VERIFIED``: the latest upload of every ``KYC_REQUIRED_DOCUMENTS`` type is VERIFIED.
* ``BANK_ACCOUNT_VERIFIED``: the application's bank account is verified. The payout
  goes only to that account.
* ``NOT_ALREADY_DISBURSED``: the application has no disbursement that is not FAILED
  and no EMI schedule.

The payout handler in main.py writes, in one transaction: the UTR, the
disbursement (net amount = the agreement's principal minus its processing fee,
and the account's bank name, masked number and IFSC), the move to DISBURSED,
the EMI schedule, the customer notification and the audit event. The unique
index ``uq_disbursements_one_active`` keeps one disbursement that is not FAILED
per application, and ``uq_disbursements_idempotency_key`` ties an
Idempotency-Key to one disbursement (``app.core.schema_patches``).

UTR (design: Open Questions 12): ``UTR_BANK_CODE``, the payout mode letter (N:
the simulated payout always goes by NEFT), YYDDD of the disbursement date and a
6-digit number from the sequence ``disbursement_utr_seq``, for example
``SIMLN25331000042``.

EMI schedule: the regular instalment is the agreement's EMI, which is
P * r * (1 + r)^n / ((1 + r)^n - 1) with r = annual rate / 12 / 100, rounded to
the paisa. Each month's interest is the outstanding principal times r, rounded
to the paisa, and the rest of the EMI repays principal. The last instalment
repays the remaining principal, so the principal components add up to the
principal exactly. Instalment k is due k months after the disbursement date (a
day that the month does not have becomes its last day). Amounts are computed
in Decimal and rounded half up.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Iterable, Optional, Sequence

from dateutil.relativedelta import relativedelta
from fastapi import HTTPException, status as http_status
from sqlalchemy import func, select, text

import models
from app import lifecycle
from app.core.settings import get_settings

COMPLETED = "COMPLETED"
FAILED = "FAILED"

# The simulated payout always goes by NEFT; the UTR's mode letter records the mode.
PAYOUT_MODE = "NEFT"
MODE_LETTERS = {"NEFT": "N", "RTGS": "R", "IMPS": "I"}

# Sequence of the UTR's 6-digit number (1 to 999999, then it starts again).
UTR_SEQUENCE = "disbursement_utr_seq"

# The disbursement date (UTR date and due dates) is the date in Indian Standard
# Time, which has no daylight saving time.
BUSINESS_TZ = timezone(timedelta(hours=5, minutes=30), "IST")

# Largest accepted gap between the agreement's EMI and the EMI that its terms give.
EMI_TOLERANCE = Decimal("1.00")

_PAISA = Decimal("0.01")
_EPOCH = datetime.min.replace(tzinfo=timezone.utc)
# disbursements.bank_name holds 100 characters; bank_account_details.bank_name holds 255.
_BANK_NAME_LENGTH = 100

_DOCUMENT_STATE_TEXT = {
    None: "not uploaded",
    "PENDING": "waiting for verification",
    "REJECTED": "rejected, a new upload is needed",
}


def money(value) -> Decimal:
    """A rupee amount as a Decimal rounded half up to the paisa."""
    return Decimal(str(value)).quantize(_PAISA, rounding=ROUND_HALF_UP)


def rupees(value) -> str:
    return f"Rs.{money(value):,.2f}"


def business_date(moment: datetime) -> date:
    """The disbursement date of a payout made at ``moment``."""
    return moment.astimezone(BUSINESS_TZ).date()


# ---------------------------------------------------------------------------
# Agreement terms and EMI schedule
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Terms:
    """The loan agreement's figures that the payout and its EMI schedule use."""

    principal: Decimal
    processing_fee: Decimal
    net_amount: Decimal  # principal minus processing fee: the amount paid out
    annual_rate: Decimal  # percent per year
    tenure_months: int
    emi: Decimal


@dataclass(frozen=True)
class Instalment:
    number: int
    due_date: date
    emi: Decimal
    principal: Decimal
    interest: Decimal
    outstanding: Decimal  # principal still owed after this instalment


def agreement_terms(agreement) -> Terms:
    principal = money(agreement.loan_amount)
    fee = money(agreement.processing_fee or 0)
    return Terms(
        principal=principal,
        processing_fee=fee,
        net_amount=principal - fee,
        annual_rate=Decimal(str(agreement.interest_rate)),
        tenure_months=int(agreement.tenure_months),
        emi=money(agreement.emi_amount),
    )


def formula_emi(principal: Decimal, annual_rate: Decimal, tenure_months: int) -> Decimal:
    """P * r * (1 + r)^n / ((1 + r)^n - 1), rounded to the paisa; P / n without interest."""
    rate = annual_rate / Decimal(1200)
    if rate == 0:
        return money(principal / tenure_months)
    growth = (1 + rate) ** tenure_months
    return money(principal * rate * growth / (growth - 1))


def build_emi_schedule(terms: Terms, disbursed_on: date) -> list[Instalment]:
    """The instalments of ``terms`` for a loan disbursed on ``disbursed_on`` (module docstring).

    Raises ValueError when the EMI does not repay the principal over the tenure.
    """
    rate = terms.annual_rate / Decimal(1200)
    outstanding = terms.principal
    schedule = []
    for number in range(1, terms.tenure_months + 1):
        interest = money(outstanding * rate)
        if number < terms.tenure_months:
            principal = terms.emi - interest
            if principal <= 0 or principal > outstanding:
                raise ValueError(
                    f"an EMI of {rupees(terms.emi)} does not repay {rupees(terms.principal)} "
                    f"at {terms.annual_rate}% over {terms.tenure_months} months"
                )
        else:
            principal = outstanding
        outstanding -= principal
        schedule.append(Instalment(
            number=number,
            due_date=disbursed_on + relativedelta(months=number),
            emi=principal + interest,
            principal=principal,
            interest=interest,
            outstanding=outstanding,
        ))
    return schedule


def terms_problem(terms: Terms) -> Optional[str]:
    """Why an EMI schedule cannot be built from the agreement's terms, or None."""
    if terms.principal <= 0 or terms.tenure_months < 1 or terms.annual_rate < 0:
        return "The signed agreement has no valid principal, interest rate or tenure."
    if not Decimal(0) <= terms.processing_fee < terms.principal:
        return (
            f"The signed agreement's processing fee of {rupees(terms.processing_fee)} "
            f"is not below its principal of {rupees(terms.principal)}."
        )
    expected = formula_emi(terms.principal, terms.annual_rate, terms.tenure_months)
    if abs(terms.emi - expected) > EMI_TOLERANCE:
        return (
            f"The signed agreement's EMI of {rupees(terms.emi)} does not match its principal, "
            f"rate and tenure, which give {rupees(expected)}."
        )
    try:
        build_emi_schedule(terms, date.today())
    except ValueError as error:
        return f"No EMI schedule can be built from the signed agreement: {error}."
    return None


# ---------------------------------------------------------------------------
# UTR and Idempotency-Key fingerprint
# ---------------------------------------------------------------------------

def format_utr(bank_code: str, disbursed_on: date, number: int, mode: str = PAYOUT_MODE) -> str:
    day_of_year = disbursed_on.timetuple().tm_yday
    return f"{bank_code}{MODE_LETTERS[mode]}{disbursed_on:%y}{day_of_year:03d}{number:06d}"


async def next_utr(db, disbursed_on: date) -> str:
    number = await db.scalar(text(f"SELECT nextval('{UTR_SEQUENCE}')"))
    return format_utr(get_settings().utr_bank_code, disbursed_on, int(number))


def request_fingerprint(application_id, transaction_ref: Optional[str], remarks: Optional[str]) -> str:
    """SHA-256 (hex) of the canonical JSON of a disbursement request."""
    canonical = json.dumps(
        {"application_id": str(application_id), "transaction_ref": transaction_ref, "remarks": remarks},
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Preconditions
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Check:
    code: str
    label: str
    passed: bool
    message: str

    def as_dict(self) -> dict:
        return {"code": self.code, "label": self.label, "passed": self.passed, "message": self.message}


@dataclass(frozen=True)
class Evaluation:
    application: Any
    checks: tuple
    agreement: Any
    bank_account: Any
    existing: Any  # the disbursement that is not FAILED, if any
    terms: Optional[Terms]  # None without an agreement

    @property
    def can_disburse(self) -> bool:
        return all(check.passed for check in self.checks)

    @property
    def unmet(self) -> list:
        return [check for check in self.checks if not check.passed]


class DisbursementBlocked(HTTPException):
    """HTTP 409 with the unmet preconditions (``response_fields`` go into the JSON body)."""

    error_code = "DISBURSEMENT_PRECONDITIONS_UNMET"

    def __init__(self, evaluation: Evaluation):
        unmet = evaluation.unmet
        super().__init__(
            status_code=http_status.HTTP_409_CONFLICT,
            detail="This loan cannot be disbursed yet. " + " ".join(check.message for check in unmet),
        )
        self.response_fields = {
            "lifecycle_status": evaluation.application.lifecycle_status,
            "unmet_preconditions": [check.as_dict() for check in unmet],
            "preconditions": [check.as_dict() for check in evaluation.checks],
            "existing_disbursement": disbursement_summary(evaluation.existing),
        }


def required_document_statuses(documents: Iterable[Any], codes: Sequence[str]) -> dict:
    """The status of the latest upload of each required code, None when it has none.

    The same rule as ``lifecycle.required_documents_state``: ``documents`` have
    ``id``, ``document_type``, ``verification_status`` and ``uploaded_at``.
    """
    latest: dict = {}
    for doc in documents:
        code = lifecycle.document_code(doc.document_type, codes)
        if code is None:
            continue
        key = (doc.uploaded_at or _EPOCH, str(doc.id))
        if code not in latest or key > latest[code][0]:
            latest[code] = (key, (doc.verification_status or "PENDING").upper())
    return {code: latest[code][1] if code in latest else None for code in codes}


def _lifecycle_check(status: Optional[str]) -> Check:
    code, label = "LIFECYCLE_AGREEMENT_SIGNED", "Loan status is AGREEMENT_SIGNED"
    if status == lifecycle.AGREEMENT_SIGNED:
        return Check(code, label, True,
                     "The loan is approved, its KYC is verified and its agreement is signed (AGREEMENT_SIGNED).")
    if status in lifecycle.OFFICER_REVIEW_STATUSES:
        message = (f"The application is {status}: an officer has not approved it, and only an approved "
                   "loan with a signed agreement can be disbursed.")
    elif status == lifecycle.REJECTED:
        message = "The application was rejected."
    elif status in lifecycle.DISBURSED_STAGES:
        message = f"The loan has already been disbursed (status {status})."
    else:
        message = (f"The application is {status}. It can be disbursed once it is AGREEMENT_SIGNED "
                   "(KYC verified and the agreement signed).")
    return Check(code, label, False, message)


def _agreement_check(agreement, terms: Optional[Terms]) -> Check:
    code, label = "AGREEMENT_SIGNED", "Loan agreement signed"
    if agreement is None:
        return Check(code, label, False, "No loan agreement has been issued for this application.")
    agreement_status = (agreement.status or "PENDING").upper()
    if agreement_status != "SIGNED":
        return Check(code, label, False, f"The loan agreement is {agreement_status}, not signed.")
    problem = terms_problem(terms)
    if problem:
        return Check(code, label, False, problem)
    signed_on = f" on {agreement.signed_at:%d %b %Y}" if agreement.signed_at else ""
    return Check(code, label, True, (
        f"Signed{signed_on}: principal {rupees(terms.principal)}, processing fee "
        f"{rupees(terms.processing_fee)}, EMI {rupees(terms.emi)} for {terms.tenure_months} months "
        f"at {terms.annual_rate}% a year."
    ))


def _kyc_check(documents, codes: Sequence[str]) -> Check:
    code, label = "KYC_VERIFIED", "Required KYC documents verified"
    states = required_document_statuses(documents, codes)
    unverified = [
        f"{doc_code} ({_DOCUMENT_STATE_TEXT.get(state, (state or '').lower())})"
        for doc_code, state in states.items()
        if state != "VERIFIED"
    ]
    if unverified:
        return Check(code, label, False, "These required KYC documents are not verified: " + ", ".join(unverified) + ".")
    return Check(code, label, True, "Every required KYC document is verified: " + ", ".join(codes) + ".")


def _bank_check(account) -> Check:
    code, label = "BANK_ACCOUNT_VERIFIED", "Borrower bank account verified"
    if account is None:
        return Check(code, label, False, "The customer has not added a bank account for this application.")
    described = f"{account.bank_name} account {account.account_number_masked} (IFSC {account.ifsc_code})"
    if not account.is_verified:
        return Check(code, label, False, f"The bank account {described} is not verified.")
    return Check(code, label, True, f"The payout goes to the verified {described}.")


def _not_disbursed_check(existing, instalments: int) -> Check:
    code, label = "NOT_ALREADY_DISBURSED", "Not disbursed yet"
    if existing is not None:
        when = f" on {existing.processed_at:%d %b %Y}" if existing.processed_at else ""
        reference = f"UTR {existing.utr}" if existing.utr else f"disbursement {str(existing.id)[:8]}"
        return Check(code, label, False,
                     f"The loan was already disbursed{when} ({reference}, status {existing.status}).")
    if instalments:
        return Check(code, label, False,
                     f"An EMI schedule with {instalments} instalments already exists for this application.")
    return Check(code, label, True, "The application has no disbursement and no EMI schedule yet.")


async def active_disbursement(db, application_id):
    """The application's disbursement that is not FAILED, or None."""
    result = await db.execute(
        select(models.Disbursement)
        .where(
            models.Disbursement.application_id == application_id,
            models.Disbursement.status.is_distinct_from(FAILED),
        )
        .order_by(models.Disbursement.created_at)
        .limit(1)
    )
    return result.scalars().first()


async def evaluate(db, application) -> Evaluation:
    """Every precondition of paying out ``application`` (module docstring), read in ``db``."""
    agreement = (await db.execute(
        select(models.LoanAgreement).where(models.LoanAgreement.application_id == application.id)
    )).scalars().first()
    account = (await db.execute(
        select(models.BankAccountDetails).where(models.BankAccountDetails.application_id == application.id)
    )).scalars().first()
    documents = (await db.execute(
        select(
            models.KYCDocument.id,
            models.KYCDocument.document_type,
            models.KYCDocument.verification_status,
            models.KYCDocument.uploaded_at,
        ).where(models.KYCDocument.application_id == application.id)
    )).all()
    existing = await active_disbursement(db, application.id)
    instalments = await db.scalar(
        select(func.count(models.Repayment.id)).where(models.Repayment.application_id == application.id)
    )

    terms = agreement_terms(agreement) if agreement is not None else None
    checks = (
        _lifecycle_check(application.lifecycle_status),
        _agreement_check(agreement, terms),
        _kyc_check(documents, get_settings().kyc_required_documents),
        _bank_check(account),
        _not_disbursed_check(existing, int(instalments or 0)),
    )
    return Evaluation(
        application=application,
        checks=checks,
        agreement=agreement,
        bank_account=account,
        existing=existing,
        terms=terms,
    )


# ---------------------------------------------------------------------------
# Rows and responses
# ---------------------------------------------------------------------------

def new_disbursement(
    application,
    account,
    terms: Terms,
    *,
    admin_id,
    utr: str,
    processed_at: datetime,
    transaction_ref: Optional[str],
    remarks: Optional[str],
    idempotency_key: Optional[str],
    fingerprint: Optional[str],
):
    """The COMPLETED disbursement row of a payout to ``account`` (the verified bank account)."""
    return models.Disbursement(
        id=uuid.uuid4(),
        application_id=application.id,
        user_id=application.user_id,
        amount=float(terms.net_amount),
        transaction_ref=transaction_ref,
        utr=utr,
        status=COMPLETED,
        bank_name=(account.bank_name or "")[:_BANK_NAME_LENGTH] or None,
        account_number_masked=account.account_number_masked,
        ifsc_code=account.ifsc_code,
        processed_by=admin_id,
        remarks=remarks,
        processed_at=processed_at,
        idempotency_key=idempotency_key,
        idempotency_fingerprint=fingerprint,
    )


def schedule_rows(application_id, schedule: Sequence[Instalment]) -> list:
    return [
        models.Repayment(
            application_id=application_id,
            emi_number=instalment.number,
            due_date=instalment.due_date,
            emi_amount=float(instalment.emi),
            principal_component=float(instalment.principal),
            interest_component=float(instalment.interest),
            outstanding_principal=float(instalment.outstanding),
            payment_status="DUE",
            late_fee=0,
        )
        for instalment in schedule
    ]


def schedule_summary(schedule: Sequence[Instalment]) -> dict:
    return {
        "instalments": len(schedule),
        "first_due_date": schedule[0].due_date.isoformat() if schedule else None,
        "last_due_date": schedule[-1].due_date.isoformat() if schedule else None,
        "monthly_emi": float(schedule[0].emi) if schedule else None,
        "total_principal": float(sum((i.principal for i in schedule), Decimal(0))),
        "total_interest": float(sum((i.interest for i in schedule), Decimal(0))),
        "total_payable": float(sum((i.emi for i in schedule), Decimal(0))),
    }


def payout_account(account) -> Optional[dict]:
    if account is None:
        return None
    return {
        "bank_name": account.bank_name,
        "account_number_masked": account.account_number_masked,
        "ifsc_code": account.ifsc_code,
        "account_holder_name": account.account_holder_name,
        "is_verified": bool(account.is_verified),
    }


def disbursement_summary(record) -> Optional[dict]:
    if record is None:
        return None
    return {
        "disbursement_id": str(record.id),
        "utr": record.utr,
        "status": record.status,
        "amount": record.amount,
        "processed_at": record.processed_at.isoformat() if record.processed_at else None,
    }


def check_response(evaluation: Evaluation) -> dict:
    """Body of GET /admin/applications/{id}/disbursement-check."""
    application = evaluation.application
    terms = evaluation.terms
    if terms is not None:
        principal = float(terms.principal)
    else:
        principal = float(money(application.loan_amount)) if application.loan_amount is not None else None
    return {
        "application_id": str(application.id),
        "tracking_id": lifecycle.tracking_ref(application.id),
        "lifecycle_status": application.lifecycle_status,
        "can_disburse": evaluation.can_disburse,
        "preconditions": [check.as_dict() for check in evaluation.checks],
        "unmet_preconditions": [check.as_dict() for check in evaluation.unmet],
        "payout_account": payout_account(evaluation.bank_account),
        "principal": principal,
        "processing_fee": float(terms.processing_fee) if terms else None,
        "net_amount": float(terms.net_amount) if terms else None,
        "interest_rate": float(terms.annual_rate) if terms else None,
        "tenure_months": terms.tenure_months if terms else None,
        "monthly_emi": float(terms.emi) if terms else None,
        "payout_mode": PAYOUT_MODE,
        "existing_disbursement": disbursement_summary(evaluation.existing),
    }


async def find_by_idempotency_key(db, idempotency_key: str):
    result = await db.execute(
        select(models.Disbursement).where(models.Disbursement.idempotency_key == idempotency_key)
    )
    return result.scalars().first()


async def payout_response(db, record) -> dict:
    """Body of POST /admin/disbursements/{id}, for a new payout and for a repeated Idempotency-Key."""
    agreement = (await db.execute(
        select(models.LoanAgreement).where(models.LoanAgreement.application_id == record.application_id)
    )).scalars().first()
    lifecycle_status = await db.scalar(
        select(models.LoanApplication.lifecycle_status).where(models.LoanApplication.id == record.application_id)
    )
    rows = (await db.execute(
        select(models.Repayment)
        .where(models.Repayment.application_id == record.application_id)
        .order_by(models.Repayment.emi_number)
    )).scalars().all()
    stored = [
        Instalment(r.emi_number, r.due_date, money(r.emi_amount), money(r.principal_component),
                   money(r.interest_component), money(r.outstanding_principal))
        for r in rows
    ]
    return {
        "message": "Disbursement processed successfully",
        "disbursement_id": str(record.id),
        "application_id": str(record.application_id),
        "status": record.status,
        "utr": record.utr,
        # The admin's own reference for the transfer, as entered (external reference).
        "transaction_ref": record.transaction_ref,
        "amount": record.amount,
        "principal_amount": agreement.loan_amount if agreement is not None else None,
        "processing_fee": agreement.processing_fee if agreement is not None else None,
        "net_amount": record.amount,
        "payout_mode": PAYOUT_MODE,
        "lifecycle_status": lifecycle_status,
        "payout_account": {
            "bank_name": record.bank_name,
            "account_number_masked": record.account_number_masked,
            "ifsc_code": record.ifsc_code,
        },
        "processed_at": record.processed_at.isoformat() if record.processed_at else None,
        "emi_schedule": schedule_summary(stored),
    }
