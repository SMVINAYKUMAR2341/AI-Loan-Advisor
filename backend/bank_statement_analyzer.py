"""Compatibility alias for app.services.bank_statement_analyzer."""
import sys
from app.services import bank_statement_analyzer as _module

sys.modules[__name__] = _module
