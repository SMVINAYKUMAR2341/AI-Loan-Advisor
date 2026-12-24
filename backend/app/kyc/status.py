"""Shared KYC verification roll-up and completion eligibility helpers."""

from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from app import models
from app import lifecycle
from app.core.settings import get_settings


def _missing_required_doc_types(documents: list[models.KYCDocument], required_codes: tuple[str, ...]) -> list[str]:
    """Return required document types that do not yet have a VERIFIED document."""
    return [
        code for code in required_codes
        if not lifecycle.required_documents_state(documents, (code,))[1]
    ]


async def recompute_kyc_status(
    db: AsyncSession,
    application_id,
    kyc_tracking: Optional[models.KYCStatusTracking] = None,
) -> dict[str, Any]:
    """Recompute KYC step 1 and disbursement readiness from stored documents, bank, and agreement."""
    settings = get_settings()
    required_codes = tuple(settings.kyc_required_documents)
    # Sessions disable autoflush; include pending uploads and deletions in the roll-up.
    await db.flush()

    documents = (
        await db.execute(
            select(models.KYCDocument).where(models.KYCDocument.application_id == application_id)
        )
    ).scalars().all()
    bank = (
        await db.execute(
            select(models.BankAccountDetails).where(models.BankAccountDetails.application_id == application_id)
        )
    ).scalars().first()
    agreement = (
        await db.execute(
            select(models.LoanAgreement).where(models.LoanAgreement.application_id == application_id)
        )
    ).scalars().first()

    if kyc_tracking is None:
        kyc_tracking = (
            await db.execute(
                select(models.KYCStatusTracking).where(models.KYCStatusTracking.application_id == application_id)
            )
        ).scalars().first()

    verified_count = sum(1 for d in documents if (d.verification_status or "").upper() == "VERIFIED")
    all_required_current, all_required_verified = lifecycle.required_documents_state(
        documents,
        required_codes,
    )
    missing_docs = _missing_required_doc_types(documents, required_codes)
    from app.kyc.bank_review import bank_verified
    bank_ok = await bank_verified(db, bank)
    agreement_ok = bool(agreement and (agreement.status or "").upper() == "SIGNED")

    missing: list[str] = []
    if missing_docs:
        missing.append(f"Documents pending admin verification: {', '.join(missing_docs)}")
    if not bank_ok:
        missing.append("Bank details require re-entry or verification" if bank else "Bank details not submitted")
    if not agreement_ok:
        missing.append("Loan agreement not signed")

    if agreement_ok:
        from app.services.instruments import blockers
        missing.extend(await blockers(db, agreement, bank))
    all_complete = all_required_verified and bank_ok and agreement_ok and not missing

    if kyc_tracking is not None:
        kyc_tracking.step_1_docs_required = len(required_codes)
        kyc_tracking.step_1_docs_uploaded = len(documents)
        kyc_tracking.step_1_docs_verified = verified_count
        kyc_tracking.step_2_bank_details = "COMPLETED" if bank_ok else ("IN_PROGRESS" if bank else "NOT_STARTED")
        kyc_tracking.step_3_agreement = "COMPLETED" if agreement_ok else ("IN_PROGRESS" if agreement else "NOT_STARTED")
        if all_required_verified:
            kyc_tracking.step_1_documents = "COMPLETED"
        elif documents:
            kyc_tracking.step_1_documents = "IN_PROGRESS"
        else:
            kyc_tracking.step_1_documents = "NOT_STARTED"

        if all_complete:
            kyc_tracking.overall_status = "COMPLETED"
            kyc_tracking.can_proceed_to_disbursement = True
            if kyc_tracking.completed_at is None:
                kyc_tracking.completed_at = datetime.now(timezone.utc)
        else:
            kyc_tracking.can_proceed_to_disbursement = False
            kyc_tracking.completed_at = None
            if kyc_tracking.overall_status == "COMPLETED" or (documents and kyc_tracking.overall_status == "NOT_STARTED"):
                kyc_tracking.overall_status = "IN_PROGRESS"

    return {
        "required_document_types": list(required_codes),
        "missing_document_types": [
            code for code in required_codes
            if not lifecycle.required_documents_state(documents, (code,))[0]
        ],
        "documents_current": all_required_current,
        "verified_count": verified_count,
        "all_verified": all_required_verified,
        "all_complete": all_complete,
        "missing": missing,
        "kyc_tracking": kyc_tracking,
    }
