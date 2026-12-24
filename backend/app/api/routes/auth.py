import base64
import asyncio
import os
import time
import uuid
import smtplib
from email.message import EmailMessage
from datetime import timezone
from cryptography.hazmat.primitives.twofactor import InvalidToken
from cryptography.hazmat.primitives.twofactor.totp import TOTP
from cryptography.hazmat.primitives.hashes import SHA1
import jwt
from jwt import InvalidTokenError as JWTError
from sqlalchemy import update

from sqlalchemy.exc import IntegrityError
from app.services.audit import log_audit
from datetime import datetime
from datetime import timedelta
from fastapi import APIRouter
from fastapi import Depends
from fastapi import HTTPException
from fastapi import Request
from fastapi import status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from app.core import auth
from app import database
from app import models
from app import schemas


router = APIRouter()


def _mfa_ok(admin, otp, now):
    key = os.getenv(f"ADMIN_TOTP_{admin.id.hex.upper()}")
    if key is None:
        return auth._settings.environment != "production"
    if not otp or (admin.last_login and int(admin.last_login.timestamp()) // 30 >= int(now.timestamp()) // 30):
        return False
    try:
        return TOTP(base64.b32decode(key), 6, SHA1(), 30).verify(otp.encode(), now.timestamp()) is None
    except (ValueError, InvalidToken):
        return False


def generate_customer_id() -> str:
    """Generate a unique customer ID like LA20250001"""
    year = datetime.now().year
    random_num = str(datetime.now().timestamp())[-4:].replace('.', '')[:4]
    return f"LA{year}{random_num.zfill(4)}"


@router.post("/signup", response_model=schemas.UserResponse)
async def signup(user: schemas.UserCreate, request: Request, db: AsyncSession = Depends(database.get_db)):
    """Register a new user with complete profile data"""
    auth.limit_attempts(request, user.mobile_number)
    try:
        reserved_id = await auth.route_customer(db, mobile=user.mobile_number, signup=True, email=user.email)
        # Check if user exists
        match = models.User.mobile_number == user.mobile_number
        if user.email:
            match = match | (models.User.email == user.email)
        query = select(models.User.id).where(match).limit(1)
        result = await db.execute(query)
        existing_user = result.scalars().first()

        if existing_user:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="User with this mobile number or email already exists"
            )

        # Hash password and PIN
        hashed_password = await auth.credential_work(auth.get_password_hash, user.password)
        hashed_pin = await auth.credential_work(auth.get_password_hash, user.pin) if user.pin else None

        # Generate customer ID
        customer_id = generate_customer_id()

        # Create new user with all form data
        db_user = models.User(
            customer_id=customer_id,
            role="customer",
            mobile_number=user.mobile_number,
            email=user.email,
            password_hash=hashed_password,
            pin_hash=hashed_pin,
            security_hint=user.security_hint,
            # Personal Details
            title=user.title,
            first_name=user.first_name,
            middle_name=user.middle_name,
            last_name=user.last_name,
            date_of_birth=user.date_of_birth,
            gender=user.gender,
            nationality=user.nationality,
            # Address
            address_line1=user.address_line1,
            address_line2=user.address_line2,
            city=user.city,
            state=user.state,
            pincode=user.pincode,
            same_as_permanent=user.same_as_permanent,
            # KYC
            pan_number=user.pan_number.upper() if user.pan_number else None,
            aadhaar_last4=user.aadhaar_last4,
            aadhaar_consent=user.aadhaar_consent,
            kyc_skipped=user.kyc_skipped,
            kyc_verified=False,  # Will be verified separately
            # Consents
            terms_consent=user.terms_consent,
            privacy_consent=user.privacy_consent,
            data_consent=user.data_consent,
            remember_device=user.remember_device,
            enable_passkey=user.enable_passkey,
            final_consent=user.final_consent,
            has_signature=user.has_signature,
            signature_data=user.signature_data,
        )

        if reserved_id is not None:
            db_user.id = reserved_id
        db.add(db_user)
        await db.commit()
        await db.refresh(db_user)

        return db_user
    except HTTPException:
        raise
    except IntegrityError as exc:
        await db.rollback()
        if getattr(exc.orig, "sqlstate", None) != "23505":
            raise
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Registration conflicts with an existing account.",
        ) from None


@router.post("/login", response_model=schemas.LoginResponse)
async def login(
    user_credentials: schemas.UserLogin,
    request: Request,
    db: AsyncSession = Depends(database.get_db)
):
    """
    Login user with full credential verification - Returns JWT token
    Verifies: mobile_number, password, customer_id (optional), email (optional), pin (optional)
    Logs: device info, location, session tracking
    """
    from app.utils import device_utils

    auth.limit_attempts(request, user_credentials.mobile_number)
    expected_id = await auth.route_customer(db, mobile=user_credentials.mobile_number)
    query = select(models.User).where(models.User.mobile_number == user_credentials.mobile_number)
    if expected_id is not None:
        query = query.where(models.User.id == expected_id)
    result = await db.execute(query)
    user = result.scalars().first()

    if not user or not user.is_active or user.role != "customer":
        # Log failed login attempt (can't associate with user, so skip)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid credentials"
        )

    # Verify password
    if not await auth.credential_work(auth.verify_password, user_credentials.password, user.password_hash):
        # Log failed login
        await log_audit(
            db, user.id,
            models.AuditAction.LOGIN_FAILED,
            description="Failed login attempt - invalid password",
            request=request,
            actor_type="customer",
        )
        await db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid credentials"
        )

    # Verify customer_id if provided
    if user_credentials.customer_id:
        if user.customer_id != user_credentials.customer_id:
            await log_audit(
                db, user.id,
                models.AuditAction.LOGIN_FAILED,
                description="Failed login attempt - invalid Customer ID",
                request=request,
                actor_type="customer",
            )
            await db.commit()
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid Customer ID"
            )

    # Verify email if provided
    if user_credentials.email:
        if not user.email or user.email.lower() != user_credentials.email.lower():
            await log_audit(
                db, user.id,
                models.AuditAction.LOGIN_FAILED,
                description="Failed login attempt - invalid email",
                request=request,
                actor_type="customer",
            )
            await db.commit()
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid email address"
            )

    # Verify PIN (Mandatory if user has set a PIN)
    if user.pin_hash:
        if not user_credentials.pin:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="PIN is required"
            )
        if not await auth.credential_work(auth.verify_password, user_credentials.pin, user.pin_hash):
            await log_audit(
                db, user.id,
                models.AuditAction.LOGIN_FAILED,
                description="Failed login attempt - invalid PIN",
                request=request,
                actor_type="customer",
            )
            await db.commit()
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid PIN"
            )

    # ===== SUCCESS - Create Session and Log =====
    # Capture response fields before commit.
    identity = dict(user_id=str(user.id), customer_id=user.customer_id,
                    first_name=user.first_name, role=user.role)
    if not user.password_hash.startswith("$argon2id$") or (user.pin_hash and not user.pin_hash.startswith("$argon2id$")):
        old = auth.credential_stamp(user)
        await db.refresh(user, with_for_update=True)
        if old != auth.credential_stamp(user) or not user.is_active:
            raise HTTPException(401, "Sign in again")
        await auth.credential_work(auth.upgrade_credentials, user, user_credentials.password, user_credentials.pin)
    stamp = auth.credential_stamp(user)
    try:
        # Get device info
        user_agent = request.headers.get("User-Agent", "")
        ip = device_utils.get_client_ip(request)
        device_info = device_utils.parse_user_agent(user_agent)
        device_hash = device_utils.generate_device_hash(user_agent, ip)
        location = device_utils.get_location_from_ip(ip)

        # Check if new device or location
        is_new_device = await device_utils.check_new_device(db, user.id, device_hash)
        is_new_location = await device_utils.check_new_location(db, user.id, location.get("city"))

        # Create session record
        session_id = uuid.uuid4()
        token_hash = device_utils.hash_ip(str(session_id))

        new_session = models.UserSession(
            id=session_id,
            user_id=user.id,
            device_type=device_info.get("device_type"),
            browser=device_info.get("browser"),
            os=device_info.get("os"),
            device_hash=device_hash,
            ip_hash=device_utils.hash_ip(ip),
            location_city=location.get("city"),
            location_country=location.get("country"),
            is_new_device=is_new_device,
            is_new_location=is_new_location,
            token_hash=token_hash
        )
        db.add(new_session)
        await db.flush()

        # Log successful login
        await log_audit(
            db, user.id,
            models.AuditAction.LOGIN_SUCCESS,
            description="User logged in successfully",
            request=request,
            session_id=session_id,
            actor_type="customer",
        )
        await db.commit()
    except Exception:
        await db.rollback()
        raise HTTPException(503, "Unable to establish session") from None

    # Generate token
    access_token_expires = timedelta(minutes=auth.ACCESS_TOKEN_EXPIRE_MINUTES)
    access_token = auth.create_access_token(
        data={"sid": str(session_id), "cv": stamp, "user_id": identity["user_id"], "role": identity["role"]},
        expires_delta=access_token_expires
    )

    return {
        "message": "Login successful",
        **identity,
        "access_token": access_token,
        "token_type": "bearer"
    }


@router.post("/admin/login", response_model=schemas.LoginResponse)
async def admin_login(
    credentials: schemas.AdminLogin,
    request: Request,
    db: AsyncSession = Depends(database.get_db)
):
    auth.limit_attempts(request, credentials.admin_id)
    query = select(models.AdminUser).where(models.AdminUser.admin_id == credentials.admin_id.strip())
    admin = (await db.execute(query)).scalars().first()
    valid = (admin and admin.is_active and admin.email == credentials.email and admin.pin_hash
             and auth.staff_role(admin) in auth.ROLE_PERMISSIONS
             and await auth.credential_work(auth.verify_password, credentials.password, admin.password_hash)
             and await auth.credential_work(auth.verify_password, credentials.pin, admin.pin_hash))
    if valid:
        old = auth.credential_stamp(admin)
        await db.refresh(admin, with_for_update=True)
        now = datetime.now(timezone.utc)
        valid = admin.is_active and old == auth.credential_stamp(admin) and admin.email == credentials.email
        if valid and not credentials.otp and os.getenv(f"ADMIN_TOTP_{admin.id.hex.upper()}"):
            raise HTTPException(401, "Authenticator code required")
        valid = valid and _mfa_ok(admin, credentials.otp, now)
    if not valid:
        if admin:
            await log_audit(db, admin.id, models.AuditAction.LOGIN_FAILED, request=request, actor_type="admin")
            await db.commit()
        raise HTTPException(401, "Invalid credentials")
    await auth.credential_work(auth.upgrade_credentials, admin, credentials.password, credentials.pin)
    admin.last_login = now
    await db.flush()
    await log_audit(db, admin.id, models.AuditAction.LOGIN_SUCCESS, request=request, actor_type="admin")
    stamp = auth.credential_stamp(admin)
    await db.commit()

    # Generate token with special admin type
    access_token_expires = timedelta(minutes=auth.ADMIN_TOKEN_EXPIRE_MINUTES)
    access_token = auth.create_access_token(
        data={
            "cv": stamp,
            "user_id": str(admin.id),
            "role": "bank_officer",
            "user_type": "admin", # Distinguish from customers
            "admin_id": str(admin.id)
        },
        expires_delta=access_token_expires
    )

    return {
        "message": "Admin login successful",
        "user_id": str(admin.id),
        "customer_id": admin.admin_id, # Return admin_id as customer_id for frontend compatibility
        "first_name": admin.first_name,
        "role": "bank_officer",
        "access_token": access_token,
        "token_type": "bearer"
    }

@router.post("/logout")
async def logout(user=Depends(auth.get_current_user), db=Depends(database.get_db)):
    await db.execute(update(models.UserSession).where(
        models.UserSession.id == user._session_id, models.UserSession.user_id == user.id
    ).values(is_active=False, ended_at=datetime.now(timezone.utc)))
    await log_audit(db, user.id, models.AuditAction.LOGOUT, actor_type="customer", session_id=user._session_id)
    await db.commit()
    return {"message": "Signed out"}


@router.post("/admin/logout")
async def staff_logout(admin=Depends(auth.authenticated_staff), db=Depends(database.get_db)):
    # Advance the session marker, preserving the TOTP replay guard.
    admin.last_login = datetime.now(timezone.utc)
    await log_audit(db, admin.id, models.AuditAction.LOGOUT, actor_type="admin")
    await db.commit()
    return {"message": "Signed out"}


def issue_reset_token(account):
    """Trusted recovery service only, after independent identity verification."""
    return jwt.encode({"type": "reset", "uid": str(account.id), "cv": auth.credential_stamp(account),
                       "staff": isinstance(account, models.AdminUser),
                       "exp": int(time.time()) + 600, "jti": uuid.uuid4().hex},
                      auth.SECRET_KEY, algorithm=auth.ALGORITHM)

@router.post("/auth/forgot-password")
async def forgot_password(body: schemas.PasswordRecoveryRequest, request: Request,
                          db=Depends(database.get_db)):
    """Send a short-lived recovery link without disclosing account existence."""
    account = await db.scalar(select(models.User).where(models.User.email.ilike(body.email)))
    if account and account.is_active:
        token = issue_reset_token(account)
        base = os.getenv("CUSTOMER_PORTAL_URL", "http://127.0.0.1:8080").rstrip("/")
        message = EmailMessage()
        message["Subject"] = "Loan Advisor password recovery"
        message["From"] = os.getenv("SMTP_FROM", "")
        message["To"] = account.email
        message.set_content(f"Use this link within 10 minutes to reset your password:\n{base}/reset-password?token={token}\n\nIf you did not request this, ignore this email.")
        host = os.getenv("SMTP_HOST")
        user = os.getenv("SMTP_USER")
        password = os.getenv("SMTP_PASSWORD")
        if host and message["From"]:
            def deliver():
                with smtplib.SMTP_SSL(host, int(os.getenv("SMTP_PORT", "465")), timeout=10) as smtp:
                    if user and password:
                        smtp.login(user, password)
                    smtp.send_message(message)
            try:
                await asyncio.to_thread(deliver)
            except (OSError, smtplib.SMTPException):
                pass
    return {"message": "If an active account matches, recovery instructions have been sent."}


@router.post("/auth/reset-password")
async def reset_password(body: schemas.ResetPassword, request: Request, db=Depends(database.get_db)):
    auth.limit_attempts(request, "reset-" + body.token[-32:])
    try:
        claims = jwt.decode(body.token, auth.SECRET_KEY, algorithms=[auth.ALGORITHM],
                            options={"require": ["exp"]})
        if claims["type"] != "reset" or type(claims["staff"]) is not bool:
            raise ValueError
        uid = uuid.UUID(claims["uid"])
    except (JWTError, ValueError, KeyError, TypeError):
        raise HTTPException(401, "Invalid recovery link") from None
    if not claims["staff"]:
        await auth.route_customer(db, uid)
    account = await db.get(models.AdminUser if claims["staff"] else models.User, uid,
                           with_for_update=True, populate_existing=True)
    if not account or not account.is_active:
        raise HTTPException(401, "Invalid recovery link")
    auth._validate_stamp(account, claims)
    account.password_hash = await auth.credential_work(auth.get_password_hash, body.new_password)
    await log_audit(db, uid, models.AuditAction.PASSWORD_CHANGED, description="Verified password recovery",
                    actor_type="admin" if claims["staff"] else "customer", request=request)
    await db.commit()
    return {"message": "Password changed. Sign in again."}
