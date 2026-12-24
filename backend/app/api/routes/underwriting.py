from app.services.review_scope import reopen, require_submitted, collecting, submitted, missing_materials
"""Role-scoped underwriting actions, serialized on the parent application."""

import base64
from app.services import participant_guest as guest, underwriting as service
from app.services.upload_documents import store_evidence, read_evidence
import json
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal
from uuid import UUID, uuid4

from app import database, lifecycle, models
from app.agreements import validate_signature_png
from app.core import auth
from app.core.crypto import decrypt_text, encrypt_text
from app.services import participant_otp, custody
from app.services.security_policy import ASSETS, PRODUCTS, Intake, policy
from app.services.underwriting import (
    Case,
    Draft,
    Evidence,
    Recipient,
    assess,
    fetch,
    notify,
    now,
    outstanding,
    read,
    require,
    save,
    verified,
    verify_bank,
)
from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from sqlalchemy import delete, select


def private(response: Response):
    response.headers["Cache-Control"] = "private, no-store"


router = APIRouter(dependencies=[Depends(private)])
customer = Depends(auth.get_current_user)
officer = Depends(auth.get_current_review_officer)
session = Depends(database.get_db)


Document = Annotated[str, Field(max_length=4200000)]
SHARING = (
    "I consent to include my name, relationship, income, debt, employment, masked identity numbers, "
    "identity and income documents and signature in the agreement shared with the borrower and lender."
)


class Action(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)
    version: int
    action: str
    key: str = Field("", max_length=60)
    guest: StrictBool = False
    name: str = Field("", max_length=160)
    relationship: Literal["Spouse", "Parent", "Sibling", "Child", "Friend", "Other"] | None = None
    entry: Literal["self", "prefill"] = "self"
    mobile: str = Field("", max_length=16)
    note: str = Field("", max_length=800)
    file: Document = Field("", repr=False)
    income_file: Document = Field("", repr=False)
    extra_files: list[Document] = Field(default_factory=list, max_length=3, repr=False)
    signature: Document = Field("", repr=False)
    share_agreement: StrictBool = False
    employment: str = Field("", max_length=120)
    aadhaar_last4: str = Field("", pattern=r"^(?:[0-9]{4})?$")
    pan_last4: str = Field("", pattern=r"^(?:[0-9]{3}[A-Za-z])?$")
    owner_name: str = Field("", max_length=160)
    address: str = Field("", max_length=500)
    registration: str = Field("", max_length=80)
    chassis: str = Field("", max_length=80)
    engine: str = Field("", max_length=80)
    kind: ASSETS | None = None
    owner: Literal["Self", "Joint", "Spouse", "Parent", "Third party"] = "Self"
    financed: StrictBool = False
    value: float = Field(0, ge=0, le=1e12)
    charges: float = Field(0, ge=0, le=1e12)
    income: float = Field(0, ge=0, le=1e12)
    debt: float = Field(0, ge=0, le=1e12)
    consent: StrictBool = False
    legal: StrictBool = False
    ownership: StrictBool = False
    password: str = Field("", max_length=128)
    code: str = Field("", max_length=6)
    intake: Intake | None = None


@router.get("/loan-draft")
async def get_draft(user=customer, db=session):
    draft = await db.get(Draft, user.id)
    return json.loads(decrypt_text(draft.payload)) if draft else None


@router.delete("/loan-draft")
async def discard_draft(user=customer, db=session):
    await db.execute(delete(Draft).where(Draft.user_id == user.id))
    await db.commit()
    return {"discarded": True}


@router.put("/loan-draft")
async def save_draft(body: dict, user=customer, db=session):
    payload = json.dumps(body, allow_nan=False)
    require(set(body) == {"form", "intake"} and len(payload) < 24000, "Invalid draft")
    await db.merge(Draft(user_id=user.id, payload=encrypt_text(payload)))
    await db.commit()
    return {"saved": True}


@router.get("/underwriting/products")
async def products(user=customer):
    return {
        k: dict(fields=v[0].split("|"), document=v[1], **policy(k).model_dump())
        for k, v in PRODUCTS.items()
    }


async def load(db, ident, user=None, lock=False):
    query = select(models.LoanApplication).where(models.LoanApplication.id == ident)
    if user:
        query = query.where(models.LoanApplication.user_id == user.id)
    loan = await db.scalar(query.with_for_update() if lock else query)
    if not loan or not (loan.features_json or {}).get("underwriting"):
        raise HTTPException(404, "Application unavailable")
    row, data = await fetch(db, loan)
    return loan, row, data


def replaceable(loan, person):
    return loan.lifecycle_status == lifecycle.KYC_VERIFIED and bool(
        person.get("sharing_declined") or person.get("replacement") and (
            person.get("declined") or not person.get("accepted"))
    )


def editable(loan, person):
    return loan.lifecycle_status in lifecycle.OFFICER_REVIEW_STATUSES or (
        loan.lifecycle_status == lifecycle.KYC_VERIFIED and person.get("replacement") is True
    )


def public_person(person):
    return {k: v for k, v in person.items() if k not in ("signature_png", "_access")}


def invalidate_signatures(d):
    for person in d["roles"].values():
        for field in ("signed", "signed_terms", "share_agreement", "sharing_consent", "signature_png", "signed_snapshot"):
            person.pop(field, None)


def view(loan, row, d, staff=False):
    c=custody.ledger(d)
    result = dict(
        d,
        version=row.version,
        stage=loan.lifecycle_status,
        pending=missing_materials(d) if collecting(loan) and not submitted(loan) else outstanding(loan, d),
        editable=loan.lifecycle_status in lifecycle.OFFICER_REVIEW_STATUSES,
        **assess(loan, d),
    )
    result["marital_status"] = loan.marital_status
    result["sms_available"] = guest.sms_ready()
    result["tracking"]=custody.tracking(loan,d)
    result["roles"] = {
        k: public_person(person)
        for k, person in d["roles"].items()
    }
    if not staff:
        result["custody"]=custody.public(c)
        for k in ("final", "lien", "clearance", "released"):
            if d.get(k):
                result[k] = {"at": d[k]["at"]}
        result["roles"] = {
            k: {
                "replaceable": replaceable(loan, p),
                **{f: p[f]
                for f in ("spouse", "invited", "accepted", "signed", "declined", "expires", "guest", "relationship", "entry", "sharing_declined")
                if f in p}
            }
            for k, p in d["roles"].items()
        }
        private_keys = set(d["roles"]) | {k + "-income" for k in d["roles"]}
        result["files"] = {k: v for k, v in d["files"].items() if k not in private_keys}
        result["files"] = {k:v for k,v in result["files"].items() if not k.endswith(("-authority","-handover","-valuation"))}
        result["history"] = [{k: v for k, v in e.items() if k != "actor"} for e in d["history"]]
        result.pop("budget")
        result["reviews"] = {
            k: {name: v[name] for name in ("at", "status", "value", "note") if name in v}
            for k, v in d["reviews"].items()
            if k not in private_keys
        }
    return result


@router.get("/underwriting/{ident}")
async def mine(ident: UUID, user=customer, db=session):
    return view(*await load(db, ident, user))


@router.get("/underwriting/{ident}/no-dues")
async def certificate(ident: UUID, user=customer, db=session):
    from fpdf import FPDF

    loan, _, data = await load(db, ident, user)
    require(loan.lifecycle_status == lifecycle.CLOSED and data.get("clearance"), "Clearance pending")
    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 18)
    pdf.cell(0, 16, "Loan Advisor | No-dues confirmation", ln=1)
    pdf.set_font("Helvetica", "", 11)
    for line in (
        f"Application {ident}",
        f"Principal INR {data['amount']:,.2f}    Term {data['months']} months",
        "All scheduled instalments have been paid. No dues were recorded by the reviewing officer.",
        "Clearance recorded " + data["clearance"]["at"],
        "Release recorded " + data["released"]["at"]
        if data.get("released")
        else "Security release pending.",
        "This application record does not itself release a registered security interest.",
    ):
        pdf.cell(0, 9, line, ln=1)
    return Response(
        bytes(pdf.output()),
        media_type="application/pdf",
        headers={
            "Cache-Control": "private, no-store",
            "Content-Disposition": "attachment; filename=no-dues.pdf",
        },
    )


@router.get("/admin/underwriting/{ident}")
async def review(ident: UUID, admin=officer, db=session):
    loan, row, data = await load(db, ident)
    require_submitted(loan)
    return view(loan, row, data, staff=True)


def check(row, body):
    require(row.version == body.version, "This application changed. Refresh before continuing.")


async def evidence(db, loan, d, key, encoded):
    try:
        raw = base64.b64decode(encoded, validate=True)
    except ValueError:
        raise HTTPException(422, "Invalid document")
    require(
        len(raw) <= 3 * 1024 * 1024 and raw.startswith((b"%PDF-", b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff")),
        "Upload one PDF, PNG or JPEG up to 3 MB",
    )
    ident = uuid4()
    db.add(Evidence(id=ident, application_id=loan.id, payload=await store_evidence(loan.id, ident, raw)))
    d["files"][key] = str(ident)
    d["reviews"].pop(key, None)


@router.get("/admin/underwriting/{ident}/files/{file_id}")
async def download(ident: UUID, file_id: UUID, admin=officer, db=session):
    loan, _, d = await load(db, ident)
    require_submitted(loan)
    if str(file_id) not in d["files"].values():
        raise HTTPException(404, "Document unavailable")
    doc = await db.scalar(select(Evidence).where(Evidence.id == file_id, Evidence.application_id == ident))
    if not doc:
        raise HTTPException(404, "Document unavailable")
    return {"file": base64.b64encode(await read_evidence(doc)).decode("ascii")}


def group_keys(d, key):
    if key in d["roles"]:
        return (key, key + "-income")
    if key in d["assets"]:
        return (key, *(f"{key}-extra-{i}" for i in range(1, 4)))
    return (key,)


def invalidate_owner_review(d, key):
    if key.endswith("-owner"):
        asset = key.removesuffix("-owner")
        for slot in group_keys(d, asset):
            d["reviews"].pop(slot, None)
        d["files"].pop(asset + "-valuation", None)


def clear_group(d, key):
    # Retain historical encrypted records, but retire all current references.
    invalidate_owner_review(d, key)
    for slot in group_keys(d, key):
        d["files"].pop(slot, None)
        d["reviews"].pop(slot, None)
    if key in d["assets"]:
        d["files"].pop(key + "-valuation", None)
        d["reviews"].pop(key + "-valuation", None)


def group_files(d, key):
    return {k: d["files"][k] for k in group_keys(d, key) if k in d["files"]}


def verified_group(d, key):
    files = group_files(d, key)
    # Previous releases only supported one primary document per review.
    snapshot = d["reviews"].get(key, {}).get("files")
    return (key in files and all(verified(d, k) for k in files)
            and (snapshot == files or (snapshot is None and len(files) == 1)))


async def reset_person(db, loan, d, key, declined=False):
    current = await db.get(Recipient, (loan.id, key))
    if current:
        await db.delete(current)
        await db.flush()
    d["roles"][key] = {"spouse": d["roles"][key]["spouse"], "declined": declined}
    clear_group(d, key)


@router.post("/underwriting/{ident}")
async def update(ident: UUID, body: Action, user=customer, db=session):
    loan, row, d = await load(db, ident, user, True)
    check(row, body)
    action, key = body.action, body.key
    previous = d["roles"].get(key, {})
    if action == "Resend" or (action == "Invite" and body.guest):
        cutoff = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
        require(sum(event["action"] in ("Invite", "Resend") and event["at"] > cutoff
                    for event in d["history"]) < 10, "Hourly invitation limit reached")
    if action == "Resend":
        require(previous.get("guest") and not previous.get("sharing_declined")
                and guest_allowed(loan, key, previous), "Guest invitation unavailable")
        access = previous["_access"]
        current = datetime.now(UTC)
        require(access["link_until"] - 7 * 86400 + 60 <= current.timestamp(),
                "Wait one minute before resending")
        await guest.invite(loan, previous, access["phone"])
        previous["_access"]["sent"] = access.get("sent", [])
        previous["expires"] = (current + timedelta(days=7)).isoformat()
        save(db, row, d, user.id, action, key)
        await db.commit()
        return view(loan, row, d)
    replacing = action == "Invite" and replaceable(loan, previous)
    if replacing:
        require(not await db.scalar(select(models.LoanAgreement.id).where(
            models.LoanAgreement.application_id == loan.id)), "Agreement already issued")
        d.pop("final", None)
    if action == "Registration":
        require(
            d["product"] == "VEHICLE" and loan.lifecycle_status in lifecycle.REPAYMENT_STATUSES,
            "Registration not due",
        )
        await evidence(db, loan, d, "registration", body.file)
    else:
        require(
            replacing or loan.lifecycle_status in lifecycle.OFFICER_REVIEW_STATUSES,
            "Application locked after preliminary approval",
        )
        if action == "Purpose":
            require(body.intake, "Enter purpose details")
            try:
                body.intake.check(
                    d["product"],
                    loan.marital_status == "Married",
                    loan.loan_amount,
                    loan.monthly_debt_payments,
                )
            except ValueError as exc:
                raise HTTPException(422, str(exc))
            d.update(details=body.intake.details, debts=[x.model_dump() for x in body.intake.debts])
            d["reviews"].clear()
            d["files"].pop("purpose", None)
        elif action == "Upload":
            require(key == "purpose" or key in d["assets"], "Unknown document")
            require(not body.extra_files or key in d["assets"], "Extra files require collateral")
            clear_group(d, key)
            await evidence(db, loan, d, key, body.file)
            for i, encoded in enumerate(body.extra_files, 1):
                await evidence(db, loan, d, f"{key}-extra-{i}", encoded)
        elif action == "Asset":
            require(
                body.kind and body.note and body.value > body.charges and len(d["assets"]) < 10,
                "Check asset details and charges",
            )
            require(body.owner != "Spouse" or loan.marital_status == "Married", "Check ownership")
            key = str(uuid4())
            d["assets"][key] = {
                "kind": body.kind,
                "description": body.note,
                "owner": body.owner,
                "value": body.value,
                "charges": body.charges,
                "financed": body.financed,
                **{field: getattr(body, field) for field in (
                    "owner_name", "address", "registration", "chassis", "engine"
                ) if getattr(body, field) and (field not in ("chassis", "engine") or body.kind == "Vehicle")},
            }
            if body.owner != "Self":
                d["roles"][key + "-owner"] = {"spouse": body.owner == "Spouse"}
        elif action == "Remove":
            require(key in d["assets"], "Unknown collateral")
            if key + "-owner" in d["roles"]:
                await reset_person(db, loan, d, key + "-owner")
                del d["roles"][key + "-owner"]
            clear_group(d, key)
            del d["assets"][key]
        elif action == "Individual":
            require("co-applicant" in d["roles"], "Already individual")
            await reset_person(db, loan, d, "co-applicant")
            del d["roles"]["co-applicant"]
            d["reviews"].clear()
        elif action == "Guarantor":
            require("guarantor" not in d["roles"], "Guarantor already requested")
            d["roles"]["guarantor"] = {"spouse": False}
        elif action in ("Invite", "Cancel"):
            require(key in d["roles"], "Unknown role")
            person = d["roles"][key]
            if action == "Cancel":
                await reset_person(db, loan, d, key)
                if key == "guarantor" and not d["policy"]["guarantor"]:
                    del d["roles"][key]
            else:
                require(body.consent and (replacing or not person.get("accepted")),
                        "Confirm permission to invite this person")
                relationship = body.relationship or ("Spouse" if person["spouse"] else "Other")
                require(relationship != "Spouse" or loan.marital_status == "Married", "Check marital status")
                require(not person["spouse"] or relationship == "Spouse", "Spouse required")
                number = guest.mobile(body.mobile)
                require(number != guest.mobile(user.mobile_number, registered=True), "You cannot invite yourself.")
                for slot, other in d["roles"].items():
                    if slot == key or slot.endswith("-owner") or key.endswith("-owner"):
                        continue
                    phone = other.get("_access", {}).get("phone")
                    if other.get("user"):
                        account = await db.get(models.User, UUID(other["user"]))
                        phone = guest.mobile(account.mobile_number, registered=True)
                    require(phone != number, "Co-applicant and guarantor must be different people")
                await reset_person(db, loan, d, key)
                target = d["roles"][key]
                target.update(relationship=relationship, entry=body.entry, guest=body.guest,
                              replacement=replacing, invited=now(),
                              expires=(datetime.now(UTC) + timedelta(days=7)).isoformat())
                if body.entry == "prefill":
                    require(body.name, "Enter participant name")
                    target.update(name=body.name, details=body.note, income=body.income, debt=body.debt,
                                  employment=body.employment, aadhaar_last4=body.aadhaar_last4,
                                  pan_last4=body.pan_last4.upper())
                if body.guest:
                    await guest.invite(loan, target, number)
                else:
                    recipient_id = await guest.registered_recipient(db, number, user)
                    db.add(Recipient(application_id=loan.id, slot=key, user_id=recipient_id))
                    notify(db, loan, recipient_id, "Review a new participation invitation on your dashboard.")
                    target.update(user=str(recipient_id))
        else:
            raise HTTPException(422, "Unknown action")
    if action != "Registration":
        invalidate_signatures(d)
    reopen(loan)
    save(db, row, d, user.id, action, key)
    await db.commit()
    return view(loan, row, d)


def terms(d, key):
    obligation = {
        "co-applicant": "I agree to joint repayment of this loan.",
        "guarantor": "I guarantee repayment of outstanding principal and contractual interest if the borrower defaults.",
    }.get(key)
    if not obligation:
        obligation = (
            "I consent to pledge this asset: " + d["assets"][key.removesuffix("-owner")]["description"]
        )
    return f"{obligation} Principal INR {d['amount']}, annual rate {d['rate']}%, {d['months']} months, monthly EMI INR {d['emi']}."


LEGACY_AGREEMENTS = {"v1.0", "v2.0", "v3.0", "v4.0", "v4.1", "v4.2"}


def signing_mode(loan, d, key, version):
    person = d["roles"][key]
    if not (d.get("final") and person.get("accepted") and verified_group(d, key)):
        return None
    if version is None and loan.lifecycle_status == lifecycle.KYC_VERIFIED:
        if (d.get("offer") or {}).get("status") != "accepted":
            return None
        if not person.get("signed") or not service.participant_current(d, key):
            return "agreement"
    elif (version in LEGACY_AGREEMENTS and not person.get("signed")
          and loan.lifecycle_status == lifecycle.AGREEMENT_SIGNED):
        return "legacy"
    return None


@router.get("/participation")
async def inbox(user=customer, db=session):
    rows = await db.execute(
        select(Recipient, Case, models.LoanApplication, models.LoanAgreement.agreement_version)
        .join(Case, Case.application_id == Recipient.application_id)
        .join(models.LoanApplication, models.LoanApplication.id == Recipient.application_id)
        .outerjoin(models.LoanAgreement, models.LoanAgreement.application_id == Recipient.application_id)
        .where(Recipient.user_id == user.id)
    )
    result = []
    for rec, row, loan, version in rows:
        d = read(row)
        key = rec.slot
        person = d["roles"][key]
        if person.get("user") != str(user.id):
            continue
        applicant = await db.get(models.User, loan.user_id)
        mode = signing_mode(loan, d, key, version)
        result.append(
            dict(
                id=loan.id,
                key=key,
                version=row.version,
                terms=terms(d, key),
                sharing_terms=SHARING if version is None else None,
                agreement_issued=version is not None,
                legacy_sign=mode == "legacy",
                can_sign=mode is not None,
                product=d["product"],
                applicant=f"{applicant.first_name} {applicant.last_name}",
                review=d["reviews"].get(key),
                final=bool(d.get("final")),
                released=bool(d.get("released")),
                stage=loan.lifecycle_status,
                otp=participant_otp.required(),
                editable=editable(loan, person),
                **public_person(person),
            )
        )
    return result


@router.post("/participation/{ident}")
async def respond(ident: UUID, body: Action, user=customer, db=session):
    loan, row, d = await load(db, ident, lock=True)
    key = body.key
    person = d["roles"].get(key, {})
    if person.get("user") != str(user.id):
        raise HTTPException(404, "Invitation unavailable")
    return await participant_response(db, loan, row, d, body, user)


async def participant_response(db, loan, row, d, body, user=None):
    key = body.key
    person = d["roles"][key]
    check(row, body)
    if body.action in ("Sign", "DeclineSharing") or (body.action == "Code" and (d.get("final") or person.get("signed"))):
        version = await db.scalar(select(models.LoanAgreement.agreement_version).where(
            models.LoanAgreement.application_id == loan.id
        ).limit(1))
        mode = signing_mode(loan, d, key, version)
        require(mode or (body.action == "DeclineSharing" and version is None
                         and loan.lifecycle_status == lifecycle.KYC_VERIFIED and d.get("final")
                         and person.get("accepted")), "Signature unavailable or already recorded")
    if user and body.action in ("Code", "Sign", "Accept") and participant_otp.required():
        require(
            (not person.get("signed") or body.action in ("Sign", "Code"))
            and (person.get("accepted") or now() < person["expires"])
            and loan.lifecycle_status in lifecycle.OFFICER_REVIEW_STATUSES + lifecycle.APPROVED_STAGES,
            "Invitation closed",
        )
        await participant_otp.verify(db, loan, user, body)
        if body.action == "Code":
            return {"ok": True}
    if body.action == "Sign":
        require(
            body.consent
            and (user is None or auth.verify_password(body.password, user.password_hash)),
            "Confirm the terms and your account password",
        )
        if mode == "agreement":
            require(body.share_agreement, SHARING)
        require(body.signature.startswith("data:image/png;base64,"), "Draw your signature as a PNG")
        png = validate_signature_png(body.signature)
        person["signature_png"] = base64.b64encode(png).decode("ascii")
        if mode == "agreement":
            person.pop("sharing_declined", None)
            person.update(share_agreement=True, sharing_consent=SHARING)
        else:
            # Store the undertaking separately without modifying the signed PDF.
            person.update(share_agreement=False, legacy_undertaking=True)
        person.update(signed=now(), signed_terms=terms(d, key))
    elif body.action == "DeclineSharing":
        require(version is None, "Agreement already issued")
        person.update(sharing_declined=now(), share_agreement=False)
        for field in ("signed", "signed_terms", "sharing_consent", "signature_png", "signed_snapshot"):
            person.pop(field, None)
    else:
        require(editable(loan, person) and not d.get("final"), "Review closed")
        invalidate_signatures(d)
        if body.action == "Decline":
            await reset_person(db, loan, d, key, True)
            d["roles"][key]["replacement"] = bool(person.get("replacement"))
        elif body.action == "Accept":
            require(person.get("accepted") or now() < person["expires"], "Invitation expired")
            require(
                body.consent and body.note and (user is None or auth.verify_password(body.password, user.password_hash)),
                "Confirm consent, your details and password",
            )
            if not key.endswith("-owner"):
                require(body.income > 0, "Enter monthly income")
            clear_group(d, key)
            await evidence(db, loan, d, key, body.file)
            if body.income_file:
                await evidence(db, loan, d, key + "-income", body.income_file)
            require(user or body.name, "Enter your name")
            person.update(
                accepted=now(),
                name=f"{user.first_name} {user.last_name}" if user else body.name,
                details=body.note,
                income=body.income,
                debt=body.debt,
                employment=body.employment,
                aadhaar_last4=body.aadhaar_last4,
                pan_last4=body.pan_last4.upper(),
            )
        else:
            raise HTTPException(422, "Unknown response")
    reopen(loan)
    save(db, row, d, user.id if user else "guest:" + key, body.action if user else "Guest" + body.action, key)
    notify(db, loan, loan.user_id, "A participant updated their response. Review your application checks.")
    await db.commit()
    return {"ok": True}


@router.post("/admin/underwriting/{ident}")
async def decide(ident: UUID, body: Action, admin=officer, db=session):
    loan, row, d = await load(db, ident, lock=True)
    require_submitted(loan)
    check(row, body)
    action, key = body.action, body.key
    require(len(body.note) >= 5, "Provide review notes or a reference")
    stamp = {"note": body.note, "at": now(), "officer": str(admin.id)}
    if action in ("Verified", "Corrections"):
        require(
            loan.lifecycle_status in lifecycle.OFFICER_REVIEW_STATUSES
            or (loan.lifecycle_status == lifecycle.KYC_VERIFIED and not d.get("final")
                and (d["roles"].get(key, {}).get("replacement")
                     or d["roles"].get(key + "-owner", {}).get("replacement")))
            or (key == "registration" and loan.lifecycle_status in lifecycle.DISBURSED_STAGES),
            "Review closed",
        )
        require(
            key in d["files"]
            and (key in ("purpose", "registration") or key in d["assets"] or key in d["roles"]),
            "Evidence is required",
        )
        if action == "Verified":
            if key == "purpose":
                require(d["details"], "Customer must complete purpose details")
            elif key in d["roles"]:
                require(d["roles"][key].get("accepted"), "Consent required")
            elif key in d["assets"]:
                require(
                    body.ownership and body.legal and body.value > d["assets"][key]["charges"],
                    "Confirm ownership, legal clearance and valuation",
                )
                await evidence(db, loan, d, key + "-valuation", body.file)
                stamp.update(value=body.value, legal=True, ownership=True)
        files = group_files(d, key)
        for slot in files:
            d["reviews"][slot] = dict(status=action, **stamp)
        d["reviews"][key]["files"] = files
    elif action == "Final":
        require(
            all(verified_group(d, k) for k in (*d["assets"], *d["roles"])),
            "Review all current participant and collateral documents",
        )
        if d.get("custody_version"):
            missing=custody.before_final(d)
            require(not missing,"Complete physical checks: "+", ".join(missing))
        require(
            loan.lifecycle_status == lifecycle.KYC_VERIFIED
            and not d.get("final")
            and not assess(loan, d)["missing"],
            "Complete preliminary approval, applicant KYC and all checks",
        )
        await verify_bank(db, loan)
        for participant in d["roles"].values():
            participant.pop("replacement", None)
        d["final"] = stamp
    elif action == "Lien":
        if d.get("custody_version"):
            require(not custody.unregistered(d),"Record security creation for each asset first")
        require(
            d["assets"]
            and d.get("final")
            and loan.lifecycle_status == lifecycle.AGREEMENT_SIGNED
            and all(p.get("signed") for p in d["roles"].values())
            and not d.get("lien"),
            "All agreements must be signed first",
        )
        d["lien"] = stamp
    elif action in ("Clearance", "Release"):
        require(loan.lifecycle_status == lifecycle.CLOSED, "Repayment is incomplete")
        if action == "Clearance":
            require(not d.get("clearance"), "Already cleared")
            d["clearance"] = stamp
        else:
            require(
                d.get("clearance") and not d.get("released") and body.consent,
                "Confirm guarantee discharge, lien release and document return",
            )
            if d.get("custody_version"):
                require(not custody.release_pending(d),"Resolve registered charges and acknowledged returns first")
            d["released"] = stamp
    else:
        raise HTTPException(422, "Unknown decision")
    if action == "Corrections":
        reopen(loan)
    save(db, row, d, admin.id, action, key)
    notify(db, loan, loan.user_id, f"{action} recorded. Open application checks for details.")
    for slot, person in d["roles"].items():
        if person.get("user") and (action in ("Final", "Release") or slot == key):
            notify(
                db,
                loan,
                UUID(person["user"]),
                f"{action} recorded. Check participation requests on your dashboard.",
            )
    if action == "Verified":
        from app.services.hybrid import evaluate
        if await evaluate(db, loan):
            _, d = await fetch(db, loan)
    await db.commit()
    return view(loan, row, d, True)


class GuestAction(Action):
    session: str = Field(max_length=128, repr=False)
    action: Literal["Accept", "Decline", "Sign", "DeclineSharing"]


GUARANTEE_STAGES = (lifecycle.AGREEMENT_SIGNED,) + lifecycle.DISBURSED_STAGES


def guest_allowed(loan, key, person):
    if loan.lifecycle_status in GUARANTEE_STAGES:
        return bool(key == "guarantor" and person.get("accepted") and person.get("signed")
                    and person.get("share_agreement") and not person.get("sharing_declined")
                    and not person.get("declined"))
    return loan.lifecycle_status in lifecycle.OFFICER_REVIEW_STATUSES + (
        lifecycle.APPROVED, lifecycle.KYC_PENDING, lifecycle.KYC_SUBMITTED, lifecycle.KYC_VERIFIED
    )


async def guest_context(db, value, kind):
    loan, row, data = await load(db, guest.ident(value), lock=True)
    key, person, state = guest.lookup(data, value, kind)
    require(guest_allowed(loan, key, person), "Invitation closed")
    if kind == "session":
        require(state.get("session_stage") == loan.lifecycle_status and state.get("version") == row.version,
                "Verify this invitation again")
    return loan, row, data, key, person, state


async def persist_access(db, row, data):
    # OTP attempts and sessions must not invalidate concurrent review versions.
    row.payload = encrypt_text(json.dumps(data, allow_nan=False))
    await db.commit()


@router.post("/guest/code")
async def guest_code(body: guest.Link, db=session):
    loan, row, data, _, _, state = await guest_context(db, body.token, "link")
    await guest.challenge(state)
    state["code_stage"] = loan.lifecycle_status
    await persist_access(db, row, data)
    return {"ok": True}


@router.post("/guest/verify")
async def guest_verify(body: guest.Verification, db=session):
    loan, row, data, key, person, state = await guest_context(db, body.token, "link")
    if state.get("code_stage") != loan.lifecycle_status or not guest.verify(state, body.code):
        await persist_access(db, row, data)
        raise HTTPException(401, "Invalid or expired code")
    applicant = await db.get(models.User, loan.user_id)
    invitation = dict(
        id=loan.id, key=key, version=row.version, terms=terms(data, key), sharing_terms=SHARING,
        agreement_issued=loan.lifecycle_status in GUARANTEE_STAGES, legacy_sign=False,
        can_sign=bool(signing_mode(loan, data, key, None)),
        product=data["product"], applicant=f"{applicant.first_name} {applicant.last_name}",
        review=data["reviews"].get(key), final=bool(data.get("final")), released=False,
        stage=loan.lifecycle_status, otp=False, editable=editable(loan, person), **public_person(person),
    )
    credential = guest.issue(loan.id, state, "session", 900)
    state["session_stage"] = loan.lifecycle_status
    state["version"] = row.version
    await persist_access(db, row, data)
    return {"session": credential, "invitation": invitation}


@router.post("/guest/respond")
async def guest_respond(body: GuestAction, db=session):
    loan, row, data, key, _, state = await guest_context(db, body.session, "session")
    require(loan.lifecycle_status not in GUARANTEE_STAGES, "Participation closed")
    require(body.key == key and state["version"] == body.version, "Verify this invitation again")
    state.pop("session")
    return await participant_response(db, loan, row, data, body)
