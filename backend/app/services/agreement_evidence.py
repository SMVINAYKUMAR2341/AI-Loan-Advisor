"""Allowlisted verified originals, embedded intact in the two-party loan agreement."""
from app.services.upload_documents import read_evidence
from uuid import UUID

from sqlalchemy import select

from app import models
from app.agreements import sha256_hex
from app.core.crypto import open_document
from app.services.underwriting import Case, Evidence, read, require, verified


def evidence_plan(case, extended):
    """Only current, reviewed groups. Never export superseded files or internal records."""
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
                    person.get("signed") and person.get("share_agreement") and person.get("signature_png"),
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


async def originals(db, application_id, case, extended=True):
    if case is None:
        return []
    documents, marks = evidence_plan(case, extended)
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


async def frozen_files(db, agreement):
    if agreement.agreement_version not in ("v4.0", "v4.1", "v4.2", "v4.3"):
        return []
    row = await db.get(Case, agreement.application_id)
    files = await originals(db, agreement.application_id, read(row) if row else None, agreement.agreement_version == "v4.3")
    summary = agreement.agreement_summary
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
