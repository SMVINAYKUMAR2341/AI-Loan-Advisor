"""Compatibility alias for app.schemas."""
import sys
from app import schemas as _module

sys.modules[__name__] = _module
