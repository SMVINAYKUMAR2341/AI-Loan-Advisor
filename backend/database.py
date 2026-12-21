"""Compatibility alias for app.database."""
import sys
from app import database as _module

sys.modules[__name__] = _module
