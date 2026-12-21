import uuid
from datetime import datetime, timezone
from sqlalchemy import Column, String, Integer, DateTime, ForeignKey, Numeric, Index, text
from sqlalchemy.dialects.postgresql import UUID, JSONB
from app.database import Base


def now():
    return datetime.now(timezone.utc)


class Entry(Base):
    __tablename__ = "funding_entries"
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    data = Column(JSONB, nullable=False)
    version = Column(Integer, nullable=False, default=1)
    status = Column(String, nullable=False, default="DRAFT")
    editor_id = Column(UUID(as_uuid=True))
    updated_at = Column(DateTime(timezone=True), nullable=False, default=now)


class Claim(Base):
    __tablename__ = "funding_claims"
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(ForeignKey("users.id"), nullable=False, index=True)
    entry_id = Column(ForeignKey("funding_entries.id"), nullable=False)
    snapshot = Column(JSONB, nullable=False)
    status = Column(String, nullable=False, default="REQUESTED")
    note = Column(String, nullable=False, default="")
    amount = Column(Numeric(14, 2))
    consent_at = Column(DateTime(timezone=True), nullable=False, default=now)
    withdrawn_at = Column(DateTime(timezone=True))
    updated_at = Column(DateTime(timezone=True), nullable=False, default=now)
    __table_args__ = (Index("uq_funding_tracking", "user_id", "entry_id", unique=True,
                             postgresql_where=text("status NOT IN ('WITHDRAWN','DECLINED')")),)


class Event(Base):
    __tablename__ = "funding_events"
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    target = Column(UUID(as_uuid=True), nullable=False, index=True)
    actor_id = Column(UUID(as_uuid=True), nullable=True)
    action = Column(String, nullable=False)
    detail = Column(String, nullable=False)
    revision = Column(JSONB)
    created_at = Column(DateTime(timezone=True), nullable=False, default=now)

