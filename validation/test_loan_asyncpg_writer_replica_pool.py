"""Offline module tests with synthetic settings and no dotenv access."""
import asyncio
import importlib.util
import os
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import exc

MODULE = Path(__file__).resolve().parents[1] / "backend/app/database/__init__.py"
SINGLE = "postgresql+asyncpg://test@one.invalid/demo"
MULTI = "postgresql+asyncpg://test@/demo?host=a.invalid:5432&host=b.invalid:5433"


def load(writer=SINGLE, reader="", proxy=False):
    settings = SimpleNamespace(
        sqlalchemy_url=writer, db_pool_size=4, db_max_overflow=1,
        db_pool_timeout=6, db_pool_recycle=900, db_command_timeout=15,
        db_connect_timeout=7, db_use_pgbouncer=proxy,
    )
    stub = SimpleNamespace(ENV_FILE=None, get_database_settings=lambda: settings)
    spec = importlib.util.spec_from_file_location("isolated_db", MODULE)
    db = importlib.util.module_from_spec(spec)
    with pytest.MonkeyPatch.context() as modules, patch(
        "dotenv.load_dotenv"
    ), patch.dict(os.environ, READ_DATABASE_URL=reader):
        modules.setitem(sys.modules, "app.core.settings", stub)
        spec.loader.exec_module(db)
    return db


def parameters(engine):
    # Intercept SQLAlchemy immediately before the driver opens a connection.
    with patch.object(engine.dialect, "connect") as connect:
        engine.pool._creator()
        return connect.call_args.kwargs


@pytest.mark.parametrize("url", [SINGLE, "postgresql+asyncpg://test@/demo?host=/cloudsql/mock"])
def test_legacy_pool(url):
    db = load(url)
    assert db.read_engine is db.engine
    assert db.AsyncReadSessionLocal is db.AsyncSessionLocal
    assert db.engine.pool.size() == 4
    assert db.engine.pool.timeout() == 6
    assert "target_session_attrs" not in parameters(db.engine)


def test_native_selection_and_reader_isolation():
    db = load(MULTI, SINGLE + "?sslmode=require", True)
    writer = parameters(db.engine)
    assert writer["host"] == ["a.invalid", "b.invalid"]
    assert writer["port"] == [5432, 5433]
    assert writer["target_session_attrs"] == "read-write"
    assert writer["statement_cache_size"] == writer["prepared_statement_cache_size"] == 0
    assert "default_transaction_read_only" not in writer["server_settings"]
    reader = parameters(db.read_engine)
    assert reader["ssl"] == "require"
    assert reader["target_session_attrs"] == "standby"
    assert reader["server_settings"]["default_transaction_read_only"] == "on"
    assert db.AsyncReadSessionLocal.kw["bind"] is db.read_engine
    assert db.AsyncSessionLocal.kw["bind"] is db.engine


def test_demoted_writer_rejected():
    db = load(MULTI)
    assert db.event.contains(db.engine.sync_engine, "checkout", db._check_writer)
    connection = MagicMock()
    connection.run_async.return_value = False
    with pytest.raises(exc.DisconnectionError):
        db._check_writer(connection, None, None)


def test_reader_rollback_and_close():
    db = load(reader=SINGLE)
    session = AsyncMock()
    session.__aenter__.return_value = session
    db.AsyncReadSessionLocal = lambda: session

    async def exercise():
        dependency = db.get_read_db()
        assert await dependency.__anext__() is session
        with pytest.raises(ValueError):
            await dependency.athrow(ValueError())

    asyncio.run(exercise())
    session.rollback.assert_awaited_once()
    session.__aexit__.assert_awaited_once()
