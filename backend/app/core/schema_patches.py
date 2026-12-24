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
import uuid
from collections import Counter, defaultdict
from datetime import datetime, timezone
from types import SimpleNamespace

from sqlalchemy import insert, text
from sqlalchemy.schema import CreateSchema
from sqlalchemy.ext.asyncio import AsyncConnection

from app import models
from app import lifecycle
from app.disbursement import FAILED as DISBURSEMENT_FAILED, UTR_SEQUENCE
from app.core.audit import append_audit_event
from app.core.audit_chain import canonical_timestamp, to_jsonable
from app.core.settings import get_settings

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


async def _constraint_exists(conn: AsyncConnection, table: str, constraint: str) -> bool:
    result = await conn.execute(
        text("""
            SELECT 1
            FROM pg_constraint
            WHERE conrelid = to_regclass(CAST(:table AS text))
              AND conname = :constraint
        """),
        {"table": table, "constraint": constraint},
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


LIFECYCLE_EVENTS_TABLE = "docs.lifecycle_events"

# Must match models.LifecycleEvent.
LIFECYCLE_EVENTS_DDL = """
    CREATE TABLE IF NOT EXISTS docs.lifecycle_events (
        seq bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        id uuid NOT NULL,
        application_id uuid NOT NULL,
        event_type varchar(40) NOT NULL,
        from_status varchar(20),
        to_status varchar(20) NOT NULL,
        actor_type varchar(10) NOT NULL,
        actor_id uuid,
        reason text,
        occurred_at timestamptz NOT NULL DEFAULT now(),
        payload jsonb NOT NULL DEFAULT '{}'::jsonb,
        CONSTRAINT uq_lifecycle_events_id UNIQUE (id),
        CONSTRAINT ck_lifecycle_events_actor_type CHECK (actor_type IN ('customer', 'admin', 'system')),
        CONSTRAINT ck_lifecycle_events_payload_object CHECK (jsonb_typeof(payload) = 'object')
    )
"""

LIFECYCLE_EVENTS_INDEXES = (
    ("ix_lifecycle_events_application",
     "CREATE INDEX IF NOT EXISTS ix_lifecycle_events_application "
     "ON docs.lifecycle_events (application_id, occurred_at, seq)"),
)

LIFECYCLE_EVENTS_TRIGGERS = (
    ("trg_lifecycle_events_append_only",
     "CREATE TRIGGER trg_lifecycle_events_append_only "
     "BEFORE UPDATE OR DELETE ON docs.lifecycle_events "
     "FOR EACH ROW EXECUTE FUNCTION public.forbid_mutation()"),
    ("trg_lifecycle_events_no_truncate",
     "CREATE TRIGGER trg_lifecycle_events_no_truncate "
     "BEFORE TRUNCATE ON docs.lifecycle_events "
     "FOR EACH STATEMENT EXECUTE FUNCTION public.forbid_mutation()"),
)


async def _create_docs_lifecycle_events(conn: AsyncConnection) -> None:
    """The append-only ``docs.lifecycle_events`` history of lifecycle_status (bugfix 2.1)."""
    if not await _schema_exists(conn, "docs"):
        await conn.execute(text("CREATE SCHEMA IF NOT EXISTS docs"))
        logger.info("Created schema docs")
    if not await _function_exists(conn, FORBID_MUTATION_SIGNATURE):
        await conn.execute(text(FORBID_MUTATION_DDL))
        logger.info("Created function %s", FORBID_MUTATION_SIGNATURE)
    if not await _relation_exists(conn, LIFECYCLE_EVENTS_TABLE):
        await conn.execute(text(LIFECYCLE_EVENTS_DDL))
        logger.info("Created table %s", LIFECYCLE_EVENTS_TABLE)
    for name, ddl in LIFECYCLE_EVENTS_INDEXES:
        if not await _relation_exists(conn, f"docs.{name}"):
            await conn.execute(text(ddl))
            logger.info("Created index docs.%s", name)
    for name, ddl in LIFECYCLE_EVENTS_TRIGGERS:
        if not await _trigger_exists(conn, LIFECYCLE_EVENTS_TABLE, name):
            await conn.execute(text(ddl))
            logger.info("Created trigger %s on %s", name, LIFECYCLE_EVENTS_TABLE)


LIFECYCLE_STATUS_CHECK = "ck_loan_applications_lifecycle_status"
LIFECYCLE_STATUS_INDEX = "ix_loan_applications_lifecycle_status"

# Today's fields of every application that has no lifecycle_status yet.
LIFECYCLE_BACKFILL_FACTS_SQL = """
    SELECT la.id,
           lp.decision AS prediction_decision,
           lp.ml_probability,
           (SELECT r.final_decision
              FROM officer_reviews AS r
             WHERE r.application_id = la.id
             ORDER BY r.reviewed_at DESC NULLS LAST, r.id DESC
             LIMIT 1) AS review_decision,
           EXISTS (SELECT 1 FROM bank_account_details AS b WHERE b.application_id = la.id)
               AS has_bank_account,
           (SELECT k.overall_status
              FROM kyc_status_tracking AS k
             WHERE k.application_id = la.id
             LIMIT 1) AS kyc_overall_status,
           EXISTS (SELECT 1 FROM loan_agreements AS a WHERE a.application_id = la.id) AS has_agreement,
           (SELECT coalesce(a.status, 'PENDING')
              FROM loan_agreements AS a
             WHERE a.application_id = la.id
             LIMIT 1) AS agreement_status,
           EXISTS (
               SELECT 1 FROM disbursements AS d
                WHERE d.application_id = la.id AND d.status = 'COMPLETED'
           ) AS has_completed_disbursement,
           (SELECT count(DISTINCT r.emi_number) FILTER (WHERE r.payment_status = 'PAID')
              FROM repayments AS r
             WHERE r.application_id = la.id) AS emis_paid,
           (SELECT count(DISTINCT r.emi_number)
              FROM repayments AS r
             WHERE r.application_id = la.id) AS emis_scheduled
    FROM loan_applications AS la
    LEFT JOIN loan_predictions AS lp ON lp.application_id = la.id
    WHERE la.lifecycle_status IS NULL
    ORDER BY la.created_at, la.id
"""


async def _backfill_lifecycle_status(conn: AsyncConnection) -> None:
    """Set lifecycle_status once for applications that have none, by ``lifecycle.backfill_status``.

    Each backfilled application gets a BACKFILL row in docs.lifecycle_events
    with the fields the status came from, and one system audit event
    LIFECYCLE_BACKFILL_REPORT lists the counts per status, the applications
    whose decision came from the ML thresholds, and the anomalies (for example
    an agreement signed before the documents were verified, which stays at
    the earlier KYC status). Applications that already have a status are
    never changed, so a later run finds nothing to do.
    """
    rows = list((await conn.execute(text(LIFECYCLE_BACKFILL_FACTS_SQL))).mappings())
    if not rows:
        return

    documents = defaultdict(list)
    result = await conn.execute(text("""
        SELECT d.id, d.application_id, d.document_type, d.verification_status, d.uploaded_at
        FROM kyc_documents AS d
        JOIN loan_applications AS la ON la.id = d.application_id
        WHERE la.lifecycle_status IS NULL
    """))
    for doc in result.mappings():
        documents[doc["application_id"]].append(SimpleNamespace(**doc))

    required_codes = tuple(get_settings().kyc_required_documents)
    backfilled_at = datetime.now(timezone.utc)
    updates, events = [], []
    counts = Counter()
    fallback, anomalies = [], []
    for row in rows:
        application_docs = documents.get(row["id"], [])
        current, verified = lifecycle.required_documents_state(application_docs, required_codes)
        kyc = lifecycle.KycEvidence(
            has_documents=bool(application_docs),
            has_bank_account=bool(row["has_bank_account"]),
            required_current=current,
            required_verified=verified,
            agreement_status=row["agreement_status"] if row["has_agreement"] else None,
        )
        facts = lifecycle.BackfillFacts(
            prediction_decision=row["prediction_decision"],
            ml_probability=row["ml_probability"],
            review_decision=row["review_decision"],
            kyc=kyc,
            kyc_completed=row["kyc_overall_status"] == "COMPLETED",
            disbursed=bool(row["has_completed_disbursement"]),
            emis_paid=int(row["emis_paid"] or 0),
            emis_scheduled=int(row["emis_scheduled"] or 0),
        )
        outcome = lifecycle.backfill_status(facts)
        counts[outcome.status] += 1
        if outcome.fallback:
            fallback.append(str(row["id"]))
        if outcome.notes:
            anomalies.append({
                "application_id": str(row["id"]),
                "status": outcome.status,
                "notes": outcome.notes,
            })

        updates.append({"id": row["id"], "status": outcome.status, "at": backfilled_at})
        events.append({
            "id": uuid.uuid4(),
            "application_id": row["id"],
            "event_type": lifecycle.BACKFILL_EVENT,
            "from_status": None,
            "to_status": outcome.status,
            "actor_type": "system",
            "actor_id": None,
            "reason": "Status set once from the existing records",
            "occurred_at": backfilled_at,
            "payload": to_jsonable({
                "source": "backfill",
                "credit_decision": outcome.decision,
                "decision_source": outcome.decision_source,
                "decision_from_thresholds": outcome.fallback,
                "prediction_decision": facts.prediction_decision,
                "latest_review_decision": facts.review_decision,
                "kyc_tracking_status": row["kyc_overall_status"],
                "kyc_documents": len(application_docs),
                "required_documents_current": kyc.required_current,
                "required_documents_verified": kyc.required_verified,
                "bank_account": kyc.has_bank_account,
                "agreement_status": kyc.agreement_status,
                "disbursed": facts.disbursed,
                "emis_paid": facts.emis_paid,
                "emis_scheduled": facts.emis_scheduled,
                "anomalies": outcome.notes,
            }),
        })

    await conn.execute(
        text("""
            UPDATE loan_applications
            SET lifecycle_status = :status, lifecycle_updated_at = :at
            WHERE id = :id AND lifecycle_status IS NULL
        """),
        updates,
    )
    await conn.execute(insert(models.LifecycleEvent.__table__), events)
    await append_audit_event(conn, {
        "occurred_at": backfilled_at,
        "actor_type": "system",
        "actor_id": None,
        "action": lifecycle.BACKFILL_REPORT_ACTION,
        "category": "LOAN",
        "severity": "WARNING" if anomalies else "INFO",
        "entity_type": "loan_application",
        "description": f"Lifecycle status set once for {len(rows)} existing loan applications",
        "payload": {
            "counts": dict(sorted(counts.items())),
            "required_documents": list(required_codes),
            "decisions_from_thresholds": fallback,
            "anomalies": anomalies,
        },
    })
    logger.info(
        "Backfilled loan_applications.lifecycle_status for %d applications: %s (%d anomalies)",
        len(rows), dict(sorted(counts.items())), len(anomalies),
    )


async def _add_loan_application_lifecycle_status(conn: AsyncConnection) -> None:
    """loan_applications.lifecycle_status and lifecycle_updated_at (bugfix 2.1).

    The columns are added nullable, backfilled once (``_backfill_lifecycle_status``),
    then get their defaults, NOT NULL, the CHECK over ``lifecycle.STATES`` and
    an index. When a row holds a value outside the states, startup stops with
    the list of rows.
    """
    for column, column_type in (
        ("lifecycle_status", "VARCHAR(20)"),
        ("lifecycle_updated_at", "TIMESTAMPTZ"),
    ):
        if not await _column_exists(conn, "loan_applications", column):
            await conn.execute(text(
                f"ALTER TABLE loan_applications ADD COLUMN IF NOT EXISTS {column} {column_type} NULL"
            ))
            logger.info("Added loan_applications.%s", column)

    await _backfill_lifecycle_status(conn)

    columns = {
        row["column_name"]: row
        for row in (await conn.execute(text("""
            SELECT column_name, is_nullable, column_default
            FROM information_schema.columns
            WHERE table_schema = current_schema()
              AND table_name = 'loan_applications'
              AND column_name IN ('lifecycle_status', 'lifecycle_updated_at')
        """))).mappings()
    }
    if columns["lifecycle_updated_at"]["is_nullable"] == "YES":
        # Rows of the new column that the backfill did not reach (none are expected).
        await conn.execute(text("""
            UPDATE loan_applications
            SET lifecycle_updated_at = now()
            WHERE lifecycle_updated_at IS NULL
        """))
    for column, default in (("lifecycle_status", "'SUBMITTED'"), ("lifecycle_updated_at", "now()")):
        if columns[column]["column_default"] is None:
            await conn.execute(text(
                f"ALTER TABLE loan_applications ALTER COLUMN {column} SET DEFAULT {default}"
            ))
        if columns[column]["is_nullable"] == "YES":
            await conn.execute(text(f"ALTER TABLE loan_applications ALTER COLUMN {column} SET NOT NULL"))
            logger.info("Set loan_applications.%s NOT NULL", column)

    if not await _constraint_exists(conn, "loan_applications", LIFECYCLE_STATUS_CHECK):
        states = lifecycle.sql_state_list()
        invalid = list((await conn.execute(text(f"""
            SELECT id, lifecycle_status
            FROM loan_applications
            WHERE lifecycle_status NOT IN ({states})
            ORDER BY created_at, id
            LIMIT 20
        """))).mappings())
        if invalid:
            listed = ", ".join(f"{row['id']} ({row['lifecycle_status']!r})" for row in invalid)
            raise SchemaPatchError(
                f"Cannot add {LIFECYCLE_STATUS_CHECK}: these loan applications have a "
                f"lifecycle_status outside {states}: {listed}"
            )
        await conn.execute(text(f"""
            ALTER TABLE loan_applications
            ADD CONSTRAINT {LIFECYCLE_STATUS_CHECK} CHECK (lifecycle_status IN ({states}))
        """))
        logger.info("Added %s", LIFECYCLE_STATUS_CHECK)

    if not await _index_exists(conn, LIFECYCLE_STATUS_INDEX):
        await conn.execute(text(
            f"CREATE INDEX IF NOT EXISTS {LIFECYCLE_STATUS_INDEX} ON loan_applications (lifecycle_status)"
        ))
        logger.info("Created index %s", LIFECYCLE_STATUS_INDEX)


# ML predictions are immutable (bugfix 2.2) and officer reviews append-only (2.4).
APPEND_ONLY_PUBLIC_TRIGGERS = (
    ("funding_events", "trg_funding_events_append_only", "BEFORE UPDATE OR DELETE", "ROW"),
    ("funding_events", "trg_funding_events_no_truncate", "BEFORE TRUNCATE", "STATEMENT"),
    ("loan_predictions", "trg_loan_predictions_immutable", "BEFORE UPDATE OR DELETE", "ROW"),
    ("loan_predictions", "trg_loan_predictions_no_truncate", "BEFORE TRUNCATE", "STATEMENT"),
    ("officer_reviews", "trg_officer_reviews_append_only", "BEFORE UPDATE OR DELETE", "ROW"),
    ("officer_reviews", "trg_officer_reviews_no_truncate", "BEFORE TRUNCATE", "STATEMENT"),
)


async def _make_predictions_and_reviews_append_only(conn: AsyncConnection) -> None:
    """Triggers that reject changes to funding, prediction and review history."""
    for table, name, timing, level in APPEND_ONLY_PUBLIC_TRIGGERS:
        if not await _relation_exists(conn, table):
            continue
        if not await _trigger_exists(conn, table, name):
            await conn.execute(text(
                f"CREATE TRIGGER {name} {timing} ON {table} "
                f"FOR EACH {level} EXECUTE FUNCTION public.forbid_mutation()"
            ))
            logger.info("Created trigger %s on %s", name, table)


async def _private_prediction_delete(conn: AsyncConnection) -> None:
    # The endpoint sets the scope only in the transaction holding the loan lock.
    await conn.execute(text("""
        CREATE OR REPLACE FUNCTION public.guard_prediction_change() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
          IF TG_OP = 'DELETE' AND EXISTS (
            SELECT 1 FROM public.loan_applications a
            WHERE a.id = OLD.application_id
              AND a.user_id::text || '/' || a.id::text = current_setting('loan.discard_scope', true)
              AND a.lifecycle_status = 'PENDING_REVIEW'
              AND a.features_json @> '{"underwriting": true}'
              AND NOT (a.features_json ? 'review_submitted')
              AND NOT EXISTS (SELECT 1 FROM public.officer_reviews r WHERE r.application_id=a.id)
          ) THEN RETURN OLD; END IF;
          RAISE EXCEPTION 'Protected loan prediction' USING ERRCODE='23514';
        END $$
    """))
    if not await conn.scalar(text("""
        SELECT EXISTS (SELECT FROM pg_trigger WHERE tgrelid='public.loan_predictions'::regclass
        AND tgname='trg_loan_predictions_immutable' AND tgfoid='public.guard_prediction_change()'::regprocedure)
    """)):
        await conn.execute(text("DROP TRIGGER IF EXISTS trg_loan_predictions_immutable ON public.loan_predictions"))
        await conn.execute(text("""
            CREATE TRIGGER trg_loan_predictions_immutable BEFORE UPDATE OR DELETE ON public.loan_predictions
            FOR EACH ROW EXECUTE FUNCTION public.guard_prediction_change()
        """))


REPORT_QR_TOKENS_TABLE = "report_qr_tokens"

# Must match models.ReportQrToken. ``create_all`` creates the table first on
# startup; these statements keep its DDL with the other schema changes.
REPORT_QR_TOKENS_DDL = """
    CREATE TABLE IF NOT EXISTS report_qr_tokens (
        token_hash char(64) PRIMARY KEY,
        application_id uuid NOT NULL REFERENCES loan_applications (id) ON DELETE CASCADE,
        user_id uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
        created_at timestamptz NOT NULL DEFAULT now(),
        expires_at timestamptz NOT NULL,
        revoked_at timestamptz,
        CONSTRAINT ck_report_qr_tokens_token_hash CHECK (token_hash ~ '^[0-9a-f]{64}$')
    )
"""

REPORT_QR_TOKENS_INDEXES = (
    ("ix_report_qr_tokens_application",
     "CREATE INDEX IF NOT EXISTS ix_report_qr_tokens_application ON report_qr_tokens (application_id)"),
)


async def _create_report_qr_tokens(conn: AsyncConnection) -> None:
    """``report_qr_tokens``: report share tokens, stored hashed with an expiry (bugfix 2.7)."""
    if not await _relation_exists(conn, REPORT_QR_TOKENS_TABLE):
        await conn.execute(text(REPORT_QR_TOKENS_DDL))
        logger.info("Created table %s", REPORT_QR_TOKENS_TABLE)
    for name, ddl in REPORT_QR_TOKENS_INDEXES:
        if not await _index_exists(conn, name):
            await conn.execute(text(ddl))
            logger.info("Created index %s", name)


DISBURSEMENT_COLUMNS = (
    ("utr", "VARCHAR(22)"),
    ("idempotency_key", "VARCHAR(100)"),
    ("idempotency_fingerprint", "VARCHAR(64)"),
)
DISBURSEMENT_ONE_ACTIVE_INDEX = "uq_disbursements_one_active"
DISBURSEMENT_INDEXES = (
    ("uq_disbursements_utr",
     "CREATE UNIQUE INDEX IF NOT EXISTS uq_disbursements_utr ON disbursements (utr)"),
    ("uq_disbursements_idempotency_key",
     "CREATE UNIQUE INDEX IF NOT EXISTS uq_disbursements_idempotency_key "
     "ON disbursements (idempotency_key) WHERE idempotency_key IS NOT NULL"),
)


async def _add_disbursement_safeguards(conn: AsyncConnection) -> None:
    """UTR and Idempotency-Key columns, one disbursement that is not FAILED per
    application, and the UTR number sequence (bugfix 2.39, 2.40)."""
    for column, column_type in DISBURSEMENT_COLUMNS:
        if not await _column_exists(conn, "disbursements", column):
            await conn.execute(text(
                f"ALTER TABLE disbursements ADD COLUMN IF NOT EXISTS {column} {column_type} NULL"
            ))
            logger.info("Added disbursements.%s", column)

    for name, ddl in DISBURSEMENT_INDEXES:
        if not await _index_exists(conn, name):
            await conn.execute(text(ddl))
            logger.info("Created index %s", name)

    if not await _index_exists(conn, DISBURSEMENT_ONE_ACTIVE_INDEX):
        duplicates = await conn.execute(
            text("""
                SELECT application_id, array_agg(id ORDER BY created_at, id) AS disbursement_ids
                FROM disbursements
                WHERE status IS DISTINCT FROM :failed
                GROUP BY application_id
                HAVING count(*) > 1
                ORDER BY application_id
                LIMIT 20
            """),
            {"failed": DISBURSEMENT_FAILED},
        )
        rows = list(duplicates.mappings())
        if rows:
            listed = "; ".join(
                f"application {row['application_id']}: disbursements "
                + ", ".join(str(disbursement_id) for disbursement_id in row["disbursement_ids"])
                for row in rows
            )
            raise SchemaPatchError(
                f"Cannot create {DISBURSEMENT_ONE_ACTIVE_INDEX}: these loan applications have more "
                f"than one disbursement that is not {DISBURSEMENT_FAILED}: {listed}. Decide which "
                f"payout is real, set the others to {DISBURSEMENT_FAILED}, then start the backend again."
            )
        await conn.execute(text(f"""
            CREATE UNIQUE INDEX IF NOT EXISTS {DISBURSEMENT_ONE_ACTIVE_INDEX}
            ON disbursements (application_id)
            WHERE status IS DISTINCT FROM '{DISBURSEMENT_FAILED}'
        """))
        logger.info("Created index %s", DISBURSEMENT_ONE_ACTIVE_INDEX)

    if not await _relation_exists(conn, UTR_SEQUENCE):
        await conn.execute(text(
            f"CREATE SEQUENCE IF NOT EXISTS {UTR_SEQUENCE} MINVALUE 1 MAXVALUE 999999 CYCLE"
        ))
        logger.info("Created sequence %s", UTR_SEQUENCE)


async def _add_bank_account_encryption_columns(conn: AsyncConnection) -> None:
    """Add verification_ref and requires_reentry to bank_account_details; flag legacy SHA-256 hashes."""
    await conn.execute(text("""
        ALTER TABLE bank_account_details
            ADD COLUMN IF NOT EXISTS verification_ref VARCHAR(100),
            ADD COLUMN IF NOT EXISTS requires_reentry BOOLEAN DEFAULT FALSE
    """))
    await conn.execute(text("""
        UPDATE bank_account_details
        SET requires_reentry = TRUE,
            is_verified = FALSE
        WHERE account_number_encrypted ~ '^[0-9a-f]{64}$'
          AND COALESCE(requires_reentry, FALSE) = FALSE
    """))


async def _create_docs_ocr_results(conn: AsyncConnection) -> None:
    """Create docs.ocr_results JSONB table for local Tesseract OCR output."""
    await conn.execute(text("CREATE SCHEMA IF NOT EXISTS docs"))
    await conn.execute(text("""
        CREATE TABLE IF NOT EXISTS docs.ocr_results (
            id UUID PRIMARY KEY,
            document_id UUID NOT NULL UNIQUE REFERENCES kyc_documents(id),
            application_id UUID NOT NULL REFERENCES loan_applications(id),
            engine VARCHAR(50) NOT NULL DEFAULT 'tesseract',
            engine_version VARCHAR(100),
            status VARCHAR(30) NOT NULL,
            confidence DOUBLE PRECISION,
            extracted_fields JSONB NOT NULL DEFAULT '{}'::jsonb,
            masked_raw_text TEXT,
            error_message TEXT,
            created_at TIMESTAMPTZ DEFAULT NOW()
        )
    """))
    await conn.execute(text(
        "CREATE INDEX IF NOT EXISTS ix_docs_ocr_results_application_id ON docs.ocr_results (application_id)"
    ))


async def _create_agreement_artifacts(conn: AsyncConnection) -> None:
    """Create agreement_artifacts table and immutability triggers for signed agreements."""
    await conn.execute(text("""
        CREATE TABLE IF NOT EXISTS agreement_artifacts (
            id UUID PRIMARY KEY,
            agreement_id UUID NOT NULL UNIQUE REFERENCES loan_agreements(id),
            application_id UUID NOT NULL REFERENCES loan_applications(id),
            signature_png BYTEA,
            pdf_bytes BYTEA NOT NULL,
            pdf_sha256 VARCHAR(64) NOT NULL,
            created_at TIMESTAMPTZ DEFAULT NOW()
        )
    """))
    await conn.execute(text(
        "CREATE INDEX IF NOT EXISTS ix_agreement_artifacts_application_id ON agreement_artifacts (application_id)"
    ))
    await conn.execute(text("""
        CREATE OR REPLACE FUNCTION reject_agreement_artifact_mutation()
        RETURNS TRIGGER AS $$
        BEGIN
            RAISE EXCEPTION 'agreement_artifacts rows are immutable once written';
        END;
        $$ LANGUAGE plpgsql;
    """))
    await conn.execute(text("""
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_trigger WHERE tgname = 'trg_agreement_artifacts_immutable'
            ) THEN
                CREATE TRIGGER trg_agreement_artifacts_immutable
                BEFORE UPDATE OR DELETE ON agreement_artifacts
                FOR EACH ROW EXECUTE FUNCTION reject_agreement_artifact_mutation();
            END IF;
        END $$;
    """))
    await conn.execute(text("""
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname = 'trg_instruments_immutable') THEN
                CREATE TRIGGER trg_instruments_immutable BEFORE UPDATE OR DELETE ON instrument_artifacts
                FOR EACH ROW EXECUTE FUNCTION reject_agreement_artifact_mutation();
            END IF;
            IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname = 'trg_counter_immutable') THEN
                CREATE TRIGGER trg_counter_immutable BEFORE UPDATE OR DELETE ON countersigned_agreements
                FOR EACH ROW EXECUTE FUNCTION reject_agreement_artifact_mutation();
            END IF;
        END $$;
    """))
    await conn.execute(text("""
        CREATE OR REPLACE FUNCTION reject_signed_agreement_mutation()
        RETURNS TRIGGER AS $$
        BEGIN
            IF OLD.status = 'SIGNED' THEN
                RAISE EXCEPTION 'Signed loan_agreements row % cannot be modified', OLD.id;
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
    """))
    await conn.execute(text("""
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_trigger WHERE tgname = 'trg_loan_agreements_signed_immutable'
            ) THEN
                CREATE TRIGGER trg_loan_agreements_signed_immutable
                BEFORE UPDATE ON loan_agreements
                FOR EACH ROW EXECUTE FUNCTION reject_signed_agreement_mutation();
            END IF;
        END $$;
    """))


    from app.services.agreement_versions import install
    await install(conn)


# Applied in order. Append new patches at the end.
async def migrate_v001_listing_indexes(conn: AsyncConnection) -> None:
    """Match new and existing installations without changing existing records."""
    for table, name in (
        (models.LoanApplication, "ix_loan_applications_user_created_id"),
        (models.LoanApplication, "ix_loan_applications_created_id"),
        (models.TicketMessage, "ix_ticket_messages_ticket_created_id"),
    ):
        index = next(idx for idx in table.__table__.indexes if idx.name == name)
        await conn.run_sync(lambda sync_conn: index.create(sync_conn, checkfirst=True))


PATCHES = (
    migrate_v001_listing_indexes,
    _add_loan_application_idempotency,
    _point_officer_columns_at_admin_users,
    _create_docs_audit_events,
    _copy_audit_logs_to_docs,
    _create_docs_lifecycle_events,
    _add_loan_application_lifecycle_status,
    _make_predictions_and_reviews_append_only,
    _private_prediction_delete,
    _create_report_qr_tokens,
    _add_disbursement_safeguards,
    _add_bank_account_encryption_columns,
    _create_docs_ocr_results,
    _create_agreement_artifacts,
)


async def apply_schema_patches(conn: AsyncConnection) -> None:
    """Apply every patch in the caller's transaction."""
    # Serialise concurrent startups (several workers) until this transaction ends.
    await conn.execute(text("SELECT pg_advisory_xact_lock(hashtext('app.core.schema_patches'))"))
    for patch in PATCHES:
        await patch(conn)


async def initialize_database_schema(conn: AsyncConnection) -> None:
    """Create namespaces before ORM tables, then apply migrations in one transaction."""
    from app.database import officer_review_schema
    from app.services import mail_queue, hybrid, mandates, payments, prepayment, revisions, participant_otp  # noqa: F401

    # Serialize the initial table creation too, not only the later patches.
    await conn.execute(text("SELECT pg_advisory_xact_lock(hashtext('app.core.schema_patches'))"))
    for schema in sorted({table.schema for table in models.Base.metadata.tables.values() if table.schema}):
        await conn.execute(CreateSchema(schema, if_not_exists=True))
    await conn.run_sync(models.Base.metadata.create_all)
    await officer_review_schema.migrate_officer_review_foreign_key(conn)
    await apply_schema_patches(conn)
    from pathlib import Path
    ddl = Path(__file__).resolve().parents[3] / "database/migrations/repayment_receipts.sql"
    await conn.execute(text(ddl.read_text(encoding="utf-8")))
    # A receipt represents a committed settlement. Corrections require a new record.
    if not await conn.scalar(text("""
        SELECT EXISTS (SELECT FROM pg_trigger WHERE tgrelid='public.repayment_receipts'::regclass
                       AND tgname='protect_receipts')
    """)):
        await conn.execute(text("""
            CREATE OR REPLACE FUNCTION public.reject_receipt_change() RETURNS trigger
            LANGUAGE plpgsql AS $$ BEGIN
                RAISE EXCEPTION 'Settlement receipts are append-only' USING ERRCODE='55000';
            END; $$
        """))
        await conn.execute(text("""
            CREATE TRIGGER protect_receipts BEFORE UPDATE OR DELETE OR TRUNCATE
            ON public.repayment_receipts FOR EACH STATEMENT
            EXECUTE FUNCTION public.reject_receipt_change()
        """))
