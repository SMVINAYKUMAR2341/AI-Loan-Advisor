"""Idempotent schema changes applied at startup.

``Base.metadata.create_all`` creates missing tables but never changes an
existing one, so new columns and indexes on existing tables are added here.
The startup handler in ``main.py`` calls ``apply_schema_patches(conn)`` after
``create_all`` and the officer review foreign key helper, in the same
transaction. Each patch checks the catalog first, so later runs change
nothing. No patch drops a table or column, deletes rows, or disables a
foreign key or trigger (a foreign key on the wrong table is replaced by the
right one in the same transaction): when existing data blocks a change, the
patch raises ``SchemaPatchError`` listing the rows, and startup stops.
"""

import logging
from datetime import datetime, timezone

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.audit import append_audit_event
from app.core.audit_chain import canonical_timestamp

logger = logging.getLogger(__name__)

LOAN_APPLICATION_IDEMPOTENCY_INDEX = "uq_loan_applications_user_idempotency_key"

# Columns that record the acting bank officer; they reference admin_users.id (bugfix 2.21, 2.37).
OFFICER_ACTOR_COLUMNS = (
    ("kyc_documents", "verified_by"),
    ("disbursements", "processed_by"),
    ("deletion_requests", "reviewed_by"),
)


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


async def _relation_exists(conn: AsyncConnection, name: str) -> bool:
    """A table or index, schema-qualified (for example ``docs.audit_events``)."""
    return await _index_exists(conn, name)


async def _schema_exists(conn: AsyncConnection, schema: str) -> bool:
    result = await conn.execute(
        text("SELECT 1 FROM pg_namespace WHERE nspname = :schema"), {"schema": schema}
    )
    return result.first() is not None


async def _function_exists(conn: AsyncConnection, signature: str) -> bool:
    result = await conn.execute(
        text("SELECT to_regprocedure(CAST(:signature AS text)) IS NOT NULL"), {"signature": signature}
    )
    return bool(result.scalar())


async def _trigger_exists(conn: AsyncConnection, table: str, trigger: str) -> bool:
    result = await conn.execute(
        text("""
            SELECT 1
            FROM pg_trigger
            WHERE tgrelid = to_regclass(CAST(:table AS text))
              AND tgname = :trigger
              AND NOT tgisinternal
        """),
        {"table": table, "trigger": trigger},
    )
    return result.first() is not None


async def _foreign_keys(conn: AsyncConnection, table: str, column: str) -> list:
    """Foreign keys on ``table.column`` in the current schema, with the referenced table."""
    result = await conn.execute(
        text("""
            SELECT con.conname AS name, ref.relname AS referenced_table
            FROM pg_constraint AS con
            JOIN pg_class AS rel ON rel.oid = con.conrelid
            JOIN pg_namespace AS nsp ON nsp.oid = rel.relnamespace
            JOIN pg_class AS ref ON ref.oid = con.confrelid
            JOIN pg_attribute AS att
              ON att.attrelid = con.conrelid AND att.attnum = ANY (con.conkey)
            WHERE con.contype = 'f'
              AND nsp.nspname = current_schema()
              AND rel.relname = :table
              AND att.attname = :column
            ORDER BY con.conname
        """),
        {"table": table, "column": column},
    )
    return list(result.mappings())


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


async def _point_officer_column_at_admin_users(conn: AsyncConnection, table: str, column: str) -> None:
    """Make ``table.column`` reference admin_users.id, as officer_reviews.officer_id does.

    Same algorithm as ``officer_review_schema.migrate_officer_review_foreign_key``:
    a value that is a users id is remapped to the admin_users row with the same
    email, and when any value maps to no admin, startup stops with the list
    and nothing changes. The users foreign key is dropped before the remap,
    because it rejects admin ids, and the new foreign key validates every row
    in the same transaction.
    """
    if not await _relation_exists(conn, table):
        return
    foreign_keys = await _foreign_keys(conn, table, column)
    if any(fk["referenced_table"] == "admin_users" for fk in foreign_keys):
        return

    unmapped = await conn.execute(text(f"""
        SELECT t.{column} AS officer_id,
               count(*) AS row_count,
               (array_agg(t.id ORDER BY t.id))[1:5] AS sample_rows
        FROM {table} AS t
        WHERE t.{column} IS NOT NULL
          AND NOT EXISTS (SELECT 1 FROM admin_users AS a WHERE a.id = t.{column})
          AND NOT EXISTS (
              SELECT 1
              FROM users AS u
              JOIN admin_users AS a ON lower(a.email) = lower(u.email)
              WHERE u.id = t.{column}
          )
        GROUP BY t.{column}
        ORDER BY t.{column}
        LIMIT 20
    """))
    rows = list(unmapped.mappings())
    if rows:
        listed = "; ".join(
            f"{row['officer_id']} ({row['row_count']} rows, for example "
            + ", ".join(str(row_id) for row_id in row["sample_rows"])
            + ")"
            for row in rows
        )
        raise SchemaPatchError(
            f"Cannot point {table}.{column} at admin_users.id: these {column} values match "
            f"no admin_users row by id or by email: {listed}"
        )

    for fk in foreign_keys:
        name = str(fk["name"]).replace('"', '""')
        await conn.execute(text(f'ALTER TABLE {table} DROP CONSTRAINT "{name}"'))
    remapped = await conn.execute(text(f"""
        UPDATE {table} AS t
        SET {column} = a.id
        FROM users AS u
        JOIN admin_users AS a ON lower(a.email) = lower(u.email)
        WHERE t.{column} = u.id
          AND NOT EXISTS (SELECT 1 FROM admin_users AS existing WHERE existing.id = t.{column})
    """))
    await conn.execute(text(f"""
        ALTER TABLE {table}
        ADD CONSTRAINT {table}_{column}_fkey
        FOREIGN KEY ({column}) REFERENCES admin_users (id)
    """))
    logger.info(
        "Pointed %s.%s at admin_users.id (%d rows remapped by email)", table, column, remapped.rowcount
    )


async def _point_officer_columns_at_admin_users(conn: AsyncConnection) -> None:
    """kyc_documents.verified_by, disbursements.processed_by, deletion_requests.reviewed_by (bugfix 2.21, 2.37)."""
    for table, column in OFFICER_ACTOR_COLUMNS:
        await _point_officer_column_at_admin_users(conn, table, column)


AUDIT_EVENTS_TABLE = "docs.audit_events"

# Must match models.AuditEvent.
AUDIT_EVENTS_DDL = """
    CREATE TABLE IF NOT EXISTS docs.audit_events (
        seq bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        id uuid NOT NULL,
        occurred_at timestamptz NOT NULL,
        actor_type varchar(10) NOT NULL,
        actor_id uuid,
        action varchar(100) NOT NULL,
        category varchar(50),
        severity varchar(20),
        entity_type varchar(50),
        entity_id uuid,
        description text,
        session_id uuid,
        ip_hash varchar(64),
        ip_address varchar(50),
        user_agent varchar(500),
        device_type varchar(50),
        browser varchar(100),
        os varchar(100),
        location_city varchar(100),
        location_country varchar(100),
        payload jsonb NOT NULL DEFAULT '{}'::jsonb,
        prev_hash char(64) NOT NULL,
        hash char(64) NOT NULL,
        CONSTRAINT uq_audit_events_id UNIQUE (id),
        CONSTRAINT uq_audit_events_hash UNIQUE (hash),
        CONSTRAINT ck_audit_events_actor_type CHECK (actor_type IN ('customer', 'admin', 'system')),
        CONSTRAINT ck_audit_events_hashes CHECK (prev_hash ~ '^[0-9a-f]{64}$' AND hash ~ '^[0-9a-f]{64}$'),
        CONSTRAINT ck_audit_events_payload_object CHECK (jsonb_typeof(payload) = 'object')
    )
"""

AUDIT_EVENTS_INDEXES = (
    ("ix_audit_events_actor",
     "CREATE INDEX IF NOT EXISTS ix_audit_events_actor "
     "ON docs.audit_events (actor_type, actor_id, occurred_at)"),
    ("ix_audit_events_entity",
     "CREATE INDEX IF NOT EXISTS ix_audit_events_entity ON docs.audit_events (entity_id, occurred_at)"),
    ("ix_audit_events_action",
     "CREATE INDEX IF NOT EXISTS ix_audit_events_action ON docs.audit_events (action)"),
    # One copy per legacy audit_logs row.
    ("uq_audit_events_legacy_audit_log_id",
     "CREATE UNIQUE INDEX IF NOT EXISTS uq_audit_events_legacy_audit_log_id "
     "ON docs.audit_events ((payload ->> 'legacy_audit_log_id')) "
     "WHERE (payload ->> 'legacy_audit_log_id') IS NOT NULL"),
)

# Shared trigger function for append-only tables; SQLSTATE 23001 restrict_violation.
FORBID_MUTATION_SIGNATURE = "public.forbid_mutation()"
FORBID_MUTATION_DDL = """
    CREATE OR REPLACE FUNCTION public.forbid_mutation() RETURNS trigger
    LANGUAGE plpgsql AS $$
    BEGIN
        RAISE EXCEPTION '%.% is append-only: % is not allowed', TG_TABLE_SCHEMA, TG_TABLE_NAME, TG_OP
            USING ERRCODE = 'restrict_violation';
    END;
    $$
"""

AUDIT_EVENTS_TRIGGERS = (
    ("trg_audit_events_append_only",
     "CREATE TRIGGER trg_audit_events_append_only "
     "BEFORE UPDATE OR DELETE ON docs.audit_events "
     "FOR EACH ROW EXECUTE FUNCTION public.forbid_mutation()"),
    ("trg_audit_events_no_truncate",
     "CREATE TRIGGER trg_audit_events_no_truncate "
     "BEFORE TRUNCATE ON docs.audit_events "
     "FOR EACH STATEMENT EXECUTE FUNCTION public.forbid_mutation()"),
)


async def _create_docs_audit_events(conn: AsyncConnection) -> None:
    """Schema ``docs`` and the append-only, hash-chained ``docs.audit_events`` (bugfix 2.44 to 2.46)."""
    if not await _schema_exists(conn, "docs"):
        await conn.execute(text("CREATE SCHEMA IF NOT EXISTS docs"))
        logger.info("Created schema docs")
    if not await _relation_exists(conn, AUDIT_EVENTS_TABLE):
        await conn.execute(text(AUDIT_EVENTS_DDL))
        logger.info("Created table %s", AUDIT_EVENTS_TABLE)
    for name, ddl in AUDIT_EVENTS_INDEXES:
        if not await _relation_exists(conn, f"docs.{name}"):
            await conn.execute(text(ddl))
            logger.info("Created index docs.%s", name)
    if not await _function_exists(conn, FORBID_MUTATION_SIGNATURE):
        await conn.execute(text(FORBID_MUTATION_DDL))
        logger.info("Created function %s", FORBID_MUTATION_SIGNATURE)
    for name, ddl in AUDIT_EVENTS_TRIGGERS:
        if not await _trigger_exists(conn, AUDIT_EVENTS_TABLE, name):
            await conn.execute(text(ddl))
            logger.info("Created trigger %s on %s", name, AUDIT_EVENTS_TABLE)


async def _copy_audit_logs_to_docs(conn: AsyncConnection) -> None:
    """Copy each audit_logs row into docs.audit_events once, in created_at order.

    Each copy keeps the row's id, timestamp, actor, action, device fields and
    extra_data (as ``payload.metadata``), and is marked with
    ``payload.source = "audit_logs"`` and ``payload.legacy_audit_log_id``.
    Rows already copied are skipped, and a unique index on the legacy id
    prevents a second copy. audit_logs and its rows are left unchanged.
    """
    if not await _relation_exists(conn, "audit_logs"):
        return
    result = await conn.execute(text("""
        SELECT l.id, l.user_id, l.action, l.event_category, l.severity, l.entity_type,
               l.entity_id, l.description, l.extra_data, l.session_id, l.device_type,
               l.browser, l.os, l.ip_hash, l.ip_address, l.user_agent, l.location_city,
               l.location_country, l.created_at,
               u.role AS legacy_role, a.id AS admin_id
        FROM audit_logs AS l
        LEFT JOIN users AS u ON u.id = l.user_id
        LEFT JOIN admin_users AS a ON lower(a.email) = lower(u.email)
        WHERE NOT EXISTS (
            SELECT 1
            FROM docs.audit_events AS e
            WHERE (e.payload ->> 'legacy_audit_log_id') = l.id::text
        )
        ORDER BY l.created_at, l.id
    """))
    rows = list(result.mappings())
    if not rows:
        return

    undated = [str(row["id"]) for row in rows if row["created_at"] is None]
    if undated:
        raise SchemaPatchError(
            "Cannot copy audit_logs into docs.audit_events with their original time: "
            "these rows have no created_at: " + ", ".join(undated[:20])
        )

    copied_at = canonical_timestamp(datetime.now(timezone.utc))
    for row in rows:
        payload = {
            "source": "audit_logs",
            "legacy_audit_log_id": str(row["id"]),
            "legacy_user_id": str(row["user_id"]),
            "copied_at": copied_at,
        }
        role = row["legacy_role"]
        if role in (None, "customer"):
            actor_type, actor_id = "customer", row["user_id"]
        else:
            # A legacy officer account in users: the admin with the same email, else system.
            payload["legacy_role"] = role
            actor_type, actor_id = ("admin", row["admin_id"]) if row["admin_id"] else ("system", None)
        if row["extra_data"] is not None:
            payload["metadata"] = row["extra_data"]

        await append_audit_event(conn, {
            "id": row["id"],
            "occurred_at": row["created_at"],
            "actor_type": actor_type,
            "actor_id": actor_id,
            "action": row["action"],
            "category": row["event_category"],
            "severity": row["severity"],
            "entity_type": row["entity_type"],
            "entity_id": row["entity_id"],
            "description": row["description"],
            "session_id": row["session_id"],
            "ip_hash": row["ip_hash"],
            "ip_address": row["ip_address"],
            "user_agent": row["user_agent"],
            "device_type": row["device_type"],
            "browser": row["browser"],
            "os": row["os"],
            "location_city": row["location_city"],
            "location_country": row["location_country"],
            "payload": payload,
        })
    logger.info("Copied %d audit_logs rows into %s", len(rows), AUDIT_EVENTS_TABLE)


# Applied in order. Append new patches at the end.
PATCHES = (
    _add_loan_application_idempotency,
    _point_officer_columns_at_admin_users,
    _create_docs_audit_events,
    _copy_audit_logs_to_docs,
)


async def apply_schema_patches(conn: AsyncConnection) -> None:
    """Apply every patch in the caller's transaction."""
    # Serialise concurrent startups (several workers) until this transaction ends.
    await conn.execute(text("SELECT pg_advisory_xact_lock(hashtext('app.core.schema_patches'))"))
    for patch in PATCHES:
        await patch(conn)
