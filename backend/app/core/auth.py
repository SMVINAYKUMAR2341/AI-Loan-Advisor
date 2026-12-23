"""Credential verification, revocable access tokens and authorization dependencies."""
from collections import OrderedDict
import hashlib
import hmac
import os
import time
import uuid
from datetime import timezone
from functools import partial
import anyio
import bcrypt
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError, InvalidHashError
from fastapi import Request
from datetime import datetime, timedelta
from typing import Optional, List

from passlib.context import CryptContext
import jwt
from jwt import InvalidTokenError as JWTError
from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from app.database import get_db
from app.core.customer_routing import RoutingUnavailable, route_customer
from app.core.settings import get_settings


# =============================================================================
# CONFIGURATION
# =============================================================================

# JWT settings. Outside ENVIRONMENT=test, Settings refuses to load without a
# JWT_SECRET_KEY of at least 32 characters; there is no default secret.
_settings = get_settings()
SECRET_KEY = _settings.jwt_secret_key or uuid.uuid4().hex + uuid.uuid4().hex
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = _settings.access_token_expire_minutes  # 2880 (48 hours) for customers
ADMIN_TOKEN_EXPIRE_MINUTES = 60

_hasher = PasswordHasher(memory_cost=65536, time_cost=3, parallelism=2)
_legacy = CryptContext(schemes=["pbkdf2_sha256"])
_hash_slots = anyio.CapacityLimiter(1 if os.getenv("LOAN_SMALL_INSTANCE") == "1" else 4)


async def credential_work(fn, *args):
    return await anyio.to_thread.run_sync(partial(fn, *args), limiter=_hash_slots)


# OAuth2 scheme for token extraction from headers
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="login")

# The `user_type` claim tells the two token roles apart: /admin/login sets
# "admin", customer tokens carry no user_type (or "customer").
ADMIN_TOKEN_TYPE = "admin"
CUSTOMER_TOKEN_TYPES = (None, "customer")


_attempts = OrderedDict()


def limit_attempts(request, identity):
    now = time.monotonic()
    for key, limit in ((("ip", request.client.host if request and request.client else "unknown"), 60),
                       (("account", hashlib.sha256(identity.strip().casefold().encode()).digest()), 10)):
        start, count = _attempts.pop(key, (now, 0))
        if now - start >= 60:
            start, count = now, 0
        _attempts[key] = (start, count + 1)
        if len(_attempts) > 20000:
            _attempts.popitem(last=False)
        if count >= limit:
            raise HTTPException(429, "Too many attempts", headers={"Retry-After": "60"})


def _wrong_role(detail: str) -> HTTPException:
    """403 FORBIDDEN_ROLE for a valid token used on an endpoint of the other role."""
    exc = HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=detail)
    exc.error_code = "FORBIDDEN_ROLE"  # returned by the HTTPException handler in main.py
    return exc


# =============================================================================
# PASSWORD UTILITIES
# =============================================================================

def verify_password(plain_password: str, hashed_password: str) -> bool:
    if not plain_password or not hashed_password:
        return False
    try:
        if hashed_password.startswith("$argon2id$"):
            return _hasher.verify(hashed_password, plain_password)
        raw = plain_password.encode("utf-8")
        if hashed_password.startswith(("$2a$", "$2b$", "$2y$")):
            return bcrypt.checkpw(raw[:72], hashed_password.encode("ascii"))
        # Old PBKDF2 writers discarded incomplete UTF-8 characters.
        return _legacy.verify(raw[:72].decode("utf-8", "ignore"), hashed_password)
    except (ValueError, TypeError, VerificationError, InvalidHashError):
        return False


def get_password_hash(password: str) -> str:
    if not password:
        raise ValueError("Empty credential")
    return _hasher.hash(password)


def upgrade_credentials(account, password, pin):
    # A legacy prefix cannot establish the discarded suffix. Never silently
    # bind the account to an arbitrary suffix from a login attempt.
    for field, value in (("password_hash", password), ("pin_hash", pin)):
        stored = getattr(account, field)
        if stored and value and not stored.startswith("$argon2id$") and len(value.encode()) < 69:
            setattr(account, field, get_password_hash(value))


def credential_stamp(account):
    fields = [str(account.id), account.password_hash, account.pin_hash or ""]
    if hasattr(account, "designation"):
        fields.extend([staff_role(account), str(account.last_login.astimezone(timezone.utc)
                       if account.last_login else ""), os.getenv(f"ADMIN_TOTP_{account.id.hex.upper()}", "")])
    return hmac.new(SECRET_KEY.encode(), "\0".join(fields).encode(), hashlib.sha256).hexdigest()


def _validate_stamp(account, payload):
    stamp = payload.get("cv")
    if not isinstance(stamp, str) or not hmac.compare_digest(stamp, credential_stamp(account)):
        raise HTTPException(401, "Sign in again")


# =============================================================================
# JWT TOKEN UTILITIES
# =============================================================================

def create_access_token(data: dict, expires_delta: Optional[timedelta] = None) -> str:
    """
    Create a JWT access token.
    
    Args:
        data: Payload data (should include user_id and role)
        expires_delta: Optional custom expiration time
    
    Returns:
        Encoded JWT token string
    """
    to_encode = data.copy()
    
    if expires_delta is not None:
        expire = datetime.utcnow() + expires_delta
    else:
        expire = datetime.utcnow() + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    
    to_encode.update({
        "exp": expire,
        "iat": datetime.utcnow(),
        "type": "access", "jti": uuid.uuid4().hex
    })
    
    encoded_jwt = jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)
    return encoded_jwt


def verify_token(token: str) -> Optional[dict]:
    """
    Verify and decode a JWT token.
    
    Returns:
        Decoded payload if valid, None if invalid
    """
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        now = time.time()
        if (payload.get("type") != "access" or type(payload.get("exp")) is not int
                or type(payload.get("iat")) is not int or not payload["iat"] <= now < payload["exp"]):
            return None
        return payload
    except (JWTError, TypeError, ValueError):
        return None


# =============================================================================
# DEPENDENCY INJECTION - AUTHENTICATION
# =============================================================================

async def get_current_user(
    token: str = Depends(oauth2_scheme),
    db: AsyncSession = Depends(get_db)
):
    """
    FastAPI dependency to get the current authenticated customer.
    
    Raises:
        HTTPException 401 if token is invalid or user not found
        HTTPException 403 FORBIDDEN_ROLE for an admin token
    """
    from app import models  # Import here to avoid circular imports
    
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    
    # Verify token
    payload = verify_token(token)
    if payload is None:
        raise credentials_exception
    
    # Admin tokens are never accepted as customer logins.
    if payload.get("user_type") not in CUSTOMER_TOKEN_TYPES:
        raise _wrong_role("This endpoint requires a customer login")
    
    user_id: str = payload.get("user_id")
    if not isinstance(user_id, str):
        raise credentials_exception
    
    # Fetch user from database
    try:
        from uuid import UUID as PyUUID
        uuid_obj = PyUUID(user_id)
        await route_customer(db, uuid_obj)
        session_id = PyUUID(str(payload.get("sid")))
        query = select(models.User).join(models.UserSession).where(
            models.User.id == uuid_obj, models.UserSession.id == session_id,
            models.UserSession.is_active.is_(True))
        result = await db.execute(query)
        user = result.scalars().first()
        
        if user is None or user.role != "customer":
            raise credentials_exception
        
        if not user.is_active:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="User account is deactivated"
            )
        
        _validate_stamp(user, payload)
        user._auth_iat = payload["iat"]
        user._session_id = session_id
        return user
        
    except ValueError:
        raise credentials_exception


async def get_current_active_user(current_user = Depends(get_current_user)):
    """
    Ensure the current user is active.
    """
    if not current_user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Inactive user"
        )
    return current_user


# =============================================================================
# ROLE-BASED ACCESS CONTROL
# =============================================================================

def require_role(allowed_roles: List[str]):
    """
    Factory function to create a role-checking dependency.
    
    Checks `users.role` of a customer token. Admin-only endpoints use
    `get_current_admin` or `require_admin()` instead, never a users role.
    
    Usage:
        @app.get("/customer-only")
        async def customer_endpoint(user = Depends(require_role(["customer"]))):
            ...
    
    Args:
        allowed_roles: List of role names that can access the endpoint
    
    Returns:
        Dependency function that checks user role
    """
    async def role_checker(current_user = Depends(get_current_user)):
        if current_user.role not in allowed_roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Access denied. Required role: {', '.join(allowed_roles)}"
            )
        return current_user
    
    return role_checker


# Role shortcuts for common use cases. Officers are admin_users rows, so there is
# no users-table officer shortcut; use get_current_admin for admin endpoints.
require_customer = require_role(["customer"])


# =============================================================================
# OPTIONAL: Token for non-protected endpoints
# =============================================================================

async def get_optional_user(
    token: Optional[str] = Depends(OAuth2PasswordBearer(tokenUrl="login", auto_error=False)),
    db: AsyncSession = Depends(get_db)
):
    """
    Get current user if authenticated, None otherwise.
    Useful for endpoints that work for both authenticated and anonymous users.
    """
    if token is None:
        return None
    
    try:
        return await get_current_user(token, db)
    except RoutingUnavailable:
        raise
    except HTTPException:
        return None


# =============================================================================
# ADMIN AUTHENTICATION (Separate from customers)
# =============================================================================

async def authenticated_staff(
    token: str = Depends(oauth2_scheme),
    db: AsyncSession = Depends(get_db)
):
    """
    FastAPI dependency to get the current authenticated ADMIN user.
    Accepts only tokens issued by /admin/login (user_type "admin") and
    resolves them to an active admin_users row; there is no fallback to the
    customer users table.
    
    Raises:
        HTTPException 401 if token is invalid or admin not found
        HTTPException 403 FORBIDDEN_ROLE for a customer token
    """
    from app import models
    from uuid import UUID as PyUUID
    
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate admin credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    
    # Verify token
    payload = verify_token(token)
    if payload is None:
        raise credentials_exception
    
    user_type = payload.get("user_type")
    if user_type in CUSTOMER_TOKEN_TYPES:
        raise _wrong_role("This endpoint requires an admin login")
    if user_type != ADMIN_TOKEN_TYPE:
        raise credentials_exception
    
    user_id = payload.get("user_id") or payload.get("admin_id")
    if user_id is None:
        raise credentials_exception
    
    try:
        uuid_obj = PyUUID(str(user_id))
    except ValueError:
        raise credentials_exception
    
    query = select(models.AdminUser).where(models.AdminUser.id == uuid_obj)
    result = await db.execute(query)
    admin = result.scalars().first()
    
    if admin is None or not admin.is_active:
        raise credentials_exception
    
    _validate_stamp(admin, payload)
    if staff_role(admin) not in ROLE_PERMISSIONS:
        raise _wrong_role("No staff permissions")
    admin._auth_iat = payload["iat"]
    return admin


ROLE_PERMISSIONS = {
    "SUPPORT_AGENT": {"tickets.manage"},
    "LOAN_OFFICER": {"loans.read", "loans.decide", "kyc.review", "reports.read",
                     "agreements.sign", "notifications.send"},
    "FINANCE_OFFICER": {"finance.read", "finance.disburse", "finance.repay", "finance.reconcile"},
    "AUDITOR": {"audit.read", "audit.verify"},
    "SUPER_ADMIN": {"staff.manage", "system.configure", "tickets.assign"},
}
_FLAGS = {"loans.decide": "can_approve_loans", "kyc.review": "can_verify_kyc",
          "finance.disburse": "can_disburse", "notifications.send": "can_send_notifications"}


def staff_role(admin):
    role = (getattr(admin, "designation", "") or "").strip().upper().replace(" ", "_")
    return "LOAN_OFFICER" if role in ("BANK_OFFICER", "SENIOR_BANK_OFFICER") else role


def has_permission(admin, permission):
    flag = _FLAGS.get(permission)
    return bool(getattr(admin, "is_active", False)
                and permission in ROLE_PERMISSIONS.get(staff_role(admin), ())
                and (not flag or getattr(admin, flag, False)))


def require_owner(user, owner_id):
    if not owner_id or str(user.id) != str(owner_id) or getattr(user, "role", None) != "customer":
        raise _wrong_role("Owner required")
    return user


def require_assigned(admin, assignee_id):
    if (not assignee_id or str(admin.id) != str(assignee_id) or not admin.is_active
            or staff_role(admin) not in ROLE_PERMISSIONS):
        raise _wrong_role("Assignment required")
    return admin


def check_fresh(principal, max_age_seconds=600):
    if not 0 <= time.time() - getattr(principal, "_auth_iat", 0) <= max_age_seconds:
        raise HTTPException(401, "Sign in again to continue")
    return principal


async def require_fresh_auth(user=Depends(get_current_user)):
    return check_fresh(user)


def require_permission(permission: str, fresh: bool = False):
    async def authorize(admin=Depends(authenticated_staff)):
        if not has_permission(admin, permission):
            raise _wrong_role("Insufficient permissions")
        return check_fresh(admin) if fresh else admin
    return authorize


# Compatibility for unconverted endpoints. New handlers must explicitly opt in.
_LEGACY = {
    **dict.fromkeys(("get_application_full_details", "get_application_timeline_admin",
                     "get_application_by_tracking_id", "get_admin_dashboard_stats",
                     "get_all_applications", "get_application_details", "staff_view",
                     "request_documents"), "loans.read"),
    **dict.fromkeys(("verify_document", "verify_document_admin", "view_document_admin",
                     "get_all_documents", "validate_document_with_external_ocr"), "kyc.review"),
    **dict.fromkeys(("get_all_disbursements", "get_disbursement_check", "get_admin_bank_details",
                     "get_all_repayments", "get_emi_schedule"), "finance.read"),
    **dict.fromkeys(("get_admin_reports", "admin_download_report"), "reports.read"),
    **dict.fromkeys(("send_notification_to_customer", "get_all_notifications",
                     "send_bulk_emi_reminders", "get_notification_templates",
                     "get_notification_template"), "notifications.send"),
    "initiate_payment": "finance.repay",
    "update_notification_template": "system.configure",
    "create_admin_bank_details": "system.configure",
    "update_admin_bank_details": "system.configure",
    "process_disbursement": "finance.disburse",
    "update_application_decision": "loans.decide",
}


async def get_current_admin(token: str = Depends(oauth2_scheme), db: AsyncSession = Depends(get_db),
                            request: Request = None):
    admin = await authenticated_staff(token, db)
    name = getattr(request.scope.get("endpoint"), "__name__", "") if request else ""
    permission = _LEGACY.get(name)
    if not permission or not has_permission(admin, permission):
        raise _wrong_role("Explicit staff permission required")
    return check_fresh(admin) if request.method != "GET" else admin


def require_admin():
    return get_current_admin


get_current_review_officer = require_permission("loans.decide", fresh=True)

async def staff_self_write(request: Request, admin=Depends(authenticated_staff), db=Depends(get_db)):
    check_fresh(admin)
    limit_attempts(request, str(admin.id))
    stamp = credential_stamp(admin)
    await db.refresh(admin, with_for_update=True)
    if not admin.is_active or stamp != credential_stamp(admin):
        raise HTTPException(401, "Sign in again")
    return admin
