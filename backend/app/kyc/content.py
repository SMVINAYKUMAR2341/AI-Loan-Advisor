"""Bound document decoding before image quality checks and OCR."""
import io
import math
import threading

from fastapi import HTTPException

from app.services.upload_documents import scan_document

# PDFium requires serialized access across worker threads.
PDF_LOCK = threading.Lock()


def check_page(width, height):
    if not (0 < width <= 5000 and 0 < height <= 5000
            and math.ceil(width * 2) * math.ceil(height * 2) <= 16_000_000):
        raise ValueError("Unsupported page dimensions")


def validate_content(data, mime):
    if not data or len(data) > 5 * 1024 * 1024:
        raise HTTPException(400, "Upload a nonempty document up to 5 MB")
    scan_document(data)
    try:
        if mime == "application/pdf":
            import pypdfium2 as pdfium
            if not data.startswith(b"%PDF-") or not data.rstrip().endswith(b"%%EOF"):
                raise ValueError
            with PDF_LOCK, pdfium.PdfDocument(data) as pdf:
                if not 1 <= len(pdf) <= 100 or pdf.count_attachments():
                    raise ValueError
                for index in range(len(pdf)):
                    check_page(*pdf.get_page_size(index))
            return
        from PIL import Image
        expected = {"image/png": "PNG", "image/jpeg": "JPEG", "image/jpg": "JPEG"}[mime]
        with Image.open(io.BytesIO(data), formats=[expected]) as image:
            if image.width * image.height > 20_000_000 or getattr(image, "n_frames", 1) != 1:
                raise ValueError
            image.verify()
        with Image.open(io.BytesIO(data), formats=[expected]) as image:
            image.load()
    except ImportError:
        raise HTTPException(503, "Document validation unavailable") from None
    except Exception:
        raise HTTPException(400, "Invalid document or mismatched file type") from None
