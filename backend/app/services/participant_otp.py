"""One-use email challenges for participant acceptance and signature."""

import hmac
import os
import secrets
import smtplib
import ssl
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage

from app.core.settings import get_settings
from app.database import Base
from fastapi import HTTPException
from sqlalchemy import Column, DateTime, ForeignKey, Integer, String
from sqlalchemy.dialects.postgresql import UUID
from starlette.concurrency import run_in_threadpool


class Challenge(Base):
    __tablename__ = "underwriting_challenges"
    application_id = Column(UUID(as_uuid=True), ForeignKey("loan_applications.id"), primary_key=True)
    slot = Column(String(60), primary_key=True)
    digest = Column(String(64), nullable=False)
    sent = Column(DateTime(timezone=True), nullable=False)
    attempts = Column(Integer, nullable=False)


def required():
    return bool(os.getenv("PARTICIPANT_SMTP_HOST")) or get_settings().environment == "production"


def deliver(address, code):
    message = EmailMessage()
    message["Subject"] = "Confirm your loan participation"
    message["To"] = address
    message["From"] = os.environ["PARTICIPANT_SMTP_FROM"]
    message.set_content(f"Your confirmation code is {code}. It expires in five minutes. Do not share it.")
    with smtplib.SMTP_SSL(
        os.environ["PARTICIPANT_SMTP_HOST"],
        int(os.getenv("PARTICIPANT_SMTP_PORT", "465")),
        context=ssl.create_default_context(),
        timeout=8,
    ) as smtp:
        smtp.login(os.environ["PARTICIPANT_SMTP_USER"], os.environ["PARTICIPANT_SMTP_PASSWORD"])
        smtp.send_message(message)


async def verify(db, loan, user, body):
    current = datetime.now(UTC)
    row = await db.get(Challenge, (loan.id, body.key))

    def digest(code):
        data = f"{loan.id}:{user.id}:{body.key}:{body.version}:{code}"
        return hmac.digest(get_settings().jwt_secret_key.encode(), data.encode(), "sha256").hex()

    if body.action == "Code":
        if not user.email:
            raise HTTPException(409, "An account email is required.")
        if row and current - row.sent < timedelta(minutes=1):
            raise HTTPException(429, "Wait a minute before requesting another code.")
        code = f"{secrets.randbelow(1000000):06d}"
        try:
            await run_in_threadpool(deliver, user.email, code)
        except (OSError, KeyError, ValueError, smtplib.SMTPException):
            raise HTTPException(503, "Email verification service unavailable.") from None
        await db.merge(
            Challenge(application_id=loan.id, slot=body.key, digest=digest(code), sent=current, attempts=0)
        )
        await db.commit()
        return
    if not row or row.attempts >= 5 or current - row.sent > timedelta(minutes=5):
        raise HTTPException(409, "Request a new verification code.")
    if not hmac.compare_digest(row.digest, digest(body.code)):
        row.attempts += 1
        await db.commit()
        raise HTTPException(409, "Invalid verification code.")
    await db.delete(row)
