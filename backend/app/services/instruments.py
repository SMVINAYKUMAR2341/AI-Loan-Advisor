"""Server-owned instrument terms, signed files and pre-disbursement controls."""
import base64
from datetime import date
import json
from uuid import UUID

from sqlalchemy import select

from app import models
from app.agreements import sha256_hex
from app.core.crypto import encrypt_text, decrypt_text, open_document
from app.disbursement import agreement_terms, build_emi_schedule
from app.services.underwriting import require

TITLES = {"note": "Demand promissory note", "standing": "Standing instruction",
          "debit": "Single debit mandate", "guarantee": "Guarantor agreement"}


def read(row):
    return json.loads(decrypt_text(row.payload)) if row else None


def encode(plan):
    return encrypt_text(json.dumps(plan, allow_nan=False))


def bank_fingerprint(bank):
    if not bank or not bank.is_verified or bank.requires_reentry:
        return None
    return sha256_hex(json.dumps([str(bank.id), bank.account_number_encrypted,
                                  bank.account_holder_name, bank.bank_name, bank.ifsc_code]).encode())


def guest_signer(agreement, person):
    phone = person.get("_access", {}).get("phone")
    require(person.get("guest") and phone and person.get("signed_snapshot")
            and person.get("accepted") and person.get("signed") and not person.get("declined")
            and not person.get("sharing_declined"), "Guest guarantor consent required")
    return "guest:" + sha256_hex(json.dumps(
        [str(agreement.id), "guarantor", phone, person["signed_snapshot"]]).encode())


def draft_pdf(agreement, entry):
    from app.services.loan_documents import Folio
    pdf = Folio("Independent instrument", agreement.id, "Unsigned draft")
    pdf.start(f"Separate execution   /   Revision {entry['revision']}", entry["title"])
    pdf.paragraph(entry["name"], 12)
    pdf.table([("Capacity", entry["role"]), ("Application", str(agreement.application_id))])
    pdf.paragraph(entry["terms"], 10.5)
    pdf.heading("Terms fingerprint   /   SHA-256")
    pdf.paragraph(entry["digest"], 9)
    pdf.signature(None, "", entry["role"].upper())
    pdf.check()
    return bytes(pdf.output())


def make_plan(a, bank, customer, person, selected, officer, reference, stamp, master_sha):
    kinds = set(selected)
    if person:
        kinds.add("guarantee")
    account = bank_fingerprint(bank)
    require(not kinds.intersection({"debit", "standing"}) or account, "Verify the repayment account first")
    rows = build_emi_schedule(agreement_terms(a), date(2000, 1, 1))
    start = 1 if "debit" in kinds else 0
    require("standing" not in kinds or len(rows) > start, "No remaining instalments for a standing instruction")
    name = " ".join(f"{customer.first_name or ''} {customer.last_name or ''}".split()) or customer.email
    lender = "LoanAdvisor Financial Services"
    amount = f"INR {a.loan_amount:,.2f}"
    rate = f"{a.interest_rate:g}% per annum"
    account_ref = (f"{bank.bank_name}, account {bank.account_number_masked}, IFSC {bank.ifsc_code}"
                   if account else "")
    entries = {}
    for kind in TITLES:
        if kind not in kinds:
            continue
        if kind == "note":
            terms = (f"On demand I promise to pay {lender} {amount} with interest at {rate} under the linked "
                     "facility. All payments already received against this debt must be credited. This note "
                     "does not create a second loan. Present any required original for separate branch review.")
        elif kind == "standing":
            limit = max(r.emi for r in rows[start:])
            terms = (f"I instruct my bank to pay {lender} from {account_ref} on the monthly due dates "
                     f"for instalments {start+1} through {len(rows)} only. Use the scheduled EMI, capped at "
                     f"INR {limit:,.2f} per payment, including the adjusted final amount. Stop on closure or "
                     "confirmed cancellation. No duplicate debit is authorised. Bank activation is separate.")
        elif kind == "debit":
            terms = (f"I authorise a single payment of INR {rows[0].emi:,.2f} to {lender} from {account_ref} "
                     "for instalment 1 only, on its scheduled due date one month after payout. This authority "
                     "expires after that date or earlier settlement. No repeat debit or other charges are authorised.")
        else:
            signer = guest_signer(a, person) if person.get("guest") else person.get("user")
            require(signer and person.get("accepted") and person.get("name"),
                    "Confirm the assigned guarantor before issuing documents")
            require(signer != str(customer.id), "A borrower cannot guarantee their own loan")
            terms = (f"I guarantee the debt of {name} to {lender}. On default and written demand, I will pay "
                     f"the unpaid principal up to {amount} plus outstanding contractual interest at {rate}. "
                     f"The scheduled term is {a.tenure_months} months. This guarantee ends on settlement of "
                     "the covered debt. It grants no collateral pledge or debit authority.")
        entry = dict(title=TITLES[kind], kind=kind, terms=terms,
                     role="Guarantor" if kind == "guarantee" else "Borrower",
                     name=person["name"] if kind == "guarantee" else name,
                     signer=signer if kind == "guarantee" else str(customer.id),
                     revision=1, status="Awaiting signature", history=[])
        if kind in ("standing", "debit"):
            entry["account"] = account
        entry["digest"] = sha256_hex(json.dumps([str(a.id), master_sha, entry], sort_keys=True).encode())
        entries[kind] = entry
    return dict(agreement=str(a.id), master_sha=master_sha, reference=reference, issued_at=stamp,
                officer=str(officer.id), entries=entries)


async def file_bytes(db, agreement, entry):
    # Registered artifacts require a users FK. Guest artifacts live in the encrypted
    # manifest, bound to the agreement, guest identity and revision.
    if entry["signer"].startswith("guest:"):
        artifact = entry.get("artifact") or {}
        require(entry["kind"] == "guarantee" and artifact.get("agreement") == str(agreement.id)
                and artifact.get("signer") == entry["signer"] and artifact.get("revision") == entry["revision"],
                "Guest guarantee unavailable")
        data = base64.b64decode(artifact["pdf"], validate=True)
        require(sha256_hex(data) == entry["sha256"], "Signed file integrity check failed")
        return data
    artifact = await db.get(models.InstrumentArtifact, UUID(entry["artifact"]))
    require(artifact and artifact.agreement_id == agreement.id and artifact.kind == entry["kind"]
            and artifact.revision == entry["revision"] and str(artifact.signer_id) == entry["signer"],
            "Signed file unavailable")
    data = base64.b64decode(decrypt_text(artifact.payload), validate=True)
    require(sha256_hex(data) == artifact.pdf_sha256 == entry["sha256"], "Signed file integrity check failed")
    return data


async def master_digest(db, agreement):
    artifact = await db.scalar(select(models.AgreementArtifact).where(
        models.AgreementArtifact.agreement_id == agreement.id))
    require(artifact and artifact.pdf_sha256 == sha256_hex(open_document(artifact.pdf_bytes)), "Check the signed loan agreement")
    return artifact.pdf_sha256


async def blockers(db, agreement, bank, verify_files=False):
    if getattr(agreement, "agreement_version", None) not in ("v4.0", "v4.1", "v4.2", "v4.3"):
        return []
    from app.kyc.bank_review import bank_verified
    if not await bank_verified(db, bank):
        return ["Officer verification of bank proof required"]
    plan = read(await db.get(models.InstrumentPlan, agreement.id))
    if not plan:
        return ["Officer must confirm the separate document requirements"]
    require(plan["agreement"] == str(agreement.id), "Wrong document manifest")
    final = await db.get(models.CountersignedAgreement, agreement.id)
    if not final or final.borrower_sha256 != plan["master_sha"]:
        return ["Lender signature required"]
    if verify_files:
        from app.services.agreement_evidence import final_copy
        await final_copy(db, agreement.id)
        require(plan["master_sha"] == await master_digest(db, agreement), "Signed agreement changed")
    pending = []
    for entry in plan["entries"].values():
        if entry["status"] != "Verified":
            pending.append(entry["title"] + " - " + entry["status"])
        elif "account" in entry and entry["account"] != bank_fingerprint(bank):
            pending.append("Repayment account changed since signature")
        elif verify_files:
            await file_bytes(db, agreement, entry)
    return pending
