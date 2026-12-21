"""Compatibility alias for app.core.exceptions."""
import sys
from app.core import exceptions as _module

sys.modules[__name__] = _module
