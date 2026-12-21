"""Run with docker compose exec -T api python - on the isolated test stack."""
import asyncio
import os
from io import BytesIO

import httpx
from PIL import Image, ImageDraw, ImageFont
from pypdfium2 import PdfDocument

from app.kyc import ocr
from app.services import pdf_client
from app.services.loan_documents import HEADINGS

for key, target in (("OCR_SERVICE_URL", "http://ocr:8091"),
                    ("PREDICTION_SERVICE_URL", "http://prediction:8091"),
                    ("PDF_WORKER_URL", "http://pdf-worker:8092")):
    assert os.environ[key] == target

with httpx.Client(timeout=60, trust_env=False) as client:
    for portal in ("customer", "admin"):
        origin = f"http://{portal}:8080"
        assert "<html" in client.get(origin).raise_for_status().text.lower()
        assert client.get(origin + "/api/readyz").raise_for_status().json()["database"] == "connected"
        assert client.get(origin + "/api/loan-applications").status_code in (401, 403)
        print(portal, "HTML, DB readiness and anonymous denial passed")
    client.post("http://customer:8080/api/predict-loan",
                json={"applicant_income": 50000, "loan_amount": 100}).raise_for_status()
    print("Proxied prediction passed")

image = Image.new("RGB", (900, 150), "white")
ImageDraw.Draw(image).text((40, 35), "SAMPLE DOCUMENT", fill="black", font=ImageFont.load_default(size=64))
buf = BytesIO()
image.save(buf, "PNG")
scan = asyncio.run(ocr.run_ocr(buf.getvalue(), mime_type="image/png"))
assert scan["status"] == "OK" and "SAMPLE DOCUMENT" in scan["masked_raw_text"], scan["status"]
print("OCR text verified")

report = pdf_client.request_pdf("report", applicant=dict(full_name="Synthetic", loan_amount=12000,
                                loan_duration=12, monthly_income=5000),
                                analysis=dict(interest_rate={"annual": 10}, debt=0))
titles = HEADINGS + [f"Instruction {n}" for n in range(3)] + [f"Clause {n}" for n in range(16)]
titles += ["Key Facts Statement (KFS)", "Amortization"] + [f"Annexure {n}" for n in range(12)]
summary = "\f".join(f"{heading}\n\nSynthetic fixture\n\nReview" for heading in titles)
draft = pdf_client.request_pdf("agreement", borrower_name="Synthetic", files=[], signature=None, counter=None,
                               agreement=dict(agreement_version="v4.3", id="demo43", created_at="2026-01-01", loan_amount=12000,
                                              interest_rate=10, tenure_months=12, emi_amount=1100,
                                              processing_fee=0, total_payable=13200, agreement_summary=summary))
for raw, marker in ((report, "synthetic"), (draft, "synthetic fixture")):
    pages = PdfDocument(raw)
    if raw is draft:
        assert len(pages) == 30
    assert marker in " ".join(page.get_textpage().get_text_range() for page in pages).lower()
    print("PDF content verified", len(pages), "pages")

