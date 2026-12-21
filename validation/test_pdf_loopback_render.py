"""Exercise the real HTTP transport with synthetic inputs only."""
import secrets
import socket
import threading
import time
from datetime import datetime, timezone
from io import BytesIO
from types import SimpleNamespace

import pytest
import uvicorn
from fastapi import HTTPException
from pypdf import PdfReader

from app import pdf_worker
from app.services import pdf_client


@pytest.fixture
def live_pdf(monkeypatch):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{sock.getsockname()[1]}"
        monkeypatch.setenv("PDF_WORKER_URL", url)
        monkeypatch.setenv("PDF_WORKER_TOKEN", secrets.token_hex(32))
        server = uvicorn.Server(uvicorn.Config(pdf_worker.app, log_config=None,
                                                access_log=False, ws="none"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 15
            while not server.started:
                assert thread.is_alive() and time.monotonic() < deadline
                time.sleep(0.02)
            yield url
        finally:
            server.should_exit = True
            thread.join(10)
            assert not thread.is_alive()


def test_loopback_rendering(live_pdf):
    from app.agreements import render_agreement_pdf

    report = pdf_client.request_pdf(
        "report", applicant=dict(full_name="Synthetic", loan_amount=12000,
                                 loan_duration=12, monthly_income=5000),
        analysis=dict(interest_rate={"annual": 10}, debt=0))
    agreement = render_agreement_pdf(SimpleNamespace(
        id="demo42", created_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        loan_amount=12000, interest_rate=10, tenure_months=12,
        emi_amount=1100, processing_fee=0, total_payable=13200,
        agreement_summary="Synthetic terms"), "Synthetic")
    for raw, marker in [(report, "synthetic"), (agreement, "synthetic terms")]:
        pages = PdfReader(BytesIO(raw)).pages
        assert marker in " ".join(page.extract_text() for page in pages).lower()


def test_unsigned_payload(live_pdf):
    raw = pdf_client.request_pdf(
        "agreement", borrower_name="Synthetic", files=[], signature=None, counter=None,
        agreement=dict(id="demo43", created_at="2026-01-01", loan_amount=12000,
                       interest_rate=10, tenure_months=12, emi_amount=1100,
                       processing_fee=0, total_payable=13200, agreement_summary="Draft"))
    assert len(PdfReader(BytesIO(raw)).pages) > 0


def test_missing_worker_url(monkeypatch):
    monkeypatch.delenv("PDF_WORKER_URL", raising=False)
    monkeypatch.setenv("PDF_WORKER_TOKEN", secrets.token_hex(32))
    with pytest.raises(HTTPException) as exc:
        pdf_client.request_pdf("report")
    assert exc.value.status_code == 503
