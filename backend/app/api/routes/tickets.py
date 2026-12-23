"""Ticket endpoints and shared transaction service."""
from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import database, models, schemas
from app.core import auth, crypto
from app.services.audit import log_audit
from .ticket_models import Assignment, Attachment, TicketEvent

router = APIRouter()
T, M = models.SupportTicket, models.TicketMessage
DB = Annotated[AsyncSession, Depends(database.get_db)]
Customer = Annotated[models.User, Depends(auth.get_current_user)]
Agent = Annotated[models.AdminUser, Depends(auth.require_permission("tickets.manage"))]
Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0)]
Body = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=8000)]
Priority = Literal["Low", "Medium", "High"]
SLA_HOURS = {"Low": 72, "Medium": 48, "High": 24}
ACTIVE = {"IN_PROGRESS", "WAITING_FOR_CUSTOMER", "ESCALATED", "RESOLVED"}
TRANSITIONS = {
    "OPEN": {"ASSIGNED", "ESCALATED"},
    "ASSIGNED": ACTIVE,
    "IN_PROGRESS": ACTIVE - {"IN_PROGRESS"},
    "WAITING_FOR_CUSTOMER": ACTIVE - {"WAITING_FOR_CUSTOMER"},
    "ESCALATED": ACTIVE - {"ESCALATED"},
    "RESOLVED": {"REOPENED", "CLOSED"},
    "REOPENED": ACTIVE,
    "CLOSED": set(),
}


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Reply(Input):
    message: Body
    attachment_text: str | None = Field(None, min_length=1, max_length=32768)


class Create(Input):
    subject: str = Field(min_length=1, max_length=200)
    category: str = Field(min_length=1, max_length=50)
    priority: Priority = "Medium"
    initial_message: Body


class Change(Input):
    status: Literal["IN_PROGRESS", "WAITING_FOR_CUSTOMER", "ESCALATED", "RESOLVED", "CLOSED", "REOPENED"]
    resolution_summary: Body | None = None


class Assign(Input):
    agent_id: UUID


class Note(Input):
    message: Body


class Filters:
    def __init__(self, limit: Limit = 50, offset: Offset = 0, status: str = "",
                 q: str = Query("", max_length=200), category: str = Query("", max_length=50),
                 priority: Priority | None = None):
        self.limit, self.offset = limit, offset
        self.conditions = []
        if status and status != "ALL":
            if status not in TRANSITIONS:
                raise HTTPException(422, "Unknown ticket status")
            self.conditions.append(T.status == status)
        if q.strip():
            self.conditions.append(or_(T.subject.icontains(q.strip(), autoescape=True),
                                       T.ticket_id.icontains(q.strip(), autoescape=True)))
        if category:
            self.conditions.append(T.category == category)
        if priority:
            self.conditions.append(T.priority == priority)


def summary(ticket, assignment=None, staff=False):
    data = {key: getattr(ticket, key) for key in (
        "id", "ticket_id", "subject", "category", "priority", "status", "created_at", "updated_at")}
    data["sla_due_at"] = ticket.created_at + timedelta(hours=SLA_HOURS.get(ticket.priority, 48))
    if staff:
        data["assigned_agent_id"] = assignment.agent_id if assignment else None
        data["next_statuses"] = sorted(TRANSITIONS.get(ticket.status, set()))
    else:
        data["user_id"] = ticket.user_id
    return data


async def listing(db, filters, customer=None, agent=None):
    stmt = select(T).where(*filters.conditions)
    if customer:
        stmt = stmt.where(T.user_id == customer.id).order_by(T.created_at.desc())
    else:
        stmt = stmt.add_columns(Assignment.agent_id).outerjoin(Assignment, Assignment.ticket_id == T.id)
        if auth.has_permission(agent, "tickets.manage"):
            stmt = stmt.where(Assignment.agent_id == agent.id)
        elif not auth.has_permission(agent, "tickets.assign"):
            raise HTTPException(403, "Ticket access required")
        stmt = stmt.order_by(func.coalesce(T.updated_at, T.created_at).desc())
    rows = await db.execute(stmt.order_by(T.id.desc()).offset(filters.offset).limit(filters.limit))
    if customer:
        return [summary(t) for t in rows.scalars()]
    return [dict(summary(t, staff=True), assigned_agent_id=aid,
                 can_assign=auth.has_permission(agent, "tickets.assign")) for t, aid in rows]


@router.get("/tickets")
async def get_my_tickets(db: DB, current_user: Customer, filters: Filters = Depends()):
    return await listing(db, filters, customer=current_user)


@router.get("/admin/tickets")
async def admin_get_tickets(db: DB, admin=Depends(auth.authenticated_staff), filters: Filters = Depends()):
    return await listing(db, filters, agent=admin)


class TicketService:
    def __init__(self, db, actor, staff=False):
        self.db, self.actor, self.staff = db, actor, staff
        self.assignment = None

    async def load(self, ref, *, write=False, assigning=False):
        try:
            condition = T.id == UUID(str(ref))
        except ValueError:
            condition = T.ticket_id == ref
        stmt = select(T).where(condition)
        if not self.staff:
            stmt = stmt.where(T.user_id == self.actor.id)
        # Lock the parent before checking current assignment, including on reassign.
        if write or self.staff:
            stmt = stmt.with_for_update(read=not write)
        self.ticket = await self.db.scalar(stmt)
        if not self.ticket:
            raise HTTPException(404, "Ticket not found")
        self.assignment = await self.db.get(Assignment, self.ticket.id)
        if self.staff and not assigning and (
                not self.assignment or self.assignment.agent_id != self.actor.id):
            raise HTTPException(404, "Ticket not found")
        return self

    def transition(self, target):
        if target not in TRANSITIONS.get(self.ticket.status, set()):
            raise HTTPException(409, "Invalid ticket transition")
        self.ticket.status = target
        self.ticket.updated_at = datetime.now(timezone.utc)
        if target == "REOPENED" and self.assignment:
            self.assignment.resolution = None

    async def finish(self, action, *, note=None):
        t = self.ticket
        aid = self.assignment.agent_id if self.assignment else None
        self.db.add(TicketEvent(ticket_id=t.id, actor_id=self.actor.id, action=action,
                                agent_id=aid, status=t.status, private_note=note))
        if not note:
            t.updated_at = datetime.now(timezone.utc)
            if self.staff:
                self.db.add(models.Notification(user_id=t.user_id, type="in_app", trigger="ticket_update",
                    message=f"Ticket {t.ticket_id} updated ({t.status}).", status="delivered"))
        await self.db.flush()
        await log_audit(self.db, self.actor.id, action, "ticket", t.id,
                        metadata={"status": t.status, "agent_id": str(aid) if aid else None},
                        actor_type="admin" if self.staff else "customer")
        await self.db.commit()

    async def reply(self, body, initial=False):
        t = self.ticket
        if t.status == "CLOSED" or (self.staff and t.status == "RESOLVED"):
            raise HTTPException(409, "Ticket is not active")
        if t.status == "RESOLVED":
            self.transition("REOPENED")
        elif (self.staff and t.status in {"ASSIGNED", "REOPENED"}) or (
                not self.staff and t.status == "WAITING_FOR_CUSTOMER"):
            self.transition("IN_PROGRESS")
        msg = M(ticket_id=t.id, sender_id=self.actor.id, sender_type="ADMIN" if self.staff else "CUSTOMER",
                message=body.message, created_at=datetime.now(timezone.utc))
        self.db.add(msg)
        await self.db.flush()
        if body.attachment_text:
            if any(ord(c) < 32 and c not in "\t\r\n" for c in body.attachment_text):
                raise HTTPException(422, "Plain text only")
            self.db.add(Attachment(message_id=msg.id, ciphertext=crypto.seal_document(body.attachment_text.encode())))
        result = schemas.TicketMessageResponse.model_validate(msg).model_dump()
        result["has_attachment"] = bool(body.attachment_text)
        await self.finish("ticket_created" if initial else "ticket_reply")
        return result

    async def detail(self, limit, offset):
        stmt = (select(M, Attachment.message_id).outerjoin(Attachment, Attachment.message_id == M.id)
                .where(M.ticket_id == self.ticket.id, func.upper(M.sender_type).in_(["ADMIN", "CUSTOMER"]))
                .order_by(M.created_at.desc(), M.id.desc()).offset(offset).limit(limit + 1))
        rows = (await self.db.execute(stmt)).all()
        messages = [dict(schemas.TicketMessageResponse.model_validate(m).model_dump(),
                         has_attachment=aid is not None) for m, aid in reversed(rows[:limit])]
        return dict(summary(self.ticket, self.assignment, self.staff), messages=messages,
                    has_more=len(rows) > limit,
                    resolution_summary=self.assignment.resolution if self.assignment else None)

    async def download(self, message_id):
        data = await self.db.scalar(select(Attachment.ciphertext).join(M, M.id == Attachment.message_id)
            .where(M.ticket_id == self.ticket.id, M.id == message_id, M.sender_type.in_(["ADMIN", "CUSTOMER"])))
        if data is None:
            raise HTTPException(404, "Attachment not found")
        return Response(crypto.open_document(data), media_type="text/plain", headers={
            "Content-Disposition": 'attachment; filename="support.txt"', "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store"})


@router.post("/tickets")
async def create_ticket(ticket: Create, current_user: Customer, db: DB):
    service = TicketService(db, current_user)
    t = service.ticket = T(user_id=current_user.id, ticket_id=f"TKT-{uuid4().hex[:16].upper()}",
                           status="OPEN", subject=ticket.subject, category=ticket.category, priority=ticket.priority)
    db.add(t)
    await db.flush()
    result = summary(t)
    result["messages"] = [await service.reply(Reply(message=ticket.initial_message), initial=True)]
    return result


@router.get("/tickets/{ticket_id}")
async def get_ticket_details(ticket_id: str, current_user: Customer, db: DB, limit: Limit = 50, offset: Offset = 0):
    service = await TicketService(db, current_user).load(ticket_id)
    return await service.detail(limit, offset)


@router.get("/admin/tickets/{ticket_id}")
async def admin_get_ticket_details(ticket_id: UUID, admin: Agent, db: DB, limit: Limit = 50, offset: Offset = 0):
    service = await TicketService(db, admin, True).load(ticket_id)
    return await service.detail(limit, offset)


@router.post("/tickets/{ticket_id}/messages")
@router.post("/tickets/{ticket_id}/message")
async def reply_ticket(ticket_id: UUID, message: Reply, current_user: Customer, db: DB):
    service = await TicketService(db, current_user).load(ticket_id, write=True)
    return await service.reply(message)


@router.post("/admin/tickets/{ticket_id}/messages")
async def admin_reply_ticket(ticket_id: UUID, message: Reply, admin: Agent, db: DB):
    service = await TicketService(db, admin, True).load(ticket_id, write=True)
    return await service.reply(message)


@router.put("/admin/tickets/{ticket_id}/assignment")
async def assign_ticket(ticket_id: UUID, body: Assign, db: DB,
                        admin=Depends(auth.require_permission("tickets.assign", fresh=True))):
    service = await TicketService(db, admin, True).load(ticket_id, write=True, assigning=True)
    agent = await db.get(models.AdminUser, body.agent_id)
    if not agent or not auth.has_permission(agent, "tickets.manage"):
        raise HTTPException(422, "Active support agent required")
    if service.ticket.status == "CLOSED":
        raise HTTPException(409, "Ticket closed")
    if not service.assignment:
        service.assignment = Assignment(ticket_id=ticket_id)
        db.add(service.assignment)
    service.assignment.agent_id = agent.id
    if service.ticket.status == "OPEN":
        service.transition("ASSIGNED")
    await service.finish("ticket_assigned")
    return {"agent_id": body.agent_id}


@router.put("/admin/tickets/{ticket_id}/status")
async def admin_update_ticket_status(ticket_id: UUID, status_update: Change, admin: Agent, db: DB):
    service = await TicketService(db, admin, True).load(ticket_id, write=True)
    service.transition(status_update.status)
    if status_update.status == "RESOLVED":
        resolution = status_update.resolution_summary or await db.scalar(
            select(M.message).where(M.ticket_id == ticket_id, M.sender_type == "ADMIN")
            .order_by(M.created_at.desc(), M.id.desc()).limit(1))
        if not resolution:
            raise HTTPException(422, "Resolution summary required")
        service.assignment.resolution = resolution
    result = await service.detail(50, 0)
    await service.finish("ticket_escalated" if status_update.status == "ESCALATED" else "ticket_status")
    return result


@router.post("/admin/tickets/{ticket_id}/notes")
async def add_note(ticket_id: UUID, body: Note, admin: Agent, db: DB):
    service = await TicketService(db, admin, True).load(ticket_id, write=True)
    await service.finish("ticket_note", note=crypto.encrypt_text(body.message))
    return {"saved": True}


@router.get("/admin/tickets/{ticket_id}/history")
async def history(ticket_id: UUID, admin: Agent, db: DB, limit: Limit = 50, offset: Offset = 0):
    await TicketService(db, admin, True).load(ticket_id)
    events = await db.scalars(select(TicketEvent).where(TicketEvent.ticket_id == ticket_id)
        .order_by(TicketEvent.created_at.desc(), TicketEvent.id.desc()).limit(limit).offset(offset))
    return [dict(action=e.action, actor_id=e.actor_id, agent_id=e.agent_id, status=e.status,
                 created_at=e.created_at, note=crypto.decrypt_text(e.private_note) if e.private_note else None)
            for e in events]


@router.get("/tickets/{ticket_id}/attachments/{message_id}")
async def customer_attachment(ticket_id: UUID, message_id: UUID, current_user: Customer, db: DB):
    service = await TicketService(db, current_user).load(ticket_id)
    return await service.download(message_id)


@router.get("/admin/tickets/{ticket_id}/attachments/{message_id}")
async def agent_attachment(ticket_id: UUID, message_id: UUID, admin: Agent, db: DB):
    service = await TicketService(db, admin, True).load(ticket_id)
    return await service.download(message_id)
