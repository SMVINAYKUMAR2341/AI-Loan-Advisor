"""Officer decisions bind one encrypted account revision to one application proof."""
from hashlib import sha256
from uuid import UUID

from pydantic import BaseModel, Field, StrictBool
from sqlalchemy import select

from app import models
from app.core import crypto
from app.kyc.bank import verify_bank_deterministic


class BankDecision(BaseModel):
    ownership_confirmed: StrictBool = False
    approved: StrictBool
    account_number: str = Field('', repr=False, max_length=18)
    bank_details_id: UUID
    bank_revision: str
    proof_document_id: UUID
    reason: str = Field("", max_length=500)


def revision(bank):
    fields = (bank.id, bank.application_id, bank.user_id, bank.account_number_encrypted,
              bank.ifsc_code, bank.account_holder_name, bank.bank_name, bank.account_type)
    return sha256(repr(fields).encode()).hexdigest()[:32]


async def bank_state(db, bank):
    if bank is None:
        return {}
    rev = revision(bank)
    docs = (await db.scalars(select(models.KYCDocument).where(
        models.KYCDocument.application_id == bank.application_id,
        models.KYCDocument.user_id == bank.user_id,
        models.KYCDocument.document_type.in_((
            "BANK_PROOF_CANCELLED_CHEQUE", "CANCELLED_CHEQUE",
            "ADDRESS_PROOF_BANK_STATEMENT", "BANK_STATEMENT")),
    ).order_by(models.KYCDocument.uploaded_at.desc(), models.KYCDocument.id.desc()))).all()
    latest = {}
    for doc in docs:
        kind = "CANCELLED_CHEQUE" if doc.document_type.endswith("CHEQUE") else "BANK_STATEMENT"
        latest.setdefault(kind, doc)
    proofs = {k: d for k, d in latest.items()
              if d.verification_status in ("PENDING", "VERIFIED") and d.file_path and d.file_size}
    kind = next((k for k in ("CANCELLED_CHEQUE", "BANK_STATEMENT") if k in proofs), None)
    proof_id = str(proofs[kind].id) if kind else None
    status = "REENTRY_REQUIRED"
    profile_name = None
    review_name = False
    if bank.verification_method == "DOCUMENT_REJECTED":
        status = "REJECTED"
    elif not bank.requires_reentry and crypto.is_encrypted_token(bank.account_number_encrypted):
        user = await db.scalar(select(models.User).join(
            models.LoanApplication, models.LoanApplication.user_id == models.User.id
        ).where(models.LoanApplication.id == bank.application_id, models.User.id == bank.user_id))
        acct = crypto.decrypt_text(bank.account_number_encrypted)
        checks = verify_bank_deterministic(
            application_id=str(bank.application_id), account_number=acct,
            ifsc_code=bank.ifsc_code, account_holder_name=bank.account_holder_name,
            profile_name=user.full_name if user else None)
        profile_name = user.full_name if user else None
        review_name = checks.get("name_review_required", False)
        if review_name:
            rev = sha256(f"{rev}:ownership:{profile_name}".encode()).hexdigest()[:32]
        if checks["preliminary_passed"] and crypto.mask_account_number(acct) == bank.account_number_masked:
            # Legacy deterministic checks allow reuse, never officer verification.
            if bank.verification_method in ("DETERMINISTIC", "PRELIMINARY", "OFFICER_DOCUMENT"):
                status = "PRELIMINARY"
            if (bank.verification_method == "OFFICER_DOCUMENT" and bank.is_verified
                    and bank.verified_at and proof_id and bank.verification_ref == f"{rev}:{proof_id}"):
                status = "VERIFIED"
    return dict(id=str(bank.id), bank_revision=rev, verification_status=status,
                name_review_required=review_name, profile_name=profile_name,
                requires_reentry=status in ("REENTRY_REQUIRED", "REJECTED"),
                is_verified=status == "VERIFIED", proof_type=kind, proof_document_id=proof_id)


async def bank_verified(db, bank):
    return bool((await bank_state(db, bank)).get("is_verified"))


async def admin_bank(db, application_id):
    bank = await db.scalar(select(models.BankAccountDetails).where(
        models.BankAccountDetails.application_id == application_id))
    if bank:
        return {**await bank_state(db, bank), "account_holder_name": bank.account_holder_name,
                "bank_name": bank.bank_name, "account_number_masked": bank.account_number_masked,
                "ifsc_code": bank.ifsc_code, "account_type": bank.account_type}
