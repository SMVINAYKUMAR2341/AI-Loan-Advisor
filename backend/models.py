"""Compatibility alias for app.models."""
import sys
from app import models as _module

sys.modules[__name__] = _module
