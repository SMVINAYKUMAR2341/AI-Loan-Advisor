from app.services.audit import log_audit
from fastapi import APIRouter
from fastapi import Depends
from fastapi import HTTPException
from fastapi import Request
from fastapi import status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from typing import Optional
from app.core import auth
from app import database
from app import models
from app import schemas


router = APIRouter()


@router.get("/user/me", response_model=schemas.UserResponse)
async def read_users_me(current_user: models.User = Depends(auth.get_current_user)):
    """Return only the authenticated customer's public profile fields."""
    if current_user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not logged in"
        )
    return current_user


@router.get("/user/{user_id}", response_model=schemas.UserResponse)
async def get_user(user_id: str, current_user: models.User = Depends(auth.get_current_user)):
    """Get user profile by ID"""
    from uuid import UUID as PyUUID
    try:
        uuid_obj = PyUUID(user_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid user ID format")

    if current_user.id != uuid_obj:
        raise HTTPException(status_code=404, detail="User not found")
    return current_user


@router.put("/user/password")
async def change_password(
    request: schemas.PasswordChangeRequest,
    current_user: models.User = Depends(auth.get_current_user),
    db: AsyncSession = Depends(database.get_db)
):
    """Change user password"""

    # Verify current password
    if not await auth.credential_work(auth.verify_password, request.current_password, current_user.password_hash):
        raise HTTPException(status_code=400, detail="Current password is incorrect")

    # Update password
    current_user.password_hash = await auth.credential_work(auth.get_password_hash, request.new_password)

    # Log audit
    await log_audit(
        db, current_user.id,
        models.AuditAction.PASSWORD_CHANGED,
        description="Password changed successfully",
        actor_type="customer",
    )

    await db.commit()

    return {"message": "Password changed successfully"}


@router.put("/user/profile", response_model=schemas.UserResponse)
async def update_profile(
    request: schemas.ProfileUpdateRequest,
    current_user: models.User = Depends(auth.get_current_user),
    db: AsyncSession = Depends(database.get_db)
):
    """Update user profile"""

    # Update fields if provided
    if request.first_name is not None:
        current_user.first_name = request.first_name
    if request.last_name is not None:
        current_user.last_name = request.last_name
    if request.email is not None:
        current_user.email = request.email
    if request.address_line1 is not None:
        current_user.address_line1 = request.address_line1
    if request.address_line2 is not None:
        current_user.address_line2 = request.address_line2
    if request.city is not None:
        current_user.city = request.city
    if request.state is not None:
        current_user.state = request.state
    if request.pincode is not None:
        current_user.pincode = request.pincode

    # Log audit
    await log_audit(
        db, current_user.id,
        models.AuditAction.PROFILE_UPDATED,
        description="Profile updated",
        actor_type="customer",
    )

    await db.commit()
    await db.refresh(current_user)

    return current_user


@router.put("/user/pin")
async def change_pin(
    request: Request,
    pin_data: schemas.PinChange,
    current_user: models.User = Depends(auth.get_current_user),
    db: AsyncSession = Depends(database.get_db)
):
    """Change user PIN - requires current PIN verification"""
    # Verify current PIN
    if not current_user.pin_hash:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No PIN set for this account"
        )

    if not await auth.credential_work(auth.verify_password, pin_data.current_pin, current_user.pin_hash):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Current PIN is incorrect"
        )

    # Hash new PIN
    new_hash = await auth.credential_work(auth.get_password_hash, pin_data.new_pin)
    current_user.pin_hash = new_hash

    # Log the action
    await log_audit(
        db, current_user.id,
        models.AuditAction.PASSWORD_CHANGED,  # We'll use same action for PIN change
        description="PIN changed successfully",
        request=request,
        actor_type="customer",
    )

    await db.commit()

    return {"message": "PIN changed successfully"}
