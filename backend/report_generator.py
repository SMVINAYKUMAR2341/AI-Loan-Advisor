"""Compatibility alias for app.services.report_generator."""
import sys
from app.services import report_generator as _module

sys.modules[__name__] = _module
