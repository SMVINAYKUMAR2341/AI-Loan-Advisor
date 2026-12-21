"""Opt-in real worker check with synthetic inputs only."""
import asyncio
import io
import os
import runpy
import secrets
import socket
import threading
import time

import pytest


@pytest.mark.skipif(os.getenv("REAL_COMPUTE_TEST") != "1", reason="requires local ML and Tesseract")
def test_loopback_real_compute(monkeypatch):
    import uvicorn
    from PIL import Image, ImageDraw, ImageFont
    from app.services.private_compute import Prediction, invoke
    from app.kyc import ocr

    monkeypatch.setenv("COMPUTE_SERVICE_TOKEN", secrets.token_hex(24))
    monkeypatch.setenv("COMPUTE_ROLE", "both")
    monkeypatch.setattr(ocr, "_SEMAPHORE", asyncio.Semaphore(1))
    app = runpy.run_module("compute_worker")["app"]
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{sock.getsockname()[1]}"
        monkeypatch.setenv("OCR_SERVICE_URL", url)
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 600
            while not server.started:
                assert thread.is_alive() and time.monotonic() < deadline
                time.sleep(.05)
            image = Image.new("RGB", (900, 150), "white")
            ImageDraw.Draw(image).text((40, 35), "SAMPLE DOCUMENT", fill="black",
                                       font=ImageFont.load_default(size=64))
            buf = io.BytesIO()
            image.save(buf, "PNG")
            scan = asyncio.run(ocr.run_ocr(buf.getvalue(), mime_type="image/png"))
            print(scan)
            features = dict(monthly_income=80000, loan_amount=250000, loan_duration=36,
                            monthly_debt_payments=3000, loan_purpose="PERSONAL", cibil_score=760)
            result = invoke(url, "predict", {"features": features}, 15, Prediction)
            print(result["model_version"], result["ml_probability"])
            assert result["model_version"].startswith("xgboost_")
            assert result["decision"] == "PENDING_REVIEW"
            assert scan["status"] == "OK" and "SAMPLE DOCUMENT" in scan["masked_raw_text"]
        finally:
            server.should_exit = True
            thread.join(5)
