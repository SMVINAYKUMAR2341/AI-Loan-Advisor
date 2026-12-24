from starlette.concurrency import run_in_threadpool
from app import lifecycle
from cryptography.fernet import InvalidToken
from app.services import agreement_evidence as evidence
from app.core.crypto import open_document, seal_document
from uuid import UUID, uuid4
from app.services import underwriting, offers
from app.kyc.eligibility import verify_kyc_eligibility
from app.services.audit import log_audit
from datetime import datetime
from datetime import timezone
from fastapi import APIRouter
from fastapi import Depends
from fastapi import HTTPException
from fastapi import Request
from fastapi import Response
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy import text
from app.services.agreement_compact import render_async
from app.core import auth
from app import database
from app import models
from app import schemas


def private(response: Response):
    response.headers["Cache-Control"] = "private, no-store"


router = APIRouter(dependencies=[Depends(private)])


async def agreement_officer(admin=Depends(auth.get_current_review_officer)):
    if not auth.has_permission(admin, "agreements.sign"):
        raise HTTPException(403, "Agreement permission required")
    return admin





def check_terms(case, amount, rate, months, emi):
    if case["roles"]:
        underwriting.require(
            (case["amount"], case["rate"], case["months"], case["emi"]) ==
            (float(amount), float(rate), months, float(emi)),
            "Participant terms differ from the sanction. Review and sign the current terms.",
        )


def consent_for(agreement):
    from app.term_packet import CONSENT
    if agreement.agreement_version == "v4.3":
        return f"{CONSENT} Agreement ID {agreement.id}."
    return CONSENT


async def check_access(db, agreement, application=None):
    signed = agreement.consent_given and (agreement.status or "").upper() == "SIGNED"
    if signed and agreement.agreement_version != "v4.3":
        return
    if application is None:
        application = await db.get(models.LoanApplication, agreement.application_id)
        underwriting.require(application and application.user_id == agreement.user_id, "Application mismatch")
        await lifecycle.lock_status(db, application)
    underwriting.require(await db.scalar(select(models.LoanAgreement.id).where(
        models.LoanAgreement.application_id == application.id,
        models.LoanAgreement.id == agreement.id)), "Agreement superseded. Refresh the current terms.")
    if not underwriting.enabled(application):
        return
    _, case = await underwriting.fetch(db, application)
    if not signed or case.get("offer"):
        offers.accepted(application, case, agreement)
    if not signed:
        await offers.unreserved(db, application)
        await offers.replaceable(db, application, case, agreement)
    if signed and "issued_participants" not in case and not case.get("disclosure_required"):
        return  # Historical frozen record
    underwriting.require_disclosures(case)
    check_terms(case, agreement.loan_amount, agreement.interest_rate,
                agreement.tenure_months, agreement.emi_amount)
    underwriting.require(not case["roles"] or "issued_participants" in case,
                         "Reissue the draft with participant disclosures")


@router.get("/kyc/{application_id}/agreement")
async def get_loan_agreement(
    application_id: str,
    current_user: models.User = Depends(auth.get_current_user),
    db: AsyncSession = Depends(database.get_db)
):
    """
    Generate and return loan agreement (Step 3).
    Creates agreement record if not exists (never after disbursement).
    """
    application, prediction, kyc_tracking = await verify_kyc_eligibility(
        application_id, current_user.id, db, allow_disbursed=True
    )

    await lifecycle.lock_status(db, application)
    # Check if agreement already exists
    agree_query = select(models.LoanAgreement).where(
        models.LoanAgreement.application_id == application.id,
        models.LoanAgreement.user_id == application.user_id,
    )
    agree_result = await db.execute(agree_query)
    agreement = agree_result.scalars().first()

    if not agreement and application.lifecycle_status in lifecycle.DISBURSED_STAGES:
        raise HTTPException(status_code=404, detail="No loan agreement is on file for this loan.")

    if agreement:
        await check_access(db, agreement, application)
    if not agreement:
        from app.term_packet import current_packet

        agreement_id = uuid4()
        case = offer = None
        security = "Refer to the sanction letter for any security requirements."
        if underwriting.enabled(application):
            await db.refresh(application, attribute_names=["loan_amount", "loan_duration"])
            row, case = await underwriting.fetch(db, application)
            await offers.unreserved(db, application)
            await offers.replaceable(db, application, case, None)
            offer = offers.accepted(application, case)
            await underwriting.ready(db, application)
            selected = offer["selection"]
            loan_amount, interest_rate, tenure_months, emi, processing_fee = (
                selected[k] for k in ("amount", "rate", "months", "emi", "fee")
            )
            offer["agreement_id"] = str(agreement_id)
            case["issued_participants"] = {
                key: person["signed_snapshot"] for key, person in case["roles"].items()
            }
            collateral = ", ".join(f"{a['kind']} (ref {key})" for key,a in sorted(case["assets"].items()))
            roles = ", ".join(k if not k.endswith("-owner") else "asset owner" for k in case["roles"])
            security = f"Collateral: {collateral or 'none'}. Additional signers: {roles or 'none'}. Review {case['final']['at']}."
            if any(a["kind"] in ("Gold","Silver") for a in case["assets"].values()):
                security += " By signing, I consent to the bank conducting surprise verification and assay of pledged metal during the loan, including in my absence. The pledge is due back on full repayment or settlement, within seven working days at the latest."
            security += f" Offer version {offer['version']} accepted {offer['accepted_at']}."
        else:
            from decimal import Decimal
            from app.disbursement import formula_emi, money

            features = application.features_json or {}
            loan_amount = application.loan_amount or features.get("loan_amount")
            interest_rate = prediction.interest_rate
            tenure_months = application.loan_duration or features.get("loan_duration")
            if not loan_amount or loan_amount <= 0 or not tenure_months or tenure_months <= 0 or interest_rate is None or interest_rate < 0:
                raise HTTPException(409, "Complete the sanctioned loan terms before issuing the agreement.")
            emi = float(formula_emi(money(loan_amount), Decimal(str(interest_rate)), tenure_months))
            processing_fee = float(money(money(loan_amount) * Decimal("0.02")))
        bank = await db.scalar(select(models.BankAccountDetails).where(
            models.BankAccountDetails.application_id == application.id,
            models.BankAccountDetails.user_id == current_user.id))
        agreement_text, total_payable = current_packet(
            f"{current_user.first_name or ''} {current_user.last_name or ''}".strip() or current_user.email,
            application.id, application.loan_purpose or "See sanction letter", security,
            loan_amount, interest_rate, tenure_months, emi, processing_fee, case, bank=bank,
        )

        agreement_text += evidence.borrower_section(current_user, application, bank, case)
        files = await evidence.originals(db, application.id, case)
        files += await evidence.borrower_files(db, application.id, current_user.id)
        agreement_text = evidence.bind(agreement_text, files)
        agreement = models.LoanAgreement(
            id=agreement_id,
            application_id=application.id,
            user_id=current_user.id,
            agreement_version="v4.3",
            loan_amount=loan_amount,
            interest_rate=interest_rate,
            tenure_months=tenure_months,
            emi_amount=round(emi, 2),
            processing_fee=round(processing_fee, 2),
            total_payable=round(total_payable, 2),
            agreement_summary=agreement_text.strip()
        )
        if offer:
            offer["agreement_sha256"] = offers.agreement_digest(agreement)
            offers.accepted(application, case, agreement)
            underwriting.save(db, row, case, current_user.id, "AgreementIssued")
        db.add(agreement)
        await db.flush()  # assigns agreement.id for the lifecycle event
        # KYC_VERIFIED -> AGREEMENT_ISSUED; an agreement created before KYC is verified
        # leaves the status, which reaches AGREEMENT_ISSUED when the last document is verified
        await lifecycle.sync_kyc(
            db, application, actor_type="customer", actor_id=current_user.id,
            trigger="agreement_created", details={"agreement_id": agreement.id},
        )
        await log_audit(db, current_user.id, "AGREEMENT_ISSUED", entity_type="loan_agreement",
                        entity_id=agreement.id, actor_type="customer",
                        metadata={"version": agreement.agreement_version})
        await db.commit()
        await db.refresh(agreement)

    from app.term_packet import CONSENT
    return {
        "agreement": {
            "consent_statement": consent_for(agreement) if agreement.agreement_version in ("v3.0", "v4.0", "v4.1", "v4.2", "v4.3") else None,
            "id": str(agreement.id),
            "agreement_version": agreement.agreement_version,
            "loan_amount": agreement.loan_amount,
            "interest_rate": agreement.interest_rate,
            "tenure_months": agreement.tenure_months,
            "emi_amount": agreement.emi_amount,
            "processing_fee": agreement.processing_fee,
            "total_payable": agreement.total_payable,
            "agreement_text": agreement.agreement_summary,
            "consent_given": agreement.consent_given,
            "signed_at": agreement.signed_at.isoformat() if agreement.signed_at else None,
            "status": agreement.status
        }
    }


async def generate_professional_agreement_pdf(agreement: models.LoanAgreement, borrower_name: str):
    """
    Shared helper to generate professional Loan Agreement PDF.
    RBI Compliant with digital signature seal.
    """
    from fastapi.responses import StreamingResponse
    from fpdf import FPDF
    import io
    from datetime import datetime

    class LoanAgreementPDF(FPDF):
        def header(self):
            # Top Border
            self.set_draw_color(20, 184, 166)  # Teal
            self.set_line_width(1)
            self.line(10, 10, 200, 10)

            # Logo & Brand
            self.set_font('Arial', 'B', 16)
            self.set_text_color(0, 51, 102)
            self.set_xy(10, 15)
            self.cell(0, 10, 'LOANADVISOR FINANCIAL SERVICES', 0, 0, 'L')

            self.set_font('Arial', 'B', 8)
            self.set_text_color(100, 100, 100)
            self.set_xy(10, 22)
            self.cell(0, 5, 'Certified Digital Lending Partner | RBI Compliant Platform', 0, 0, 'L')

            # Compliance Badge
            self.set_fill_color(20, 184, 166)
            self.set_text_color(255, 255, 255)
            self.set_font('Arial', 'B', 7)
            self.set_xy(165, 15)
            self.cell(35, 6, 'RBI COMPLIANT', 0, 0, 'C', True)

            self.ln(20)

        def footer(self):
            self.set_y(-25)
            self.set_font('Arial', 'I', 7)
            self.set_text_color(150, 150, 150)
            self.multi_cell(0, 4, 'This is a digitally generated document issued under the Information Technology Act, 2000. '
                           'Consent obtained via secure e-signature platform. Version: v1.0. '
                           'Confidential - Not for public distribution.', 0, 'C')
            self.set_font('Arial', '', 7)
            self.cell(0, 10, f'Page {self.page_no()}/{{nb}} | Doc-ID: {str(agreement.id).upper()}', 0, 0, 'C')

    pdf = LoanAgreementPDF()
    pdf.alias_nb_pages()
    pdf.add_page()

    # Title
    pdf.ln(5)
    pdf.set_font('Arial', 'B', 22)
    pdf.set_text_color(0, 0, 0)
    pdf.cell(0, 15, 'LOAN AGREEMENT', 0, 1, 'C')

    pdf.set_font('Arial', '', 10)
    pdf.cell(0, 5, f'Agreement Date: {datetime.now().strftime("%d %B %Y")}', 0, 1, 'C')
    pdf.ln(10)

    # Summary Table
    pdf.set_fill_color(240, 249, 255)
    pdf.set_font('Arial', 'B', 12)
    pdf.cell(190, 10, '  KEY LOAN PARAMETERS', 0, 1, 'L', True)

    pdf.set_font('Arial', '', 10)
    table_data = [
        ['Borrower Name', borrower_name],
        ['Principal Amount', f"Rs.{agreement.loan_amount:,.2f}"],
        ['Annual Interest Rate', f"{agreement.interest_rate}%"],
        ['Loan Tenure', f"{agreement.tenure_months} Months"],
        ['Monthly EMI Amount', f"Rs.{agreement.emi_amount:,.2f}"],
        ['Processing Fee', f"Rs.{agreement.processing_fee:,.2f}"],
        ['Total Payable Amount', f"Rs.{agreement.total_payable:,.2f}"]
    ]

    for row in table_data:
        pdf.set_font('Arial', 'B', 10)
        pdf.cell(80, 8, f'  {row[0]}', 1, 0, 'L')
        pdf.set_font('Arial', '', 10)
        pdf.cell(110, 8, f'  {row[1]}', 1, 1, 'L')

    pdf.ln(10)

    # Terms Table
    pdf.set_fill_color(248, 250, 252)
    pdf.set_font('Arial', 'B', 12)
    pdf.cell(190, 10, '  DETAILED TERMS & CONDITIONS', 0, 1, 'L', True)

    pdf.set_font('Arial', '', 9)
    terms = [
        ['Payment Due Date', 'The same calendar date of each month as the disbursement date.'],
        ['Late Fee Penalty', '2.0% per month on any overdue balance.'],
        ['Prepayment Terms', 'Allowed after 6 successful EMI payments with 0% penalty.'],
        ['Security', 'See clause 4 of the signed terms.'],
        ['Regulatory Authority', 'Governed by Reserve Bank of India (RBI) guidelines.']
    ]

    for row in terms:
        pdf.set_font('Arial', 'B', 9)
        pdf.cell(60, 8, f'  {row[0]}', 1, 0, 'L')
        pdf.set_font('Arial', '', 9)
        pdf.cell(130, 8, f'  {row[1]}', 1, 1, 'L')

    pdf.ln(10)

    # Standard Terms Box
    pdf.set_font('Arial', 'B', 11)
    pdf.cell(0, 10, 'Standard Declaration', 0, 1, 'L')
    pdf.set_font('Arial', 'I', 9)
    pdf.set_text_color(80, 80, 80)
    pdf.multi_cell(0, 5, agreement.agreement_summary.replace("Ã¢â€šÂ¹", "Rs."))

    pdf.ln(10)

    # Signature Seal
    if agreement.signed_at:
        pdf.set_draw_color(16, 185, 129)  # Emerald
        pdf.set_line_width(2)
        pdf.set_fill_color(236, 253, 245)

        # Draw Seal Box
        seal_x = 130
        seal_y = pdf.get_y()
        if seal_y > 230: # Page break if near bottom
            pdf.add_page()
            seal_y = pdf.get_y()

        pdf.rect(seal_x, seal_y, 60, 40, 'FD')

        pdf.set_xy(seal_x + 5, seal_y + 5)
        pdf.set_font('Arial', 'B', 12)
        pdf.set_text_color(5, 150, 105)
        pdf.cell(50, 8, 'DIGITALLY SIGNED', 0, 1, 'C')

        pdf.set_font('Arial', '', 8)
        pdf.set_text_color(100, 100, 100)
        pdf.set_x(seal_x + 5)
        pdf.cell(50, 5, f'Authenticated: {agreement.signed_at.strftime("%d-%b-%Y %H:%M")}', 0, 1, 'C')
        pdf.set_x(seal_x + 5)
        pdf.cell(50, 5, f'IP Hash: {agreement.ip_address_hash[:16] if agreement.ip_address_hash else "SHA-256"}', 0, 1, 'C')

        # Tick icon placeholder
        pdf.set_font('Courier', 'B', 14)
        pdf.set_xy(seal_x + 5, seal_y + 25)
        pdf.cell(50, 10, '[VERIFIED-AUTH]', 0, 0, 'C')
    else:
        pdf.set_font('Arial', 'B', 10)
        pdf.set_text_color(220, 38, 38)
        pdf.cell(0, 10, 'UNSIGNED DOCUMENT - NOT VALID FOR DISBURSEMENT', 0, 1, 'C')

    # Output to Stream
    pdf_out = io.BytesIO()
    pdf_out.write(pdf.output(dest='S'))
    pdf_out.seek(0)

    return StreamingResponse(
        pdf_out,
        media_type="application/pdf",
        headers={"Content-Disposition": f"attachment; filename=LoanAgreement_{agreement.id.hex[:8]}.pdf"}
    )


def artifact_bytes(agreement, value, magic):
    """Only historical pre-v4 records may contain raw PDF/PNG bytes."""
    if not agreement.agreement_version.startswith("v4.") and value.startswith(magic):
        return value
    try:
        return open_document(value)
    except InvalidToken:
        raise HTTPException(409, "Agreement integrity check failed") from None


async def audited_download(db, agreement, borrower_name, actor, actor_type):
    await check_access(db, agreement)
    response = await _serve_agreement_pdf(db, agreement, borrower_name)
    await log_audit(db, actor.id, "AGREEMENT_DOWNLOAD", entity_type="loan_agreement",
                    entity_id=agreement.id, actor_type=actor_type,
                    metadata={"version": agreement.agreement_version,
                              "pdf_sha256": response.headers["X-Content-SHA256"]})
    await db.commit()
    return response


async def _serve_agreement_pdf(db: AsyncSession, agreement: models.LoanAgreement, borrower_name: str) -> Response:
    """Return frozen PDF bytes for signed agreements (freezing legacy ones once), or a draft for unsigned."""
    from app.agreements import render_agreement_pdf, sha256_hex

    if agreement.consent_given or (agreement.status or "").upper() == "SIGNED":
        artifact = (
            await db.execute(
                select(models.AgreementArtifact).where(models.AgreementArtifact.agreement_id == agreement.id)
            )
        ).scalars().first()
        if artifact is None and agreement.agreement_version in ("v2.0", "v3.0", "v4.0", "v4.1", "v4.2", "v4.3"):
            raise HTTPException(status_code=409, detail="Signed agreement file missing")
        data = None
        if artifact is not None:
            data = artifact_bytes(agreement, artifact.pdf_bytes, b"%PDF-")
            if artifact.application_id != agreement.application_id or sha256_hex(data) != artifact.pdf_sha256:
                raise HTTPException(409, "Agreement integrity check failed")
        if agreement.agreement_version in ("v4.0", "v4.1", "v4.2", "v4.3"):
            final = await db.get(models.CountersignedAgreement, agreement.id)
            if final:
                if final.borrower_sha256 != artifact.pdf_sha256:
                    raise HTTPException(409, "Agreement parent mismatch")
                try:
                    data, digest = await evidence.final_copy(db, agreement.id)
                except InvalidToken:
                    raise HTTPException(409, "Countersignature integrity check failed") from None
                return Response(content=data, media_type="application/pdf", headers={
                    "Content-Disposition": f"attachment; filename=LoanAgreement_{agreement.id.hex[:8]}.pdf",
                    "Cache-Control": "private, no-store", "X-Content-SHA256": digest})
        if artifact is None:
            pdf_bytes = await run_in_threadpool(render_agreement_pdf, agreement, borrower_name, signature_png=None)
            pdf_hash = sha256_hex(pdf_bytes)
            artifact = models.AgreementArtifact(
                agreement_id=agreement.id,
                application_id=agreement.application_id,
                signature_png=None,
                pdf_bytes=seal_document(pdf_bytes),
                pdf_sha256=pdf_hash,
            )
            db.add(artifact)
            data = pdf_bytes
        return Response(
            content=data,
            media_type="application/pdf",
            headers={
                "Content-Disposition": f"attachment; filename=LoanAgreement_{agreement.id.hex[:8]}.pdf",
                "Cache-Control": "private, no-store",
                "X-Content-SHA256": artifact.pdf_sha256,
            },
        )

    files = await evidence.frozen_files(db, agreement)
    draft_bytes = (await render_async(agreement, None, files) if agreement.agreement_version in ("v4.2", "v4.3")
                   else await run_in_threadpool(render_agreement_pdf, agreement, borrower_name, files=files))
    return Response(
        content=draft_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f"attachment; filename=LoanAgreement_{agreement.id.hex[:8]}_DRAFT.pdf",
            "Cache-Control": "private, no-store",
            "X-Content-SHA256": sha256_hex(draft_bytes),
        },
    )


@router.get("/kyc/{application_id}/agreement/download")
async def download_loan_agreement(
    application_id: str,
    current_user: models.User = Depends(auth.get_current_user),
    db: AsyncSession = Depends(database.get_db)
):
    """Download Loan Agreement PDF (frozen bytes with X-Content-SHA256 when signed)."""
    application, prediction, kyc_tracking = await verify_kyc_eligibility(
        application_id, current_user.id, db, allow_disbursed=True
    )

    agree_query = select(models.LoanAgreement).where(
        models.LoanAgreement.application_id == application.id,
        models.LoanAgreement.user_id == application.user_id,
    )
    agreement = (await db.execute(agree_query)).scalars().first()
    if not agreement:
        raise HTTPException(status_code=400, detail="Agreement not found. Please view it first to generate.")

    borrower_name = f"{current_user.first_name or ''} {current_user.last_name or ''}".strip() or current_user.email
    return await audited_download(db, agreement, borrower_name, current_user, "customer")


@router.get("/admin/applications/{application_id}/agreement/download")
async def admin_download_loan_agreement(
    application_id: str,
    current_admin: models.AdminUser = Depends(agreement_officer),
    db: AsyncSession = Depends(database.get_db)
):
    """Admin endpoint to download the Loan Agreement PDF (frozen bytes when signed)."""
    from sqlalchemy.orm import selectinload
    query = select(models.LoanApplication).options(
        selectinload(models.LoanApplication.user)
    ).where(models.LoanApplication.id == application_id)
    application = (await db.execute(query)).scalars().first()
    if not application:
        raise HTTPException(status_code=404, detail="Application not found")

    agree_query = select(models.LoanAgreement).where(
        models.LoanAgreement.application_id == application.id,
        models.LoanAgreement.user_id == application.user_id,
    )
    agreement = (await db.execute(agree_query)).scalars().first()
    if not agreement:
        raise HTTPException(status_code=404, detail="Agreement not found")

    borrower_name = f"{application.user.first_name or ''} {application.user.last_name or ''}".strip() or application.user.email
    return await audited_download(db, agreement, borrower_name, current_admin, "admin")


@router.post("/kyc/{application_id}/agreement/sign")
async def sign_loan_agreement(
    application_id: str,
    sign_data: schemas.AgreementSignRequest,
    request: Request,
    current_user: models.User = Depends(auth.require_fresh_auth),
    db: AsyncSession = Depends(database.get_db)
):
    """Sign the loan agreement with a drawn PNG signature and freeze the PDF artifact."""
    from app.utils import device_utils
    from app.agreements import render_agreement_pdf, sha256_hex, validate_signature_png
    from app.kyc.status import recompute_kyc_status

    application, prediction, kyc_tracking = await verify_kyc_eligibility(
        application_id, current_user.id, db
    )

    if await lifecycle.lock_status(db, application) not in lifecycle.APPROVED_STAGES:
        raise HTTPException(409, "Loan is no longer open for signing")
    await underwriting.ready(db, application)
    if not sign_data.consent_checkbox:
        raise HTTPException(status_code=400, detail="You must check the consent checkbox to sign")

    agree_query = select(models.LoanAgreement).where(
        models.LoanAgreement.application_id == application.id,
        models.LoanAgreement.user_id == application.user_id,
    )
    agreement = (await db.execute(agree_query)).scalars().first()
    if not agreement:
        raise HTTPException(status_code=400, detail="Agreement not found. Generate it first.")

    if agreement.consent_given or (agreement.status or "").upper() == "SIGNED":
        raise HTTPException(status_code=409, detail="Agreement already signed")

    await check_access(db, agreement, application)
    consent = sign_data.consent_text_acknowledged
    if not consent.strip() or len(consent) > 8192 or (
        agreement.agreement_version in ("v3.0", "v4.0", "v4.1", "v4.2", "v4.3") and consent != consent_for(agreement)
    ):
        raise HTTPException(409, "Review the current agreement and consent statement")
    sig_bytes = await run_in_threadpool(validate_signature_png, sign_data.signature_png)

    ip = device_utils.get_client_ip(request)
    ip_hash = device_utils.hash_ip(ip)
    now_utc = datetime.now(timezone.utc)

    agreement.consent_given = True
    agreement.consent_checkbox_text = consent
    agreement.signed_at = now_utc
    agreement.ip_address_hash = ip_hash
    agreement.user_agent = request.headers.get("User-Agent", "")
    agreement.status = "SIGNED"

    borrower_name = f"{current_user.first_name or ''} {current_user.last_name or ''}".strip() or current_user.email
    files = await evidence.frozen_files(db, agreement)
    pdf_bytes = (await render_async(agreement, sig_bytes, files) if agreement.agreement_version in ("v4.2", "v4.3")
                 else await run_in_threadpool(render_agreement_pdf, agreement, borrower_name, signature_png=sig_bytes, files=files))
    pdf_hash = sha256_hex(pdf_bytes)

    artifact = models.AgreementArtifact(
        agreement_id=agreement.id,
        application_id=application.id,
        signature_png=seal_document(sig_bytes),
        pdf_bytes=seal_document(pdf_bytes),
        pdf_sha256=pdf_hash,
    )
    db.add(artifact)
    await db.flush()

    kyc_tracking.step_3_agreement = "COMPLETED"
    await recompute_kyc_status(db, application.id, kyc_tracking)

    await log_audit(
        db, current_user.id,
        models.AuditAction.CONSENT_ACCEPTED,
        entity_type="loan_agreement",
        entity_id=agreement.id,
        description="Loan agreement signed digitally with drawn signature",
        metadata={"pdf_sha256": pdf_hash, "version": agreement.agreement_version,
                  "consent_sha256": sha256_hex(consent.encode()), "signed_at": now_utc.isoformat()},
        request=request,
        actor_type="customer",
    )
    await lifecycle.sync_kyc(
        db, application, actor_type="customer", actor_id=current_user.id,
        trigger="agreement_signed", details={"agreement_id": agreement.id, "pdf_sha256": pdf_hash},
    )

    await db.commit()
    return {
        "message": "Agreement signed successfully",
        "signed_at": agreement.signed_at.isoformat(),
        "agreement_id": str(agreement.id),
        "pdf_sha256": pdf_hash,
    }


@router.get("/admin/applications/{application_id}/agreement")
async def get_admin_application_agreement(
    application_id: str,
    admin = Depends(agreement_officer),
    db: AsyncSession = Depends(database.get_db)
):
    """Get signed loan agreement for an application"""
    from sqlalchemy.orm import selectinload

    # Fetch agreement
    query = (
        select(models.LoanAgreement)
        .join(models.LoanApplication, models.LoanApplication.id == models.LoanAgreement.application_id)
        .where(models.LoanAgreement.application_id == application_id,
               models.LoanAgreement.user_id == models.LoanApplication.user_id)
    )
    result = await db.execute(query)
    agreement = result.scalars().first()

    if not agreement:
        raise HTTPException(status_code=404, detail="Agreement not found for this application")

    await check_access(db, agreement)
    import base64
    artifact = (
        await db.execute(
            select(models.AgreementArtifact).where(models.AgreementArtifact.agreement_id == agreement.id)
        )
    ).scalars().first()
    final = await db.get(models.CountersignedAgreement, agreement.id)
    if artifact and artifact.application_id != agreement.application_id:
        raise HTTPException(409, "Agreement mismatch")
    ink = artifact_bytes(agreement, artifact.signature_png, b"\x89PNG\r\n\x1a\n") if artifact and artifact.signature_png else None
    sig_data_url = (
        f"data:image/png;base64,{base64.b64encode(ink).decode('ascii')}"
        if artifact and artifact.signature_png
        else None
    )

    result = {
        "id": str(agreement.id),
        "application_id": str(agreement.application_id),
        "agreement_version": agreement.agreement_version,
        "loan_amount": agreement.loan_amount,
        "interest_rate": agreement.interest_rate,
        "tenure_months": agreement.tenure_months,
        "emi_amount": agreement.emi_amount,
        "processing_fee": agreement.processing_fee,
        "total_payable": agreement.total_payable,
        "agreement_summary": agreement.agreement_summary,
        "consent_given": agreement.consent_given,
        "signed_at": agreement.signed_at.isoformat() if agreement.signed_at else None,
        "ip_address_hash": agreement.ip_address_hash,
        "pdf_sha256": final.pdf_sha256 if final else artifact.pdf_sha256 if artifact else None,
        "countersigned_at": final.signed_at.isoformat() if final else None,
        "signature_png": sig_data_url,
        "status": agreement.status
    }
    await log_audit(db, admin.id, "AGREEMENT_VIEW", entity_type="loan_agreement",
                    entity_id=agreement.id, actor_type="admin")
    await db.commit()
    return result


@router.get("/kyc/{application_id}/agreement/history")
async def agreement_history(application_id: UUID, current_user=Depends(auth.get_current_user),
                            db: AsyncSession = Depends(database.get_db)):
    """Historical signatures are evidence only. Never return a reusable consent or signature."""
    loan = await db.scalar(select(models.LoanApplication).where(
        models.LoanApplication.id == application_id, models.LoanApplication.user_id == current_user.id
    ).with_for_update())
    if not loan:
        raise HTTPException(404, "Application unavailable")
    rows = (await db.execute(text("""
        SELECT v.id AS agreement_id, v.signed_at, v.agreement_version,
               h.offer_version, h.superseded_at, a.pdf_sha256
        FROM public.loan_agreement_versions v
        JOIN public.agreement_artifacts a ON a.agreement_id=v.id AND a.application_id=v.application_id
        LEFT JOIN public.agreement_supersessions h ON h.agreement_id=v.id
        WHERE v.application_id=:loan AND v.user_id=:owner AND v.status='SIGNED' AND v.consent_given
        ORDER BY v.signed_at DESC, v.id
    """), dict(loan=loan.id, owner=current_user.id))).mappings().all()
    current = {}
    if underwriting.enabled(loan):
        _, case = await underwriting.fetch(db, loan)
        current = case.get("offer") or {}
    versions = []
    for row in rows:
        item = dict(row)
        item["status"] = "SUPERSEDED" if row["superseded_at"] else "SIGNED"
        if not row["superseded_at"] and current.get("agreement_id") == str(row["agreement_id"]):
            item["offer_version"] = current["version"]
        versions.append(item)
    return versions
