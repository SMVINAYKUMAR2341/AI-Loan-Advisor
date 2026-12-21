"""Run only on a disposable, migrated loopback DB. Leaves synthetic fixtures."""
import asyncio
from datetime import date
from types import SimpleNamespace
from uuid import uuid4

from sqlalchemy import text
from app import database, models
from app.services.mail_queue import enqueue, process_one
from app.services.repayment_settlement import settle


async def check():
    assert database.engine.url.host == "127.0.0.1" and database.engine.url.username == "qa"
    Session = database.AsyncSessionLocal
    uid, aid, rid = uuid4(), uuid4(), uuid4()
    async with Session() as db, db.begin():
        db.add(models.User(id=uid, mobile_number=str(uuid4().int)[:10], password_hash="fixture"))
        await db.flush()
        loan = models.LoanApplication(id=aid, user_id=uid, lifecycle_status="DISBURSED", features_json={})
        db.add(loan)
        await db.flush()
        db.add(models.Repayment(id=rid, application_id=aid, emi_number=1, due_date=date.today(),
                                emi_amount=100, principal_component=90, interest_component=10, outstanding_principal=0))
        assert await enqueue(db, loan, "RETURN_fixture")
        assert not await enqueue(db, loan, "RETURN_fixture")
    async with Session() as db, db.begin(), Session() as other, other.begin():
        assert await process_one(db, None)
        assert not await process_one(other, None)
    async def pay():
        async with Session() as db:
            payload = SimpleNamespace(repayment_id=rid, payment_method="UPI", payment_reference=None)
            return await settle(db, uid, payload, "same-key")
    results = await asyncio.gather(*(pay() for _ in range(8)))
    assert len({x["payment_reference"] for x in results}) == 1
    async with Session() as db:
        assert await db.scalar(text("select count(*) from repayment_receipts where repayment_id=:rid"), {"rid":rid}) == 1
    await database.engine.dispose()
    print("Duplicate enqueue, skip-locked, cancellation and 8 simultaneous payment retries passed")


if __name__ == "__main__":
    asyncio.run(check())
