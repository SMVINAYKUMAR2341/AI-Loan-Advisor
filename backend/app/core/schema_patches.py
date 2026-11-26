"""Idempotent schema changes applied at startup.

``Base.metadata.create_all`` creates missing tables but never changes an
existing one, so new columns and indexes on existing tables are added here.
The startup handler in ``main.py`` calls ``apply_schema_patches(conn)`` after
``create_all`` and the officer review foreign key helper, in the same
transaction. Each patch checks the catalog first, so later runs change
nothing. No patch drops a table or column, deletes rows, or disables a
foreign key or trigger: when existing data blocks a change, the patch raises
``SchemaPatchError`` listing the rows, and startup stops.
"""

import logging

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

logger = logging.getLogger(__name__)

LOAN_APPLICATION_IDEMPOTENCY_INDEX = "uq_loan_applications_user_idempotency_key"


class SchemaPatchError(RuntimeError):
    """Existing data blocks a schema change; the message lists the rows."""


async def _column_exists(conn: AsyncConnection, table: str, column: str) -> bool:
    result = await conn.execute(
        text("""
            SELECT 1
            FROM information_schema.columns
            WHERE table_schema = current_schema()
              AND table_name = :table
              AND column_name = :column
        """),
        {"table": table, "column": column},
    )
    return result.first() is not None


async def _index_exists(conn: AsyncConnection, index: str) -> bool:
    result = await conn.execute(
        text("SELECT to_regclass(CAST(:index AS text)) IS NOT NULL"), {"index": index}
    )
    return bool(result.scalar())


async def _add_loan_application_idempotency(conn: AsyncConnection) -> None:
    """Idempotency-Key columns and the (user_id, idempotency_key) unique index (bugfix 2.57)."""
    for column, column_type in (
        ("idempotency_key", "VARCHAR(100)"),
        ("idempotency_fingerprint", "VARCHAR(64)"),
    ):
        if not await _column_exists(conn, "loan_applications", column):
            await conn.execute(text(
                f"ALTER TABLE loan_applications ADD COLUMN IF NOT EXISTS {column} {column_type} NULL"
            ))
            logger.info("Added loan_applications.%s", column)

    if await _index_exists(conn, LOAN_APPLICATION_IDEMPOTENCY_INDEX):
        return

    duplicates = await conn.execute(text("""
        SELECT user_id, idempotency_key, array_agg(id ORDER BY created_at, id) AS application_ids
        FROM loan_applications
        WHERE idempotency_key IS NOT NULL
        GROUP BY user_id, idempotency_key
        HAVING count(*) > 1
        ORDER BY user_id, idempotency_key
        LIMIT 20
    """))
    rows = list(duplicates.mappings())
    if rows:
        listed = "; ".join(
            f"user_id {row['user_id']}, key {row['idempotency_key']!r}: applications "
            + ", ".join(str(application_id) for application_id in row["application_ids"])
            for row in rows
        )
        raise SchemaPatchError(
            f"Cannot create {LOAN_APPLICATION_IDEMPOTENCY_INDEX}: these loan applications "
            f"share a customer and Idempotency-Key: {listed}"
        )

    await conn.execute(text(f"""
        CREATE UNIQUE INDEX IF NOT EXISTS {LOAN_APPLICATION_IDEMPOTENCY_INDEX}
        ON loan_applications (user_id, idempotency_key)
        WHERE idempotency_key IS NOT NULL
    """))
    logger.info("Created index %s", LOAN_APPLICATION_IDEMPOTENCY_INDEX)


# Applied in order. Append new patches at the end.
PATCHES = (
    _add_loan_application_idempotency,
)


async def apply_schema_patches(conn: AsyncConnection) -> None:
    """Apply every patch in the caller's transaction."""
    # Serialise concurrent startups (several workers) until this transaction ends.
    await conn.execute(text("SELECT pg_advisory_xact_lock(hashtext('app.core.schema_patches'))"))
    for patch in PATCHES:
        await patch(conn)
