"""Standalone synthetic checks. No PostgreSQL connections."""
import asyncio
import os
import sqlite3
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4


async def check(path):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
    os.environ.update(ENVIRONMENT="test", DATABASE_URL="postgresql+asyncpg://localhost/test",
                      READ_DATABASE_URL="", JWT_SECRET_KEY="synthetic-test-only-" * 3)
    from app.core import auth
    from app.api.routes import auth as routes
    from app.database import AsyncSessionLocal
    from app.core.customer_routing import RoutingUnavailable

    for key in list(os.environ):
        if key.startswith(("CUSTOMER_CELL_", "CUSTOMER_SHARD_", "CUSTOMER_ROUTING_")):
            del os.environ[key]
    uid, reserved = uuid4(), uuid4()
    person = SimpleNamespace(mobile_number="0000000000", email=None)
    token = auth.create_access_token(dict(user_id=str(uid), home_cell="west", shard_id="B"))

    async def guard_checks(blocked):
        for call in (lambda db: routes.login(person, None, db),
                     lambda db: routes.signup(person, db),
                     lambda db: auth.get_optional_user(token, db)):
            async with AsyncSessionLocal() as db:
                db.execute = AsyncMock(side_effect=AssertionError("SQL reached"))
                try:
                    await call(db)
                except RoutingUnavailable as error:
                    assert blocked and error.status_code == 503
                    db.execute.assert_not_awaited()
                except AssertionError as error:
                    assert not blocked and str(error) == "SQL reached"
                    db.execute.assert_awaited_once()
                else:
                    raise AssertionError("unexpected auth success")

    await guard_checks(False)
    for key in ("CUSTOMER_CELL_ID", "CUSTOMER_SHARD_ID", "CUSTOMER_ROUTING_DB", "CUSTOMER_SHARD_A_URL"):
        with patch.dict(os.environ, {key: ""}):
            await guard_checks(True)
    os.environ.update(CUSTOMER_CELL_ID="east", CUSTOMER_SHARD_ID="A", CUSTOMER_ROUTING_DB=str(path))
    await guard_checks(True)
    with sqlite3.connect(path) as con:
        con.execute("CREATE TABLE customer_routes(customer_id TEXT, mobile_number TEXT, email TEXT, home_cell TEXT, shard_id TEXT, state TEXT)")
        con.executemany("INSERT INTO customer_routes VALUES(?,?,NULL,?,?,?)", [
            (str(uid), person.mobile_number, "east", "A", "active"),
            (str(reserved), "0000000001", "east", "A", "reserved")])
    async with AsyncSessionLocal() as db:
        db.execute = AsyncMock(return_value=MagicMock())
        assert await auth.get_current_user(token, db) is db.execute.return_value.scalars().first()
        assert await auth.route_customer(db, mobile=person.mobile_number) == uid
    async with AsyncSessionLocal() as db:
        assert await auth.route_customer(db, mobile="0000000001", signup=True) == reserved
    async with AsyncSessionLocal() as db:
        db.execute = AsyncMock(return_value=MagicMock())
        db.execute.return_value.scalars.return_value.first.return_value = None
        try:
            await routes.login(person, None, db)
        except auth.HTTPException as error:
            assert error.status_code == 401
        assert uid in db.execute.await_args.args[0].compile().params.values()
    for changes in ({"CUSTOMER_CELL_ID": "west"}, {"CUSTOMER_SHARD_ID": "B"}, {"DATABASE_URL": ""}):
        with patch.dict(os.environ, changes):
            await guard_checks(True)
    with con:
        con.execute("UPDATE customer_routes SET state='disabled'")
    await guard_checks(True)
    with con:
        con.execute("UPDATE customer_routes SET state='active'")
        con.execute("INSERT INTO customer_routes SELECT * FROM customer_routes")
    con.close()
    await guard_checks(True)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        asyncio.run(check(Path(folder) / "routes.sqlite"))
    print("Customer home-cell authentication checks passed")

