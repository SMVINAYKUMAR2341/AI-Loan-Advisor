"""Transactional outbox for branch reminders. No addresses or secrets in jobs."""
import asyncio
import logging
import os
import smtplib
from datetime import UTC, datetime, timedelta

from sqlalchemy import Column, DateTime, Index, Integer, String, select, text
from sqlalchemy.dialects.postgresql import UUID, insert

from app import database, lifecycle, models


class Reminder(database.Base):
    __tablename__ = "branch_mail_outbox"
    application_id = Column(UUID(as_uuid=True), primary_key=True)
    trigger = Column(String(50), primary_key=True)
    owner_id = Column(UUID(as_uuid=True), nullable=False)
    state = Column(String(12), nullable=False, default="pending")
    attempts = Column(Integer, nullable=False, default=0)
    due = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    __table_args__ = (Index("ix_branch_due", "due", postgresql_where=text("state = 'pending'")),)


async def enqueue(db, loan, trigger):
    stmt = insert(Reminder).values(application_id=loan.id, owner_id=loan.user_id, trigger=trigger)
    return bool(await db.scalar(stmt.on_conflict_do_nothing().returning(Reminder.application_id)))


async def process_one(db, deliver):
    from app.services import custody
    from app.services.underwriting import Case, read

    job = await db.scalar(select(Reminder).execution_options(populate_existing=True).where(
        Reminder.state == "pending", Reminder.due <= text("now()")
    ).order_by(Reminder.due).limit(1).with_for_update(skip_locked=True))
    if job is None:
        return False
    loan = await db.get(models.LoanApplication, job.application_id, with_for_update=True, populate_existing=True)
    case = await db.get(Case, job.application_id, populate_existing=True)
    owner = await db.get(models.User, job.owner_id, populate_existing=True)
    data = read(case) if case else {}
    notice = await db.scalar(select(models.Notification.message).where(
        models.Notification.application_id == job.application_id,
        models.Notification.user_id == job.owner_id,
        models.Notification.trigger == job.trigger,
        models.Notification.type == "UNDERWRITING",
    ))
    if (not loan or loan.user_id != job.owner_id or loan.lifecycle_status != lifecycle.CLOSED
            or not owner or not (owner.email or "").strip() or not notice or not data.get("custody_version")
            or data.get("released") or any(v.get("heir") for v in custody.ledger(data)["visits"])
            or not any(not x["completed"] for x in custody.tracking(loan, data, datetime.now(custody.IST).date()))):
        job.state = "cancelled"
        return True
    job.attempts += 1
    try:
        await asyncio.to_thread(deliver, owner.email, notice)
    except (OSError, KeyError, ValueError, smtplib.SMTPException):
        job.due = datetime.now(UTC) + timedelta(seconds=30 * 2 ** job.attempts)
        if job.attempts >= 5:
            job.state = "failed"
            logging.error("Branch reminder exhausted delivery attempts")
    else:
        job.state = "sent"
        db.add(models.Notification(user_id=job.owner_id, application_id=job.application_id,
                                   type="email", trigger=job.trigger, message=notice))
    return True


async def main():
    from app.services.custody_reminders import deliver
    if not all(os.getenv("PARTICIPANT_SMTP_" + key) for key in ("HOST", "FROM", "USER", "PASSWORD")):
        raise SystemExit("Configure participant SMTP before starting the mail worker")
    while True:
        async with database.AsyncSessionLocal() as db, db.begin():
            worked = await process_one(db, deliver)
        if not worked:
            await asyncio.sleep(3)
