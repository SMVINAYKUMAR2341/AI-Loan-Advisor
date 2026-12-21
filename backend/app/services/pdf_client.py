"""Internal PDF client. Only projected render inputs cross the service boundary."""
import base64
import os

import httpx
from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder

LIMIT = 64 * 1024 * 1024


def enabled():
    return bool(os.getenv("PDF_WORKER_URL"))


def request_pdf(kind, **data):
    token = os.getenv("PDF_WORKER_TOKEN", "")
    if not enabled() or len(token) < 32:
        raise HTTPException(503, "PDF worker unavailable")
    url = os.environ["PDF_WORKER_URL"].rstrip("/") + "/v1/" + kind
    try:
        with httpx.stream("POST", url, json=jsonable_encoder(data),
                          headers={"Authorization": "Bearer " + token},
                          timeout=httpx.Timeout(60, connect=3), trust_env=False) as response:
            if response.status_code == 413:
                raise HTTPException(413, "PDF inputs too large")
            if response.status_code == 200 and response.headers.get("content-type") == "application/pdf":
                result = bytearray()
                for chunk in response.iter_bytes():
                    result.extend(chunk)
                    if len(result) > LIMIT:
                        raise HTTPException(502, "Oversized PDF")
                if result.startswith(b"%PDF-") and result.rstrip().endswith(b"%%EOF"):
                    return bytes(result)
    except httpx.HTTPError:
        pass
    raise HTTPException(503, "PDF worker unavailable")


def encode(data):
    return base64.b64encode(data).decode("ascii") if data is not None else None


def agreement_job(a, signature, files, counter=None, borrower_name=""):
    fields = ("agreement_version created_at signed_at id application_id loan_amount "
              "tenure_months agreement_summary emi_amount interest_rate processing_fee "
              "total_payable ip_address_hash").split()
    return request_pdf("agreement", agreement={k: getattr(a, k, None) for k in fields},
                       borrower_name=borrower_name, signature=encode(signature),
                       files=[[name, label, mime, encode(raw)] for name, label, mime, raw in files],
                       counter=dict(counter, signature=encode(counter["signature"])) if counter else None)
