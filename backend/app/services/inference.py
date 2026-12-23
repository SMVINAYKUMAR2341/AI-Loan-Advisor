import os
from app.services.private_compute import Prediction, invoke
from app.core.runtime import settings
from app.services.capacity import PredictionGate, analyze

small = os.getenv("LOAN_SMALL_INSTANCE") == "1"
gate = PredictionGate(1 if small else settings.prediction_max_concurrency,
                      99 if small else settings.prediction_max_waiting,
                      60 if small else settings.prediction_queue_timeout_seconds,
                      settings.prediction_execution_timeout_seconds)
run_prediction_with_backpressure = gate.run


def _analyze_loan(features):
    review = settings.environment == "production"
    if url := os.getenv("PREDICTION_SERVICE_URL"):
        return invoke(url, "predict", {"features": features, "manual_review": review},
                      settings.prediction_execution_timeout_seconds, Prediction)
    return analyze(features, manual_review=review)
