"""Compatibility alias for app.ml.loan_predictor."""
import sys
from app.ml import loan_predictor as _module

sys.modules[__name__] = _module
