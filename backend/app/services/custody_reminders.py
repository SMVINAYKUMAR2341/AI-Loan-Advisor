"""Run once daily from backend. Dry-run by default. No network calls without --send-email."""

import argparse
import asyncio
import os
import smtplib
import ssl
from datetime import datetime
from email.message import EmailMessage

from app import database, lifecycle, models
from app.services import custody, mail_queue
from app.services.underwriting import Case, read
from sqlalchemy import select


def deliver(address, body):
    message = EmailMessage()
    message["Subject"] = "Branch collection reminder"
    message["To"] = address
    message["From"] = os.environ["PARTICIPANT_SMTP_FROM"]
    message.set_content(body)
    if len(message["To"].addresses) != 1:
        raise ValueError("Expected one reminder recipient")
    smtp = smtplib.SMTP_SSL(
        os.environ["PARTICIPANT_SMTP_HOST"],
        int(os.getenv("PARTICIPANT_SMTP_PORT", "465")),
        context=ssl.create_default_context(),
        timeout=10,
    )
    try:
        smtp.login(os.environ["PARTICIPANT_SMTP_USER"], os.environ["PARTICIPANT_SMTP_PASSWORD"])
        refused = smtp.send_message(message)
        if refused:
            raise smtplib.SMTPRecipientsRefused(refused)
        # DATA was accepted. A failed QUIT must not schedule another delivery.
        try:
            smtp.quit()
        except OSError:
            pass
    finally:
        smtp.close()


async def run(db, *, apply=False, send_email=False, today=None, only=None):
    today = today or datetime.now(custody.IST).date()
    counts = {"due": 0, "recorded": 0, "queued": 0, "manual_contact": 0}
    ids = list(
        await db.scalars(
            select(models.LoanApplication.id)
            .join(Case, Case.application_id == models.LoanApplication.id)
            .where(models.LoanApplication.lifecycle_status == lifecycle.CLOSED)
        )
    )
    for ident in ids:
        if only is not None and only != ident:
            continue
        async with db.begin_nested():
            loan = await db.scalar(
                select(models.LoanApplication).where(models.LoanApplication.id == ident).with_for_update()
            )
            if not loan or loan.lifecycle_status != lifecycle.CLOSED:
                continue
            case = await db.get(Case, ident)
            if not case:
                continue
            d = read(case)
            if not d.get("custody_version") or d.get("released"):
                continue
            outstanding = [x for x in custody.tracking(loan, d, today) if not x["completed"]]
            if not outstanding:
                continue
            elapsed = (today - loan.lifecycle_updated_at.astimezone(custody.IST).date()).days
            if elapsed < 0 or (elapsed % 7 and not any(x["days"] in (3, 1, 0, -1) for x in outstanding)):
                continue
            counts["due"] += 1
            if not apply:
                continue
            trigger = "RETURN_" + today.isoformat()
            existing = list(
                await db.scalars(
                    select(models.Notification.type).where(
                        models.Notification.application_id == ident, models.Notification.trigger == trigger
                    )
                )
            )
            body = (
                f"Application {lifecycle.tracking_ref(ident)}: please contact your servicing branch to arrange return "
                "of outstanding collateral or confirm registry clearance. Review My Loans for details."
            )
            if "UNDERWRITING" not in existing:
                db.add(
                    models.Notification(
                        user_id=loan.user_id,
                        application_id=ident,
                        type="UNDERWRITING",
                        trigger=trigger,
                        message=body,
                    )
                )
                counts["recorded"] += 1
            if send_email and "email" not in existing:
                owner = await db.get(models.User, loan.user_id)
                if owner and (owner.email or "").strip() and not any(v.get("heir") for v in custody.ledger(d)["visits"]):
                    if await mail_queue.enqueue(db, loan, trigger):
                        counts["queued"] += 1
                else:
                    counts["manual_contact"] += 1
        if apply:
            await db.commit()
    return counts


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--send-email", action="store_true")
    args = parser.parse_args()
    if args.send_email and not args.apply:
        parser.error("--send-email requires --apply")
    try:
        async with database.AsyncSessionLocal() as db:
            print(await run(db, apply=args.apply, send_email=args.send_email))
    finally:
        await database.engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
