"""Borrower document centre and officer branch work queue."""

from uuid import UUID

from app.services.assessment_view import current_prediction
from app import lifecycle, models
from app.api.routes.underwriting import (
    check,
    customer,
    evidence,
    load,
    notify,
    officer,
    private,
    save,
    session,
    view,
)
from app.services.upload_documents import read_evidence, read_kyc
from app.services import custody as cu
from app.services.underwriting import Case, Evidence, Record, read, require
from app.utils.storage import borrower_upload_key
from fastapi import APIRouter, Depends, HTTPException, Response
from fpdf import FPDF
from sqlalchemy import select

router = APIRouter(dependencies=[Depends(private)])


async def branches(db):
    rows = await db.scalars(select(cu.Branch).order_by(cu.Branch.code))
    return [cu.BranchInput.model_validate(x, from_attributes=True).model_dump(mode="json") for x in rows]


@router.get("/admin/custody")
async def queue(admin=officer, db=session):
    from app.services.review_scope import in_queue
    rows = await db.execute(
        select(models.LoanApplication, Case)
        .join(Case, Case.application_id == models.LoanApplication.id)
        .where(
            in_queue(), models.LoanApplication.lifecycle_status.in_(
                lifecycle.APPROVED_STAGES + lifecycle.DISBURSED_STAGES + (lifecycle.DOCUMENTS_REQUIRED,)
            )
        )
    )
    entries = []
    for loan, row in rows:
        d = read(row)
        if not d.get("custody_version") or d.get("released"):
            continue
        c = cu.ledger(d)
        if not d["assets"] and not any(not x.get("checked") for x in c.get("originals", {}).values()):
            continue
        entries.append(
            {
                "id": loan.id,
                "stage": loan.lifecycle_status,
                "tracking": cu.tracking(loan, d),
                "visit": c["visits"][-1] if c["visits"] else None,
                "incidents": sum(bool(x.get("incident_open")) for x in c["items"].values()),
            }
        )
    entries.sort(key=lambda r: min((x["days"] for x in r["tracking"] if not x["completed"]), default=99999))
    return {"branches": await branches(db), "entries": entries}


@router.put("/admin/custody/branches")
async def configure(body: cu.BranchInput, admin=officer, db=session):
    await db.merge(cu.Branch(**body.model_dump(mode="json")))
    await db.commit()
    return await branches(db)


@router.get("/admin/custody/branches")
async def sites(admin=officer, db=session):
    return await branches(db)


async def mutate(db, ident, body, operator, staff):
    loan, row, d = await load(db, ident, None if staff else operator, True)
    if staff:
        from app.services.review_scope import require_submitted
        require_submitted(loan)
    require(d.get("custody_version"), "Legacy case requires manual reconciliation")
    check(row, body)
    key = await cu.apply(db, loan, d, body, staff, operator.id, evidence)
    save(db, row, d, operator.id, body.action, key)
    if staff:
        message = f"{body.action} recorded. Open My Loans for your branch and custody details."
        if body.action == "Delay":
            message = "Return delay: " + body.note
        notify(db, loan, loan.user_id, message)
    from app.services.hybrid import evaluate
    if await evaluate(db, loan):
        d = read(row)
    result = view(loan, row, d, staff)
    await db.commit()
    return result


@router.post("/admin/custody/{ident}")
async def staff_action(ident: UUID, body: cu.Move, admin=officer, db=session):
    return await mutate(db, ident, body, admin, True)


@router.post("/custody/{ident}")
async def borrower_action(ident: UUID, body: cu.Move, user=customer, db=session):
    return await mutate(db, ident, body, user, False)


async def owned(db, ident, user):
    loan = await db.scalar(
        select(models.LoanApplication).where(
            models.LoanApplication.id == ident, models.LoanApplication.user_id == user.id
        )
    )
    if not loan:
        raise HTTPException(404, "Loan unavailable")
    return loan


async def rows(db, model, ident):
    return (await db.scalars(select(model).where(model.application_id == ident))).all()


def fields(obj, keys):
    return {k: getattr(obj, k, None) for k in keys.split()}


def safe_file(doc, user):
    return borrower_upload_key(doc.file_path, user.id)


def submitted(loan):
    keys = "gender age employment_status education_level experience job_tenure monthly_income monthly_debt_payments loan_amount loan_duration loan_purpose marital_status number_of_dependents home_ownership_status property_area cibil_score previous_loan_defaults joint_requested"
    features = loan.features_json or {}
    return {k: features.get(k, getattr(loan, k, None)) for k in keys.split()}


async def attachments(db, ident):
    history = await db.scalars(
        select(Record).where(Record.application_id == ident).order_by(Record.version)
    )
    files = {}
    for row in history:
        d = read(row)
        for key, value in d["files"].items():
            if value in files:
                continue
            asset = d["assets"].get(key)
            issued = d.get("custody", {}).get("issued", {}).get(key)
            if asset:
                label = asset["kind"] + " · " + asset["description"]
            elif key in ("purpose", "registration"):
                label = d["document"] if key == "purpose" else "Vehicle registration and insurance"
            elif issued:
                label = issued["label"]
            elif "-extra-" in key and key.partition("-extra-")[0] in d["assets"]:
                label = "Additional collateral evidence"
            elif key.endswith("-receipt"):
                label = "Signed custody receipt"
            elif key.endswith("-inspection"):
                label = "Branch inspection report"
            elif key.endswith("-assay"):
                label = "Assay certificate"
            else:
                continue
            files[value] = {
                "id": value,
                "key": key,
                "label": label,
                "revision": row.version,
                "at": d["history"][-1]["at"],
            }
    return files


@router.get("/my-loans/{ident}")
async def dossier(ident: UUID, user=customer, db=session):
    loan = await owned(db, ident, user)
    case = await db.get(Case, ident)
    data = read(case) if case else {}
    docs = []
    for doc in await rows(db, models.KYCDocument, ident):
        if doc.user_id != user.id:
            continue
        docs.append(
            dict(
                **fields(
                    doc,
                    "id document_type file_name uploaded_at verification_status verification_notes verified_at",
                ),
                available=bool(safe_file(doc, user)) and "AADHAAR" not in doc.document_type.upper(),
            )
        )
    files = await attachments(db, ident) if case else {}
    for uid, info in files.items():
        info["current"] = data["files"].get(info["key"]) == uid
    bank = await db.scalar(
        select(models.BankAccountDetails).where(models.BankAccountDetails.application_id == ident)
    )
    agreement = await db.scalar(
        select(models.LoanAgreement).where(models.LoanAgreement.application_id == ident)
    )
    payments = await rows(db, models.Repayment, ident)
    return {
        "id": ident,
        "created": loan.created_at,
        "form": submitted(loan),
        "original": data.get("submitted"),
        "kyc": docs,
        "files": list(files.values()),
        "agreement": fields(agreement, "status signed_at emi_amount total_payable processing_fee")
        if agreement
        else None,
        "bank": fields(
            bank, "bank_name account_holder_name account_number_masked ifsc_code account_type is_verified"
        )
        if bank
        else None,
        "payouts": [
            fields(x, "amount utr status processed_at") for x in await rows(db, models.Disbursement, ident)
        ],
        "repayments": [
            fields(
                x,
                "emi_number due_date emi_amount principal_component interest_component outstanding_principal payment_status payment_date payment_amount payment_reference",
            )
            for x in sorted(payments, key=lambda x: x.emi_number)
        ],
        "branches": [x for x in await branches(db) if x["active"]],
        "case": view(loan, case, data) if case else None,
    }


def binary(raw, name):
    for magic, ext, mime in [
        (b"%PDF-", "pdf", "application/pdf"),
        (b"\x89PNG\r\n\x1a\n", "png", "image/png"),
        (b"\xff\xd8\xff", "jpg", "image/jpeg"),
    ]:
        if raw.startswith(magic):
            return Response(
                raw,
                media_type=mime,
                headers={
                    "Cache-Control": "private, no-store",
                    "X-Content-Type-Options": "nosniff",
                    "Content-Disposition": f'attachment; filename="{name}.{ext}"',
                },
            )
    raise HTTPException(415, "Unsupported attachment")


@router.get("/my-loans/{ident}/files/{file_id}")
async def attachment(ident: UUID, file_id: UUID, user=customer, db=session):
    await owned(db, ident, user)
    doc = await db.scalar(
        select(models.KYCDocument).where(
            models.KYCDocument.id == file_id,
            models.KYCDocument.user_id == user.id,
            models.KYCDocument.application_id == ident,
        )
    )
    if doc and "AADHAAR" not in doc.document_type.upper():
        path = safe_file(doc, user)
        if path:
            return binary(await read_kyc(path), str(file_id))
    if str(file_id) in await attachments(db, ident):
        record = await db.scalar(
            select(Evidence).where(Evidence.id == file_id, Evidence.application_id == ident)
        )
        if record:
            return binary(await read_evidence(record), str(file_id))
    raise HTTPException(404, "Document unavailable")


@router.get("/my-loans/{ident}/agreement-draft")
async def agreement_draft(ident: UUID, user=customer, db=session):
    """Borrower-only preview. Never issue an agreement or advance the loan."""
    from decimal import Decimal
    from types import SimpleNamespace
    from datetime import datetime, timezone
    from app.disbursement import formula_emi, money
    from app.term_packet import current_packet
    from app.services.agreement_compact import render_async

    loan = await owned(db, ident, user)
    if loan.lifecycle_status == lifecycle.REJECTED or await db.scalar(
        select(models.LoanAgreement.id).where(models.LoanAgreement.application_id == ident)
    ):
        raise HTTPException(409, "Draft unavailable. Check your loan records.")
    row = await db.get(Case, ident)
    prediction = await db.scalar(select(models.LoanPrediction).where(
        models.LoanPrediction.application_id == ident))
    prediction = current_prediction(loan, prediction)
    if not row or not prediction or prediction.interest_rate is None or not loan.loan_duration:
        raise HTTPException(409, "Complete the assessment first.")
    case = read(row)
    amount, months, rate = loan.loan_amount, loan.loan_duration, prediction.interest_rate
    emi = float(formula_emi(money(amount), Decimal(str(rate)), months))
    fee = float(money(money(amount) * Decimal("0.02")))
    security = ", ".join(a["kind"] for a in case["assets"].values()) or "None listed"
    bank = await db.scalar(select(models.BankAccountDetails).where(
        models.BankAccountDetails.application_id == ident, models.BankAccountDetails.user_id == user.id))
    packet, _ = current_packet(user.full_name or user.email, ident, loan.loan_purpose,
                               security, amount, rate, months, emi, fee, case, bank=bank)
    files = []
    def include(name, raw):
        checked = binary(raw, name)
        ext = checked.headers["Content-Disposition"].split(".")[-1].strip('"')
        files.append((name+"."+ext, name, checked.media_type, raw))

    from app.services.agreement_evidence import borrower_section, borrower_files
    files.extend(await borrower_files(db, ident, user.id, draft=True))
    for uid, info in (await attachments(db, ident)).items():
        key = info["key"]
        if case["files"].get(key) != uid or not (
            key in ("purpose", "registration") or key.partition("-extra-")[0] in case["assets"]
        ):
            continue
        record = await db.scalar(select(Evidence).where(
            Evidence.application_id == ident, Evidence.id == UUID(uid)))
        if record:
            include("loan-"+key, await read_evidence(record))
    sections = packet.split(chr(12))
    sections[0] += " Unsigned draft only. Terms and uploads are subject to verification."
    sections.extend(borrower_section(user, loan, bank, case).split(chr(12))[1:])
    for start in range(0, len(files), 6):
        sections.append("Uploaded documents " + str(start//6+1) + "\n\n" +
            "\n".join(f[0] for f in files[start:start+6]) +
            "\n\nOpen the PDF attachments panel to view the originals. Restricted copies are excluded.")
    draft = SimpleNamespace(id=ident, agreement_version="v4.3", created_at=datetime.now(timezone.utc),
        signed_at=None, loan_amount=amount, tenure_months=months, agreement_summary=chr(12).join(sections))
    return binary(await render_async(draft, None, files), "LoanAgreement_DRAFT_"+str(ident))


@router.get("/my-loans/{ident}/print/{kind}")
async def document(ident: UUID, kind: str, key: str = "", user=customer, db=session):
    loan = await owned(db, ident, user)
    row = await db.get(Case, ident)
    d = read(row) if row else {}
    c = cu.ledger(d)
    lines = [("Application", str(ident)), ("Submitted", loan.created_at)]
    if kind == "application":
        lines.extend(submitted(loan).items())
        original = d.get("submitted") or {}
        lines.extend(original.get("details", {}).items())
        for debt in original.get("debts", []):
            lines.extend(debt.items())
        lines.extend((k, original[k]) for k in ("role", "spouse", "secured") if k in original)
        for k, a in d.get("assets", {}).items():
            lines.append(("Asset", k))
            lines.extend(a.items())
    elif kind == "appointment":
        v = cu.visit(c, key)
        require(v, "Appointment unavailable")
        lines.extend(v.items())
        lines.extend(
            ("Bring", label) for label, entry in c.get("originals", {}).items() if not entry.get("checked")
        )
        lines.extend(("Bring", x["label"]) for x in c["items"].values() if not x.get("received"))
    elif kind == "receipt":
        x = cu.public(c)["items"].get(key)
        require(x and x.get("received"), "Receipt unavailable")
        lines.extend(x.items())
        lines.append(
            ("Custody", "Retained at intake" if x["retained"] else "Checked and returned at visit")
        )
    elif kind == "release":
        require(d.get("released"), "Release pending")
        lines.append(("Released", d["released"]["at"]))
        for charge in c["charges"].values():
            lines.extend(charge.items())
        lines.extend((x["label"], x.get("ack", "Checked only")) for x in c["items"].values())
    else:
        raise HTTPException(404, "Unknown document")
    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 16)
    pdf.cell(0, 14, "Loan Advisor | " + kind.title(), new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 10)
    for label, value in lines:
        text = f"{label.replace('_', ' ').lstrip('#').title()}: {value if value is not None else 'Unavailable'}"
        pdf.multi_cell(
            0, 6, text.encode("latin1", "replace").decode("latin1"), new_x="LMARGIN", new_y="NEXT"
        )
    return binary(bytes(pdf.output()), kind)
