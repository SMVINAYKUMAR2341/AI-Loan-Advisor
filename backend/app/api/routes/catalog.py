from datetime import datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field, StrictBool
from sqlalchemy import select
from app import database
from app.core import auth
from app.core.runtime import settings
from app.models.catalog import Claim, Entry, Event, now
from app.services.catalog import Product, Edit, Review, audit, claim, entry, validate_terms, visible_status


def no_cache(response: Response):
    response.headers["Cache-Control"] = "private, no-store"


router = APIRouter(dependencies=[Depends(no_cache)])
session = Depends(database.get_db)
officer = Depends(auth.get_current_review_officer)
customer = Depends(auth.get_current_user)


async def locked(db, model, key):
    row = await db.get(model, key, with_for_update=True)
    if row is None:
        raise HTTPException(404, "Record unavailable")
    return row


def current(row, version):
    if row.version != version:
        raise HTTPException(409, "This record changed. Refresh before continuing.")


@router.get("/catalog")
async def directory(db=Depends(database.get_read_db)):
    rows = await db.scalars(select(Entry).where(Entry.status == "PUBLISHED").order_by(Entry.data["title"].astext))
    return [entry(row) for row in rows if visible_status(row) == "PUBLISHED"]


@router.get("/admin/catalog")
async def inventory(db=session, admin=officer):
    return [entry(r, True) for r in await db.scalars(select(Entry).order_by(Entry.updated_at.desc()))]


@router.post("/admin/catalog")
async def create(body: Product, db=session, admin=officer):
    validate_terms(body)
    row = Entry(id=uuid4(), data=body.model_dump(mode="json"), editor_id=admin.id,
                version=1, status="DRAFT", updated_at=now())
    db.add(row)
    audit(db, row, admin, "CREATED", row.data["title"])
    await db.commit()
    return entry(row, True)


@router.put("/admin/catalog/{key}")
async def edit(key: UUID, body: Edit, db=session, admin=officer):
    row = await locked(db, Entry, key)
    current(row, body.version)
    validate_terms(body)
    if row.data["kind"] != body.kind:
        raise HTTPException(422, "Create a separate record to change product type")
    row.data = body.model_dump(mode="json", exclude={"version"})
    row.editor_id, row.status, row.updated_at = admin.id, "DRAFT", now()
    row.version += 1
    audit(db, row, admin, "EDITED", row.data["title"])
    await db.commit()
    return entry(row, True)


@router.post("/admin/catalog/{key}/status")
async def publish(key: UUID, body: Review, db=session, admin=officer):
    row = await locked(db, Entry, key)
    current(row, body.version)
    if body.status == "PUBLISHED":
        if row.editor_id is None and settings.environment == "production":
            raise HTTPException(409, "An officer must verify and save imported terms before review")
        if row.editor_id == admin.id:
            raise HTTPException(403, "A different review officer must publish these changes")
        validate_terms(Product.model_validate(row.data))
    row.status, row.updated_at = body.status, now()
    row.version += 1
    audit(db, row, admin, body.status, row.data["title"])
    await db.commit()
    return entry(row, True)


@router.get("/admin/catalog/{key}/history")
async def revisions(key: UUID, db=session, admin=officer):
    rows = await db.scalars(select(Event).where(
        Event.target == key).order_by(Event.created_at.desc()))
    return [dict(action=e.action, actor_id=e.actor_id, created_at=e.created_at,
                 revision=e.revision) for e in rows if e.revision]


@router.get("/admin/catalog/audit")
async def history(db=session, admin=officer):
    return [dict(action=e.action, target=e.target, actor_id=e.actor_id or "Initial import", created_at=e.created_at, detail=e.detail)
            for e in await db.scalars(select(Event).order_by(Event.created_at.desc()).limit(500))]


class RequestTracking(BaseModel):
    entry_id: UUID
    version: int
    consent: StrictBool


class Progress(BaseModel):
    status: Literal["REVIEWING", "DOCUMENTS_REQUIRED", "CREDITED", "DECLINED"]
    note: str = Field(max_length=1000)
    amount: Decimal | None = Field(None, gt=0, decimal_places=2, max_digits=14)
    updated_at: datetime


@router.get("/claims")
async def own(db=session, user=customer):
    rows = await db.scalars(select(Claim).where(Claim.user_id == user.id).order_by(Claim.updated_at.desc()))
    return [claim(row) for row in rows]


@router.post("/claims")
async def track(body: RequestTracking, db=session, user=customer):
    if not body.consent:
        raise HTTPException(422, "Consent is required for internal tracking")
    product = await locked(db, Entry, body.entry_id)
    current(product, body.version)
    if visible_status(product) != "PUBLISHED" or product.data["kind"] != "scheme":
        raise HTTPException(409, "This scheme is unavailable")
    existing = await db.scalar(select(Claim).where(
        Claim.user_id == user.id, Claim.entry_id == product.id,
        Claim.status.notin_(["WITHDRAWN", "DECLINED"])))
    if existing:
        return claim(existing)
    row = Claim(id=uuid4(), user_id=user.id, entry_id=product.id, snapshot=entry(product))
    db.add(row)
    audit(db, row, user, "REQUESTED", f"Internal tracking consent v1 · {product.id} revision {product.version}")
    await db.commit()
    return claim(row)


@router.delete("/claims/{key}")
async def withdraw(key: UUID, db=session, user=customer):
    row = await locked(db, Claim, key)
    if row.user_id != user.id:
        raise HTTPException(404, "Record unavailable")
    if row.status in ("CREDITED", "DECLINED"):
        raise HTTPException(409, "Tracking has ended")
    if row.status != "WITHDRAWN":
        row.status = "WITHDRAWN"
        row.updated_at = row.withdrawn_at = now()
        audit(db, row, user, "WITHDRAWN", "Internal tracking consent withdrawn")
        await db.commit()
    return claim(row)


@router.get("/admin/claims")
async def claims(db=session, admin=officer):
    return [claim(r, True) for r in await db.scalars(select(Claim).order_by(Claim.updated_at.desc()))]


@router.put("/admin/claims/{key}")
async def update_claim(key: UUID, body: Progress, db=session, admin=officer):
    row = await locked(db, Claim, key)
    if row.status in ("CREDITED", "DECLINED", "WITHDRAWN") or row.updated_at != body.updated_at:
        raise HTTPException(409, "Tracking ended or changed. Refresh to check the latest status.")
    if (body.status == "CREDITED") != (body.amount is not None) or not body.note.strip():
        raise HTTPException(422, "Provide a customer note and enter an amount only for a confirmed credit")
    row.status, row.note, row.amount = body.status, body.note.strip(), body.amount
    row.updated_at = now()
    audit(db, row, admin, body.status, f"Tracking update · {row.entry_id} · {row.amount or ''}")
    await db.commit()
    return claim(row, True)
