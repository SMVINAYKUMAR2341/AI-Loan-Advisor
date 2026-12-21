"""Compatibility alias for app.services.chatbot_model."""
import sys
from app.services import chatbot_model as _module

sys.modules[__name__] = _module
