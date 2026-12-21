"""Optional, one writer shard per cell. Never select a database from client input."""
import asyncio
import os
import re
import sqlite3
from contextlib import closing
from pathlib import Path
from uuid import UUID

from fastapi import HTTPException

from app import database


class RoutingUnavailable(HTTPException):
    def __init__(self):
        super().__init__(503, "Customer routing unavailable")


def _lookup(path, cell, shard, customer, mobile, signup, email):
    column, key = ("customer_id", str(customer)) if customer is not None else ("mobile_number", mobile)
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1)) as directory:
        directory.execute("BEGIN")
        rows = directory.execute(
            "SELECT customer_id, home_cell, shard_id, state, email, mobile_number FROM customer_routes "
            f"WHERE {column} = ? LIMIT 2", (key,),
        ).fetchall()
        if len(rows) != 1:
            raise RoutingUnavailable()
        uid, home, target, state, reserved_email, phone = rows[0]
        # Both lookup directions must identify the same unique route.
        other, value = ("mobile_number", phone) if customer is not None else ("customer_id", uid)
        matches = directory.execute(
            f"SELECT 1 FROM customer_routes WHERE {other} = ? LIMIT 2", (value,)
        ).fetchall()
        if len(matches) != 1:
            raise RoutingUnavailable()
        if (home, target, state) != (cell, shard, "reserved" if signup else "active"):
            raise RoutingUnavailable()
        if signup and reserved_email != email:
            raise RoutingUnavailable()
        if not isinstance(uid, str) or str(UUID(uid)) != uid:
            raise RoutingUnavailable()
        if customer is not None and uid != str(customer):
            raise RoutingUnavailable()
        return UUID(uid)


async def route_customer(db, customer=None, *, mobile=None, signup=False, email=None):
    """Return the directory UUID, or None only in an unconfigured installation."""
    keys = {k for k in os.environ if k.startswith(("CUSTOMER_CELL_", "CUSTOMER_SHARD_", "CUSTOMER_ROUTING_"))}
    if not keys:
        return None
    if keys != {"CUSTOMER_CELL_ID", "CUSTOMER_SHARD_ID", "CUSTOMER_ROUTING_DB"}:
        raise RoutingUnavailable()
    cell = os.environ["CUSTOMER_CELL_ID"]
    shard = os.environ["CUSTOMER_SHARD_ID"]
    path = Path(os.environ["CUSTOMER_ROUTING_DB"])
    if (not path.is_absolute() or not os.getenv("DATABASE_URL", "").strip()
            or not all(re.fullmatch("[A-Za-z0-9_-]{1,64}", value) for value in (cell, shard))
            or db.bind is not database.engine or db.sync_session.bind is not database.engine.sync_engine):
        raise RoutingUnavailable()
    try:
        uid = await asyncio.to_thread(_lookup, path, cell, shard, customer, mobile, signup, email)
    except (OSError, sqlite3.Error, ValueError):
        raise RoutingUnavailable() from None
    pin = (uid, cell, shard, signup)
    if "customer_route" in db.info:
        if db.info["customer_route"] != pin:
            raise RoutingUnavailable()
    elif db.in_transaction() or db.identity_map:
        raise RoutingUnavailable()
    db.info["customer_route"] = pin
    return uid
