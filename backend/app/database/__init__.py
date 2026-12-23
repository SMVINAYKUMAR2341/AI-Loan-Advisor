from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
from sqlalchemy.orm import sessionmaker, declarative_base
from dotenv import load_dotenv
from sqlalchemy import event, exc
from sqlalchemy.dialects.postgresql.asyncpg import dialect
from sqlalchemy.engine import make_url
import logging
import os

from app.core.settings import ENV_FILE, get_database_settings

logger = logging.getLogger(__name__)

# Settings read backend/.env themselves. Modules that still read os.environ
# directly (officer_review_schema, chatbot_model, the Cloudinary client) need
# the .env values there as well. Variables that are already set, even to an
# empty value, are never overridden.
if ENV_FILE is not None:
    load_dotenv(ENV_FILE)

# Database configuration: DATABASE_URL, or the Cloud SQL DB_* variables, plus
# pool tuning. Raises ConfigError when no connection is configured.
db_settings = get_database_settings()
DATABASE_URL = db_settings.sqlalchemy_url

db_pool_size = db_settings.db_pool_size
db_max_overflow = db_settings.db_max_overflow
db_pool_timeout = db_settings.db_pool_timeout
db_pool_recycle = db_settings.db_pool_recycle
db_command_timeout = db_settings.db_command_timeout
db_connect_timeout = db_settings.db_connect_timeout
db_use_pgbouncer = db_settings.db_use_pgbouncer

connect_args = {
    "server_settings": {
        "application_name": "loan_approval_system"
    },
    "command_timeout": db_command_timeout,
    "timeout": db_connect_timeout,
}

# Required for PgBouncer transaction pooling with asyncpg.
if db_use_pgbouncer:
    connect_args["statement_cache_size"] = 0

    connect_args["prepared_statement_cache_size"] = 0


def _check_writer(connection, record, proxy):
    # Pre-ping alone accepts a healthy server that has become a standby.
    writable = connection.run_async(
        lambda driver: driver.fetchval(
            "SELECT NOT pg_is_in_recovery() AND NOT current_setting('transaction_read_only')::boolean"
        )
    )
    if not writable:
        raise exc.DisconnectionError("Pooled PostgreSQL writer is now read-only")


def _check_reader(connection, record, proxy):
    # A standby can be promoted while its pooled connection stays alive.
    if not connection.run_async(lambda driver: driver.fetchval("SELECT pg_is_in_recovery()")):
        raise exc.DisconnectionError("Pooled PostgreSQL standby was promoted")


def _create_engine(url, *, reader=False):
    args = dict(connect_args)
    parsed = make_url(url)
    options = {}
    if parsed.drivername == "postgresql+asyncpg":
        _, options = dialect().create_connect_args(parsed)
    multiple = isinstance(options.get("host"), list)
    if reader:
        args["server_settings"] = {
            "application_name": "loan_approval_system_reader",
            "default_transaction_read_only": "on",
        }
        args["target_session_attrs"] = "standby"
    elif multiple:
        args["target_session_attrs"] = "read-write"

    result = create_async_engine(
        url,
        echo=False,
        hide_parameters=True,
        pool_pre_ping=True,
        pool_use_lifo=True,
        pool_recycle=db_pool_recycle,
        pool_size=db_pool_size,
        max_overflow=db_max_overflow,
        pool_timeout=db_pool_timeout,
        connect_args=args,
    )
    if reader:
        event.listen(result.sync_engine, "checkout", _check_reader)
    elif multiple:
        event.listen(result.sync_engine, "checkout", _check_writer)
    return result


def _sessions(bind):
    return sessionmaker(
        bind=bind,
        class_=AsyncSession,
        expire_on_commit=False,
        autocommit=False,
        autoflush=False,
    )


engine = _create_engine(DATABASE_URL)
AsyncSessionLocal = _sessions(engine)
READ_DATABASE_URL = os.getenv("READ_DATABASE_URL", "").strip().replace("sslmode=require", "ssl=require")
if READ_DATABASE_URL:
    read_engine = _create_engine(READ_DATABASE_URL, reader=True)
    AsyncReadSessionLocal = _sessions(read_engine)
else:
    read_engine = engine
    AsyncReadSessionLocal = AsyncSessionLocal

Base = declarative_base()


async def get_db():
    async with AsyncSessionLocal() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise


async def get_read_db():
    """Use for lag-tolerant queries only. Defaults to the writer."""
    async with AsyncReadSessionLocal() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise

