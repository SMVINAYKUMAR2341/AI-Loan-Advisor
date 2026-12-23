"""Private compute protocol. Configuration comes from the process environment."""
import os
from typing import Literal

import httpx
from pydantic import BaseModel, Field

from app.schemas.requests import LoanAdvisorResponse
from app.services.capacity import unavailable


class Prediction(LoanAdvisorResponse):
    inference_metadata: dict | None = None
    model_version: str = Field(min_length=1)
    ml_probability: float = Field(ge=0, le=100)
    approval_probability: float = Field(ge=0, le=100)


class OCRResult(BaseModel):
    status: Literal["OK", "NO_TEXT", "LOW_CONFIDENCE", "UNAVAILABLE", "FAILED"]
    engine: str = "tesseract"
    engine_version: str | None = None
    confidence: float | None = Field(None, ge=0, le=100)
    extracted_fields: dict
    masked_raw_text: str
    error_message: str | None = None


def token():
    value = os.environ.get("COMPUTE_SERVICE_TOKEN", "").strip()
    if not value:
        raise RuntimeError("COMPUTE_SERVICE_TOKEN required")
    return value


def invoke(url, operation, payload, timeout, schema):
    try:
        with httpx.Client(timeout=timeout, trust_env=False, follow_redirects=False) as client:
            response = client.post(url.rstrip("/") + "/v1/" + operation,
                                   headers={"Authorization": "Bearer " + token()}, json=payload)
            response.raise_for_status()
            return schema.model_validate_json(response.content).model_dump()
    except (httpx.HTTPError, ValueError, RuntimeError):
        raise unavailable("Compute service temporarily unavailable.") from None
