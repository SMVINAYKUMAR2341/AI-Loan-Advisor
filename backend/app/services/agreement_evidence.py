"""Allowlisted verified originals, embedded intact in the two-party loan agreement."""
from app.services.upload_documents import read_evidence
from uuid import UUID

from sqlalchemy import select

from app import models
from app.agreements import sha256_hex
from app.core.crypto import open_document
from app.services.underwriting import Case, Evidence, read, require, verified


def evidence_plan(case, extended, *, historical=False):
    """Only current, reviewed groups. Never export superseded files or internal records."""
    if extended and not historical:
        from app.services.underwriting import require_disclosures
        require_disclosures(case)
    slots = case["files"]
    documents = []
    marks = []
    custody = case.get("custody") or {}
    def add(key, name, label):
        require(slots.get(key), "A verified original is unavailable")
        documents.append((UUID(slots[key]), name, label))

    def check_group(key):
        review = case["reviews"].get(key, {})
        suffixes = ("-income",) if key in case["roles"] else ("-extra-1","-extra-2","-extra-3")
        group = {key+s:slots[key+s] for s in ("", *suffixes) if key+s in slots}
        require(all(verified(case,k) for k in group) and
                (review.get("files") == group or ("files" not in review and len(group)==1)),
                "Recheck verified documents before issuing the agreement")

    require(verified(case, "purpose"), "Verify the loan purpose")
    add("purpose", "loan-purpose", case["document"])
    roles = {"co-applicant": "Co-applicant", "guarantor": "Guarantor"}
    for i,key in enumerate(sorted(case["assets"]), 1):
        require(verified(case, key), "Verify the security documents")
        prefix = f"collateral-{i:02}"
        add(key, prefix, case["assets"][key]["kind"] + " / " + key)
        if not extended:
            continue
        check_group(key)
        roles[key+"-owner"] = f"Owner {i:02}"
        add(key+"-valuation", prefix+"-valuation", "Valuation report")
        for j in range(1,4):
            suffix = f"-extra-{j}"
            if key+suffix in slots:
                add(key+suffix, prefix+suffix, "Supporting collateral document")
        if key in custody.get("inspections", {}):
            for suffix in ("-assay","-inspection"):
                if key+suffix in slots:
                    add(key+suffix, prefix+suffix, "Branch inspection evidence")
        items = sorted(custody.get("items", {}).items())
        for j,(item_id,item) in enumerate(items,1):
            if item["asset"] == key and item.get("received") and item_id+"-receipt" in slots:
                add(item_id+"-receipt", prefix+f"-receipt-{j}", "Signed branch receipt")
    if extended:
        for key,person in sorted(case["roles"].items()):
            require(key in roles and verified(case,key) and person.get("accepted") and
                    person.get("signed") and person.get("share_agreement") is True and person.get("signature_png")
                    and not person.get("declined") and not person.get("sharing_declined"),
                    "Each participant must independently sign and consent to sharing before agreement issue.")
            check_group(key)
            label = roles[key]
            prefix = label.lower().replace(" ", "-")
            add(key, prefix+"-identity", label+" identity")
            if key+"-income" in slots:
                add(key+"-income", prefix+"-income", label+" income proof")
            # Hash the mark in the frozen register, draw it only in the signed record.
            from app.agreements import validate_signature_png
            marks.append(("Signature / "+label, person["signed"], "inline/signature",
                          validate_signature_png(person["signature_png"])))
    return documents, marks


async def originals(db, application_id, case, extended=True, *, historical=False):
    if case is None:
        return []
    documents, marks = evidence_plan(case, extended, historical=historical)
    rows = await db.scalars(select(Evidence).where(
        Evidence.application_id == application_id, Evidence.id.in_([ref for ref,_,_ in documents])))
    by_id = {row.id: row for row in rows}
    files = []
    for ref,name,label in documents:
        doc = by_id.get(ref)
        require(doc, "A verified original is unavailable")
        raw = await read_evidence(doc)
        if raw.startswith(b"%PDF-"):
            ext, mime = "pdf", "application/pdf"
        elif raw.startswith(b"\xff\xd8\xff"):
            ext, mime = "jpg", "image/jpeg"
        else:
            require(raw.startswith(b"\x89PNG\r\n\x1a\n"), "Unexpected evidence format")
            ext, mime = "png", "image/png"
        files.append((name + "." + ext, label, mime, raw))
    return files + marks


def manifest(files):
    pages = []
    for i in range(0, len(files), 4):
        rows = [f"{name}   /   {label}\n{len(raw):,} bytes   /   SHA-256\n{sha256_hex(raw)}"
                for name, label, _, raw in files[i:i+4]]
        pages.append("Verified attachments " + str(i//4+1) + "\n\n" + "\n\n".join(rows).replace("\n\n", "\n")
                     + "\n\nOpen the Attachments panel in a compatible PDF reader to save the original files. "
                     "The attachment names are assigned by the portal. The hashes cover the original uploaded bytes.")
    return "\f".join(pages)


def bind(text, files):
    if not files:
        return text
    pages = text.split("\f")
    pages[2] += f" See embedded file {files[0][0]}."
    count = sum(name.startswith("collateral-") for name, *_ in files)
    if count:
        pages[10] += f" The attachment register lists {count} verified collateral file(s)."
        pages[11] += " Embedded copies are separate from physical custody receipts."
    pages[19] += " I have reviewed the verified originals listed in the attachment register."
    pages[20] += " Both signers acknowledge the verified files in the attachment register."
    return "\f".join(pages) + "\f" + manifest(files)


def borrower_section(user, loan, bank, case):
    def clean(val):
        return " ".join(str(val).split()) if val is not None else ""
    address = ", ".join(filter(None, [user.address_line1, user.address_line2, user.city,
                                      user.state, user.pincode]))
    fields = [
        ("Customer ID", user.customer_id), ("Full name", user.full_name),
        ("Date of birth", user.date_of_birth), ("Gender", user.gender),
        ("Mobile", user.mobile_number), ("Email", user.email), ("Address", address),
        ("PAN ending", user.pan_number[-4:] if user.pan_number else None),
        ("Aadhaar ending", user.aadhaar_last4),
    ]
    if bank:
        fields.extend([("Account holder", bank.account_holder_name), ("Bank", bank.bank_name),
                       ("Account", bank.account_number_masked), ("IFSC", bank.ifsc_code),
                       ("Account type", bank.account_type)])
    def section(title, pairs):
        body = "\n".join(f"{clean(k)}: {clean(v)}" for k,v in pairs if clean(v))
        return "\f" + title + "\n\n" + body + "\n\nCheck these details before signing."
    details = [("Loan purpose", loan.loan_purpose)]
    for key in ("age", "employment_status", "education_level", "experience", "job_tenure",
                "marital_status", "number_of_dependents", "home_ownership_status", "monthly_income",
                "monthly_debt_payments", "cibil_score", "previous_loan_defaults"):
        details.append((key.replace("_"," ").capitalize(), (loan.features_json or {}).get(key, getattr(loan,key,None))))
    details.extend((case or {}).get("details", {}).items())
    return section("Borrower profile", fields) + section("Application details", details)


async def borrower_files(db, ident, owner, *, draft=False):
    from app.services.upload_documents import read_kyc
    from app.utils.storage import borrower_upload_key
    docs = await db.scalars(select(models.KYCDocument).where(
        models.KYCDocument.application_id == ident, models.KYCDocument.user_id == owner
    ).order_by(models.KYCDocument.uploaded_at.desc(), models.KYCDocument.id.desc()))
    files, seen = [], set()
    for doc in docs:
        kind = doc.document_type.upper()
        if kind in seen or "AADHAAR" in kind:
            continue
        seen.add(kind)
        if doc.verification_status != "VERIFIED" and not (draft and doc.verification_status == "PENDING"):
            continue
        path = borrower_upload_key(doc.file_path, owner)
        if not path:
            continue
        raw = await read_kyc(path)
        for magic, ext, mime in [(b"%PDF-", "pdf", "application/pdf"), (b"\xff\xd8\xff","jpg","image/jpeg"),
                                  (b"\x89PNG\r\n\x1a\n","png","image/png")]:
            if raw.startswith(magic):
                files.append((f"KYC-{kind}.{ext}", kind.replace("_"," "), mime, raw))
                break
        else:
            require(False, "Unsupported identity document")
    return files


async def frozen_files(db, agreement):
    if agreement.agreement_version not in ("v4.0", "v4.1", "v4.2", "v4.3"):
        return []
    row = await db.get(Case, agreement.application_id)
    case = read(row) if row else None
    historical = bool(case and "issued_participants" not in case and not case.get("disclosure_required")
                      and agreement.consent_given and agreement.status == "SIGNED")
    files = await originals(db, agreement.application_id, case, agreement.agreement_version == "v4.3",
                            historical=historical)
    summary = agreement.agreement_summary
    if "\fBorrower profile\n\n" in summary:
        files += await borrower_files(db, agreement.application_id, agreement.user_id)
    prefix = "\fVerified attachments "
    require((not files and prefix not in summary) or
            (files and summary.partition(prefix)[2] == manifest(files).removeprefix("Verified attachments ")),
            "Evidence changed after agreement issue. Do not sign this version.")
    return files


async def final_copy(db, agreement_id):
    row = await db.get(models.CountersignedAgreement, agreement_id)
    if row:
        data = open_document(row.pdf_bytes)
        require(sha256_hex(data) == row.pdf_sha256, "Countersigned agreement integrity check failed")
        return data, row.pdf_sha256
    return None
