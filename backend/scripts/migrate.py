"""Run the API's PostgreSQL bootstrap as a one-shot release job."""

import argparse
import asyncio
from pathlib import Path
import sys

# Use the package in this checkout even when invoked from a different directory.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def register_models():
    from app import models
    from app.services import mail_queue  # noqa: F401
    from app.models import catalog, joint  # noqa: F401
    from app.models import chat  # noqa: F401
    from app.api.routes import ticket_models  # noqa: F401
    from app.services import custody, participant_otp, underwriting  # noqa: F401

    return models.Base.metadata, models.DocsBase.metadata


async def migrate():
    from sqlalchemy import text
    from app import database
    from app.core.schema_patches import initialize_database_schema
    from app.core.settings import get_settings
    from app.services.catalog import seed

    try:
        settings = get_settings()
        metadata = register_models()
        expected = {f"{t.schema or 'public'}.{t.name}" for m in metadata for t in m.tables.values()}
        async with database.engine.begin() as conn:
            # The existing patches qualify some public objects and rely on the
            # search path for others. Avoid creating tables in a per-user schema.
            await conn.execute(text("SET LOCAL search_path TO public"))
            await initialize_database_schema(conn)
            await seed(conn, preview=settings.environment in ("test", "development"))
            actual = set((await conn.scalars(text("""
                SELECT schemaname || '.' || tablename FROM pg_catalog.pg_tables
                WHERE schemaname IN ('public', 'docs')
            """))).all())
            missing = expected - actual
            if missing:
                raise RuntimeError("Missing mapped tables: " + ", ".join(sorted(missing)))
        print(f"PostgreSQL bootstrap committed. Verified {len(expected)} mapped tables.")
    finally:
        await database.engine.dispose()


if __name__ == "__main__":
    argparse.ArgumentParser(description=__doc__).parse_args()
    try:
        asyncio.run(migrate())
    except Exception as exc:
        # SQL errors may include statement parameters or configuration values.
        print(f"Migration failed ({type(exc).__name__}). Check configuration, database "
              "permissions and protected PostgreSQL logs.", file=sys.stderr)
        sys.exit(1)
