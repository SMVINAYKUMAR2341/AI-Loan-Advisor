import os
from app.services.private_compute import Prediction, invoke
from app.core.runtime import settings
from app.services.capacity import PredictionGate, analyze

gate = PredictionGate(settings.prediction_max_concurrency, settings.prediction_max_waiting,
                      settings.prediction_queue_timeout_seconds, settings.prediction_execution_timeout_seconds)
run_prediction_with_backpressure = gate.run


def _analyze_loan(features):
    review = settings.environment == "production"
    if url := os.getenv("PREDICTION_SERVICE_URL"):
        return invoke(url, "predict", {"features": features, "manual_review": review},
                      settings.prediction_execution_timeout_seconds, Prediction)
    return analyze(features, manual_review=review)
