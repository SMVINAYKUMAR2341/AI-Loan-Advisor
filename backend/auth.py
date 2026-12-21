"""Compatibility alias for app.core.auth."""
import sys
from app.core import auth as _module

sys.modules[__name__] = _module
