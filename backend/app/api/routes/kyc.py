import re
from app.kyc.bank_review import bank_state, bank_verified

from app.kyc.content import validate_content
from app.services import review_scope
from app.utils.storage import borrower_upload_key
from app.kyc.eligibility import verify_kyc_eligibility
from app import lifecycle
from app.core.errors import APIException
from app.core.settings import BACKEND_DIR
from app.schemas.requests import StatementAnalysisRequest
from app.services.audit import log_audit
from app.services.upload_documents import read_kyc, store_kyc
from datetime import datetime
from datetime import timezone
from fastapi import APIRouter
from fastapi import Body
from fastapi import Depends
from fastapi import File
from fastapi import Form
from fastapi import HTTPException
from fastapi import Request
from fastapi import UploadFile
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool
from sqlalchemy.exc import OperationalError, TimeoutError as PoolTimeout
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy.sql import func
from typing import List
from typing import Optional
from uuid import UUID
from app.core import auth
from app import database
from app import models
from app import schemas


router = APIRouter()


async def _prepare_customer_change(db, application):
    from app.services.underwriting import check_editable
    await check_editable(db, application)
    if review_scope.collecting(application):
        await db.refresh(application, attribute_names=["features_json"])
        review_scope.reopen(application)
    elif lifecycle.decision_for(application.lifecycle_status) != lifecycle.APPROVED:
        raise HTTPException(409, "Application no longer accepts changes")


async def _approved_upload(db, app_uuid, user_id, *, lock=False):
    query = select(models.LoanApplication).where(models.LoanApplication.id == app_uuid)
    if lock:
        query = query.with_for_update()
    result = await db.execute(query)
    application = result.scalars().first()

    if not application or application.user_id != user_id:
        raise HTTPException(status_code=404, detail="Application not found")

    # Check if approved (an approved stage of the lifecycle status)
    pred_query = select(models.LoanPrediction).where(
        models.LoanPrediction.application_id == app_uuid
    )
    pred_result = await db.execute(pred_query)
    prediction = pred_result.scalars().first()

    if not prediction or lifecycle.decision_for(application.lifecycle_status) != lifecycle.APPROVED:
        raise HTTPException(status_code=400, detail="Documents can only be uploaded for approved loans")

    from app.services.underwriting import check_editable
    await check_editable(db, application)
    return application


@router.post("/documents/upload", response_model=schemas.KYCDocumentResponse)
async def upload_document(
    application_id: str = Form(...),
    document_type: str = Form(...),
    document_number: str = Form(None),
    file: UploadFile = File(...),
    current_user: models.User = Depends(auth.get_current_user),
    db: AsyncSession = Depends(database.get_db)
):
    """
    Upload KYC document.
    Accepts PDF, JPG, PNG. Max 5MB.
    Documents can only be uploaded for APPROVED applications.
    """
    from uuid import UUID as PyUUID

    try:
        app_uuid = PyUUID(application_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid application ID")

    user_id = current_user.id
    await _approved_upload(db, app_uuid, user_id)
    await db.rollback()  # release read transaction while decoding, scanning and running OCR
    if not re.fullmatch(r"[A-Z_]{2,50}", document_type):
        raise HTTPException(400, "Invalid document type")
    # Validate document number if provided
    from app.kyc.validator import validate_aadhaar, validate_pan
    if document_type in ["AADHAAR_FRONT", "AADHAAR_BACK"] and document_number:
        if not validate_aadhaar(document_number):
            raise HTTPException(status_code=400, detail="Invalid Aadhaar number")
    elif document_type == "PAN" and document_number:
        if not validate_pan(document_number):
            raise HTTPException(status_code=400, detail="Invalid PAN number")

    # Validate file type
    allowed_types = ["application/pdf", "image/jpeg", "image/png"]
    if file.content_type not in allowed_types:
        raise APIException(status_code=400, detail=f"Invalid file type. Allowed: PDF, JPG, PNG", error_code="INVALID_FILE_TYPE")

    # Validate file size (max 5MB)
    file_content = await file.read(5 * 1024 * 1024 + 1)
    file_size = len(file_content)
    if file_size > 5 * 1024 * 1024:
        raise APIException(status_code=400, detail="File size exceeds 5MB limit", error_code="FILE_SIZE_EXCEEDED")

    await run_in_threadpool(validate_content, file_content, file.content_type)
    try:
        from app.kyc.validator import validate_document_image
        validation_results = {}
        if file.content_type.startswith("image/"):
            validation_results = await run_in_threadpool(validate_document_image, file_content, include_ocr=False)
        if 'error' in validation_results:
            raise APIException(status_code=400, detail="Image validation failed. Check the uploaded file.", error_code="IMAGE_VALIDATION_FAILED")
        if validation_results.get('image_quality', {}).get('status') == 'POOR':
            raise APIException(status_code=400, detail=f"Poor image quality detected. Please upload a clearer image. Quality score: {validation_results['image_quality']['score']:.2f}", error_code="POOR_IMAGE_QUALITY")
    except ImportError:
        validation_results = {'image_quality': {'score': 20, 'status': 'GOOD'}}

    try:
        from app.kyc.ocr import persist_ocr_result, run_ocr
        ocr_data = await run_ocr(file_content, mime_type=file.content_type, document_type=document_type)
        name, key = await store_kyc(user_id, app_uuid, file.content_type, file_content)

        application = await _approved_upload(db, app_uuid, user_id, lock=True)
        doc = models.KYCDocument(
            application_id=app_uuid,
            user_id=user_id,
            document_type=document_type,
            file_name=name,
            file_path=key,
            file_size=file_size,
            mime_type=file.content_type,
            verification_status="PENDING",
            verification_details=validation_results
        )
        db.add(doc)
        await db.flush()  # assigns doc.id for the audit event

        if file.content_type and file.content_type.startswith("image/"):
            text = ocr_data.get("masked_raw_text") or ""
            doc.verification_details = {**validation_results, "ocr": {
                "text": text, "word_count": len(text.split()), "status": ocr_data["status"],
                "confidence": ocr_data.get("confidence")}}
        await persist_ocr_result(db, document_id=doc.id, application_id=app_uuid, ocr_data=ocr_data)

        # Log audit
        await log_audit(
            db, user_id,
            models.AuditAction.DOCUMENT_UPLOADED,
            "kyc_document",
            doc.id,
            "Uploaded KYC document",
            metadata={"file_size": file_size, "document_type": document_type},
            actor_type="customer",
        )
        await lifecycle.sync_kyc(
            db, application, actor_type="customer", actor_id=user_id,
            trigger="document_uploaded", details={"document_id": doc.id},
        )
        from app.kyc.status import recompute_kyc_status
        await recompute_kyc_status(db, application.id)

        await db.commit()
        await db.refresh(doc)
        return schemas.KYCDocumentResponse.model_validate(doc)

    except (HTTPException, OperationalError, PoolTimeout):
        await db.rollback()
        raise
    except Exception:
        await db.rollback()
        raise APIException(status_code=500, detail="Document processing failed. Check upload status before retrying.",
                           error_code="UNEXPECTED_ERROR") from None


@router.get("/documents/{application_id}", response_model=List[schemas.KYCDocumentResponse])
async def get_documents(
    application_id: str,
    current_user: models.User = Depends(auth.get_current_user),
    db: AsyncSession = Depends(database.get_db)
):
    """Get all documents for an application"""
    from uuid import UUID as PyUUID

    try:
        app_uuid = PyUUID(application_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid application ID")

    # Verify access
    app_query = select(models.LoanApplication).where(models.LoanApplication.id == app_uuid)
    app_result = await db.execute(app_query)
    application = app_result.scalars().first()

    if not application:
        raise HTTPException(status_code=404, detail="Application not found")

    # Every users row is a customer; admins use /admin endpoints.
    if application.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Access denied")

    # Get documents
    query = select(models.KYCDocument).where(
        models.KYCDocument.application_id == app_uuid
    ).order_by(models.KYCDocument.uploaded_at.desc())

    result = await db.execute(query)
    documents = result.scalars().all()

    return [schemas.KYCDocumentResponse.model_validate(doc) for doc in documents]


@router.post("/documents/{document_id}/verify", response_model=schemas.KYCDocumentResponse)
async def verify_document(
    document_id: str,
    verification: schemas.KYCVerifyRequest,
    current_admin: models.AdminUser = Depends(auth.require_permission("kyc.review", fresh=True)),
    db: AsyncSession = Depends(database.get_db)
):
    """Officer verification of document (admin token only)"""
    from uuid import UUID as PyUUID

    try:
        doc_uuid = PyUUID(document_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid document ID")

    query = select(models.KYCDocument).where(models.KYCDocument.id == doc_uuid)
    result = await db.execute(query)
    document = result.scalars().first()

    if not document:
        raise HTTPException(status_code=404, detail="Document not found")

    from app.services.underwriting import check_editable
    loan = await db.get(models.LoanApplication, document.application_id, with_for_update=True)
    review_scope.require_submitted(loan)
    await check_editable(db, loan)
    if verification.status == "REJECTED":
        review_scope.reopen(loan)
    document.verification_status = verification.status
    document.verification_notes = verification.notes
    document.verified_by = current_admin.id  # references admin_users.id
    document.verified_at = datetime.now()
    await db.flush()

    from app.kyc.status import recompute_kyc_status
    rollup = await recompute_kyc_status(db, document.application_id)

    action = models.AuditAction.DOCUMENT_VERIFIED if verification.status == "VERIFIED" else models.AuditAction.DOCUMENT_REJECTED
    await log_audit(
        db, current_admin.id,
        action,
        "kyc_document",
        document.id,
        f"{verification.status}: {document.document_type}",
        metadata={"verified_count": rollup["verified_count"]},
        actor_type="admin",
    )
    # KYC_SUBMITTED -> KYC_VERIFIED (and on to the agreement stages), or back to KYC_PENDING on a rejection
    application = await db.get(models.LoanApplication, document.application_id)
    await lifecycle.sync_kyc(
        db, application, actor_type="admin", actor_id=current_admin.id,
        trigger=f"document_{str(verification.status).lower()}", details={"document_id": document.id},
    )

    await db.commit()
    await db.refresh(document)

    return schemas.KYCDocumentResponse.model_validate(document)


def _accepts_submission(loan, case):
    # Existing loans can enter KYC before the customer submits their documents.
    return review_scope.collecting(loan) or (
        bool(case) and not case.get("final") and
        loan.lifecycle_status in (lifecycle.APPROVED, lifecycle.KYC_PENDING,
                                  lifecycle.KYC_SUBMITTED, lifecycle.KYC_VERIFIED)
    )


@router.post("/kyc/{application_id}/submit-review")
async def submit_review(application_id: UUID, current_user=Depends(auth.get_current_user),
                        db: AsyncSession = Depends(database.get_db)):
    from app.services import underwriting
    loan = await db.scalar(select(models.LoanApplication).where(
        models.LoanApplication.id == application_id,
        models.LoanApplication.user_id == current_user.id
    ).with_for_update())
    if not loan:
        raise HTTPException(404, "Application unavailable")
    if review_scope.submitted(loan):
        return {"submitted": True}
    if not underwriting.enabled(loan):
        raise HTTPException(409, "Application unavailable for submission")
    _, case = await underwriting.fetch(db, loan)
    if not _accepts_submission(loan, case):
        raise HTTPException(409, "Application is no longer collecting documents")
    missing = review_scope.missing_materials(case)
    evidence = await lifecycle.load_kyc_evidence(db, loan.id)
    if not evidence.required_current:
        missing.append("Required KYC documents")
    bank = await db.scalar(select(models.BankAccountDetails).where(
        models.BankAccountDetails.application_id == loan.id))
    state = await bank_state(db, bank)
    if state.get("verification_status") not in ("PRELIMINARY", "VERIFIED") or not state.get("proof_document_id"):
        missing.append("Bank details and cancelled cheque or bank statement")
    if missing:
        raise HTTPException(409, "Complete before submitting: " + ", ".join(missing))
    loan.features_json = {**loan.features_json, "review_submitted": True}
    await log_audit(db, current_user.id, "SUBMITTED_FOR_REVIEW", "loan_application", loan.id,
                    "Customer submitted completed application for review", actor_type="customer")
    from app.services.hybrid import evaluate
    await evaluate(db, loan)
    await db.commit()
    return {"submitted": True}


@router.get("/kyc/{application_id}/status")
async def get_kyc_status(
    application_id: str,
    current_user: models.User = Depends(auth.get_current_user),
    db: AsyncSession = Depends(database.get_db)
):
    """
    Get KYC eligibility and progress status.
    Managed applications may collect documents before officer review.
    """
    application, prediction, kyc_tracking = await verify_kyc_eligibility(
        application_id, current_user.id, db, allow_collection=True, allow_disbursed=True
    )

    # Get document count
    doc_query = select(models.KYCDocument).where(
        models.KYCDocument.application_id == application.id
    )
    doc_result = await db.execute(doc_query)
    documents = doc_result.scalars().all()

    uploaded_count = len(documents)
    verified_count = len([d for d in documents if d.verification_status == "VERIFIED"])

    from app.kyc.ocr import mask_fields, load_ocr_map
    ocr_map = await load_ocr_map(db, [d.id for d in documents])
    from app.kyc.status import recompute_kyc_status
    case = None
    rollup = await recompute_kyc_status(db, application.id, kyc_tracking)
    from app.services import underwriting
    if underwriting.enabled(application):
        _, case = await underwriting.fetch(db, application)
        if underwriting.outstanding(application, case):
            kyc_tracking.can_proceed_to_disbursement = False
    review_sent_at = None
    if review_scope.submitted(application):
        event = models.AuditEvent
        review_sent_at = await db.scalar(select(event.occurred_at).where(
            event.entity_id == application.id, event.actor_id == current_user.id,
            event.actor_type == "customer", event.action == "SUBMITTED_FOR_REVIEW"
        ).order_by(event.occurred_at.desc()).limit(1))
    await db.commit()

    return {
        "review_sent_at": review_sent_at,
        "application_id": str(application.id),
        "loan_status": lifecycle.decision_for(application.lifecycle_status),
        "lifecycle_status": application.lifecycle_status,
        "kyc_eligible": True,
        "profile_name": current_user.full_name,
        "collecting": _accepts_submission(application, case),
        "review_submitted": review_scope.submitted(application),
        "review_missing": review_scope.missing_materials(case) if _accepts_submission(application, case) else [],
        # Match the issuance gate in underwriting.ready().
        "offer_required": bool(case and case.get("final") and application.lifecycle_status == lifecycle.KYC_VERIFIED),
        "signing_blockers": underwriting.disclosure_pending(case) if case and case.get("final") else [],
        "offer_version": ((case or {}).get("offer") or {}).get("version"),
        "offer_accepted": ((case or {}).get("offer") or {}).get("status") == "accepted",
        "awaiting_sanction": underwriting.enabled(application) and not case.get("final"),
        "step_1_documents": kyc_tracking.step_1_documents,
        "step_1_docs_required": len(rollup["required_document_types"]),
        "required_document_types": rollup["required_document_types"],
        "missing_document_types": rollup["missing_document_types"],
        "can_proceed_to_bank": rollup["documents_current"],
        "step_1_docs_uploaded": uploaded_count,
        "step_1_docs_verified": verified_count,
        "step_2_bank_details": kyc_tracking.step_2_bank_details,
        "step_3_agreement": kyc_tracking.step_3_agreement,
        "overall_status": kyc_tracking.overall_status,
        "can_proceed_to_disbursement": kyc_tracking.can_proceed_to_disbursement,
        "documents": [
            {
                "id": str(d.id),
                "document_type": d.document_type,
                "file_name": d.file_name,
                "verification_status": d.verification_status,
                "uploaded_at": d.uploaded_at.isoformat(),
                "ocr_status": ocr_map[d.id].status if d.id in ocr_map else None,
                "extracted_fields": mask_fields(ocr_map[d.id].extracted_fields) if d.id in ocr_map else {},
            }
            for d in documents
        ]
    }


@router.get("/kyc/user-verified-documents")
async def get_user_verified_documents(
    exclude_application_id: Optional[str] = None,
    current_user: models.User = Depends(auth.get_current_user),
    db: AsyncSession = Depends(database.get_db)
):
    """
    Get all verified KYC documents from user's previous applications.
    Used for second loan applications to reuse verified identity documents.
    Excludes bank statements as they must be fresh for each application.
    """
    query = select(models.KYCDocument).where(
        models.KYCDocument.user_id == current_user.id,
        models.KYCDocument.verification_status == "VERIFIED"
    )

    # Exclude current application if specified
    if exclude_application_id:
        try:
            exclude_uuid = UUID(exclude_application_id)
            query = query.where(models.KYCDocument.application_id != exclude_uuid)
        except ValueError:
            pass

    result = await db.execute(query)
    all_documents = result.scalars().all()

    # Group by document type and get the most recent
    doc_by_type = {}
    for doc in all_documents:
        # Skip bank statements - they must be fresh
        if doc.document_type.endswith(("BANK_STATEMENT", "CANCELLED_CHEQUE")):
            continue

        if doc.document_type not in doc_by_type or doc.uploaded_at > doc_by_type[doc.document_type].uploaded_at:
            doc_by_type[doc.document_type] = doc

    # Get application IDs for context
    reusable_docs = []
    for doc_type, doc in doc_by_type.items():
        # Get application info
        app_query = select(models.LoanApplication).where(
            models.LoanApplication.id == doc.application_id
        )
        app_result = await db.execute(app_query)
        app = app_result.scalars().first()

        reusable_docs.append({
            "id": str(doc.id),
            "document_type": doc.document_type,
            "file_name": doc.file_name,
            "verification_status": doc.verification_status,
            "verified_at": doc.verified_at.isoformat() if doc.verified_at else None,
            "uploaded_at": doc.uploaded_at.isoformat(),
            "source_application_id": str(doc.application_id),
            "can_reuse": True
        })

    return {
        "reusable_documents": reusable_docs,
        "count": len(reusable_docs),
        "message": "Identity documents from previous applications can be reused. Bank statements must be uploaded fresh."
    }


@router.post("/kyc/{application_id}/link-previous-document")
async def link_previous_document(
    application_id: str,
    source_document_id: str = Body(..., embed=True),
    current_user: models.User = Depends(auth.get_current_user),
    db: AsyncSession = Depends(database.get_db)
):
    """
    Link a verified document from a previous application to the current application.
    Creates a new KYCDocument record pointing to the same file.
    Only works for identity documents (not bank statements).
    """
    # Verify application eligibility
    application, prediction, kyc_tracking = await verify_kyc_eligibility(
        application_id, current_user.id, db, allow_collection=True
    )

    await _prepare_customer_change(db, application)
    # Get source document
    try:
        source_doc_uuid = UUID(source_document_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid document ID")

    source_query = select(models.KYCDocument).where(
        models.KYCDocument.id == source_doc_uuid,
        models.KYCDocument.user_id == current_user.id,
        models.KYCDocument.verification_status == "VERIFIED"
    )
    source_result = await db.execute(source_query)
    source_doc = source_result.scalars().first()

    if not source_doc:
        raise HTTPException(status_code=404, detail="Source document not found or not verified")

    # Prevent linking bank statements
    if source_doc.document_type.endswith(("BANK_STATEMENT", "CANCELLED_CHEQUE")):
        raise HTTPException(
            status_code=400,
            detail="Bank statements cannot be reused. Please upload a fresh bank statement."
        )

    # Check if this document type already exists for current application
    existing_query = select(models.KYCDocument).where(
        models.KYCDocument.application_id == application.id,
        models.KYCDocument.document_type == source_doc.document_type
    )
    existing_result = await db.execute(existing_query)
    existing_doc = existing_result.scalars().first()

    if existing_doc:
        raise HTTPException(
            status_code=400,
            detail=f"{source_doc.document_type} already exists for this application"
        )

    # Create new document record linked to same file
    new_doc = models.KYCDocument(
        application_id=application.id,
        user_id=current_user.id,
        document_type=source_doc.document_type,
        file_name=source_doc.file_name,
        file_path=source_doc.file_path,
        file_size=source_doc.file_size,
        mime_type=source_doc.mime_type,
        verification_status="VERIFIED",  # Auto-verified since source is verified
        verification_notes=f"Linked from previous application: {source_doc.application_id}",
        verified_by=source_doc.verified_by,
        verified_at=datetime.utcnow()
    )
    db.add(new_doc)
    await db.flush()  # assigns new_doc.id for the audit event

    from app.kyc.ocr import mask_fields, load_ocr_map, persist_ocr_result
    src_ocr = (await load_ocr_map(db, [source_doc.id])).get(source_doc.id)
    if src_ocr is not None:
        await persist_ocr_result(
            db,
            document_id=new_doc.id,
            application_id=application.id,
            ocr_data={
                "status": src_ocr.status,
                "engine": src_ocr.engine,
                "engine_version": src_ocr.engine_version,
                "confidence": src_ocr.confidence,
                "extracted_fields": mask_fields(src_ocr.extracted_fields),
                "masked_raw_text": "",
                "error_message": None,
            },
        )

    # Update KYC tracking
    kyc_tracking.step_1_documents = "IN_PROGRESS"
    if kyc_tracking.overall_status == "NOT_STARTED":
        kyc_tracking.overall_status = "IN_PROGRESS"
        kyc_tracking.started_at = datetime.utcnow()

    # Log audit
    await log_audit(
        db, current_user.id,
        models.AuditAction.DOCUMENT_UPLOADED,
        entity_type="kyc_document",
        entity_id=new_doc.id,
        description=f"Linked {source_doc.document_type} from previous application",
        metadata={
            "source_document_id": str(source_doc.id),
            "source_application_id": str(source_doc.application_id),
            "reused": True
        },
        actor_type="customer",
    )
    await lifecycle.sync_kyc(
        db, application, actor_type="customer", actor_id=current_user.id,
        trigger="document_linked", details={"document_id": new_doc.id},
    )
    from app.kyc.status import recompute_kyc_status
    rollup = await recompute_kyc_status(db, application.id, kyc_tracking)

    await db.commit()
    await db.refresh(new_doc)

    # Get updated count
    count_query = select(func.count(models.KYCDocument.id)).where(
        models.KYCDocument.application_id == application.id
    )
    count_result = await db.execute(count_query)
    total_docs = count_result.scalar()

    return {
        "message": "Document linked successfully",
        "document_id": str(new_doc.id),
        "document_type": new_doc.document_type,
        "verification_status": new_doc.verification_status,
        "total_uploaded": total_docs,
        "required": len(rollup["required_document_types"]),
        "can_proceed": rollup["documents_current"],
        "reused_from_application": str(source_doc.application_id)
    }


@router.post("/kyc/{application_id}/documents")
async def upload_kyc_document(
    application_id: str,
    document_type: str = Form(...),  # ID_PROOF or ADDRESS_PROOF
    document_category: str = Form(...),  # PAN, PASSPORT, AADHAAR, etc
    replace_id: UUID | None = Form(None),
    file: UploadFile = File(...),
    current_user: models.User = Depends(auth.get_current_user),
    db: AsyncSession = Depends(database.get_db)
):
    """
    Upload KYC document (Step 1) with actual file.
    Accepts: PDF, JPG, PNG. Max 5MB.
    Validates all 4 required documents.
    """
    user_id = current_user.id
    application, prediction, kyc_tracking = await verify_kyc_eligibility(
        application_id, user_id, db, allow_collection=True
    )

    from app.services.underwriting import check_editable
    await check_editable(db, application)
    # Validate document type
    valid_types = ["ID_PROOF", "ADDRESS_PROOF", "BANK_PROOF"]
    if document_type not in valid_types:
        raise HTTPException(status_code=400, detail=f"Document type must be one of: {valid_types}")

    valid_categories = {
        "BANK_PROOF": ["CANCELLED_CHEQUE"],
        "ID_PROOF": ["PAN", "PASSPORT", "DRIVING_LICENSE", "VOTER_ID"],
        "ADDRESS_PROOF": ["AADHAAR", "UTILITY_BILL", "BANK_STATEMENT", "RENTAL_AGREEMENT"]
    }

    if document_category not in valid_categories.get(document_type, []):
        raise HTTPException(
            status_code=400,
            detail=f"Invalid category for {document_type}. Valid: {valid_categories[document_type]}"
        )

    doc_type_full = f"{document_type}_{document_category}"
    loan_id = application.id
    async def current_document():
        types = (doc_type_full, document_category) if document_type == "BANK_PROOF" else (doc_type_full,)
        current = await db.scalar(select(models.KYCDocument).where(
            models.KYCDocument.application_id == loan_id,
            models.KYCDocument.user_id == user_id,
            models.KYCDocument.document_type.in_(types)
        ).order_by(models.KYCDocument.uploaded_at.desc(), models.KYCDocument.id.desc()))
        if replace_id is not None and (current is None or current.id != replace_id):
            raise HTTPException(409, "This document changed. Refresh and select the current file.")
        if current and replace_id is None:
            raise HTTPException(409, "This document is already saved. Refresh and choose Replace file.")
        return current

    await current_document()
    await db.rollback()
    # Validate file
    if not file:
        raise HTTPException(status_code=400, detail="No file provided")

    allowed_types = ["application/pdf", "image/jpeg", "image/png", "image/jpg"]
    if file.content_type not in allowed_types:
        raise HTTPException(status_code=400, detail="File must be PDF, JPG, or PNG")

    # Read and validate file size
    file_content = await file.read(5 * 1024 * 1024 + 1)
    file_size = len(file_content)
    if file_size > 5 * 1024 * 1024:  # 5MB
        raise HTTPException(status_code=400, detail="File size exceeds 5MB limit")

    await run_in_threadpool(validate_content, file_content, file.content_type)
    from app.kyc.ocr import persist_ocr_result, run_ocr
    ocr_data = await run_ocr(file_content, mime_type=file.content_type, document_type=doc_type_full)
    unique_filename, file_path = await store_kyc(
        user_id, loan_id, file.content_type, file_content
    )

    await db.execute(select(models.LoanApplication.id).where(
        models.LoanApplication.id == loan_id).with_for_update())
    application, prediction, kyc_tracking = await verify_kyc_eligibility(
        application_id, user_id, db, allow_collection=True
    )

    await _prepare_customer_change(db, application)
    existing_doc = await current_document()
    if existing_doc:
        from sqlalchemy import delete
        await log_audit(db, user_id, models.AuditAction.DOCUMENT_DELETED,
                        entity_type="kyc_document", entity_id=existing_doc.id,
                        description="Replaced KYC document", actor_type="customer")
        await db.execute(delete(models.OCRResult).where(models.OCRResult.document_id == existing_doc.id))
        await db.delete(existing_doc)
        await db.flush()

    # Create document record
    doc = models.KYCDocument(
        application_id=application.id,
        user_id=user_id,
        document_type=doc_type_full,
        file_name=unique_filename,
        file_path=file_path,
        file_size=file_size,
        mime_type=file.content_type,
        verification_status="PENDING"
    )
    db.add(doc)
    await db.flush()  # assigns doc.id for the audit event

    await persist_ocr_result(db, document_id=doc.id, application_id=application.id, ocr_data=ocr_data)

    # Update KYC tracking
    kyc_tracking.step_1_documents = "IN_PROGRESS"
    if kyc_tracking.overall_status == "NOT_STARTED":
        kyc_tracking.overall_status = "IN_PROGRESS"
        kyc_tracking.started_at = datetime.utcnow()

    # Log audit
    await log_audit(
        db, user_id,
        models.AuditAction.DOCUMENT_UPLOADED,
        entity_type="kyc_document",
        entity_id=doc.id,
        description=f"Uploaded {document_category} document for KYC",
        metadata={"file_size": file_size, "file_type": file.content_type,
                  "replaced_document_id": str(replace_id) if replace_id else None},
        actor_type="customer",
    )
    # APPROVED -> KYC_PENDING on the first upload; KYC_SUBMITTED once every required type is uploaded
    await lifecycle.sync_kyc(
        db, application, actor_type="customer", actor_id=user_id,
        trigger="document_uploaded", details={"document_id": doc.id},
    )

    from app.kyc.status import recompute_kyc_status
    rollup = await recompute_kyc_status(db, application.id, kyc_tracking)

    await db.commit()
    await db.refresh(doc)

    # Return the document count alongside type-based progress
    count_query = select(func.count(models.KYCDocument.id)).where(
        models.KYCDocument.application_id == application.id
    )
    result = await db.execute(count_query)
    total_docs = result.scalar()

    return {
        "message": "Document uploaded successfully",
        "document_id": str(doc.id),
        "document_type": doc.document_type,
        "verification_status": doc.verification_status,
        "ocr_status": ocr_data["status"],
        "extracted_fields": ocr_data.get("extracted_fields") or {},
        "ocr_error": ocr_data.get("error_message"),
        "total_uploaded": total_docs,
        "required": len(rollup["required_document_types"]),
        "can_proceed": rollup["documents_current"]
    }


@router.delete("/kyc/{application_id}/documents/{document_id}")
async def delete_kyc_document(
    application_id: str,
    document_id: str,
    current_user: models.User = Depends(auth.get_current_user),
    db: AsyncSession = Depends(database.get_db)
):
    """
    Delete a KYC document by ID. Retain files that may be shared by linked records.
    """

    # Verify application ownership
    application, prediction, kyc_tracking = await verify_kyc_eligibility(
        application_id, current_user.id, db, allow_collection=True
    )

    await _prepare_customer_change(db, application)
    # Find document
    doc_query = select(models.KYCDocument).where(
        models.KYCDocument.id == document_id,
        models.KYCDocument.application_id == application.id,
        models.KYCDocument.user_id == current_user.id
    )
    result = await db.execute(doc_query)
    document = result.scalars().first()

    if not document:
        raise HTTPException(status_code=404, detail="Document not found")

    # Log audit before deletion
    await log_audit(
        db, current_user.id,
        models.AuditAction.DOCUMENT_DELETED,
        entity_type="kyc_document",
        entity_id=document.id,
        description=f"Deleted {document.document_type} document from KYC",
        metadata={},
        actor_type="customer",
    )

    # Delete from database
    deleted_document_id = document.id
    from sqlalchemy import delete
    await db.execute(delete(models.OCRResult).where(models.OCRResult.document_id == document.id))
    await db.delete(document)
    # KYC_SUBMITTED -> KYC_PENDING when a required document type has no current document any more
    await lifecycle.sync_kyc(
        db, application, actor_type="customer", actor_id=current_user.id,
        trigger="document_deleted", details={"document_id": deleted_document_id},
    )
    from app.kyc.status import recompute_kyc_status
    rollup = await recompute_kyc_status(db, application.id, kyc_tracking)
    await db.commit()

    # Get updated document count
    count_query = select(func.count(models.KYCDocument.id)).where(
        models.KYCDocument.application_id == application.id
    )
    result = await db.execute(count_query)
    total_docs = result.scalar()

    return {
        "message": "Document deleted successfully",
        "total_uploaded": total_docs,
        "required": len(rollup["required_document_types"]),
        "can_proceed": rollup["documents_current"]
    }


@router.post("/kyc/{application_id}/bank-details")
async def submit_bank_details(
    application_id: str,
    bank_data: schemas.BankDetailsSubmit,
    request: Request,
    current_user: models.User = Depends(auth.get_current_user),
    db: AsyncSession = Depends(database.get_db)
):
    """
    Submit bank account details (Step 2).
    Account number is encrypted with MultiFernet, masked, and checked before officer review.
    """
    import re
    from app.core import crypto
    from app.kyc.bank import verify_bank_deterministic

    application, prediction, kyc_tracking = await verify_kyc_eligibility(
        application_id, current_user.id, db, allow_collection=True
    )

    await lifecycle.lock_status(db, application)
    await _prepare_customer_change(db, application)
    if review_scope.collecting(application):
        evidence = await lifecycle.load_kyc_evidence(db, application.id)
        if not evidence.required_current:
            raise HTTPException(409, "Upload the required KYC documents before submitting bank details")
    if bank_data.account_number != bank_data.confirm_account_number:
        raise HTTPException(status_code=400, detail="Account numbers do not match")

    ifsc_upper = bank_data.ifsc_code.strip().upper()
    if not re.match(r'^[A-Z]{4}0[A-Z0-9]{6}$', ifsc_upper):
        raise HTTPException(status_code=400, detail="Invalid IFSC code format")

    acct_clean = bank_data.account_number.strip()
    if not re.match(r'^\d{9,18}$', acct_clean):
        raise HTTPException(status_code=400, detail="Invalid account number format (9-18 digits required)")

    existing_query = select(models.BankAccountDetails).where(
        models.BankAccountDetails.application_id == application.id
    )
    existing = (await db.execute(existing_query)).scalars().first()
    if await bank_verified(db, existing):
        raise HTTPException(status_code=400, detail="Bank details already submitted and verified for this application")

    encrypted = crypto.encrypt_text(acct_clean)
    masked = crypto.mask_account_number(acct_clean)
    verification = verify_bank_deterministic(
        application_id=str(application.id),
        account_number=acct_clean,
        ifsc_code=ifsc_upper,
        account_holder_name=bank_data.account_holder_name,
        profile_name=current_user.full_name or "",
    )
    if not verification["preliminary_passed"]:
        raise HTTPException(422, verification["reason"])

    if existing:
        existing.account_holder_name = bank_data.account_holder_name
        existing.bank_name = bank_data.bank_name
        existing.account_number_encrypted = encrypted
        existing.account_number_masked = masked
        existing.ifsc_code = ifsc_upper
        existing.account_type = bank_data.account_type
        existing.is_verified = False
        existing.verification_method = "PRELIMINARY"
        existing.verification_ref = verification["verification_id"]
        existing.requires_reentry = False
        existing.verified_at = None
        bank_details = existing
    else:
        bank_details = models.BankAccountDetails(
            application_id=application.id,
            user_id=current_user.id,
            account_holder_name=bank_data.account_holder_name,
            bank_name=bank_data.bank_name,
            account_number_encrypted=encrypted,
            account_number_masked=masked,
            ifsc_code=ifsc_upper,
            account_type=bank_data.account_type,
            is_verified=False,
            verification_method="PRELIMINARY",
            verification_ref=verification["verification_id"],
            requires_reentry=False,
            verified_at=None,
        )
        db.add(bank_details)
    await db.flush()

    kyc_tracking.step_2_bank_details = "COMPLETED" if bank_details.is_verified else "IN_PROGRESS"

    await log_audit(
        db, current_user.id,
        models.AuditAction.PROFILE_UPDATED,
        entity_type="bank_account",
        entity_id=bank_details.id,
        description="Bank details submitted and verified" if bank_details.is_verified else "Bank details submitted for officer verification",
        metadata={"is_verified": bank_details.is_verified, "verification_ref": bank_details.verification_ref},
        request=request,
        actor_type="customer",
    )
    await lifecycle.sync_kyc(
        db, application, actor_type="customer", actor_id=current_user.id,
        trigger="bank_details_saved", details={"bank_account_id": bank_details.id},
    )
    from app.kyc.status import recompute_kyc_status
    rollup = await recompute_kyc_status(db, application.id, kyc_tracking)

    await db.commit()
    await db.refresh(bank_details)

    return {
        "message": "Bank details submitted and verified" if bank_details.is_verified else verification["reason"],
        "bank_details_id": str(bank_details.id),
        "account_masked": masked,
        "bank_name": bank_data.bank_name,
        "ifsc_code": ifsc_upper,
        **await bank_state(db, bank_details),
        "verification_ref": bank_details.verification_ref,
        "verification_reason": verification["reason"],
    }


@router.get("/kyc/{application_id}/bank-details")
async def get_bank_details(
    application_id: str,
    current_user: models.User = Depends(auth.get_current_user),
    db: AsyncSession = Depends(database.get_db)
):
    """Get bank details (masked) for an application."""

    application, prediction, kyc_tracking = await verify_kyc_eligibility(
        application_id, current_user.id, db, allow_collection=True, allow_disbursed=True
    )

    bank_query = select(models.BankAccountDetails).where(
        models.BankAccountDetails.application_id == application.id
    )
    bank_details = (await db.execute(bank_query)).scalars().first()

    if not bank_details:
        return {"bank_details": None}

    reason = None
    if bank_details.verification_method == "DOCUMENT_REJECTED":
        event = models.AuditEvent
        payload = await db.scalar(select(event.payload).where(
            event.entity_id == bank_details.id, event.action == "BANK_REJECTED",
            event.actor_type == "admin",
        ).order_by(event.seq.desc()).limit(1))
        metadata = (payload or {}).get("metadata", {})
        if metadata.get("reference") == bank_details.verification_ref:
            reason = metadata.get("reason")
    return {
        "bank_details": {
            "verification_reason": reason,
            "id": str(bank_details.id),
            "account_holder_name": bank_details.account_holder_name,
            "bank_name": bank_details.bank_name,
            "account_number_masked": bank_details.account_number_masked,
            "ifsc_code": bank_details.ifsc_code,
            "account_type": bank_details.account_type,
            **await bank_state(db, bank_details),
            "verification_ref": getattr(bank_details, "verification_ref", None),
            "created_at": bank_details.created_at.isoformat() if bank_details.created_at else None,
        }
    }


@router.post("/kyc/{application_id}/complete")
async def complete_kyc(
    application_id: str,
    request: Request,
    current_user: models.User = Depends(auth.get_current_user),
    db: AsyncSession = Depends(database.get_db)
):
    """
    Complete KYC process and mark as ready for disbursement.
    Validates all steps are completed.
    """
    application, prediction, kyc_tracking = await verify_kyc_eligibility(
        application_id, current_user.id, db
    )

    from app.kyc.status import recompute_kyc_status
    rollup = await recompute_kyc_status(db, application.id, kyc_tracking)
    if not rollup["all_complete"]:
        await db.rollback()
        return JSONResponse(
            status_code=409,
            content={
                "detail": f"KYC cannot be completed yet: {'; '.join(rollup['missing'])}",
                "missing": rollup["missing"],
            },
        )

    from app.services import underwriting
    if underwriting.enabled(application):
        _, case = await underwriting.fetch(db, application)
        pending = underwriting.outstanding(application, case)
        underwriting.require(not pending, "Pending: " + ", ".join(pending))
    # Log audit
    await log_audit(
        db, current_user.id,
        models.AuditAction.KYC_COMPLETED,
        entity_type="kyc_status",
        entity_id=kyc_tracking.id,
        description="KYC process completed - eligible for disbursement",
        request=request,
        actor_type="customer",
    )
    await lifecycle.sync_kyc(
        db, application, actor_type="customer", actor_id=current_user.id,
        trigger="kyc_completed", details={"kyc_status_id": kyc_tracking.id},
    )

    await db.commit()

    return {
        "message": "KYC completed successfully!",
        "status": "COMPLETED",
        "can_proceed_to_disbursement": True,
        "completed_at": kyc_tracking.completed_at.isoformat(),
        "next_step": "Disbursement will be processed within 24-48 hours"
    }


@router.get("/mock/bank-transactions")
async def get_mock_bank_transactions():
    """
    Get mock bank transactions for demo.
    Simulates fetching bank statement from Account Aggregator.
    """
    import json
    import os

    mock_file = os.path.join(BACKEND_DIR, 'mock_bank_transactions.json')

    try:
        with open(mock_file, 'r') as f:
            data = json.load(f)

        # Return the first route's response body (transactions)
        if data.get('routes') and len(data['routes']) > 0:
            return data['routes'][0]['responses'][0]['body']
        return {"error": "No mock data available"}
    except FileNotFoundError:
        return {"error": "Mock transactions file not found"}
    except Exception:
        return {"error": "Mock transactions are unavailable"}


@router.post("/mock/analyze-statement")
async def analyze_bank_statement(request: StatementAnalysisRequest):
    """
    Analyze bank statement transactions for loan eligibility.
    Uses AI-powered analysis to assess income, expenses, and risk.
    """
    from app.services.bank_statement_analyzer import BankStatementAnalyzer

    if not request.transactions:
        raise HTTPException(status_code=400, detail="Transactions list is required")

    analyzer = BankStatementAnalyzer(request.transactions)
    analysis = analyzer.generate_full_analysis(
        requested_loan=request.requested_loan_amount,
        tenure_months=request.loan_tenure_months
    )

    return analysis


@router.get("/mock/analyze-statement")
async def analyze_mock_statement(
    loan_amount: int = 500000,
    tenure: int = 60
):
    """
    Analyze the mock bank statement for loan eligibility.
    Uses the built-in mock transaction data.
    """
    import json
    import os
    from app.services.bank_statement_analyzer import BankStatementAnalyzer

    mock_file = os.path.join(BACKEND_DIR, 'mock_bank_transactions.json')

    try:
        with open(mock_file, 'r') as f:
            data = json.load(f)

        # Extract transactions from mock file
        if data.get('routes') and len(data['routes']) > 0:
            body = data['routes'][0]['responses'][0]['body']
            transactions = body.get('transactions', [])
        else:
            return {"error": "No mock data available"}

        analyzer = BankStatementAnalyzer(transactions)
        analysis = analyzer.generate_full_analysis(
            requested_loan=loan_amount,
            tenure_months=tenure
        )

        # Add account info from mock
        analysis['account_info'] = {
            'holder': body.get('account_holder'),
            'account': body.get('account_number'),
            'bank': body.get('bank_name'),
            'period': body.get('period')
        }

        return analysis

    except FileNotFoundError:
        return {"error": "Mock transactions file not found"}
    except Exception:
        return {"error": "Statement analysis is unavailable"}


async def _owned_content(path, owner):
    key = await run_in_threadpool(borrower_upload_key, path, owner)
    if not key:
        raise HTTPException(404, "Document unavailable")
    return await read_kyc(key)


async def _legacy_cloudinary(path):
    import httpx
    try:
        async with httpx.AsyncClient(timeout=15, follow_redirects=False) as client:
            async with client.stream("GET", path) as response:
                if response.status_code != 200:
                    raise HTTPException(502, "Legacy document unavailable")
                data = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(data) + len(chunk) > 5 * 1024 * 1024:
                        raise HTTPException(400, "Document too large")
                    data.extend(chunk)
                return bytes(data)
    except httpx.HTTPError:
        raise HTTPException(502, "Legacy document unavailable") from None


@router.post("/api/validate-document-ocr")
async def validate_document_with_external_ocr(
    document_id: str,
    admin = Depends(auth.require_permission("kyc.review", fresh=True)),
    db: AsyncSession = Depends(database.get_db)
):
    """Run local Tesseract OCR on a KYC document (local file or Cloudinary URL) without auto-verifying."""
    from uuid import UUID as PyUUID
    from app.kyc.ocr import persist_ocr_result, run_ocr

    try:
        doc_uuid = PyUUID(document_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid document ID")

    document = (
        await db.execute(select(models.KYCDocument).where(models.KYCDocument.id == doc_uuid))
    ).scalars().first()
    if not document:
        raise HTTPException(status_code=404, detail="Document not found")

    path, owner = document.file_path, document.user_id
    mime_type, kind = document.mime_type, document.document_type
    await db.rollback()
    if path and path.startswith("https://res.cloudinary.com/"):
        file_bytes = await _legacy_cloudinary(path)
    else:
        file_bytes = await _owned_content(path, owner)
    await run_in_threadpool(validate_content, file_bytes, mime_type)
    ocr_data = await run_ocr(file_bytes, mime_type=mime_type, document_type=kind or "")
    document = await db.get(models.KYCDocument, doc_uuid, with_for_update=True)
    if not document or document.user_id != owner or document.file_path != path:
        raise HTTPException(409, "Document changed")
    await persist_ocr_result(db, document_id=document.id, application_id=document.application_id, ocr_data=ocr_data)
    await db.commit()

    return {
        "success": ocr_data["status"] in ("OK", "LOW_CONFIDENCE"),
        "status": ocr_data["status"],
        "confidence": ocr_data.get("confidence"),
        "extracted_fields": ocr_data.get("extracted_fields") or {},
        "extracted_text": (ocr_data.get("masked_raw_text") or "")[:500],
        "error": ocr_data.get("error_message"),
        "service": "local_tesseract",
    }


@router.post("/api/validate-id")
async def validate_id_document(document_type: str, document_number: str):
    """
    Validate Indian ID documents (PAN/Aadhaar format)
    Unlimited free validation
    """
    from app.services.external_services import validate_indian_id_documents

    if document_type not in ["PAN", "AADHAAR"]:
        raise HTTPException(status_code=400, detail="Type must be PAN or AADHAAR")

    return await validate_indian_id_documents(document_type, document_number)


@router.post("/api/verify-bank")
async def verify_bank(
    application_id: str,
    account_number: str,
    ifsc_code: str,
    account_holder_name: str,
    current_user: models.User = Depends(auth.get_current_user),
    db: AsyncSession = Depends(database.get_db)
):
    """Read-only preliminary checks."""
    from uuid import UUID as PyUUID
    from app.core import crypto
    from app.kyc.bank import verify_bank_deterministic

    try:
        app_uuid = PyUUID(application_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid application ID")

    app_query = select(models.LoanApplication).where(
        models.LoanApplication.id == app_uuid,
        models.LoanApplication.user_id == current_user.id
    )
    application = (await db.execute(app_query)).scalars().first()
    if not application:
        raise HTTPException(status_code=404, detail="Application not found")

    verification_result = verify_bank_deterministic(
        application_id=str(app_uuid),
        account_number=account_number,
        ifsc_code=ifsc_code,
        account_holder_name=account_holder_name,
        profile_name=current_user.full_name or "",
    )

    return verification_result


@router.get("/admin/documents")
async def get_all_documents(
    status: str = None,
    admin = Depends(auth.require_permission("kyc.review")),
    db: AsyncSession = Depends(database.get_db)
):
    """
    Get all KYC documents for admin verification.
    Optional filter by verification_status: PENDING, VERIFIED, REJECTED
    """
    query = (
        select(models.KYCDocument, models.User, models.LoanApplication)
        .join(models.User, models.KYCDocument.user_id == models.User.id)
        .join(models.LoanApplication, models.KYCDocument.application_id == models.LoanApplication.id)
        .where(review_scope.in_queue())
        .order_by(models.KYCDocument.uploaded_at.desc())
    )

    if status:
        query = query.where(models.KYCDocument.verification_status == status.upper())

    result = await db.execute(query)
    rows = result.all()

    from app.kyc.ocr import mask_fields, load_ocr_map
    ocr_map = await load_ocr_map(db, [doc.id for doc, _, _ in rows])

    return [{
        "id": str(doc.id),
        "document_type": doc.document_type,
        "file_name": doc.file_name,
        "file_size": doc.file_size,
        "verification_status": doc.verification_status,
        "uploaded_at": doc.uploaded_at.isoformat() if doc.uploaded_at else None,
        "customer_name": f"{user.first_name or ''} {user.last_name or ''}".strip() or "N/A",
        "customer_id": user.customer_id or str(user.id)[:8],
        "application_id": str(doc.application_id),
        "tracking_id": str(app.id)[:8].upper(),
        "loan_amount": app.loan_amount,
        "ocr_status": ocr_map[doc.id].status if doc.id in ocr_map else None,
        "extracted_fields": mask_fields(ocr_map[doc.id].extracted_fields) if doc.id in ocr_map else {},
    } for doc, user, app in rows]


@router.post("/admin/documents/{document_id}/verify")
async def verify_document_admin(
    document_id: str,
    status: str,
    notes: str = None,
    admin = Depends(auth.require_permission("kyc.review", fresh=True)),
    db: AsyncSession = Depends(database.get_db)
):
    """
    Verify or reject a KYC document.
    Status must be 'VERIFIED' or 'REJECTED'.
    Updates KYC tracking using the configured required document types.
    """
    from uuid import UUID as PyUUID

    # Validate status
    if status.upper() not in ["VERIFIED", "REJECTED"]:
        raise HTTPException(status_code=400, detail="Status must be VERIFIED or REJECTED")

    try:
        doc_uuid = PyUUID(document_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid document ID")

    query = select(models.KYCDocument).where(models.KYCDocument.id == doc_uuid)
    result = await db.execute(query)
    document = result.scalars().first()

    if not document:
        raise HTTPException(status_code=404, detail="Document not found")

    from app.services.underwriting import check_editable
    loan = await db.get(models.LoanApplication, document.application_id, with_for_update=True)
    review_scope.require_submitted(loan)
    await check_editable(db, loan)
    if status.upper() == "REJECTED":
        review_scope.reopen(loan)
    document.verification_status = status.upper()
    document.verification_notes = notes
    document.verified_by = admin.id
    document.verified_at = datetime.now()
    await db.flush()

    from app.kyc.status import recompute_kyc_status
    rollup = await recompute_kyc_status(db, document.application_id)
    verified_count = rollup["verified_count"]
    all_verified = rollup["all_verified"]

    # Log audit
    await log_audit(
        db, admin.id,
        models.AuditAction.DOCUMENT_VERIFIED if status.upper() == "VERIFIED" else models.AuditAction.DOCUMENT_REJECTED,
        entity_type="kyc_document",
        entity_id=document.id,
        description=f"Document {status.upper()}: {document.document_type}",
        metadata={"verified_count": verified_count},
        actor_type="admin",
    )
    # KYC_SUBMITTED -> KYC_VERIFIED once every required type is VERIFIED (and on to the
    # agreement stages when the agreement already exists), or back to KYC_PENDING on a rejection
    application = await db.get(models.LoanApplication, document.application_id)
    await lifecycle.sync_kyc(
        db, application, actor_type="admin", actor_id=admin.id,
        trigger=f"document_{status.lower()}", details={"document_id": document.id},
    )

    if status.upper() == "VERIFIED":
        from app.services.hybrid import evaluate
        await evaluate(db, application)
    await db.commit()
    await db.refresh(document)

    return {
        "message": f"Document {status.upper()} successfully",
        "id": str(document.id),
        "verification_status": document.verification_status,
        "verified_count": verified_count,
        "all_verified": all_verified,
        "lifecycle_status": application.lifecycle_status,
    }


@router.get("/admin/documents/{document_id}/view")
async def view_document_admin(
    document_id: str,
    admin = Depends(auth.require_permission("kyc.review", fresh=True)),
    db: AsyncSession = Depends(database.get_db)
):
    """
    View/download document file for verification.
    Returns the actual file for admin to review.
    """
    from uuid import UUID as PyUUID
    from fastapi.responses import Response

    try:
        doc_uuid = PyUUID(document_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid document ID")

    query = select(models.KYCDocument).where(models.KYCDocument.id == doc_uuid)
    result = await db.execute(query)
    document = result.scalars().first()

    if not document:
        raise HTTPException(status_code=404, detail="Document not found")

    review_scope.require_submitted(await db.get(models.LoanApplication, document.application_id))
    if not document.file_path or document.file_path.startswith(("http://", "https://")):
        raise HTTPException(404, "Document unavailable")
    data = await _owned_content(document.file_path, document.user_id)
    await log_audit(db, admin.id, "DOCUMENT_DOWNLOADED", "kyc_document", document.id,
                    "Viewed KYC document", actor_type="admin")
    await db.commit()
    filename = f"{doc_uuid}." + {"application/pdf": "pdf", "image/png": "png",
                                "image/jpeg": "jpg", "image/jpg": "jpg"}.get(document.mime_type, "bin")
    return Response(data, media_type=document.mime_type, headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{filename}",
        "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff",
    })
