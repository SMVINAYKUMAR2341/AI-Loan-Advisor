"""Stateless internal ASGI worker. Never dispatches work back to the API."""
import base64
import os
import secrets
import shutil
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings

from app.services.capacity import PredictionGate, analyze, unavailable
from app.services.private_compute import OCRResult, Prediction, token


class WorkerSettings(BaseSettings):
    compute_role: str = Field("both", pattern="^(both|prediction|ocr)$")
    max_upload_bytes: int = Field(5242880, gt=0)
    tesseract_cmd: str | None = None
    ocr_lang: str = "eng"
    ocr_max_pdf_pages: int = Field(3, gt=0)
    ocr_timeout_seconds: int = Field(30, gt=0)


class ScoreInput(BaseModel):
    features: dict[str, str | float | bool | int | None]
    manual_review: bool = True


class ScanInput(BaseModel):
    content: str
    mime_type: str | None = Field(None, max_length=256)
    document_type: str = Field("", max_length=256)


def capacity(prefix, seconds):
    return PredictionGate(int(os.getenv(prefix + "_MAX_CONCURRENCY", "2")),
                          int(os.getenv(prefix + "_MAX_WAITING", "4")),
                          float(os.getenv(prefix + "_QUEUE_TIMEOUT_SECONDS", "2")),
                          float(os.getenv(prefix + "_EXECUTION_TIMEOUT_SECONDS", str(seconds))))


settings = WorkerSettings()
authorization = ("Bearer " + token()).encode()


@asynccontextmanager
async def lifespan(app):
    # Keep model deserialization and optional SHAP imports outside the request budget.
    if settings.compute_role != "ocr":
        from app.ml.loan_advisor import get_advisor
        get_advisor()
    yield


app = FastAPI(openapi_url=None, lifespan=lifespan)


@app.middleware("http")
async def authenticate(request: Request, call_next):
    if request.url.path != "/health":
        if not secrets.compare_digest(request.headers.get("authorization", "").encode(), authorization):
            return JSONResponse({"detail": "Unauthorized"}, 401)
        limit = 65536
        if request.url.path == "/v1/ocr":
            limit += 4 * ((settings.max_upload_bytes + 2) // 3)
        length = request.headers.get("content-length", "")
        if not length.isdecimal() or len(length) > 12 or int(length) > limit:
            return JSONResponse({"detail": "Invalid request size"}, 413)
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(RequestValidationError)
async def invalid(request, exc):
    return JSONResponse({"detail": "Invalid compute request"}, 422)


@app.get("/health")
async def health():
    return {"status": "alive", "role": settings.compute_role}


if settings.compute_role != "ocr":
    predictions = capacity("PREDICTION", 15)

    @app.post("/v1/predict")
    async def predict(data: ScoreInput):
        try:
            result = await predictions.run(analyze, data.features, manual_review=data.manual_review)
            if result["model_version"] == "rules_only":
                raise unavailable()
            return Prediction.model_validate(result)
        except HTTPException:
            raise
        except Exception:
            raise unavailable() from None


if settings.compute_role != "prediction":
    from app.kyc.ocr import _run_ocr_sync

    if os.name == "nt" and not settings.tesseract_cmd and not shutil.which("tesseract"):
        binary = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Tesseract-OCR" / "tesseract.exe"
        if binary.is_file():
            settings.tesseract_cmd = str(binary)

    scans = capacity("OCR", 110)

    @app.post("/v1/ocr")
    async def scan(data: ScanInput):
        try:
            raw = base64.b64decode(data.content, validate=True)
        except ValueError:
            raise HTTPException(422, "Invalid document encoding") from None
        if not raw or len(raw) > settings.max_upload_bytes:
            raise HTTPException(413, "Invalid document size")
        result = await scans.run(_run_ocr_sync, raw, data.mime_type, data.document_type, settings)
        output = OCRResult.model_validate(result)
        if output.error_message:
            output.error_message = "Document processing failed."
        return output
