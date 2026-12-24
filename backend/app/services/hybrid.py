"""Opt-in approval of submitted underwriting cases in the caller's transaction."""


from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import JSON, Column, Integer, String, select

from app import database, lifecycle, models
from app.services import custody, review_scope, underwriting as uw
from app.services.security_policy import PRODUCTS


class Publication(database.Base):
    __tablename__ = "hybrid_rules"
    product = Column(String(40), primary_key=True)
    version = Column(Integer, primary_key=True)
    rules = Column(JSON, nullable=False)
    published_by = Column(String(36), nullable=False)
    published_at = Column(String(40), nullable=False)


class Rules(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    enabled: bool
    max_amount: float = Field(gt=0, le=10**12)
    min_probability: float = Field(ge=0, le=1)
    max_foir: float = Field(gt=0, le=100)


class Publish(Rules):
    product: str
    expected_version: int = Field(ge=0)

    @field_validator("product")
    @classmethod
    def known_product(cls, value):
        if value not in PRODUCTS:
            raise ValueError("Unknown loan product")
        return value


async def latest(db, product):
    return await db.scalar(select(Publication).where(
        Publication.product == product).order_by(Publication.version.desc()).limit(1))


async def eligible_prediction(db, loan, minimum):
    features = loan.features_json
    if "revision_prediction" in features:
        result = features["revision_prediction"]
        if not isinstance(result, dict):
            return False
        decision = result.get("decision")
        metadata = result.get("inference_metadata") or {}
    else:
        model = models.LoanPrediction
        decision = await db.scalar(select(model.decision).where(model.application_id == loan.id))
        metadata = features.get("approval_inference") or {}
    if decision != lifecycle.APPROVED or metadata.get("fallback_reason"):
        return False
    # Existing model output is an unvalidated class score. A percentage cannot
    # be inferred from its magnitude, particularly for values between 0 and 1.
    if minimum == 0:
        return True
    probability = metadata.get("validated_approval_probability")
    return (metadata.get("score_validation") == "validated"
            and type(probability) in (float, int) and minimum <= probability <= 1)


async def evaluate(db, loan) -> bool:
    """Call after saving checks under the loan lock. True only for a new final approval."""
    from app.api.routes.underwriting import verified_group

    await db.flush()
    await db.refresh(loan, with_for_update=True)
    if (loan.lifecycle_status != lifecycle.PENDING_REVIEW or not uw.enabled(loan)
            or not review_scope.submitted(loan) or review_scope.paused(loan)):
        return False
    publication = await latest(db, loan.loan_purpose)
    if publication is None:
        return False
    rules = Rules.model_validate(publication.rules)
    if not rules.enabled or not 0 < loan.loan_amount <= rules.max_amount:
        return False
    if not await eligible_prediction(db, loan, rules.min_probability):
        return False

    row = await db.get(uw.Case, loan.id, populate_existing=True)
    if row is None:
        return False
    case = uw.read(row)
    if (case.get("final") or case.get("offer") or case["product"] != loan.loan_purpose
            or case["amount"] != loan.loan_amount or case["months"] != loan.loan_duration
            or review_scope.missing_materials(case)
            or any(p.get("declined") or p.get("sharing_declined") or p.get("replacement")
                   for p in case["roles"].values())
            or not all(verified_group(case, key) for key in ("purpose", *case["roles"], *case["assets"]))
            or (case.get("custody_version") and custody.before_final(case))):
        return False
    assessment = uw.assess(loan, case)
    foir = assessment["budget"]["foir"]
    if assessment["missing"] or not 0 <= foir <= rules.max_foir:
        return False
    try:
        await uw.verify_bank(db, loan)
    except HTTPException as exc:
        if exc.status_code == 409:
            return False
        raise

    details = dict(product=publication.product, rule_version=publication.version,
                   min_probability=rules.min_probability, foir=foir, case_version=row.version)
    reason = f"Automated approval under {publication.product} rule v{publication.version}"
    await lifecycle.transition(db, loan, lifecycle.APPROVED, actor_type="system",
                               event_type="AUTO_APPROVED", reason=reason, details=details,
                               allowed_from=(lifecycle.PENDING_REVIEW,))
    await lifecycle.sync_kyc(db, loan, actor_type="system", trigger="auto_approval")
    uw.require(loan.lifecycle_status == lifecycle.KYC_VERIFIED, "Approval evidence changed")
    case["final"] = dict(note=reason, at=uw.now(), officer="system", **details)
    uw.save(db, row, case, "system", "Final", reason)
    uw.notify(db, loan, loan.user_id, "Approved. Open your application to review your offer.")
    return True
