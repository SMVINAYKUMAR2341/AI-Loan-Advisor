from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
from sqlalchemy.orm import sessionmaker, declarative_base
from dotenv import load_dotenv
import logging

from app.core.settings import ENV_FILE, get_database_settings

logger = logging.getLogger(__name__)

# Settings read backend/.env themselves. Modules that still read os.environ
# directly (officer_review_schema, chatbot_model, the Cloudinary client) need
# the .env values there as well. Variables that are already set, even to an
# empty value, are never overridden.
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

logger.info("Connecting to database...")

# Database engine
engine = create_async_engine(
    DATABASE_URL,
    echo=False,
    pool_pre_ping=True,
    pool_use_lifo=True,
    pool_recycle=db_pool_recycle,
    pool_size=db_pool_size,
    max_overflow=db_max_overflow,
    pool_timeout=db_pool_timeout,
    connect_args=connect_args,
)

# Async session
AsyncSessionLocal = sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autocommit=False,
    autoflush=False,
)

# Base model
Base = declarative_base()


async def get_db():
    async with AsyncSessionLocal() as session:
        try:
            yield session
        except Exception as e:
            logger.error(f"Database session error: {str(e)}")
            await session.rollback()
            raise
        finally:
            await session.close()
