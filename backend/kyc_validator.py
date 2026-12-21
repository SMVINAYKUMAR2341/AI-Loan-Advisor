"""Compatibility alias for app.kyc.validator."""
import sys
from app.kyc import validator as _module

sys.modules[__name__] = _module
