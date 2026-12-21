"""Live ASGI and disposable PostgreSQL placement test."""
import asyncio
import os
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path
from uuid import uuid4

import httpx

from app import database
from app.main import app


async def run():
    url = database.engine.url
    assert url.host == "127.0.0.1" and url.port == 56674 and url.username == "qa"
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "directory.db"
        os.environ.update(CUSTOMER_CELL_ID="east", CUSTOMER_SHARD_ID="A", CUSTOMER_ROUTING_DB=str(path))
        uid = str(uuid4())
        login = dict(mobile_number=str(uuid4().int)[-12:], password="Workflow-test-password")
        email = f"qa-{uid}@example.com"
        with closing(sqlite3.connect(path)) as con:
            con.execute("CREATE TABLE customer_routes(customer_id TEXT PRIMARY KEY, mobile_number TEXT, email TEXT, home_cell TEXT, shard_id TEXT, state TEXT)")
            con.execute("INSERT INTO customer_routes VALUES(?,?,?,'east','A','reserved')", (uid, login["mobile_number"], email))
            con.commit()
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client:
                signup = await client.post("/signup", json=dict(login, email=email, first_name="Fixture", last_name="Test"))
                assert signup.status_code == 200 and signup.json()["id"] == uid, signup.status_code
                assert (await client.post("/login", json=login)).status_code == 503
                con.execute("UPDATE customer_routes SET state='active'")
                con.commit()
                token = (await client.post("/login", json=login)).json()["access_token"]
                headers = {"Authorization": "Bearer " + token}
                assert (await client.get("/loan-applications", headers=headers)).status_code == 200
                con.execute("UPDATE customer_routes SET home_cell='west'")
                con.commit()
                assert (await client.get("/loan-applications", headers=headers)).status_code == 503
                print("Reserved signup, activation, login and wrong-cell rejection passed")
    await database.engine.dispose()


if __name__ == "__main__":
    asyncio.run(run())
