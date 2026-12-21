"""Synthetic tests, no network or DB. Run with backend on PYTHONPATH."""
import asyncio
import os
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.kyc import ocr
from app.services import private_compute as bridge


@pytest.fixture
def worker(monkeypatch):
    monkeypatch.setenv("COMPUTE_SERVICE_TOKEN", "synthetic-token")
    monkeypatch.setenv("COMPUTE_ROLE", "both")
    import compute_worker
    with TestClient(compute_worker.app) as client:
        yield compute_worker, client


def test_private_compute_auth_and_limits(worker):
    module, client = worker
    assert client.get("/health").status_code == 200
    assert client.post("/v1/ocr", json={}).status_code == 401
    client.headers["Authorization"] = "Bearer synthetic-token"
    assert client.post("/v1/ocr", json={"content": "!"}).status_code == 422
    with patch.object(module.predictions, "pending", module.predictions.limit):
        response = client.post("/v1/predict", json={"features": {}})
        assert response.status_code == 503
        assert response.headers["retry-after"] == "2"


def test_private_compute_ocr_roundtrip(worker, monkeypatch):
    module, client = worker
    monkeypatch.setenv("OCR_SERVICE_URL", "http://testserver")
    monkeypatch.setattr(ocr, "_get_semaphore", lambda: asyncio.Semaphore(1))
    expected = dict(status="OK", masked_raw_text="sample", extracted_fields={})
    with patch.object(module, "_run_ocr_sync", return_value=expected) as scan,             patch.object(bridge.httpx, "Client", return_value=client):
        # TestClient is already open, only borrow its post method.
        from contextlib import nullcontext
        bridge.httpx.Client.return_value = nullcontext(client)
        result = asyncio.run(ocr.run_ocr(b"sample", mime_type="image/png", document_type="PAN"))
        assert result["masked_raw_text"] == "sample"
        scan.assert_called_once_with(b"sample", "image/png", "PAN", module.settings)


def test_private_compute_prediction(worker, monkeypatch):
    module, client = worker
    result = dict(application_date="2026-01-01", decision="PENDING_REVIEW", decision_reason="review",
                  approval_probability=50, ml_probability=48, model_version="synthetic",
                  credit_score=dict(min=1, max=2, rating="test", display="1-2"),
                  interest_rate=dict(annual=12, monthly=1),
                  emi=dict(monthly=1, total_interest=1, total_repayment=2),
                  loan_details=dict(amount=1, duration_months=12, duration_years=1),
                  income_analysis=dict(monthly_income=10, annual_income=120,
                                       debt_to_income_ratio=0, emi_to_income_ratio=10),
                  coapplicant=dict(suggested=False, provided=False, reason="test"),
                  explanations=[], kyc_required=False, next_steps=[])
    client.headers["Authorization"] = "Bearer synthetic-token"
    with patch.object(module, "analyze", return_value=result) as analyze:
        response = client.post("/v1/predict", json={"features": {"monthly_income": 10}})
        assert response.status_code == 200
        assert response.json()["ml_probability"] == 48
        analyze.assert_called_once_with({"monthly_income": 10}, manual_review=True)
