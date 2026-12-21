"""Private ASGI renderer. Run one active job per process for ReportLab safety."""
import asyncio
import base64
import json
import os
import secrets
from datetime import datetime
from types import SimpleNamespace

from fastapi import FastAPI, HTTPException, Request, Response
from starlette.concurrency import run_in_threadpool

from app.services.pdf_client import LIMIT

app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
busy = asyncio.Lock()


def decode(value):
    return base64.b64decode(value, validate=True) if value is not None else None


def render(kind, body):
    data = json.loads(body)
    if kind == "report":
        from app.services.report_generator import generate_loan_report_pdf
        return bytes(generate_loan_report_pdf(SimpleNamespace(**data["applicant"]), data["analysis"]))
    if kind == "estimate":
        from app.services.customer_analysis import customer_pdf
        return customer_pdf(data["estimate"])
    from app.agreements import render_local as render_agreement_pdf
    from app.services.loan_documents import render_local_agreement as agreement_pdf
    a = SimpleNamespace(**{"created_at": None, "signed_at": None, **data["agreement"]})
    for field in ("created_at", "signed_at"):
        value = getattr(a, field)
        if value:
            setattr(a, field, datetime.fromisoformat(value))
    files = [(n, label, mime, decode(raw)) for n, label, mime, raw in data["files"]]
    signature = decode(data["signature"])
    counter = data["counter"]
    if counter:
        counter["signature"] = decode(counter["signature"])
        return agreement_pdf(a, signature, files, counter)
    return render_agreement_pdf(a, data["borrower_name"], signature, files)


@app.get("/health")
def health():
    return Response(status_code=200 if len(os.getenv("PDF_WORKER_TOKEN", "")) >= 32 else 503)


@app.post("/v1/{kind}")
async def generate(kind: str, request: Request):
    token = os.getenv("PDF_WORKER_TOKEN", "")
    if len(token) < 32 or not secrets.compare_digest(
            request.headers.get("authorization", "").encode(), ("Bearer " + token).encode()):
        raise HTTPException(401)
    if kind not in ("estimate", "report", "agreement"):
        raise HTTPException(404)
    if busy.locked():
        raise HTTPException(503)
    async with busy:
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > LIMIT:
                raise HTTPException(413)
            body.extend(chunk)
        try:
            pdf = await run_in_threadpool(render, kind, body)
        except Exception:
            raise HTTPException(500, "PDF rendering failed") from None
        return Response(bytes(pdf), media_type="application/pdf", headers={"Cache-Control": "no-store"})
