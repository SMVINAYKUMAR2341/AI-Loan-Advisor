"""Compatibility alias for app.database.officer_review_schema."""
import sys
from app.database import officer_review_schema as _module

sys.modules[__name__] = _module
