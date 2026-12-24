"""Run reminders and optionally reserve sandbox AutoPay EMIs."""
import asyncio
import logging
import os

from fastapi import HTTPException
from sqlalchemy import select

from app import database
from app.services import mail_queue


def autopay_enabled():
    if os.getenv("SANDBOX_AUTOPAY_ENABLED") != "1":
        return False
    from app.services import payments
    return payments.enabled()


async def reserve_due_once():
    if not autopay_enabled():
        return 0
    from app.services import mandates as m

    loan, emi, mandate = m.models.LoanApplication, m.models.Repayment, m.Mandate
    due = select(emi.id).where(
        emi.application_id == loan.id, emi.payment_status.in_(("DUE", "OVERDUE")),
        emi.due_date <= m.today(),
    ).order_by(emi.due_date, emi.emi_number).limit(1).scalar_subquery()
    candidates = select(loan.id, loan.user_id, mandate.id, due.label("emi_id")).join(
        mandate, mandate.active_loan == loan.id
    ).where(loan.user_id == mandate.customer_id,
            loan.lifecycle_status.in_(m.lifecycle.REPAYMENT_STATUSES))
    count = 0
    cursor = None
    while True:
        page = candidates if cursor is None else candidates.where(loan.id > cursor)
        async with database.AsyncSessionLocal() as db:
            rows = (await db.execute(page.order_by(loan.id).limit(100))).all()
        if not rows:
            return count
        cursor = rows[-1][0]
        for loan_id, actor, mandate_id, emi_id in rows:
            if emi_id is None:
                continue
            try:
                async with database.AsyncSessionLocal() as db, db.begin():
                    locked = await m.owned(db, loan_id, actor)
                    # Stable per mandate and EMI, even after a failed attempt.
                    _, replay = await m.reserve_due(db, locked, mandate_id, emi_id, emi_id)
                count += int(not replay)
            except HTTPException as exc:
                if exc.status_code not in (404, 409):
                    raise
            except Exception:
                logging.exception("Sandbox AutoPay reservation failed for mandate %s", mandate_id)


async def schedule_autopay():
    while True:
        try:
            await reserve_due_once()
        except Exception:
            logging.exception("Sandbox AutoPay scan failed")
        await asyncio.sleep(300)


async def main():
    if not autopay_enabled():
        return await mail_queue.main()
    if all(os.getenv("PARTICIPANT_SMTP_" + key) for key in ("HOST", "FROM", "USER", "PASSWORD")):
        await asyncio.gather(mail_queue.main(), schedule_autopay())
    else:
        logging.warning("SMTP incomplete, running sandbox AutoPay only")
        await schedule_autopay()


if __name__ == "__main__":
    asyncio.run(main())
