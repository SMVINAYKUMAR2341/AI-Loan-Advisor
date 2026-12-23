"""Backend configuration (design: Architecture, "Settings (core/settings.py)").

Values come from the process environment and from ``backend/.env``; a variable set
in the environment wins over ``.env``. An empty value counts as missing, and an
explicitly empty environment value is not replaced by the ``.env`` value.

``DatabaseSettings`` holds only the database fields, so ``database.py`` and the
Alembic environment work without the JWT secret or the Fernet keys. ``Settings``
adds every other variable. Building either class validates every field and raises
one ``ConfigError`` that lists every problem. The messages name variables and
never include their values.

This module must not import ``database``, ``auth`` or ``main``.
"""

import os
import re
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any, ClassVar, Literal, Optional, Union

from cryptography.fernet import Fernet
from pydantic import (
    AliasChoices,
    Field,
    ValidationError,
    ValidationInfo,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]
ENV_FILE = None if os.getenv("LOAN_DISABLE_DOTENV") == "1" else BACKEND_DIR / ".env"

JWT_SECRET_MIN_LENGTH = 32

# Today's CORS policy from main.py, kept as the default (3.3).
DEFAULT_CORS_ORIGINS = (
    "http://localhost:8080",
    "http://127.0.0.1:8080",
    "http://localhost:8081",
    "http://127.0.0.1:8081",
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "https://ai-loan-advisor-three.vercel.app",
)
DEFAULT_CORS_ORIGIN_REGEX = r"https://.*\.onrender\.com|https://.*\.vercel\.app"

CONFIGURED = "CONFIGURED"
NOT_CONFIGURED = "NOT_CONFIGURED"

_GENERATE_JWT_SECRET = 'python -c "import secrets; print(secrets.token_urlsafe(48))"'
_GENERATE_FERNET_KEY = (
    'python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"'
)


class ConfigError(RuntimeError):
    """The backend configuration is invalid. ``problems`` lists every problem found."""

    def __init__(self, problems: Union[str, list[str]]) -> None:
        self.problems = [problems] if isinstance(problems, str) else list(problems)
        details = "\n".join(f"  - {problem}" for problem in self.problems)
        super().__init__(
            "Invalid backend configuration. Fix these variables in the environment or in "
            f"backend/.env (an empty value counts as not set):\n{details}"
        )


def _is_blank(value: Any) -> bool:
    return isinstance(value, str) and not value.strip()


def _split_csv(value: Any) -> Any:
    """Turn ``"a, b,,c"`` into ``("a", "b", "c")``; other values pass through unchanged."""
    if isinstance(value, str):
        return tuple(part.strip() for part in value.split(",") if part.strip())
    return value


def _problems_from(error: ValidationError) -> list[str]:
    """One line per validation error, named by variable and without the input value."""
    problems = []
    for item in error.errors(include_url=False, include_context=False, include_input=False):
        message = item["msg"]
        if item["type"] == "value_error":
            message = message.removeprefix("Value error, ")
        name = str(item["loc"][0]).upper() if item["loc"] else ""
        problems.append(f"{name}: {message}" if name else message)
    return problems


class DatabaseSettings(BaseSettings):
    """Database connection and pool settings, used by ``database.py`` and Alembic.

    ``DATABASE_URL`` is required unless the Cloud SQL variables ``DB_PASSWORD`` and
    ``CLOUD_SQL_CONNECTION`` are set (``DB_USER`` and ``DB_NAME`` have defaults).
    """

    model_config = SettingsConfigDict(
        env_file=ENV_FILE,
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
        # Keep explicitly empty environment values: they hide the .env value and are
        # then dropped as missing by _validate_all.
        env_ignore_empty=False,
        hide_input_in_errors=True,
    )

    # Cloud SQL socket connection, used only when DATABASE_URL is not set.
    db_user: str = "loan_app_user"
    db_password: Optional[str] = Field(default=None, repr=False)
    db_name: str = "loan_app_db"
    cloud_sql_connection: Optional[str] = None
    # Declared after the Cloud SQL fields so that its validator can see them.
    database_url: Optional[str] = Field(default=None, repr=False, validate_default=True)

    # Pool tuning. As before, numbers below the minimum are raised to it.
    db_pool_size: int = 5
    db_max_overflow: int = 2
    db_pool_timeout: int = 5
    db_pool_recycle: int = 1800
    db_command_timeout: int = 60
    db_connect_timeout: int = 30
    db_use_pgbouncer: bool = False

    @model_validator(mode="wrap")
    @classmethod
    def _validate_all(cls, data: Any, handler: Any) -> Any:
        """Drop empty values so they count as missing, and report every error in one ConfigError."""
        if isinstance(data, dict):
            data = {key: value for key, value in data.items() if not _is_blank(value)}
        try:
            return handler(data)
        except ValidationError as error:
            raise ConfigError(_problems_from(error)) from None

    @field_validator("database_url")
    @classmethod
    def _database_url_or_cloud_sql(
        cls, value: Optional[str], info: ValidationInfo
    ) -> Optional[str]:
        if value:
            return value
        missing = [
            name
            for name, field in (
                ("DB_PASSWORD", "db_password"),
                ("CLOUD_SQL_CONNECTION", "cloud_sql_connection"),
            )
            if not info.data.get(field)
        ]
        if missing:
            raise ValueError(
                "is not set. Set DATABASE_URL, or set "
                + " and ".join(missing)
                + " to connect through Cloud SQL."
            )
        return value

    @field_validator(
        "db_pool_size", "db_pool_timeout", "db_pool_recycle", "db_command_timeout",
        "db_connect_timeout",
    )
    @classmethod
    def _pool_value_at_least_one(cls, value: int) -> int:
        return max(1, value)

    @field_validator("db_max_overflow")
    @classmethod
    def _overflow_at_least_zero(cls, value: int) -> int:
        return max(0, value)

    @field_validator("db_use_pgbouncer", mode="before")
    @classmethod
    def _pgbouncer_only_when_true(cls, value: Any) -> Any:
        # As before, only "true" (in any case) turns PgBouncer mode on.
        return value.strip().lower() == "true" if isinstance(value, str) else value

    @property
    def sqlalchemy_url(self) -> str:
        """The asyncpg URL for SQLAlchemy, with ``sslmode=require`` rewritten to ``ssl=require``."""
        url = self.database_url or (
            f"postgresql+asyncpg://{self.db_user}:{self.db_password}@/{self.db_name}"
            f"?host=/cloudsql/{self.cloud_sql_connection}"
        )
        if "sslmode=" in url:
            url = url.replace("sslmode=require", "ssl=require")
        return url


class Settings(DatabaseSettings):
    """Every backend setting. ``create_app()`` (today ``main.py``) builds it first."""

    environment: Literal["development", "test", "production"] = "development"
    schema_managed_externally: bool = False

    # Authentication. SECRET_KEY is the old name from .env.example. It is read only to
    # explain the rename and is never used as a key.
    legacy_secret_key: Optional[str] = Field(
        default=None, validation_alias="SECRET_KEY", repr=False, exclude=True
    )
    jwt_secret_key: Optional[str] = Field(default=None, repr=False, validate_default=True)
    access_token_expire_minutes: int = Field(default=2880, ge=1)

    # Field encryption: comma-separated Fernet keys; the first encrypts, all decrypt.
    field_encryption_keys: Annotated[tuple[str, ...], NoDecode] = Field(
        default=(), repr=False, validate_default=True
    )

    # Local OCR. When TESSERACT_CMD is unset, PATH is searched for tesseract.
    tesseract_cmd: Optional[str] = None
    ocr_lang: str = "eng"
    ocr_timeout_seconds: int = Field(default=30, ge=1)
    ocr_max_pdf_pages: int = Field(default=3, ge=1)
    ocr_max_concurrency: int = Field(default=2, ge=1)
    # OCR.space key, read only until the external OCR client is removed in Phase 4.
    ocr_space_api_key: Optional[str] = Field(default=None, repr=False)

    # Uploads (5 MiB is today's limit) and KYC.
    max_upload_bytes: int = Field(default=5 * 1024 * 1024, ge=1)
    kyc_required_documents: Annotated[tuple[str, ...], NoDecode] = (
        "PAN",
        "AADHAAR",
        "BANK_STATEMENT",
    )
    kyc_name_match_threshold: float = Field(default=0.85, gt=0, le=1)

    # Drawn signatures. The allowed image size (width, height ranges) is fixed.
    SIGNATURE_WIDTH_PX: ClassVar[tuple[int, int]] = (200, 3000)
    SIGNATURE_HEIGHT_PX: ClassVar[tuple[int, int]] = (60, 1500)
    signature_max_bytes: int = Field(default=262144, ge=1)
    signature_min_ink_pixels: int = Field(default=300, ge=1)
    signature_max_ink_ratio: float = Field(default=0.6, gt=0, le=1)

    # Report QR links (valid 24 hours today), idempotency and EMI reminders.
    report_qr_ttl_minutes: int = Field(default=24 * 60, ge=1)
    idempotency_ttl_hours: int = Field(default=168, ge=1)
    idempotency_lock_seconds: int = Field(default=60, ge=1)
    reminder_window_days: int = Field(default=3, ge=0)

    # Agreement terms: 2% is the processing fee the agreement generator uses today.
    processing_fee_percent: float = Field(default=2.0, ge=0, le=100)

    # Lender details and time estimates. An unset value is returned as null.
    lender_name: Optional[str] = None
    lender_cin: Optional[str] = None
    lender_rbi_registration: Optional[str] = None
    lender_address: Optional[str] = None
    grievance_officer_name: Optional[str] = None
    grievance_officer_email: Optional[str] = None
    grievance_officer_phone: Optional[str] = None
    time_estimate_review: Optional[str] = None
    time_estimate_disbursement: Optional[str] = None

    # Four letters that prefix simulated UTRs.
    utr_bank_code: str = "SIML"

    # Payment providers. A provider without keys is NOT_CONFIGURED. RAZORPAY_SECRET is
    # the name the code read before, still accepted.
    razorpay_key_id: Optional[str] = Field(default=None, repr=False)
    razorpay_key_secret: Optional[str] = Field(
        default=None,
        repr=False,
        validation_alias=AliasChoices("RAZORPAY_KEY_SECRET", "RAZORPAY_SECRET"),
    )
    stripe_secret_key: Optional[str] = Field(default=None, repr=False)

    # Cloudinary storage for KYC uploads.
    cloudinary_cloud_name: Optional[str] = None
    cloudinary_api_key: Optional[str] = Field(default=None, repr=False)
    cloudinary_api_secret: Optional[str] = Field(default=None, repr=False)

    # ML prediction back-pressure. As before, numbers below the minimum are raised to it.
    prediction_max_concurrency: int = 2
    prediction_max_waiting: int = Field(default=4, ge=0, le=1024)
    prediction_execution_timeout_seconds: float = Field(default=15.0, gt=0, le=120)
    prediction_queue_timeout_seconds: float = 2.0

    # CORS (3.3): today's origins and origin regex unless configured.
    cors_origins: Annotated[tuple[str, ...], NoDecode] = DEFAULT_CORS_ORIGINS
    cors_origin_regex: str = DEFAULT_CORS_ORIGIN_REGEX

    @field_validator("environment", mode="before")
    @classmethod
    def _lowercase_environment(cls, value: Any) -> Any:
        return value.strip().lower() if isinstance(value, str) else value

    @field_validator("utr_bank_code", mode="before")
    @classmethod
    def _uppercase_bank_code(cls, value: Any) -> Any:
        return value.strip().upper() if isinstance(value, str) else value

    @field_validator(
        "field_encryption_keys", "kyc_required_documents", "cors_origins", mode="before"
    )
    @classmethod
    def _split_comma_separated(cls, value: Any) -> Any:
        return _split_csv(value)

    @field_validator("jwt_secret_key")
    @classmethod
    def _check_jwt_secret(cls, value: Optional[str], info: ValidationInfo) -> Optional[str]:
        if info.data.get("environment") == "test":
            return value
        if not value:
            if info.data.get("legacy_secret_key"):
                raise ValueError(
                    "is not set. SECRET_KEY is set, but the backend does not read it: "
                    "rename SECRET_KEY to JWT_SECRET_KEY and give it a random value of at "
                    f"least {JWT_SECRET_MIN_LENGTH} characters."
                )
            raise ValueError(
                f"is not set. Set it to a random value of at least {JWT_SECRET_MIN_LENGTH} "
                f"characters, for example the output of {_GENERATE_JWT_SECRET}."
            )
        if len(value) < JWT_SECRET_MIN_LENGTH:
            raise ValueError(f"must be at least {JWT_SECRET_MIN_LENGTH} characters long.")
        return value

    @field_validator("field_encryption_keys")
    @classmethod
    def _check_fernet_keys(
        cls, value: tuple[str, ...], info: ValidationInfo
    ) -> tuple[str, ...]:
        if info.data.get("environment") == "test":
            return value
        if not value:
            raise ValueError(
                "is not set. Set it to one or more comma-separated Fernet keys; generate "
                f"one with {_GENERATE_FERNET_KEY}."
            )
        invalid = []
        for position, key in enumerate(value, start=1):
            try:
                Fernet(key)
            except (TypeError, ValueError):
                invalid.append(str(position))
        if len(invalid) == 1:
            raise ValueError(
                f"key {invalid[0]} in the list is not a valid Fernet key "
                "(32 url-safe base64-encoded bytes)."
            )
        if invalid:
            raise ValueError(
                f"keys {', '.join(invalid)} in the list are not valid Fernet keys "
                "(32 url-safe base64-encoded bytes each)."
            )
        return value

    @field_validator("kyc_required_documents")
    @classmethod
    def _check_document_codes(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if not value:
            raise ValueError(
                "must list at least one document code, for example PAN,AADHAAR,BANK_STATEMENT."
            )
        return tuple(code.upper() for code in value)

    @field_validator("utr_bank_code")
    @classmethod
    def _check_bank_code(cls, value: str) -> str:
        if not re.fullmatch(r"[A-Z]{4}", value):
            raise ValueError("must be exactly four letters, for example SIML.")
        return value

    @field_validator("cors_origin_regex")
    @classmethod
    def _check_origin_regex(cls, value: str) -> str:
        try:
            re.compile(value)
        except re.error as error:
            raise ValueError(f"is not a valid regular expression ({error}).") from None
        return value

    @field_validator("prediction_max_concurrency")
    @classmethod
    def _prediction_concurrency_at_least_one(cls, value: int) -> int:
        return max(1, value)

    @field_validator("prediction_queue_timeout_seconds")
    @classmethod
    def _prediction_timeout_at_least_a_tenth(cls, value: float) -> float:
        return max(0.1, value)

    @property
    def razorpay_status(self) -> str:
        """``CONFIGURED`` when both Razorpay keys are set, else ``NOT_CONFIGURED``."""
        return CONFIGURED if self.razorpay_key_id and self.razorpay_key_secret else NOT_CONFIGURED

    @property
    def stripe_status(self) -> str:
        """``CONFIGURED`` when the Stripe secret key is set, else ``NOT_CONFIGURED``."""
        return CONFIGURED if self.stripe_secret_key else NOT_CONFIGURED


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Build, validate and cache every setting. Raises ``ConfigError``."""
    return Settings()


@lru_cache(maxsize=1)
def get_database_settings() -> DatabaseSettings:
    """Build, validate and cache the database settings only. Raises ``ConfigError``."""
    return DatabaseSettings()
