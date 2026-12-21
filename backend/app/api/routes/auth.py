import logging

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


def generate_customer_id() -> str:
    """Generate a unique customer ID like LA20250001"""
    year = datetime.now().year
    random_num = str(datetime.now().timestamp())[-4:].replace('.', '')[:4]
    return f"LA{year}{random_num.zfill(4)}"


@router.post("/signup", response_model=schemas.UserResponse)
async def signup(user: schemas.UserCreate, db: AsyncSession = Depends(database.get_db)):
    """Register a new user with complete profile data"""
    try:
        reserved_id = await auth.route_customer(db, mobile=user.mobile_number, signup=True, email=user.email)
        # Check if user exists
        query = select(models.User).where(
            (models.User.mobile_number == user.mobile_number) |
            (models.User.email == user.email)
        )
        result = await db.execute(query)
        existing_user = result.scalars().first()

        if existing_user:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="User with this mobile number or email already exists"
            )

        # Hash password and PIN
        hashed_password = auth.get_password_hash(user.password)
        hashed_pin = auth.get_password_hash(user.pin) if user.pin else None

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
    if not auth.verify_password(user_credentials.password, user.password_hash):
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
        if not auth.verify_password(user_credentials.pin, user.pin_hash):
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
    # Rollback expires ORM attributes even when expire_on_commit is disabled.
    identity = dict(user_id=str(user.id), customer_id=user.customer_id,
                    first_name=user.first_name, role=user.role)
    mobile = user.mobile_number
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
        import uuid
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
    except Exception as audit_error:
        logging.getLogger(__name__).warning("Login audit failed: %s", type(audit_error).__name__)
        # Don't crash login for auditing errors
        await db.rollback()
        session_id = None

    # Generate token
    access_token_expires = timedelta(minutes=auth.ACCESS_TOKEN_EXPIRE_MINUTES)
    access_token = auth.create_access_token(
        data={"sub": mobile, "user_id": identity["user_id"], "role": identity["role"]},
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
    db: AsyncSession = Depends(database.get_db)
):
    """
    Admin Login - Authenticates against SEPARATE admin_users table
    """
    # Find admin user by admin_id
    query = select(models.AdminUser).where(models.AdminUser.admin_id == credentials.admin_id.strip())
    result = await db.execute(query)
    admin = result.scalars().first()

    if not admin:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid Admin ID"
        )

    # Verify Email matches
    if admin.email != credentials.email:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Email does not match Admin ID record"
        )

    if not admin.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin account is inactive"
        )

    # Verify password
    if not auth.verify_password(credentials.password, admin.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid password"
        )

    # Verify PIN (Compulsory)
    if not admin.pin_hash:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Account setup incomplete: PIN not set"
        )

    if not auth.verify_password(credentials.pin, admin.pin_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid PIN"
        )

    # Update last login
    admin.last_login = datetime.now()
    await db.commit()

    # Generate token with special admin type
    access_token_expires = timedelta(minutes=auth.ADMIN_TOKEN_EXPIRE_MINUTES)
    access_token = auth.create_access_token(
        data={
            "sub": admin.email,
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
