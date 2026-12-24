"""Offers use the same locked, encrypted revision log as participant decisions."""
from datetime import date
from decimal import Decimal
from hashlib import sha256
import json
from typing import Annotated

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select, text
from app import disbursement, lifecycle, models
from app.services.payments import Attempt
from app.services import underwriting as uw
from app.services.emi_schedule import Terms, build_emi_schedule, formula_emi, money

Amount = Annotated[Decimal, Field(gt=0, le=10**12, decimal_places=2)]
Months = Annotated[int, Field(strict=True, ge=6, le=360)]
Version = Annotated[int, Field(strict=True, ge=1)]


class Revision(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    version: Version


class Selection(Revision):
    amount: Amount
    months: Months


class Override(Revision):
    minimum: Amount
    maximum: Amount
    tenures: list[Months] = Field(min_length=1, max_length=60)
    rate: Decimal = Field(ge=0, le=100, decimal_places=4)
    fee_percent: Decimal = Field(ge=0, lt=100, decimal_places=4)
    max_emi: Amount
    reason: str = Field(min_length=5, max_length=500)

    @model_validator(mode="after")
    def bounds(self):
        if self.minimum > self.maximum or len(set(self.tenures)) != len(self.tenures):
            raise ValueError("Check amount range and duplicate tenures")
        return self


async def unreserved(db, loan):
    held = await db.scalar(select(Attempt.id).where(
        Attempt.application_id == loan.id, Attempt.kind == "PAYOUT",
        (Attempt.reservation.is_not(None)) | (Attempt.status.is_distinct_from("FAILED"))))
    uw.require(not held and not await disbursement.active_disbursement(db, loan.id),
               "Payout reserved or already processed")


def active_artifacts(db, loan):
    artifact = models.AgreementArtifact
    match = artifact.application_id == loan.id
    if db.get_bind().dialect.name == "postgresql":
        # Only exclude verified supersessions for this application and borrower.
        match = match & ~artifact.agreement_id.in_(text("""
            SELECT h.agreement_id FROM public.agreement_supersessions h
            JOIN public.loan_agreement_versions v ON v.id=h.agreement_id
            WHERE h.application_id=agreement_artifacts.application_id
              AND v.application_id=h.application_id AND v.user_id=:owner
              AND h.pdf_sha256=agreement_artifacts.pdf_sha256
        """).bindparams(owner=loan.user_id))
    return match


async def replaceable(db, loan, case, agreement):
    """Called under the application lock before creating or replacing a draft."""
    linked = (case.get("offer") or {}).get("agreement_id")
    artifact = models.AgreementArtifact
    match = active_artifacts(db, loan)
    if agreement is not None:
        uw.require(loan.lifecycle_status == lifecycle.AGREEMENT_ISSUED
                   and linked == str(agreement.id) and agreement.user_id == loan.user_id
                   and agreement.application_id == loan.id and agreement.status == "PENDING"
                   and agreement.consent_given is False and agreement.signed_at is None
                   and agreement.consent_checkbox_text is None and agreement.ip_address_hash is None
                   and agreement.user_agent is None, "Agreement is signed or inconsistent")
        match = match | (artifact.agreement_id == agreement.id)
        for model in (models.CountersignedAgreement, models.InstrumentPlan, models.InstrumentArtifact):
            uw.require(not await db.scalar(select(model.agreement_id).where(model.agreement_id == agreement.id)),
                       "Agreement has protected instruments")
    else:
        uw.require(not linked and loan.lifecycle_status == lifecycle.KYC_VERIFIED,
                   "Missing agreement or inconsistent lifecycle")
    uw.require(not await db.scalar(select(artifact.id).where(match)), "Signed artifact on file")


def basis(loan, case):
    # Exclude signing progress and later lien/registration records.
    roles = {k: [p.get(f) for f in ("accepted", "invited", "name", "income", "debt",
                                    "declined", "sharing_declined", "replacement")]
             for k, p in case["roles"].items()}
    values = [str(loan.id), str(loan.user_id), loan.monthly_income, loan.monthly_debt_payments,
              loan.loan_amount, loan.loan_duration, roles, case["final"]["at"], sum(e["action"] in ("DeclineSharing", "GuestDeclineSharing") for e in case["history"]), case["policy"],
              case["product"], case["assets"], case["amount"], case["rate"], case["months"], case["emi"]]
    return sha256(json.dumps(values, sort_keys=True, default=str, allow_nan=False).encode()).hexdigest()


def approved(case):
    uw.require(case.get("final") and not any(
        p.get("declined") or p.get("sharing_declined") or p.get("replacement")
        for p in case["roles"].values()), "Offer suspended pending final review")


def current(loan, case, version=None):
    approved(case)
    offer = case.get("offer")
    uw.require(offer and offer["basis"] == basis(loan, case)
               and (version is None or version == offer["version"]), "Offer changed. Refresh the offer.")
    return offer


def clear_signatures(case):
    for person in case["roles"].values():
        for field in ("signed", "signed_terms", "share_agreement", "sharing_consent",
                      "signature_png", "signed_snapshot"):
            person.pop(field, None)
    case.pop("issued_participants", None)


def quote(loan, case, offer, amount, months):
    principal = money(amount)
    uw.require(money(offer["minimum"]) <= principal <= money(offer["maximum"])
               and months in offer["tenures"], "Selection outside approved limits")
    rate = Decimal(str(offer["rate"]))
    fee = money(principal * Decimal(str(offer["fee_percent"])) / 100)
    emi = formula_emi(principal, rate, months)
    uw.require(0 < emi <= money(offer["max_emi"]) and 0 <= fee < principal,
               "Check EMI limit and processing fee")
    figures = dict(amount=float(principal), months=months, rate=float(rate), emi=float(emi))
    missing = uw.assess(loan, {**case, **figures})["missing"]
    uw.require(not missing, ", ".join(missing))
    try:
        rows = build_emi_schedule(Terms(principal, fee, principal-fee, rate, months, emi), date(2000, 1, 1))
    except ValueError:
        raise HTTPException(422, "Invalid repayment schedule") from None
    total = sum(r.emi for r in rows)
    return dict(**figures, fee=float(fee), net=float(principal-fee), total=float(total),
                interest=float(total-principal),
                schedule=[dict(month=r.number, principal=float(r.principal), interest=float(r.interest),
                               payment=float(r.emi), balance=float(r.outstanding)) for r in rows])


def prepare(loan, row, case, override=None):
    approved(case)
    previous = case.get("offer") or {}
    ceiling = [loan.loan_amount, loan.loan_duration]
    if previous.get("approval") == case["final"]["at"]:
        ceiling = previous["sanction"]
    if override:
        limits = override.model_dump(exclude={"version", "reason"})
        limits = {k: float(v) if isinstance(v, Decimal) else v for k, v in limits.items()}
    else:
        # Keep automatic terms within the exact officer sanction.
        limits = dict(minimum=case["amount"], maximum=case["amount"], rate=case["rate"],
                      tenures=[case["months"]], fee_percent=2, max_emi=case["emi"])
    # Automatic offers must meet the same sanction and currency constraints as revisions.
    amount = Decimal(str(limits["maximum"]))
    uw.require(0 < amount == money(amount) and amount <= Decimal(str(ceiling[0]))
               and all(6 <= months <= min(360, ceiling[1]) for months in limits["tenures"]),
               "Check sanctioned amount, paise precision and tenure")
    offer = dict(**limits, sanction=ceiling, version=row.version+1, status="issued", issued_at=uw.now(),
                 basis=basis(loan, case), approval=case["final"]["at"],
                 participants=sorted(case["roles"]), collateral=sorted(a["kind"] for a in case["assets"].values()))
    for months in offer["tenures"]:
        quote(loan, case, offer, offer["minimum"], months)
    quote(loan, case, offer, offer["maximum"], max(offer["tenures"]))
    return offer


def issue(loan, row, case, override=None, *, prepared=None):
    offer = prepared if prepared is not None else prepare(loan, row, case, override)
    # Archiving a draft consumes a revision in the same transaction.
    offer["version"] = row.version + 1
    clear_signatures(case)
    case["offer"] = offer
    return offer


def agreement_digest(agreement):
    return sha256(agreement.agreement_summary.encode("utf-8")).hexdigest()


def accepted(loan, case, agreement=None):
    offer = current(loan, case)
    uw.require(offer["status"] == "accepted" and offer["borrower"] == str(loan.user_id),
               "Accept the final offer before reviewing the agreement")
    q = offer["selection"]
    uw.require(q == quote(loan, case, offer, q["amount"], q["months"]),
               "Accepted schedule differs from current terms")
    uw.require(all(case[k] == q[k] for k in ("amount", "months", "emi", "rate"))
               and loan.loan_amount == q["amount"] and loan.loan_duration == q["months"],
               "Accepted terms changed")
    if agreement:
        uw.require(agreement.application_id == loan.id and agreement.user_id == loan.user_id and
                   offer.get("agreement_id") == str(agreement.id) and
                   (offer.get("agreement_sha256") == agreement_digest(agreement) or
                    ("agreement_sha256" not in offer and agreement.status == "SIGNED"
                     and agreement.consent_given and agreement.signed_at)) and
                   (agreement.loan_amount, agreement.interest_rate, agreement.tenure_months,
                    agreement.emi_amount, agreement.processing_fee, agreement.total_payable) ==
                   tuple(q[k] for k in ("amount", "rate", "months", "emi", "fee", "total")),
                   "Agreement does not match the accepted offer")
    return offer
