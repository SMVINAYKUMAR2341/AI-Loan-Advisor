"""Review-only invitations. No KYC, credit or lending decision may be inferred."""
from datetime import datetime, timedelta, timezone
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field, StrictBool
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import database, lifecycle
from app.core import auth
from app.models import LoanApplication, User
from app.models.catalog import Event
from app.models.joint import JointInvitation as Invitation


def private(response: Response):
    response.headers["Cache-Control"] = "private, no-store"


router = APIRouter(dependencies=[Depends(private)])


class Invite(BaseModel):
    mobile: str = Field(pattern=r"^\+?[0-9]{10,15}$", max_length=15)
    consent: StrictBool


class Answer(BaseModel):
    action: Literal["ACCEPT", "DECLINE", "WITHDRAW"]
    consent: StrictBool = False


def available(loan):
    return lifecycle.joint_requested(loan.features_json) and loan.lifecycle_status in lifecycle.OFFICER_REVIEW_STATUSES


def status(row, now):
    return "EXPIRED" if row.status == "PENDING" and row.expires_at <= now else row.status


def render(row, loan, now):
    return dict(id=row.id, reference=lifecycle.tracking_ref(loan.id), amount=loan.loan_amount,
                status=status(row, now), expires_at=row.expires_at, updated_at=row.updated_at,
                open=available(loan))


async def lookup(db, application_id, owner=None, lock=False):
    query = select(LoanApplication).where(LoanApplication.id == application_id)
    if owner is not None:
        query = query.where(LoanApplication.user_id == owner)
    loan = await db.scalar(query.with_for_update() if lock else query)
    if not loan or (loan.features_json or {}).get("participant_workflow") or not lifecycle.joint_requested(loan.features_json):
        raise HTTPException(404, "Joint request unavailable")
    return loan


async def latest(db, loan):
    return await db.scalar(select(Invitation).where(Invitation.application_id == loan.id)
                           .order_by(Invitation.created_at.desc()).limit(1))


async def summary(db, loan):
    row = await latest(db, loan)
    now = datetime.now(timezone.utc)
    return dict(invitation=render(row, loan, now) if row else None,
                can_invite=available(loan) and (not row or status(row, now) not in ("ACCEPTED", "PENDING")))


@router.get("/joint")
async def inbox(user=Depends(auth.get_current_user), db: AsyncSession = Depends(database.get_db)):
    rows = await db.execute(select(Invitation, LoanApplication).join(LoanApplication)
                            .where(Invitation.recipient_id == user.id,
                                   Invitation.status.in_(("PENDING", "ACCEPTED")))
                            .order_by(Invitation.created_at.desc()))
    now = datetime.now(timezone.utc)
    return {"invitations": [render(r, loan, now) for r, loan in rows
                            if r.status == "ACCEPTED" or (available(loan) and status(r, now) == "PENDING")]}


@router.get("/joint/{application_id}")
async def owner_view(application_id: UUID, user=Depends(auth.get_current_user),
                     db: AsyncSession = Depends(database.get_db)):
    return await summary(db, await lookup(db, application_id, user.id))


@router.get("/admin/joint/{application_id}")
async def staff_view(application_id: UUID, admin=Depends(auth.require_admin()),
                     db: AsyncSession = Depends(database.get_db)):
    return await summary(db, await lookup(db, application_id))


@router.post("/joint/{application_id}/invite")
async def invite(application_id: UUID, body: Invite, user=Depends(auth.get_current_user),
                 db: AsyncSession = Depends(database.get_db)):
    loan = await lookup(db, application_id, user.id, True)
    if not body.consent or not available(loan):
        raise HTTPException(409, "An open joint review and consent are required")
    now = datetime.now(timezone.utc)
    prior = await latest(db, loan)
    if prior and status(prior, now) in ("ACCEPTED", "PENDING"):
        raise HTTPException(409, "Withdraw the existing invitation first")
    if prior and prior.status == "PENDING":
        prior.status = "EXPIRED"
        prior.updated_at = now
        await db.flush()
    recipient = await db.scalar(select(User.id).where(User.mobile_number == body.mobile,
                                                      User.is_active.is_(True), User.id != user.id))
    if recipient is None:
        raise HTTPException(400, "Cannot invite this account. Confirm the exact registered number.")
    row = Invitation(application_id=loan.id, recipient_id=recipient, created_at=now, updated_at=now,
                     changed_by=user.id, expires_at=now + timedelta(days=7), status="PENDING")
    db.add(row)
    await db.flush()
    db.add(Event(target=row.id, actor_id=user.id, action="JOINT_INVITED", detail=row.consent_version))
    result = render(row, loan, now)
    await db.commit()
    return result


def transition(row, loan, actor, body, now):
    recipient = actor == row.recipient_id
    if not recipient and (actor != loan.user_id or body.action != "WITHDRAW"):
        raise HTTPException(403, "Only the invited customer may respond")
    current = status(row, now)
    if body.action == "WITHDRAW" and current in ("PENDING", "ACCEPTED"):
        return "WITHDRAWN"
    if current != "PENDING" or not available(loan):
        raise HTTPException(409, "Invitation no longer available")
    if body.action == "DECLINE":
        return "DECLINED"
    if body.action != "ACCEPT" or not body.consent:
        raise HTTPException(400, "Consent is required")
    return "ACCEPTED"


@router.post("/joint/{invitation_id}/respond")
async def respond(invitation_id: UUID, body: Answer, user=Depends(auth.get_current_user),
                  db: AsyncSession = Depends(database.get_db)):
    app_id = await db.scalar(select(Invitation.application_id).where(Invitation.id == invitation_id))
    loan = await lookup(db, app_id, lock=True)
    row = await db.scalar(select(Invitation).where(Invitation.id == invitation_id).with_for_update())
    now = datetime.now(timezone.utc)
    row.status = transition(row, loan, user.id, body, now)
    if row.status == "ACCEPTED":
        row.accepted_at = now
    row.updated_at, row.changed_by = now, user.id
    db.add(Event(target=row.id, actor_id=user.id, action="JOINT_" + row.status, detail=row.consent_version))
    result = {"status": row.status}
    await db.commit()
    return result
