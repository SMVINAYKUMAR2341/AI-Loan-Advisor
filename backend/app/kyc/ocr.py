"""Local Tesseract OCR runner for images and PDFs, plus docs.ocr_results persistence."""

from contextlib import closing
import asyncio
import base64
from fastapi import HTTPException
from app.services.private_compute import OCRResult, invoke
import io
import os
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from starlette.concurrency import run_in_threadpool

from app.core.settings import get_settings
from app.kyc.content import PDF_LOCK, check_page
import re
from app.kyc.parsers import mask_aadhaar_numbers, parse_document_fields

_SEMAPHORE: Optional[asyncio.Semaphore] = None


def _get_semaphore() -> asyncio.Semaphore:
    global _SEMAPHORE
    if _SEMAPHORE is None:
        _SEMAPHORE = asyncio.Semaphore(get_settings().ocr_max_concurrency)
    return _SEMAPHORE


def _run_ocr_sync(file_bytes: bytes, mime_type: Optional[str], document_type: str, settings=None) -> dict[str, Any]:
    settings = settings or get_settings()
    try:
        import pytesseract
        from PIL import Image
    except ImportError:
        return {
            "status": "UNAVAILABLE",
            "engine": "tesseract",
            "engine_version": None,
            "confidence": None,
            "extracted_fields": {},
            "masked_raw_text": "",
            "error_message": "OCR dependencies unavailable",
        }

    if settings.tesseract_cmd:
        if not os.path.exists(settings.tesseract_cmd):
            return {
                "status": "UNAVAILABLE",
                "engine": "tesseract",
                "engine_version": None,
                "confidence": None,
                "extracted_fields": {},
                "masked_raw_text": "",
                "error_message": "OCR engine unavailable",
            }
        pytesseract.pytesseract.tesseract_cmd = settings.tesseract_cmd

    try:
        version_str = str(pytesseract.get_tesseract_version())
    except Exception:
        return {
            "status": "UNAVAILABLE",
            "engine": "tesseract",
            "engine_version": None,
            "confidence": None,
            "extracted_fields": {},
            "masked_raw_text": "",
            "error_message": "OCR engine unavailable",
        }

    images: list[Any] = []
    is_pdf = (mime_type or "").lower() == "application/pdf" or file_bytes[:5] == b"%PDF-"
    try:
        if is_pdf:
            try:
                import pypdfium2 as pdfium
            except ImportError:
                return {
                    "status": "FAILED",
                    "engine": "tesseract",
                    "engine_version": version_str,
                    "confidence": None,
                    "extracted_fields": {},
                    "masked_raw_text": "",
                    "error_message": "PDF OCR unavailable",
                }
            with PDF_LOCK, pdfium.PdfDocument(file_bytes) as pdf:
                page_count = min(len(pdf), settings.ocr_max_pdf_pages)
                for idx in range(page_count):
                    check_page(*pdf.get_page_size(idx))
                    with closing(pdf[idx]) as page, closing(page.render(scale=2.0)) as bitmap:
                        images.append(bitmap.to_pil().copy())
        else:
            images.append(Image.open(io.BytesIO(file_bytes)))

        text_parts: list[str] = []
        confidences: list[float] = []
        for img in images:
            data = pytesseract.image_to_data(
                img,
                lang=settings.ocr_lang,
                timeout=settings.ocr_timeout_seconds,
                output_type=pytesseract.Output.DICT,
            )
            raw_words = data.get("text", [])
            line_keys = ("block_num", "par_num", "line_num")
            if all(key in data and len(data[key]) == len(raw_words) for key in line_keys):
                lines: dict[tuple, list[str]] = {}
                for index, word in enumerate(raw_words):
                    if word and word.strip():
                        key = tuple(data[name][index] for name in line_keys)
                        lines.setdefault(key, []).append(word.strip())
                text_parts.append("\n".join(" ".join(words) for words in lines.values()))
            else:
                # Keep compatibility with OCR providers that only return word text.
                words = [word.strip() for word in raw_words if word and word.strip()]
                text_parts.append(" ".join(words))
            for conf in data.get("conf", []):
                try:
                    c_val = float(conf)
                    if c_val >= 0:
                        confidences.append(c_val)
                except (TypeError, ValueError):
                    continue

        raw_text = "\n".join(text_parts).strip()
        avg_conf = round(sum(confidences) / len(confidences), 2) if confidences else None
        masked_text = mask_aadhaar_numbers(raw_text)
        extracted = parse_document_fields(document_type, raw_text)

        if not raw_text:
            status = "NO_TEXT"
        elif avg_conf is not None and avg_conf < 40.0:
            status = "LOW_CONFIDENCE"
        else:
            status = "OK"

        return {
            "status": status,
            "engine": "tesseract",
            "engine_version": version_str,
            "confidence": avg_conf,
            "extracted_fields": extracted,
            "masked_raw_text": masked_text,
            "error_message": None,
        }
    except Exception:
        return {
            "status": "FAILED",
            "engine": "tesseract",
            "engine_version": version_str,
            "confidence": None,
            "extracted_fields": {},
            "masked_raw_text": "",
            "error_message": "OCR processing failed",
        }
    finally:
        for image in images:
            image.close()


def mask_fields(fields):
    masked = dict(fields or {})
    for key in ("pan_number", "account_number", "aadhaar_number"):
        if masked.get(key):
            masked[key] = "****" + str(masked[key])[-4:]
    return masked


async def run_ocr(file_bytes: bytes, *, mime_type=None, document_type=""):
    result = await _run_ocr(file_bytes, mime_type=mime_type, document_type=document_type)
    result["extracted_fields"] = mask_fields(result.get("extracted_fields"))
    text = mask_aadhaar_numbers(result.get("masked_raw_text") or "")
    result["masked_raw_text"] = re.sub(
        r"(?i)[a-z]{5}[0-9]{4}[a-z]|[0-9]{9,18}", "****", text)
    if result.get("error_message"):
        result["error_message"] = "OCR unavailable or failed"
    return result


async def _run_ocr(
    file_bytes: bytes,
    *,
    mime_type: Optional[str] = None,
    document_type: str = "",
) -> dict[str, Any]:
    """Run local or remote OCR with bounded concurrency."""
    sem = _get_semaphore()
    async with sem:
        if url := os.getenv("OCR_SERVICE_URL"):
            payload = {"content": base64.b64encode(file_bytes).decode("ascii"),
                       "mime_type": mime_type, "document_type": document_type}
            try:
                return await run_in_threadpool(invoke, url, "ocr", payload,
                                               float(os.getenv("OCR_SERVICE_TIMEOUT_SECONDS", "120")), OCRResult)
            except HTTPException:
                return OCRResult(status="UNAVAILABLE", extracted_fields={}, masked_raw_text="",
                                 error_message="OCR temporarily unavailable.").model_dump()
        return await run_in_threadpool(_run_ocr_sync, file_bytes, mime_type, document_type)


async def persist_ocr_result(
    db: AsyncSession,
    *,
    document_id,
    application_id,
    ocr_data: dict[str, Any],
) -> Any:
    """Insert or replace the docs.ocr_results row for a KYC document."""
    from app import models

    existing = (
        await db.execute(
            select(models.OCRResult).where(models.OCRResult.document_id == document_id)
        )
    ).scalars().first()

    now_utc = datetime.now(timezone.utc)
    if existing is not None:
        existing.status = ocr_data["status"]
        existing.engine = ocr_data.get("engine", "tesseract")
        existing.engine_version = ocr_data.get("engine_version")
        existing.confidence = ocr_data.get("confidence")
        existing.extracted_fields = ocr_data.get("extracted_fields") or {}
        existing.masked_raw_text = ocr_data.get("masked_raw_text") or ""
        existing.error_message = ocr_data.get("error_message")
        existing.created_at = now_utc
        await db.flush()
        return existing

    row = models.OCRResult(
        id=uuid.uuid4(),
        document_id=document_id,
        application_id=application_id,
        engine=ocr_data.get("engine", "tesseract"),
        engine_version=ocr_data.get("engine_version"),
        status=ocr_data["status"],
        confidence=ocr_data.get("confidence"),
        extracted_fields=ocr_data.get("extracted_fields") or {},
        masked_raw_text=ocr_data.get("masked_raw_text") or "",
        error_message=ocr_data.get("error_message"),
        created_at=now_utc,
    )
    db.add(row)
    await db.flush()
    return row


async def load_ocr_map(db: AsyncSession, document_ids: list) -> dict[Any, Any]:
    """Return {document_id: OCRResult} for the given document IDs."""
    from app import models

    if not document_ids:
        return {}
    rows = (
        await db.execute(
            select(models.OCRResult).where(models.OCRResult.document_id.in_(document_ids))
        )
    ).scalars().all()
    return {r.document_id: r for r in rows}
