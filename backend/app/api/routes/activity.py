from app.services.audit import log_audit
from datetime import datetime
from fastapi import APIRouter
from fastapi import Depends
from fastapi import HTTPException
from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy.sql import func, true
from typing import Optional
from app.core import auth
from app import database
from app import models
import logging


router = APIRouter()


def _customer_audit_events(user_id, category: str = None):
    """The customer's own events in docs.audit_events, newest first."""
    query = select(models.AuditEvent).where(
        models.AuditEvent.actor_type == "customer",
        models.AuditEvent.actor_id == user_id,
    )
    if category is not None:
        query = query.where(models.AuditEvent.category == category)
    return query.order_by(models.AuditEvent.occurred_at.desc(), models.AuditEvent.seq.desc())


def _audit_metadata(event):
    """The caller's metadata of an audit event (audit_logs.extra_data before the move)."""
    return (event.payload or {}).get("metadata")


@router.get("/activity", response_model=dict)
async def get_all_activity(
    current_user: models.User = Depends(auth.get_current_user),
    db: AsyncSession = Depends(database.get_db)
):
    """Get all activity logs for the current user"""
    query = _customer_audit_events(current_user.id).limit(50)

    result = await db.execute(query)
    events = result.scalars().all()

    return {
        "events": [
            {
                "id": str(e.id),
                "action": e.action,
                "category": e.category or "PROFILE",
                "severity": e.severity or "INFO",
                "description": e.description or e.action.replace("_", " ").title(),
                "timestamp": e.occurred_at.isoformat() if e.occurred_at else None,
                "device": f"{e.browser or 'Unknown'} - {e.os or 'Unknown'}",
                "location": f"{e.location_city or 'Unknown'}, {e.location_country or 'Unknown'}"
            }
            for e in events
        ],
        "total_events": len(events)
    }


@router.get("/activity/dashboard")
async def get_activity_dashboard(
    current_user: models.User = Depends(auth.get_current_user),
    db: AsyncSession = Depends(database.get_db)
):
    """
    Get activity dashboard with categorized recent events.
    Shows overview of all activity categories.
    """
    try:
        categories = [
            models.EventCategory.SECURITY,
            models.EventCategory.LOAN,
            models.EventCategory.KYC,
            models.EventCategory.PAYMENT,
            models.EventCategory.PROFILE
        ]

        dashboard = {category.lower(): {"total": 0, "recent": []} for category in categories}
        event = models.AuditEvent
        scope = (event.actor_type == "customer", event.actor_id == current_user.id)
        newest = (event.occurred_at.desc(), event.seq.desc())
        ranked = select(
            event.category, event.action, event.description, event.severity, event.occurred_at,
            func.count().over(partition_by=event.category).label("total"),
            func.row_number().over(partition_by=event.category, order_by=newest).label("position"),
        ).where(*scope, event.category.in_(categories)).subquery()
        recent = select(ranked).where(ranked.c.position <= 5).order_by(
            ranked.c.category, ranked.c.position
        )
        for row in await db.execute(recent):
            bucket = dashboard[row.category.lower()]
            bucket["total"] = row.total
            bucket["recent"].append({
                "action": row.action,
                "description": row.description,
                "severity": row.severity,
                "timestamp": row.occurred_at.isoformat(),
            })

        # Anchor on the count so sessions survive a missing login event.
        session = models.UserSession
        sessions = select(func.count().label("active")).where(
            session.user_id == current_user.id, session.is_active.is_(True)
        ).subquery()
        login = select(event.occurred_at, event.location_city, event.location_country).where(
            *scope, event.action == models.AuditAction.LOGIN_SUCCESS
        ).order_by(*newest).limit(1).subquery()
        summary = select(sessions, login).select_from(sessions.outerjoin(login, true()))
        last_login = (await db.execute(summary)).one()

        return {
            "user_id": str(current_user.id),
            "last_login": last_login.occurred_at.isoformat() if last_login.occurred_at else None,
            "last_login_location": f"{last_login.location_city}, {last_login.location_country}" if last_login.occurred_at else None,
            "active_sessions": last_login.active,
            "categories": dashboard
        }
    except Exception as e:
        logging.getLogger(__name__).warning("Activity dashboard unavailable: %s", type(e).__name__)
        return {
            "user_id": str(current_user.id) if current_user else None,
            "last_login": None,
            "last_login_location": None,
            "active_sessions": 0,
            "categories": {}
        }


@router.get("/activity/{category}", response_model=dict)
async def get_activity_by_category(
    category: str,
    current_user: models.User = Depends(auth.get_current_user),
    db: AsyncSession = Depends(database.get_db)
):
    """Get activity logs filtered by category"""
    # Map frontend categories to backend enums if needed
    category_map = {
        "loans": "LOAN",
        "security": "SECURITY",
        "kyc": "KYC",
        "payments": "PAYMENT",
        "profile": "PROFILE"
    }

    db_category = category_map.get(category.lower(), category.upper())

    query = _customer_audit_events(current_user.id, db_category).limit(50)

    result = await db.execute(query)
    events = result.scalars().all()

    return {
        "events": [
            {
                "id": str(e.id),
                "action": e.action,
                "category": e.category or "PROFILE",
                "severity": e.severity or "INFO",
                "description": e.description or e.action.replace("_", " ").title(),
                "timestamp": e.occurred_at.isoformat() if e.occurred_at else None,
                "device": f"{e.browser or 'Unknown'} - {e.os or 'Unknown'}",
                "location": f"{e.location_city or 'Unknown'}, {e.location_country or 'Unknown'}"
            }
            for e in events
        ],
        "total_events": len(events)
    }


@router.get("/sessions", response_model=dict)
async def get_active_sessions(
    current_user: models.User = Depends(auth.get_current_user),
    db: AsyncSession = Depends(database.get_db)
):
    """Get active sessions (Mock for now as we use stateless JWT)"""
    # In a real app, we would query a sessions table.
    # For now, return a mock session representing the current one.
    return {
        "sessions": [
            {
                "id": "curr_session",
                "started_at": datetime.now().isoformat(),
                "browser": "Chrome",
                "os": "Windows",
                "location": "Bangalore, India",
                "device_type": "Desktop",
                "is_active": True,
                "is_new_device": False,
                "last_activity": datetime.now().isoformat()
            }
        ]
    }


@router.get("/activity/security")
async def get_security_activity(
    limit: int = 20,
    current_user: Optional[models.User] = Depends(auth.get_optional_user),
    db: AsyncSession = Depends(database.get_db)
):
    """Get security-related activity (logins, password changes, sessions)"""
    if current_user is None:
        return {"category": "Security", "events": []}
    query = _customer_audit_events(current_user.id, models.EventCategory.SECURITY).limit(limit)

    result = await db.execute(query)
    logs = result.scalars().all()

    return {
        "category": "Security",
        "events": [
            {
                "id": str(log.id),
                "action": log.action,
                "severity": log.severity,
                "description": log.description,
                "timestamp": log.occurred_at.isoformat(),
                "device": f"{log.device_type or 'Unknown'} - {log.browser or 'Unknown'} on {log.os or 'Unknown'}",
                "location": f"{log.location_city or 'Unknown'}, {log.location_country or 'Unknown'}",
                "ip": log.ip_address or "Unknown"
            }
            for log in logs
        ]
    }


@router.get("/activity/loans")
async def get_loan_activity(
    limit: int = 20,
    current_user: Optional[models.User] = Depends(auth.get_optional_user),
    db: AsyncSession = Depends(database.get_db)
):
    """Get loan-related activity (applications, decisions, reviews)"""
    if current_user is None:
        return {"category": "Loan Applications", "events": []}
    query = _customer_audit_events(current_user.id, models.EventCategory.LOAN).limit(limit)

    result = await db.execute(query)
    logs = result.scalars().all()

    # Enrich with loan application details ("loan forms")
    events = []

    # Collect application IDs
    app_ids = set()
    for log in logs:
        if log.entity_type == "loan_application" and log.entity_id:
            app_ids.add(log.entity_id)

    # Fetch applications in bulk
    applications = {}
    if app_ids:
        app_query = select(models.LoanApplication).where(models.LoanApplication.id.in_(app_ids))
        app_result = await db.execute(app_query)
        apps = app_result.scalars().all()
        applications = {app.id: app for app in apps}

    for log in logs:
        app_details = None
        if log.entity_type == "loan_application" and log.entity_id in applications:
            app = applications[log.entity_id]
            app_details = {
                "loan_amount": app.loan_amount,
                "loan_purpose": app.loan_purpose,
                "created_at": app.created_at.isoformat(),
                "features": app.features_json
            }

        events.append({
            "id": str(log.id),
            "action": log.action,
            "severity": log.severity,
            "description": log.description,
            "timestamp": log.occurred_at.isoformat(),
            "application_id": str(log.entity_id) if log.entity_id else None,
            "extra": _audit_metadata(log),
            "loan_details": app_details  # The "loan form" data from DB
        })

    return {
        "category": "Loan Applications",
        "events": events
    }


@router.get("/activity/kyc")
async def get_kyc_activity(
    limit: int = 20,
    current_user: Optional[models.User] = Depends(auth.get_optional_user),
    db: AsyncSession = Depends(database.get_db)
):
    """Get KYC-related activity (document uploads, verifications)"""
    if current_user is None:
        return {"category": "KYC & Documents", "events": []}
    query = _customer_audit_events(current_user.id, models.EventCategory.KYC).limit(limit)

    result = await db.execute(query)
    logs = result.scalars().all()

    return {
        "category": "KYC & Documents",
        "events": [
            {
                "id": str(log.id),
                "action": log.action,
                "severity": log.severity,
                "description": log.description,
                "timestamp": log.occurred_at.isoformat(),
                "document_id": str(log.entity_id) if log.entity_id else None,
                "document_type": _audit_metadata(log).get("document_type") if _audit_metadata(log) else None
            }
            for log in logs
        ]
    }


@router.get("/activity/payments")
async def get_payment_activity(
    limit: int = 20,
    current_user: Optional[models.User] = Depends(auth.get_optional_user),
    db: AsyncSession = Depends(database.get_db)
):
    """Get payment-related activity (EMI payments, schedules)"""
    if current_user is None:
        return {"category": "Payments & EMI", "events": []}
    query = _customer_audit_events(current_user.id, models.EventCategory.PAYMENT).limit(limit)

    result = await db.execute(query)
    logs = result.scalars().all()

    return {
        "category": "Payments & EMI",
        "events": [
            {
                "id": str(log.id),
                "action": log.action,
                "severity": log.severity,
                "description": log.description,
                "timestamp": log.occurred_at.isoformat(),
                "amount": _audit_metadata(log).get("amount") if _audit_metadata(log) else None,
                "emi_number": _audit_metadata(log).get("emi_number") if _audit_metadata(log) else None
            }
            for log in logs
        ]
    }


@router.get("/activity/profile")
async def get_profile_activity(
    limit: int = 20,
    current_user: Optional[models.User] = Depends(auth.get_optional_user),
    db: AsyncSession = Depends(database.get_db)
):
    """Get profile-related activity (updates, preferences, consents)"""
    if current_user is None:
        return {"category": "Profile & Settings", "events": []}
    query = _customer_audit_events(current_user.id, models.EventCategory.PROFILE).limit(limit)

    result = await db.execute(query)
    logs = result.scalars().all()

    return {
        "category": "Profile & Settings",
        "events": [
            {
                "id": str(log.id),
                "action": log.action,
                "severity": log.severity,
                "description": log.description,
                "timestamp": log.occurred_at.isoformat()
            }
            for log in logs
        ]
    }


@router.delete("/sessions/{session_id}")
async def terminate_session(
    session_id: str,
    request: Request,
    current_user: models.User = Depends(auth.get_current_user),
    db: AsyncSession = Depends(database.get_db)
):
    """Terminate a specific session"""
    from uuid import UUID as PyUUID

    try:
        sess_uuid = PyUUID(session_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid session ID")

    query = select(models.UserSession).where(
        models.UserSession.id == sess_uuid,
        models.UserSession.user_id == current_user.id
    )
    result = await db.execute(query)
    session = result.scalars().first()

    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    session.is_active = False
    session.ended_at = datetime.utcnow()

    # Log the termination
    await log_audit(
        db, current_user.id,
        models.AuditAction.SESSION_TERMINATED,
        entity_type="session",
        entity_id=sess_uuid,
        description="Session terminated remotely",
        request=request,
        actor_type="customer",
    )

    await db.commit()

    return {"message": "Session terminated successfully"}
