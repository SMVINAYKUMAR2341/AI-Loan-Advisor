"""Private inference-only Cloud Run entry point. No database, uploads or credentials."""
from contextlib import asynccontextmanager
from functools import partial
import os

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from app.services.capacity import PredictionGate, analyze
from app.services.scoring import scoring_routes

gate = PredictionGate(int(os.getenv("PREDICTION_MAX_CONCURRENCY", "2")),
                      int(os.getenv("PREDICTION_MAX_WAITING", "4")),
                      float(os.getenv("PREDICTION_QUEUE_TIMEOUT_SECONDS", "0.5")),
                      float(os.getenv("PREDICTION_EXECUTION_TIMEOUT_SECONDS", "10")))
evaluate = partial(analyze, manual_review=True)


@asynccontextmanager
async def lifespan(app):
    # Fail startup before traffic arrives if model files or encoders are incompatible.
    result = evaluate(dict(monthly_income=50000, loan_amount=100000, loan_duration=24))
    if result["model_version"] == "rules_only":
        raise RuntimeError("Model warm-up failed")
    yield


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.include_router(scoring_routes(gate.run, evaluate))


@app.exception_handler(RequestValidationError)
async def invalid(request, exc):
    return JSONResponse({"detail":"Invalid prediction fields."}, status_code=422)


@app.get("/health")
async def health():
    return {"status":"ready"}
