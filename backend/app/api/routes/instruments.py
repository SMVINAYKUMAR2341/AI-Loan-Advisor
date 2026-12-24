"""Independent signatures. Every write serializes on the loan row, including payout."""
import base64
from starlette.concurrency import run_in_threadpool
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from sqlalchemy import select

from app import database, lifecycle, models
from app.agreements import sha256_hex, validate_signature_png
from app.services.agreement_compact import render_async
from app.core import auth
from app.core.crypto import encrypt_text, open_document, seal_document
from app.services.agreement_evidence import frozen_files
from app.kyc.status import recompute_kyc_status
from app.services import instruments as service, participant_otp, underwriting
from app.services.audit import log_audit
from app.services.loan_documents import instrument_pdf, agreement_pdf
from app.services.underwriting import notify, require


def private(response: Response):
    response.headers["Cache-Control"] = "private, no-store"


router = APIRouter(dependencies=[Depends(private)])


async def agreement_officer(admin=Depends(auth.get_current_review_officer)):
    if not auth.has_permission(admin, "agreements.sign"):
        raise HTTPException(403, "Agreement permission required")
    return admin



customer = Depends(auth.get_current_user)
officer = Depends(agreement_officer)
session = Depends(database.get_db)


class Issue(BaseModel):
    model_config = ConfigDict(extra="forbid")
    selected: list[Literal["note", "standing", "debit"]] = Field(max_length=3)
    reference: str = Field(min_length=3, max_length=100)
    confirmed: StrictBool
    signature: str = Field(max_length=1500000)
    password: str = Field(max_length=128)
    borrower_sha256: str = Field(min_length=64, max_length=64)


class Sign(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int
    digest: str
    action: Literal["Code", "Sign"]
    consent: StrictBool = False
    password: str = Field("", max_length=128)
    code: str = Field("", max_length=6)
    signature: str = Field("", max_length=1500000)


class Review(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int
    sha256: str
    decision: Literal["Verify", "Return"]
    note: str = Field(min_length=3, max_length=240)
    checked: StrictBool


async def context(db, ident, user=None, write=False):
    query = select(models.LoanApplication).where(models.LoanApplication.id == ident)
    loan = await db.scalar(query.with_for_update() if write else query)
    if not loan:
        raise HTTPException(404, "Loan unavailable")
    person = None
    if underwriting.enabled(loan):
        _, case = await underwriting.fetch(db, loan)
        person = case["roles"].get("guarantor")
    if user and loan.user_id != user.id and (person or {}).get("user") != str(user.id):
        raise HTTPException(404, "Loan unavailable")
    a = await db.scalar(select(models.LoanAgreement).where(models.LoanAgreement.application_id == ident,
                                                          models.LoanAgreement.user_id == loan.user_id))
    active = bool(a and a.agreement_version in ("v4.0", "v4.1", "v4.2", "v4.3") and a.status == "SIGNED" and a.consent_given)
    if write:
        require(active and loan.lifecycle_status in lifecycle.APPROVED_STAGES, "Signing window closed")
    row = await db.get(models.InstrumentPlan, a.id) if active else None
    plan = service.read(row)
    if plan:
        require(plan["agreement"] == str(a.id), "Wrong document manifest")
    return loan, a if active else None, person, row, plan


def entry_for(plan, kind):
    if not plan or kind not in plan["entries"]:
        raise HTTPException(404, "Instrument unavailable")
    return plan["entries"][kind]


async def state(db, ident, user=None):
    loan, a, person, _, plan = await context(db, ident, user)
    entries = []
    for item in (plan or {}).get("entries", {}).values():
        own = bool(user and item["signer"] == str(user.id))
        if user and not own:
            if user.id == loan.user_id:
                entries.append(dict(kind=item["kind"], title=item["title"], status=item["status"]))
            continue
        record = {k: v for k, v in item.items() if k not in ("signer", "account", "artifact", "reviewer")}
        record["can_sign"] = own and item["status"] in ("Awaiting signature", "Returned") and (
            item["kind"] != "guarantee" or bool(person and person.get("signed")))
        entries.append(record)
    parent = await db.scalar(select(models.AgreementArtifact.pdf_sha256).where(
        models.AgreementArtifact.agreement_id == a.id)) if a and not user else None
    return dict(borrower_sha256=parent,
                countersigned_at=plan["issued_at"] if plan else None,
                final_sha256=plan["final_sha256"] if plan else None,
                active=bool(a), issued=bool(plan), closed=loan.lifecycle_status not in lifecycle.APPROVED_STAGES,
                guarantee=person is not None, otp=participant_otp.required(), entries=entries,
                reference=plan["reference"] if plan and not user else None)


@router.get("/instruments/{ident}")
async def mine(ident: UUID, user=customer, db=session):
    return await state(db, ident, user)


@router.get("/admin/instruments/{ident}")
async def queue(ident: UUID, admin=officer, db=session):
    return await state(db, ident)


async def bank_for(db, loan):
    from app.kyc.bank_review import bank_verified
    account = await db.scalar(select(models.BankAccountDetails).where(
        models.BankAccountDetails.application_id == loan.id,
        models.BankAccountDetails.user_id == loan.user_id))
    require(await bank_verified(db, account), "Officer verification of bank proof required")
    return account


async def persist(db, loan, row, plan, actor, action, request, entry=None):
    row.payload = service.encode(plan)
    await recompute_kyc_status(db, loan.id)
    fields = {k: entry[k] for k in ("kind", "revision", "digest", "sha256") if entry and k in entry}
    if action == "ISSUED":
        fields.update(pdf_sha256=plan["final_sha256"], borrower_sha256=plan["master_sha"],
                      signed_at=plan["issued_at"], confirmed=True)
    elif action == "SIGNED":
        fields.update(consent=True, signed_at=entry["signed_at"])
    if actor is None:
        fields.update(guest_guarantor=entry["signer"], method=entry["method"])
    await log_audit(db, actor.id if actor else None, "INSTRUMENT_" + action, entity_type="loan_agreement",
                    entity_id=row.agreement_id, description="Separate instrument " + action.lower(),
                    metadata=dict(fields, manifest_sha256=sha256_hex(row.payload.encode())),
                    actor_type="system" if actor is None else ("customer" if action == "SIGNED" else "admin"), request=request)
    await db.commit()
    return {"ok": True}


@router.post("/admin/instruments/{ident}")
async def issue(ident: UUID, body: Issue, request: Request, admin=officer, db=session):
    loan, a, person, row, _ = await context(db, ident, write=True)
    require(not row and body.confirmed and len(body.reference.strip()) >= 3, "Confirm a new sanction checklist")
    require(await auth.credential_work(auth.verify_password, body.password, admin.password_hash), "Check officer password")
    require(body.borrower_sha256 == await service.master_digest(db, a), "Review the current signed copy")
    png = await run_in_threadpool(validate_signature_png, body.signature)
    original = await db.scalar(select(models.AgreementArtifact.signature_png).where(
        models.AgreementArtifact.agreement_id == a.id))
    borrower_ink = open_document(original)
    require(png != borrower_ink, "Draw your own officer signature")
    stamp = datetime.now(timezone.utc)
    counter = dict(signature=png, stamp=stamp.isoformat(), officer=admin.admin_id, parent=body.borrower_sha256)
    files = await frozen_files(db, a)
    final = (await render_async(a, borrower_ink, files, counter) if a.agreement_version in ("v4.2", "v4.3")
             else await run_in_threadpool(agreement_pdf, a, borrower_ink, files, counter))
    borrower = await db.get(models.User, loan.user_id)
    plan = service.make_plan(a, await bank_for(db, loan), borrower, person, body.selected, admin,
                             body.reference.strip(), stamp.isoformat(), body.borrower_sha256)
    plan["final_sha256"] = sha256_hex(final)
    db.add(models.CountersignedAgreement(agreement_id=a.id, officer_id=admin.id, signed_at=stamp,
                                         borrower_sha256=body.borrower_sha256, pdf_bytes=seal_document(final),
                                         pdf_sha256=plan["final_sha256"]))
    row = models.InstrumentPlan(agreement_id=a.id)
    db.add(row)
    notify(db, loan, loan.user_id, "Separate document requirements confirmed. Review My Loans.")
    if person and not person.get("guest"):
        notify(db, loan, UUID(person["user"]), "Review your separate guarantee in Participation requests.")
    return await persist(db, loan, row, plan, admin, "ISSUED", request)


@router.post("/instruments/{ident}/{kind}")
async def sign(ident: UUID, kind: str, body: Sign, request: Request, user=customer, db=session):
    loan, a, person, row, plan = await context(db, ident, user, True)
    entry = entry_for(plan, kind)
    if entry["signer"] != str(user.id):
        raise HTTPException(403, "Only the assigned signer can sign")
    require(body.revision == entry["revision"] and body.digest == entry["digest"]
            and entry["status"] in ("Awaiting signature", "Returned"), "Refresh the instrument before signing")
    require(kind != "guarantee" or (person and person.get("signed") and person["user"] == str(user.id)),
            "Sign the participation terms first")
    if "account" in entry:
        require(entry["account"] == service.bank_fingerprint(await bank_for(db, loan)), "Repayment account changed")
    require(plan["master_sha"] == await service.master_digest(db, a), "Agreement changed")
    if body.action == "Sign":
        require(body.consent and await auth.credential_work(auth.verify_password, body.password, user.password_hash),
                "Confirm the instrument and your password")
    if participant_otp.required():
        challenge = SimpleNamespace(key=f"doc-{kind}-{entry['digest'][:32]}", version=entry["revision"],
                                    code=body.code, action=body.action)
        await participant_otp.verify(db, loan, user, challenge)
        if body.action == "Code":
            return {"ok": True}
    require(body.action == "Sign", "Email verification is disabled in this environment")
    png = await run_in_threadpool(validate_signature_png, body.signature)
    entry.update(status="Pending verification", signed_at=datetime.now(timezone.utc).isoformat(),
                 method="Password + email code" if participant_otp.required() else "Password")
    pdf = await run_in_threadpool(instrument_pdf, a, entry, png)
    file_id = uuid4()
    entry.update(artifact=str(file_id), sha256=sha256_hex(pdf))
    db.add(models.InstrumentArtifact(id=file_id, agreement_id=a.id, kind=kind, revision=entry["revision"],
                                     signer_id=user.id, pdf_sha256=entry["sha256"],
                                     payload=encrypt_text(base64.b64encode(pdf).decode())))
    notify(db, loan, loan.user_id, entry["title"] + " submitted for verification.")
    return await persist(db, loan, row, plan, user, "SIGNED", request, entry)


@router.post("/admin/instruments/{ident}/{kind}")
async def review(ident: UUID, kind: str, body: Review, request: Request, admin=officer, db=session):
    loan, a, _, row, plan = await context(db, ident, write=True)
    entry = entry_for(plan, kind)
    require(entry["status"] == "Pending verification" and entry["revision"] == body.revision
            and entry["sha256"] == body.sha256, "This revision is no longer pending")
    require(len(body.note.strip()) >= 3, "Provide a verification reference or correction instructions")
    await service.file_bytes(db, a, entry)
    if body.decision == "Verify":
        require(body.checked, "Confirm signer, terms and supporting evidence")
        if "account" in entry:
            require(entry["account"] == service.bank_fingerprint(await bank_for(db, loan)), "Account changed")
        entry["status"] = "Verified"
    else:
        entry["status"] = "Returned"
    stamp = datetime.now(timezone.utc).isoformat()
    entry["history"].append(dict(revision=entry["revision"], status=entry["status"], at=stamp,
                                 note=body.note.strip(), sha256=entry["sha256"]))
    if body.decision == "Return":
        if entry["signer"].startswith("guest:"):
            plan.setdefault("returned_guarantees", []).append(dict(entry))
        for field in ("artifact", "sha256", "signed_at", "method"):
            entry.pop(field, None)
        entry["revision"] += 1
    entry["reviewer"] = str(admin.id)
    if not entry["signer"].startswith("guest:"):
        notify(db, loan, UUID(entry["signer"]), entry["title"] + " - " + entry["status"])
    return await persist(db, loan, row, plan, admin, entry["status"].upper(), request, entry)


async def download(db, ident, kind, user=None, *, actor):
    _, a, _, _, plan = await context(db, ident, user)
    entry = entry_for(plan, kind)
    if user and entry["signer"] != str(user.id):
        raise HTTPException(403, "Only the assigned signer can download this record")
    require(entry.get("artifact"), "Signature pending")
    pdf = await service.file_bytes(db, a, entry)
    await log_audit(db, actor.id, "INSTRUMENT_DOWNLOAD", entity_type="loan_agreement",
                    entity_id=a.id, actor_type="customer" if user else "admin",
                    metadata={"kind": kind, "revision": entry["revision"], "pdf_sha256": entry["sha256"]})
    await db.commit()
    return Response(pdf, media_type="application/pdf", headers={
        "Content-Disposition": f'attachment; filename="{kind}-{ident}-r{entry["revision"]}.pdf"',
        "Cache-Control": "private, no-store", "X-Content-SHA256": entry["sha256"]})


@router.get("/instruments/{ident}/{kind}/pdf")
async def personal_pdf(ident: UUID, kind: str, user=customer, db=session):
    return await download(db, ident, kind, user, actor=user)


@router.get("/admin/instruments/{ident}/{kind}/pdf")
async def officer_pdf(ident: UUID, kind: str, admin=officer, db=session):
    return await download(db, ident, kind, actor=admin)


class GuestAccess(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session: str = Field(min_length=1, max_length=128, repr=False)


class GuestSignature(GuestAccess):
    revision: int
    digest: str = Field(min_length=64, max_length=64)
    consent: StrictBool
    signature: str = Field(max_length=1500000, repr=False)


async def guest_guarantee(db, token, signing=False):
    from app.api.routes.underwriting import GUARANTEE_STAGES, guest_context

    loan, case, data, key, person, access = await guest_context(db, token, "session")
    if key != "guarantor" or not person.get("guest") or loan.lifecycle_status not in GUARANTEE_STAGES:
        raise HTTPException(403, "Guest guarantor access required")
    if signing:
        require(loan.lifecycle_status == lifecycle.AGREEMENT_SIGNED, "Signing window closed")
        require(underwriting.participant_current(data, key), "Review participation terms first")
    _, agreement, _, row, plan = await context(db, loan.id, write=signing)
    entry = entry_for(plan, "guarantee") if plan else None
    if entry and (entry["kind"] != "guarantee" or entry["signer"] != service.guest_signer(agreement, person)):
        raise HTTPException(403, "Guarantee belongs to a different signer")
    return loan, agreement, row, plan, entry, case, data, access


@router.post("/guest/instruments/list")
async def guest_list(body: GuestAccess, db=session):
    loan, agreement, _, plan, entry, *_ = await guest_guarantee(db, body.session)
    closed = loan.lifecycle_status != lifecycle.AGREEMENT_SIGNED
    entries = []
    if entry:
        record = {k: v for k, v in entry.items() if k not in ("signer", "artifact", "reviewer", "account")}
        record["can_sign"] = not closed and entry["status"] in ("Awaiting signature", "Returned")
        entries.append(record)
    return dict(active=bool(agreement), issued=bool(plan), closed=closed, guarantee=True,
                otp=False, entries=entries, reference=None, borrower_sha256=None,
                countersigned_at=plan["issued_at"] if plan else None, final_sha256=None)


@router.post("/guest/instruments/pdf")
async def guest_pdf(body: GuestAccess, db=session):
    _, agreement, _, _, entry, *_ = await guest_guarantee(db, body.session)
    require(entry, "Guarantee not issued")
    if entry.get("artifact"):
        pdf = await service.file_bytes(db, agreement, entry)
    else:
        require(entry["status"] in ("Awaiting signature", "Returned"), "Signed file unavailable")
        pdf = await run_in_threadpool(service.draft_pdf, agreement, entry)
    digest = sha256_hex(pdf)
    await log_audit(db, None, "INSTRUMENT_DOWNLOAD", entity_type="loan_agreement",
                    entity_id=agreement.id, actor_type="system",
                    metadata=dict(guest_guarantor=entry["signer"], kind="guarantee",
                                  revision=entry["revision"], pdf_sha256=digest))
    await db.commit()
    return Response(pdf, media_type="application/pdf", headers={
        "Content-Disposition": f'attachment; filename="guarantee-r{entry["revision"]}.pdf"',
        "Cache-Control": "private, no-store", "X-Content-SHA256": digest})


@router.post("/guest/instruments/sign")
async def guest_sign(body: GuestSignature, request: Request, db=session):
    import json

    loan, agreement, row, plan, entry, case, data, access = await guest_guarantee(db, body.session, True)
    require(entry and body.consent and body.revision == entry["revision"] and body.digest == entry["digest"]
            and entry["status"] in ("Awaiting signature", "Returned"), "Review and accept the current guarantee")
    require(plan["master_sha"] == await service.master_digest(db, agreement), "Agreement changed")
    png = await run_in_threadpool(validate_signature_png, body.signature)
    entry.update(status="Pending verification", signed_at=datetime.now(timezone.utc).isoformat(),
                 method="Guest SMS verification and drawn signature")
    pdf = await run_in_threadpool(instrument_pdf, agreement, entry, png)
    entry.update(sha256=sha256_hex(pdf), artifact=dict(agreement=str(agreement.id), signer=entry["signer"],
                 revision=entry["revision"], pdf=base64.b64encode(pdf).decode()))
    access.pop("session")
    case.payload = encrypt_text(json.dumps(data, allow_nan=False))
    notify(db, loan, loan.user_id, "Guarantor agreement submitted for verification.")
    return await persist(db, loan, row, plan, None, "SIGNED", request, entry)
