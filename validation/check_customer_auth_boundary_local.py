"""Standalone synthetic customer/auth boundary regression. No database network."""
import asyncio
import os
import sqlite3
import sys
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4


async def check(path):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
    os.environ.update(ENVIRONMENT="test", DATABASE_URL="postgresql+asyncpg://localhost/test",
                      READ_DATABASE_URL="", JWT_SECRET_KEY="synthetic-only-" * 4)
    from app.api.routes import auth as routes
    from app.core import auth
    from app.database import AsyncSessionLocal
    from starlette.requests import Request

    async def reject(call, code):
        try:
            await call
        except auth.HTTPException as error:
            assert error.status_code == code
        else:
            raise AssertionError("unexpected authorization")

    for key in list(os.environ):
        if key.startswith(("CUSTOMER_CELL_", "CUSTOMER_SHARD_", "CUSTOMER_ROUTING_")):
            del os.environ[key]
    os.environ.update(CUSTOMER_CELL_ID="east", CUSTOMER_SHARD_ID="A", CUSTOMER_ROUTING_DB=str(path))
    uid = uuid4()
    phone = "0000000000"
    con = sqlite3.connect(path)
    with con:
        con.execute("CREATE TABLE customer_routes(customer_id TEXT, mobile_number TEXT, email TEXT, home_cell TEXT, shard_id TEXT, state TEXT)")
        con.execute("INSERT INTO customer_routes VALUES(?,?,NULL,'east','A','reserved')", (str(uid), phone))
    fields = dict(mobile_number=phone, password="Synthetic123!", pin="123456")
    async with AsyncSessionLocal() as db:
        db.execute = AsyncMock(return_value=MagicMock())
        db.execute.return_value.scalars.return_value.first.return_value = None
        db.add = MagicMock()
        db.commit = AsyncMock()
        db.refresh = AsyncMock()
        user = await routes.signup(routes.schemas.UserCreate(**fields, role="bank_officer"), db)
        assert user.id == uid and user.role == "customer"
    with con:
        con.execute("UPDATE customer_routes SET state='active'")
    async with AsyncSessionLocal() as db:
        db.execute = AsyncMock(return_value=MagicMock())
        db.execute.return_value.scalars.return_value.first.return_value = user
        db.rollback = AsyncMock()
        credentials = routes.schemas.UserLogin(**fields)
        user.is_active = False
        await reject(routes.login(credentials, None, db), 401)
        user.is_active = True
        with patch("app.utils.device_utils.get_client_ip", side_effect=RuntimeError):
            result = await routes.login(credentials, Request({"type":"http","headers":[]}), db)
        token = result["access_token"]
        request = Request({"type":"http","headers":[(b"authorization", b"Bearer " + token.encode())]})
        assert await auth.get_current_user(await auth.oauth2_scheme(request), db) is user
        db.execute.reset_mock()
        await reject(auth.get_current_admin(token, db), 403)
        admin = auth.create_access_token(dict(user_type="admin", user_id=str(uid)))
        await reject(auth.get_current_user(admin, db), 403)
        with con:
            con.execute("INSERT INTO customer_routes VALUES(?,?,NULL,'east','A','active')", (str(uid), "0000000001"))
        await reject(routes.login(credentials, None, db), 503)
        db.execute.assert_not_awaited()
    con.close()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        asyncio.run(check(Path(folder) / "synthetic.sqlite"))
    print("Synthetic signup, login, bearer and admin separation passed")
