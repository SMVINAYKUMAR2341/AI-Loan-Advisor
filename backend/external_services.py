"""Compatibility alias for app.services.external_services."""
import sys
from app.services import external_services as _module

sys.modules[__name__] = _module
