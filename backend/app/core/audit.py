"""Append events to the hash-chained ``docs.audit_events`` table.

``append_audit_event`` is the only writer: ``log_audit`` in main.py and the
startup copy of ``audit_logs`` (app/core/schema_patches.py) both use it. It
runs in the caller's transaction and never commits; the caller commits once
after it, so a business write and its audit event commit or roll back
together.

Appends are serialised with a transaction-level advisory lock
(``AUDIT_CHAIN_LOCK_ID``), held until the appending transaction ends. The
previous hash is read after the lock is granted, so under READ COMMITTED (the
PostgreSQL default) each event links to the last committed one.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Mapping

from sqlalchemy import String, insert, select, text

from app import models
from app.core.audit_chain import (
    ACTOR_TYPES,
    AUDIT_CHAIN_LOCK_ID,
    GENESIS_HASH,
    HASHED_FIELDS,
    UUID_FIELDS,
    event_hash,
    to_jsonable,
)

AUDIT_EVENTS = models.AuditEvent.__table__

# Bounded text columns. Values are cut to the column length before hashing, so
# the stored value is always the hashed value.
_MAX_LENGTHS = {
    column.name: column.type.length
    for column in AUDIT_EVENTS.columns
    if column.name in HASHED_FIELDS and isinstance(column.type, String) and column.type.length
}


def _as_uuid(value: Any) -> uuid.UUID | None:
    if value is None or isinstance(value, uuid.UUID):
        return value
    return uuid.UUID(str(value))


def prepare_event(event: Mapping[str, Any]) -> dict:
    """Validate an event and convert it to the values that are stored and hashed.

    ``event`` holds fields from ``HASHED_FIELDS``; missing fields are null,
    ``id`` defaults to a new UUID and ``occurred_at`` to now.
    """
    unknown = set(event) - set(HASHED_FIELDS)
    if unknown:
        raise ValueError(f"Unknown audit event fields: {', '.join(sorted(unknown))}")
    row = {name: event.get(name) for name in HASHED_FIELDS}

    if row["actor_type"] not in ACTOR_TYPES:
        raise ValueError(f"actor_type must be one of {', '.join(ACTOR_TYPES)}, not {row['actor_type']!r}")
    if not row["action"]:
        raise ValueError("An audit event needs an action")

    for name in UUID_FIELDS:
        row[name] = _as_uuid(row[name])
    if row["id"] is None:
        row["id"] = uuid.uuid4()

    occurred_at = row["occurred_at"] or datetime.now(timezone.utc)
    if occurred_at.tzinfo is None or occurred_at.utcoffset() is None:
        raise ValueError("occurred_at must be timezone-aware")
    row["occurred_at"] = occurred_at.astimezone(timezone.utc)

    for name, limit in _MAX_LENGTHS.items():
        if row[name] is not None:
            row[name] = str(row[name])[:limit]
    if row["description"] is not None:
        row["description"] = str(row["description"])

    payload = to_jsonable(row["payload"] or {})
    if not isinstance(payload, dict):
        raise ValueError("The audit payload must be a JSON object")
    row["payload"] = payload
    return row


async def append_audit_event(executor, event: Mapping[str, Any]) -> dict:
    """Append one event in the open transaction of ``executor`` (AsyncSession or AsyncConnection).

    Returns the stored values, including ``prev_hash`` and ``hash``.
    """
    row = prepare_event(event)
    await executor.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": AUDIT_CHAIN_LOCK_ID})
    last = await executor.execute(
        select(AUDIT_EVENTS.c.hash).order_by(AUDIT_EVENTS.c.seq.desc()).limit(1)
    )
    prev_hash = (last.scalar() or GENESIS_HASH).strip()
    row["prev_hash"] = prev_hash
    row["hash"] = event_hash(prev_hash, row)
    await executor.execute(insert(AUDIT_EVENTS).values(**row))
    return row
