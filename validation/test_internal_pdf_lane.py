"""Run with PYTHONPATH=backend from the repository root."""
from types import SimpleNamespace
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from app import pdf_worker
from app.services import pdf_client


@pytest.fixture
def worker(monkeypatch):
    monkeypatch.setenv("PDF_WORKER_TOKEN", "t" * 40)
    monkeypatch.setenv("PDF_WORKER_URL", "http://testserver")
    with TestClient(pdf_worker.app) as client:
        def stream(method, url, *, headers, json, **kwargs):
            return client.stream(method, url, headers=headers, json=json)
        monkeypatch.setattr(pdf_client.httpx, "stream", stream)
        yield client


def test_access(worker, monkeypatch):
    assert worker.post("/v1/report").status_code == 401
    monkeypatch.delenv("PDF_WORKER_TOKEN")
    assert worker.get("/health").status_code == 503
    with pytest.raises(HTTPException):
        pdf_client.request_pdf("report")


def test_estimate(worker):
    pdf = pdf_client.request_pdf("estimate", estimate=dict(
        reference="TEST", created_at="2026-01-01", amount=12000, emi=1100,
        months=12, rate=10, total_interest=800, total_repayment=12800,
        budget=None, joint=False, rules_only=True))
    assert pdf.startswith(b"%PDF-")


def test_report(worker):
    assert pdf_client.request_pdf("report", applicant=dict(
        full_name="Synthetic", loan_amount=12000, loan_duration=12, monthly_income=5000),
        analysis=dict(interest_rate={"annual": 10}, debt=0)).startswith(b"%PDF-")


def test_agreement(worker):
    from app.agreements import render_agreement_pdf
    a = SimpleNamespace(id="test", created_at="2026-01-01T00:00:00",
                        loan_amount=12000, interest_rate=10, tenure_months=12,
                        emi_amount=1100, processing_fee=0, total_payable=13200,
                        agreement_summary="Synthetic example")
    assert render_agreement_pdf(a, "Synthetic").startswith(b"%PDF-")


def test_counter(worker, monkeypatch):
    from app.services import loan_documents
    def check(a, ink, files, counter):
        assert ink == b"ink" and files == [("x", "label", "application/pdf", b"raw")]
        assert counter["signature"] == b"second"
        return b"%PDF-test\n%%EOF"
    monkeypatch.setattr(loan_documents, "render_local_agreement", check)
    pdf_client.agreement_job(SimpleNamespace(), b"ink", [("x", "label", "application/pdf", b"raw")],
                             {"signature": b"second"})


def test_busy_and_invalid(worker, monkeypatch):
    monkeypatch.setattr(pdf_worker, "busy", SimpleNamespace(locked=lambda: True))
    with pytest.raises(HTTPException) as error:
        pdf_client.request_pdf("report")
    assert error.value.status_code == 503
    monkeypatch.setattr(pdf_worker, "busy", pdf_worker.asyncio.Lock())
    monkeypatch.setattr(pdf_worker, "render", lambda *_: b"%PDF-truncated")
    with pytest.raises(HTTPException):
        pdf_client.request_pdf("report")
