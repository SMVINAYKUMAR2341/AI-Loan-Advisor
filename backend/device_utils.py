"""Compatibility alias for app.utils.device_utils."""
import sys
from app.utils import device_utils as _module

sys.modules[__name__] = _module
