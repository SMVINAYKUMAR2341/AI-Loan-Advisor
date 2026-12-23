"""Imported by the chat router and migration metadata loader."""
from uuid import uuid4

from sqlalchemy import Column, DateTime, ForeignKey, Index, JSON, String, Text, Uuid

from app.database import Base


class ChatTurn(Base):
    __tablename__ = "chat_turns"
    id = Column(Uuid, primary_key=True, default=uuid4)
    user_id = Column(Uuid, ForeignKey("users.id"), nullable=False)
    session_id = Column(Uuid, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, index=True)
    question = Column(Text, nullable=False)
    answer = Column(Text, nullable=False)
    provider = Column(String(32), nullable=False)
    sources = Column(JSON, nullable=False)
    __table_args__ = (
        Index("ix_chat_owner_session_time", "user_id", "session_id", "created_at"),
        Index("ix_chat_owner_time", "user_id", "created_at"),
    )
