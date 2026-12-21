"""Compatibility entry point for uvicorn backend.main:app and main:app."""
from app.main import app, startup

__all__ = ["app", "startup"]
