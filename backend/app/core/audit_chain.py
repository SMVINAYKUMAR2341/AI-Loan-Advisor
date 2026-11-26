"""Hash chain of ``docs.audit_events``: canonical form, hashing and verification.

Pure module: no I/O and no Settings, so the writer (``app.core.audit``), the
startup copy of ``audit_logs`` and ``python -m app.tools.verify_audit`` all
hash events the same way.

Chain
    Rows are linked in ``seq`` order. Each row stores ``prev_hash``, the
    ``hash`` of the row before it (``GENESIS_HASH``, 64 zeros, for the first
    row), and its own ``hash``::

        hash = sha256_hex(prev_hash + canonical_json(entry_body(row)))

    both strings encoded as UTF-8 (they are ASCII). An edit to any stored
    value changes that row's hash, and a removed or reordered row breaks the
    next row's ``prev_hash`` link.

Entry body
    A JSON object with every column in ``HASHED_FIELDS``: all columns except
    ``seq``, ``prev_hash`` and ``hash``. Each value is written as:

    * ``None`` -> ``null``;
    * UUID columns (``UUID_FIELDS``) -> lowercase hyphenated string;
    * ``occurred_at`` -> UTC ISO-8601 with microseconds, for example
      ``2025-01-24T10:15:30.123456+00:00`` (naive timestamps are rejected);
    * text columns -> the string as stored;
    * ``payload`` -> the JSON object as stored.

Canonical JSON
    ``json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
    allow_nan=False)``.

Payload values
    ``to_jsonable`` converts a payload before it is stored and hashed, so that
    the JSONB value read back hashes to the same bytes. Strings, integers,
    booleans, null, lists and objects (with string keys) are kept. A float is
    kept as a JSON number only when its ``repr`` is plain decimal notation and
    it is not ``-0.0``; PostgreSQL then returns the same digits. Other floats
    (exponent notation such as ``1e+20``, ``-0.0``, ``nan``, ``inf``) become
    their ``repr`` string, because JSONB would return them changed or reject
    them. Decimals, UUIDs, dates and other objects become strings.
"""

from __future__ import annotations

import hashlib
import json
import math
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
from enum import Enum
from typing import Any, Iterable, Mapping, Optional

GENESIS_HASH = "0" * 64

# Key of the transaction-level advisory lock that serialises appends (the ASCII
# bytes "auditlog"). It is above the int4 range of hashtext(), so it never
# collides with the schema patch lock.
AUDIT_CHAIN_LOCK_ID = 0x61756469746C6F67

ACTOR_TYPES = ("customer", "admin", "system")

HASHED_FIELDS = (
    "id",
    "occurred_at",
    "actor_type",
    "actor_id",
    "action",
    "category",
    "severity",
    "entity_type",
    "entity_id",
    "description",
    "session_id",
    "ip_hash",
    "ip_address",
    "user_agent",
    "device_type",
    "browser",
    "os",
    "location_city",
    "location_country",
    "payload",
)
UUID_FIELDS = frozenset({"id", "actor_id", "entity_id", "session_id"})
TIMESTAMP_FIELDS = frozenset({"occurred_at"})


def to_jsonable(value: Any) -> Any:
    """Convert a payload value to JSON types that survive a JSONB round trip unchanged."""
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, Enum):
        return to_jsonable(value.value)
    if isinstance(value, str):
        return str(value)
    if isinstance(value, int):
        return int(value)
    if isinstance(value, float):
        text = repr(float(value))
        plain = math.isfinite(value) and "e" not in text and "E" not in text
        if plain and not (value == 0.0 and math.copysign(1.0, value) < 0):
            return float(value)
        return text
    if isinstance(value, Mapping):
        return {str(key): to_jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [to_jsonable(item) for item in value]
    if isinstance(value, datetime):
        if value.tzinfo is not None and value.utcoffset() is not None:
            return canonical_timestamp(value)
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).hex()
    if isinstance(value, (Decimal, uuid.UUID)):
        return str(value)
    return str(value)


def canonical_timestamp(value: datetime) -> str:
    """UTC ISO-8601 with microseconds, for example 2025-01-24T10:15:30.123456+00:00."""
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("audit timestamps must be timezone-aware")
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds")


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def _canonical_field(name: str, value: Any) -> Any:
    if value is None:
        return None
    if name in UUID_FIELDS:
        return str(value if isinstance(value, uuid.UUID) else uuid.UUID(str(value)))
    if name in TIMESTAMP_FIELDS:
        return canonical_timestamp(value)
    return value


def entry_body(event: Mapping[str, Any]) -> dict:
    """The hashed content of an event: every column except seq, prev_hash and hash."""
    return {name: _canonical_field(name, event[name]) for name in HASHED_FIELDS}


def event_hash(prev_hash: str, event: Mapping[str, Any]) -> str:
    """sha256(prev_hash + canonical JSON of the entry body), as 64 lowercase hex digits."""
    data = (prev_hash + canonical_json(entry_body(event))).encode("utf-8")
    return hashlib.sha256(data).hexdigest()


@dataclass(frozen=True)
class BrokenLink:
    """The first event whose link or hash does not match."""

    seq: int
    event_id: str
    reason: str
    expected: str
    found: str


@dataclass(frozen=True)
class ChainCheck:
    """Result of ``verify_chain``: events verified before any break, and the last good link."""

    checked: int
    last_seq: Optional[int]
    last_hash: str
    broken: Optional[BrokenLink] = None

    @property
    def ok(self) -> bool:
        return self.broken is None


def verify_chain(rows: Iterable[Mapping[str, Any]], prev_hash: str = GENESIS_HASH) -> ChainCheck:
    """Check rows given in seq order and return the first broken link, if any.

    ``prev_hash`` is the hash of the row before the first one given (the
    genesis value when ``rows`` starts at the beginning of the chain), so a
    long chain can be checked in batches by passing each batch's ``last_hash``
    on to the next call.
    """
    checked = 0
    last_seq: Optional[int] = None
    for row in rows:
        stored_prev = (row["prev_hash"] or "").strip()
        stored_hash = (row["hash"] or "").strip()
        if stored_prev != prev_hash:
            return ChainCheck(checked, last_seq, prev_hash, BrokenLink(
                seq=row["seq"], event_id=str(row["id"]),
                reason="prev_hash does not match the hash of the previous event",
                expected=prev_hash, found=stored_prev,
            ))
        expected = event_hash(stored_prev, row)
        if stored_hash != expected:
            return ChainCheck(checked, last_seq, prev_hash, BrokenLink(
                seq=row["seq"], event_id=str(row["id"]),
                reason="hash does not match the event's content",
                expected=expected, found=stored_hash,
            ))
        prev_hash = stored_hash
        last_seq = row["seq"]
        checked += 1
    return ChainCheck(checked, last_seq, prev_hash)
