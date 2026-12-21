"""Agreement signature validation, deterministic PDF rendering, and SHA-256 helpers."""

import base64
import hashlib
import io
import os
import tempfile
from datetime import datetime, timezone
from typing import Optional

from fastapi import HTTPException
from fpdf import FPDF
from PIL import Image

from app.core.settings import get_settings

_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def validate_signature_png(data_url: Optional[str]) -> bytes:
    """Decode and validate a drawn signature PNG data URL."""
    if not data_url or not isinstance(data_url, str):
        raise HTTPException(status_code=422, detail="Drawn signature PNG is required")

    raw_b64 = data_url.strip()
    if raw_b64.startswith("data:"):
        header, _, payload = raw_b64.partition(",")
        if "image/png" not in header.lower() or ";base64" not in header.lower():
            raise HTTPException(status_code=422, detail="Signature must be a base64-encoded PNG data URL")
        raw_b64 = payload

    try:
        raw_bytes = base64.b64decode(raw_b64, validate=True)
    except Exception:
        raise HTTPException(status_code=422, detail="Invalid base64 encoding for signature PNG")

    settings = get_settings()
    if len(raw_bytes) > settings.signature_max_bytes:
        raise HTTPException(
            status_code=422,
            detail=f"Signature PNG exceeds maximum size of {settings.signature_max_bytes} bytes",
        )
    if not raw_bytes.startswith(_PNG_MAGIC):
        raise HTTPException(status_code=422, detail="Signature payload is not a valid PNG image")

    try:
        img = Image.open(io.BytesIO(raw_bytes))
        img.load()
    except Exception:
        raise HTTPException(status_code=422, detail="Signature PNG image could not be decoded")

    width, height = img.size
    min_w, max_w = settings.SIGNATURE_WIDTH_PX
    min_h, max_h = settings.SIGNATURE_HEIGHT_PX
    if not (min_w <= width <= max_w and min_h <= height <= max_h):
        raise HTTPException(
            status_code=422,
            detail=f"Signature dimensions {width}x{height} outside allowed range ({min_w}-{max_w} x {min_h}-{max_h})",
        )

    rgba = img.convert("RGBA")
    pixels = rgba.getdata()
    total_pixels = width * height
    ink_pixels = sum(1 for r, g, b, a in pixels if a > 20 and (r < 240 or g < 240 or b < 240))
    if ink_pixels < settings.signature_min_ink_pixels:
        raise HTTPException(status_code=422, detail="Signature is too faint or empty; please draw your signature")
    if total_pixels > 0 and (ink_pixels / total_pixels) > settings.signature_max_ink_ratio:
        raise HTTPException(status_code=422, detail="Signature covers too much of the canvas")

    return raw_bytes


def render_agreement_pdf(agreement, borrower_name: str, signature_png=None, files=()) -> bytes:
    from app.services import pdf_client
    if pdf_client.enabled():
        return pdf_client.agreement_job(agreement, signature_png, files, borrower_name=borrower_name)
    return render_local(agreement, borrower_name, signature_png, files)


def render_local(
    agreement,
    borrower_name: str,
    signature_png: Optional[bytes] = None,
    files=(),
) -> bytes:
    """Render a loan agreement PDF deterministically from stored agreement fields."""
    if getattr(agreement, "agreement_version", None) in ("v4.0", "v4.1", "v4.2", "v4.3"):
        from app.services.loan_documents import render_local_agreement as agreement_pdf
        return agreement_pdf(agreement, signature_png, files)
    if getattr(agreement, "agreement_version", None) in ("v2.0", "v3.0"):
        from app.agreement_booklet import render
        return render(agreement, signature_png)
    doc_date = agreement.signed_at or agreement.created_at or datetime.now(timezone.utc)

    class LoanAgreementPDF(FPDF):
        def header(self):
            self.set_fill_color(240, 245, 255)
            self.rect(0, 0, 210, 40, "F")
            self.set_font("Arial", "B", 16)
            self.set_text_color(0, 51, 102)
            self.set_xy(10, 15)
            self.cell(0, 10, "LOANADVISOR FINANCIAL SERVICES", 0, 0, "L")
            self.set_font("Arial", "B", 8)
            self.set_text_color(100, 100, 100)
            self.set_xy(10, 22)
            self.cell(0, 5, "Certified Digital Lending Partner | RBI Compliant Platform", 0, 0, "L")
            self.set_fill_color(20, 184, 166)
            self.set_text_color(255, 255, 255)
            self.set_font("Arial", "B", 7)
            self.set_xy(165, 15)
            self.cell(35, 6, "RBI COMPLIANT", 0, 0, "C", True)
            self.ln(20)

        def footer(self):
            self.set_y(-25)
            self.set_font("Arial", "I", 7)
            self.set_text_color(150, 150, 150)
            self.multi_cell(
                0,
                4,
                "This is a digitally generated document issued under the Information Technology Act, 2000. "
                "Consent obtained via secure e-signature platform. Version: v1.0. "
                "Confidential - Not for public distribution.",
                0,
                "C",
            )
            self.set_font("Arial", "", 7)
            self.cell(0, 10, f"Page {self.page_no()}/{{nb}} | Doc-ID: {str(agreement.id).upper()}", 0, 0, "C")

    pdf = LoanAgreementPDF()
    pdf.alias_nb_pages()
    pdf.add_page()

    pdf.ln(5)
    pdf.set_font("Arial", "B", 22)
    pdf.set_text_color(0, 0, 0)
    pdf.cell(0, 15, "LOAN AGREEMENT", 0, 1, "C")

    pdf.set_font("Arial", "", 10)
    pdf.cell(0, 5, f'Agreement Date: {doc_date.strftime("%d %B %Y")}', 0, 1, "C")
    pdf.ln(10)

    pdf.set_fill_color(240, 249, 255)
    pdf.set_font("Arial", "B", 12)
    pdf.cell(190, 10, "  KEY LOAN PARAMETERS", 0, 1, "L", True)

    pdf.set_font("Arial", "", 10)
    table_data = [
        ["Borrower Name", borrower_name],
        ["Principal Amount", f"Rs.{agreement.loan_amount:,.2f}"],
        ["Annual Interest Rate", f"{agreement.interest_rate}%"],
        ["Loan Tenure", f"{agreement.tenure_months} Months"],
        ["Monthly EMI Amount", f"Rs.{agreement.emi_amount:,.2f}"],
        ["Processing Fee", f"Rs.{agreement.processing_fee:,.2f}"],
        ["Total Payable Amount", f"Rs.{agreement.total_payable:,.2f}"],
    ]
    for row in table_data:
        pdf.set_font("Arial", "B", 10)
        pdf.cell(80, 8, f"  {row[0]}", 1, 0, "L")
        pdf.set_font("Arial", "", 10)
        pdf.cell(110, 8, f"  {row[1]}", 1, 1, "L")

    pdf.ln(10)
    pdf.set_fill_color(248, 250, 252)
    pdf.set_font("Arial", "B", 12)
    pdf.cell(190, 10, "  DETAILED TERMS & CONDITIONS", 0, 1, "L", True)

    pdf.set_font("Arial", "", 9)
    terms = [
        ["Payment Due Date", "The same calendar date of each month as the disbursement date."],
        ["Late Fee Penalty", "2.0% per month on any overdue balance."],
        ["Prepayment Terms", "Allowed after 6 successful EMI payments with 0% penalty."],
        ["Security", "See clause 4 of the signed terms."],
        ["Regulatory Authority", "Governed by Reserve Bank of India (RBI) guidelines."],
    ]
    for row in terms:
        pdf.set_font("Arial", "B", 9)
        pdf.cell(60, 8, f"  {row[0]}", 1, 0, "L")
        pdf.set_font("Arial", "", 9)
        pdf.cell(130, 8, f"  {row[1]}", 1, 1, "L")

    pdf.ln(10)
    pdf.set_font("Arial", "B", 11)
    pdf.cell(0, 10, "Standard Declaration", 0, 1, "L")
    pdf.set_font("Arial", "I", 9)
    pdf.set_text_color(80, 80, 80)
    pdf.multi_cell(0, 5, (agreement.agreement_summary or "").replace("\u20b9", "Rs."))

    pdf.ln(10)
    if agreement.signed_at:
        pdf.set_draw_color(16, 185, 129)
        pdf.set_line_width(1.5)
        pdf.set_fill_color(236, 253, 245)

        seal_x = 120
        seal_y = pdf.get_y()
        if seal_y > 220:
            pdf.add_page()
            seal_y = pdf.get_y()

        pdf.rect(seal_x, seal_y, 75, 48, "FD")
        pdf.set_xy(seal_x + 3, seal_y + 3)
        pdf.set_font("Arial", "B", 10)
        pdf.set_text_color(5, 150, 105)
        pdf.cell(69, 6, "DIGITALLY SIGNED", 0, 1, "C")

        pdf.set_font("Arial", "", 7)
        pdf.set_text_color(100, 100, 100)
        pdf.set_x(seal_x + 3)
        pdf.cell(69, 4, f'Signed At: {agreement.signed_at.strftime("%d-%b-%Y %H:%M UTC")}', 0, 1, "C")
        pdf.set_x(seal_x + 3)
        ip_short = (agreement.ip_address_hash or "SHA-256")[:16]
        pdf.cell(69, 4, f"IP Hash: {ip_short}", 0, 1, "C")

        if signature_png:
            tmp_path = None
            try:
                with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
                    tmp.write(signature_png)
                    tmp_path = tmp.name
                pdf.image(tmp_path, x=seal_x + 10, y=seal_y + 19, w=55, h=24)
            finally:
                if tmp_path and os.path.exists(tmp_path):
                    os.unlink(tmp_path)
        else:
            pdf.set_font("Courier", "B", 10)
            pdf.set_xy(seal_x + 3, seal_y + 26)
            pdf.cell(69, 8, "[SIGNED BY TYPED CONSENT]", 0, 0, "C")
    else:
        pdf.set_font("Arial", "B", 10)
        pdf.set_text_color(220, 38, 38)
        pdf.cell(0, 10, "UNSIGNED DOCUMENT - NOT SIGNED", 0, 1, "C")

    raw = pdf.output(dest="S")
    return bytes(raw) if isinstance(raw, (bytes, bytearray)) else raw.encode("latin-1")
