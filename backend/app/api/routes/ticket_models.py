"""Additive tables for the ticket workflow. Register with the shared metadata."""
from uuid import uuid4

from sqlalchemy import Column, DateTime, ForeignKey, Index, LargeBinary, String, Text, func
from sqlalchemy.dialects.postgresql import UUID

from app.database import Base


class Assignment(Base):
    __tablename__ = "ticket_assignments"
    ticket_id = Column(UUID(as_uuid=True), ForeignKey("support_tickets.id"), primary_key=True)
    agent_id = Column(UUID(as_uuid=True), ForeignKey("admin_users.id"), nullable=False, index=True)
    resolution = Column(Text)


class TicketEvent(Base):
    __tablename__ = "ticket_events"
    __table_args__ = (Index("ix_ticket_events_thread", "ticket_id", "created_at", "id"),)
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    ticket_id = Column(UUID(as_uuid=True), ForeignKey("support_tickets.id"), nullable=False)
    actor_id = Column(UUID(as_uuid=True), nullable=False)
    action = Column(String(40), nullable=False)
    status = Column(String(32), nullable=False)
    agent_id = Column(UUID(as_uuid=True))
    private_note = Column(Text)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class Attachment(Base):
    __tablename__ = "ticket_attachments"
    message_id = Column(UUID(as_uuid=True), ForeignKey("ticket_messages.id"), primary_key=True)
    ciphertext = Column(LargeBinary, nullable=False)
