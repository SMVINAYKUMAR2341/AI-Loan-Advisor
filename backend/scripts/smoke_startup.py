"""Startup smoke check for the Loan Advisor backend.

Run from backend\\ as:  python scripts\\smoke_startup.py

Imports ``main``, runs the app's startup and shutdown handlers through
``main.app.router.lifespan_context`` against the configured database, and
sends a few read-only GET requests in-process through httpx ``ASGITransport``.
No server is started. Exits 1 on any startup error or 5xx response, else 0.
"""

import asyncio
import os
import re
import sys
from pathlib import Path

# The backend directory (this file's parent's parent) must be importable.
BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import httpx  # noqa: E402

PATHS = ("/openapi.json", "/", "/health", "/docs")
SECRET_NAME = re.compile(r"PASSWORD|SECRET|TOKEN|KEY|DATABASE_URL|DSN", re.IGNORECASE)
URL_CREDENTIALS = re.compile(r"(://[^:/@\s]+:)[^@\s]+@")


def redact(text: str) -> str:
    """Hide credentials so error output never shows values from .env."""
    text = URL_CREDENTIALS.sub(r"\1***@", text)
    for name, value in os.environ.items():
        if value and len(value) >= 4 and SECRET_NAME.search(name):
            text = text.replace(value, "***")
    return text


async def dispose_engine() -> None:
    """Close pooled database connections before the event loop closes."""
    try:
        import database

        engine = getattr(database, "engine", None)
        if engine is not None:
            await engine.dispose()
    except Exception:
        pass


async def run() -> int:
    step = "import main"
    failed = False
    try:
        import main

        app = main.app
        handlers = len(getattr(app.router, "on_startup", []))

        step = "startup"
        async with app.router.lifespan_context(app):
            print(f"Startup: ok ({handlers} on_startup handler(s) ran)")
            print(f"Routes: {len(app.routes)}")

            transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                for path in PATHS:
                    step = f"GET {path}"
                    response = await client.get(path)
                    line = f"GET {path} -> {response.status_code}"
                    if response.status_code >= 500:
                        failed = True
                        line += f"  FAIL: {redact(response.text[:300])}"
                    elif path == "/openapi.json" and response.status_code == 200:
                        line += f" ({len(response.json().get('paths', {}))} OpenAPI paths)"
                    print(line)

            step = "shutdown"
    except Exception as exc:
        print(f"FAIL at {step}: {type(exc).__name__}: {redact(str(exc))}")
        return 1
    finally:
        await dispose_engine()

    if failed:
        print("Result: FAIL (5xx response)")
        return 1
    print("Result: OK")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(run()))
