"""Compatibility alias for app.ml.loan_advisor."""
import sys
from app.ml import loan_advisor as _module

sys.modules[__name__] = _module
