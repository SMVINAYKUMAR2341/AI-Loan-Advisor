"""Versioned funding directory. No lender submission or payment side effects."""
from datetime import date, timedelta
from zoneinfo import ZoneInfo
import json
from pathlib import Path
from typing import Literal
from uuid import NAMESPACE_URL, uuid5
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, TypeAdapter, field_validator
from sqlalchemy.dialects.postgresql import insert
from fastapi import HTTPException
from app.models.catalog import Entry, Event, now


def today():
    return now().astimezone(ZoneInfo("Asia/Kolkata")).date()


class Product(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, allow_inf_nan=False)
    kind: Literal["bank", "scheme"]
    category: str = Field(min_length=1, max_length=100)
    title: str = Field(min_length=1, max_length=180)
    benefit: str = Field(min_length=1, max_length=600)
    description: str = Field(min_length=1, max_length=4000)
    purpose: Literal["EDUCATION", "MEDICAL", "HOUSING", "BUSINESS", "AGRICULTURE", "OTHER"]
    source_url: str = Field(max_length=2048)
    state: str | None = Field(None, max_length=100)
    max_income: float | None = Field(None, gt=0, le=1e12)
    max_amount: float | None = Field(None, gt=0, le=1e12)
    rate: float | None = Field(None, ge=0, le=100)
    valid_until: date
    support_type: Literal["CSIS", "PMVL"] | None = None

    @field_validator("source_url")
    @classmethod
    def check_source(cls, value):
        url = TypeAdapter(HttpUrl).validate_python(value)
        if url.scheme != "https" or url.username or url.password or url.port != 443 or not url.host.endswith((".in", ".org", ".com")):
            raise ValueError("Use an official HTTPS .in, .org or .com source")
        return str(url)


class Edit(Product):
    version: int


class Review(BaseModel):
    status: Literal["PUBLISHED", "SUSPENDED"]
    version: int


def visible_status(row):
    # A development database moved to production must not expose unreviewed imports.
    from app.core.runtime import settings
    if row.editor_id is None and settings.environment == "production" and row.status == "PUBLISHED":
        return "DRAFT"
    if row.status == "PUBLISHED" and date.fromisoformat(row.data["valid_until"]) < today():
        return "EXPIRED"
    return row.status


def entry(row, staff=False):
    item = dict(row.data, id=str(row.id), version=row.version, updated_at=row.updated_at.isoformat())
    if staff:
        item.update(status=visible_status(row), editor_id=str(row.editor_id) if row.editor_id else None)
    return item


def claim(row, staff=False):
    item = dict(id=row.id, title=row.snapshot["title"], entry_id=row.entry_id,
                status=row.status, note=row.note, updated_at=row.updated_at,
                amount=float(row.amount) if row.amount is not None else None,
                consent_at=row.consent_at, withdrawn_at=row.withdrawn_at)
    if staff:
        item.update(user_id=row.user_id, snapshot=row.snapshot)
    return item


def audit(db, row, actor, action, detail):
    db.add(Event(target=row.id, actor_id=actor.id, action=action, detail=detail,
                 revision=entry(row, True) if isinstance(row, Entry) else None))


def validate_terms(product):
    if product.support_type and (product.kind != "scheme" or product.purpose != "EDUCATION"):
        raise HTTPException(422, "Student support calculations apply only to education schemes")
    if product.valid_until < today():
        raise HTTPException(422, "Review date has passed")
    if product.rate is not None and product.valid_until > today() + timedelta(days=31):
        raise HTTPException(422, "Review priced products within 31 days")


async def seed(conn, *, preview=False):
    # Stable identifiers prevent startup from overwriting edits or restoring suspended entries.
    raw = json.loads(Path(__file__).with_name("catalog_seed.json").read_text(encoding="utf-8-sig"))
    status = "PUBLISHED" if preview else "DRAFT"
    rows = [dict(id=uuid5(NAMESPACE_URL, "loanadvisor:2026-12:" + item["title"]),
                 data=Product.model_validate(item).model_dump(mode="json"), status=status)
            for item in raw]
    created = await conn.execute(insert(Entry).values(rows).on_conflict_do_nothing(
        index_elements=["id"]).returning(Entry.id, Entry.updated_at, Entry.data))
    revisions = [dict(target=key, actor_id=None, action="IMPORTED", detail=data["title"],
                      revision=dict(data, id=str(key), status=status, version=1,
                                    editor_id=None, updated_at=stamp.isoformat()))
                 for key, stamp, data in created]
    if revisions:
        await conn.execute(insert(Event).values(revisions))
