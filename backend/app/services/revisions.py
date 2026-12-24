"""Application-scoped encrypted edits and append-only submitted snapshots."""
import json
from typing import Literal

from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Column, DDL, ForeignKey, Integer, Text, event, select
from sqlalchemy.dialects.postgresql import UUID

from app import database, models, schemas
from app.core.crypto import encrypt_text
from app.services import review_scope, underwriting as uw
from app.services.security_policy import Intake


class ApplicationDraft(database.Base):
    __tablename__ = "application_drafts"
    application_id = Column(UUID(as_uuid=True), ForeignKey("loan_applications.id"), primary_key=True)
    payload = Column(Text, nullable=False)


class ApplicationRevision(database.Base):
    __tablename__ = "application_revisions"
    application_id = Column(UUID(as_uuid=True), ForeignKey("loan_applications.id"), primary_key=True)
    revision = Column(Integer, primary_key=True)
    payload = Column(Text, nullable=False)


for statement in (
    """CREATE OR REPLACE FUNCTION immutable_application_revision() RETURNS trigger
       LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'Application revisions are immutable'; END; $$""",
    """CREATE TRIGGER protect_application_revisions BEFORE UPDATE OR DELETE OR TRUNCATE
       ON application_revisions FOR EACH STATEMENT EXECUTE FUNCTION immutable_application_revision()""",
):
    event.listen(ApplicationRevision.__table__, "after_create", DDL(statement).execute_if(dialect="postgresql"))


class Terms(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    loan_amount: float = Field(ge=1, le=1e12)
    loan_duration: int = Field(ge=6, le=360)
    monthly_income: float = Field(gt=0, le=1e12)
    monthly_debt_payments: float = Field(ge=0, le=1e12)
    employment_status: Literal["Employed", "Self-Employed", "Unemployed"]


class Edit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=0, strict=True)
    values: Terms


def version(loan):
    return int(loan.features_json.get("revision", 1))


def validate(loan, expected):
    uw.require(review_scope.collecting(loan), "This application is closed to edits.")
    uw.require(version(loan) == expected, "Application changed. Reload before editing.")


def inputs(loan):
    return {k: loan.features_json.get(k, getattr(loan, k, None))
            for k in schemas.LoanApplicationCreate.model_fields if k != "intake"}


def prepare(loan, case, edit):
    validate(loan, edit.revision)
    before = inputs(loan)
    values = edit.values.model_dump()
    changed = sorted(k for k in values if values[k] != before[k])
    if not changed:
        raise HTTPException(422, "Change at least one submitted value.")
    if case["details"]:
        try:
            Intake(details=case["details"], debts=case["debts"]).check(
                case["product"], loan.marital_status == "Married",
                values["loan_amount"], values["monthly_debt_payments"])
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
    return {**before, **values}, changed


def encrypted(data):
    return encrypt_text(json.dumps(jsonable_encoder(data), allow_nan=False))


def advance(loan, paused, **updates):
    loan.features_json = {**loan.features_json, **updates, "review_paused": paused,
                          "revision": version(loan) + 1}


async def workflow(db, loan):
    draft = await db.get(ApplicationDraft, loan.id)
    history = await db.scalars(select(ApplicationRevision).where(
        ApplicationRevision.application_id == loan.id).order_by(ApplicationRevision.revision.desc()))
    values = inputs(loan)
    return dict(revision=version(loan), editable=review_scope.collecting(loan),
                review_paused=review_scope.paused(loan), submitted=review_scope.submitted(loan),
                values={k: values[k] for k in Terms.model_fields},
                draft=uw.read(draft) if draft else None,
                history=[dict(revision=r.revision, **uw.read(r)["summary"]) for r in history])


async def snapshot_original(db, loan, row, case):
    # Called under the application lock, before the first draft or direct revision.
    if await db.get(ApplicationRevision, (loan.id, 1)):
        return
    db.add(ApplicationRevision(application_id=loan.id, revision=1, payload=encrypted(dict(
        features=inputs(loan), case_version=row.version, assessment=uw.assess(loan, case),
        prediction_source="loan_predictions", application_id=loan.id,
        summary=dict(at=loan.created_at, changed=[], checks=[])))))


async def save_draft(db, loan, case, edit, *, row=None):
    prepare(loan, case, edit)
    await snapshot_original(db, loan, row or await db.get(uw.Case, loan.id), case)
    await db.merge(ApplicationDraft(application_id=loan.id, payload=encrypted(edit.values.model_dump())))
    advance(loan, True)


async def discard(db, loan, expected):
    validate(loan, expected)
    draft = await db.get(ApplicationDraft, loan.id)
    uw.require(draft and review_scope.paused(loan), "No saved draft.")
    await db.delete(draft)
    advance(loan, False)


async def submit(db, loan, row, case, edit, prediction):
    features, changed = prepare(loan, case, edit)
    checks = review_scope.affected_checks(changed)
    await snapshot_original(db, loan, row, case)
    old_terms = (case["amount"], case["months"], case["rate"])
    for key in changed:
        setattr(loan, key, features[key])
    case.update(amount=loan.loan_amount, months=loan.loan_duration,
                rate=prediction["interest_rate"]["annual"])
    case["emi"] = uw.contractual_emi(case)
    if old_terms != (case["amount"], case["months"], case["rate"]) and case["roles"]:
        from app.api.routes.underwriting import invalidate_signatures
        invalidate_signatures(case)
        checks.add("participant_consent")
    if "income" in checks:
        doc = models.KYCDocument
        proofs = await db.scalars(select(doc).where(
            doc.application_id == loan.id, doc.user_id == loan.user_id,
            doc.document_type.in_(("INCOME_PROOF", "SALARY_SLIP", "EMPLOYMENT_PROOF", "ITR"))
        ).order_by(doc.uploaded_at.desc(), doc.id.desc()).with_for_update())
        seen = set()
        for proof in proofs:
            if proof.document_type in seen:
                continue
            seen.add(proof.document_type)
            if proof.verification_status != "VERIFIED":
                continue
            proof.verification_status = "PENDING"
            proof.verified_at = proof.verified_by = proof.verification_notes = None
    assessment = uw.assess(loan, case)
    uw.save(db, row, case, loan.user_id, "Application revised", ", ".join(changed))
    # Preserve review_submitted, including False for a returned application.
    advance(loan, False, **edit.values.model_dump(), review_checks=sorted(checks),
            revision_prediction=jsonable_encoder(prediction))
    db.add(ApplicationRevision(application_id=loan.id, revision=version(loan), payload=encrypted(dict(
        features=features, prediction=prediction, assessment=assessment, case_version=row.version,
        summary=dict(at=uw.now(), changed=changed, checks=sorted(checks))))))
    draft = await db.get(ApplicationDraft, loan.id)
    if draft:
        await db.delete(draft)
