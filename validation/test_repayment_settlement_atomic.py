"""Synthetic SQLite transaction tests. No application startup or configured database."""
import asyncio
import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import HTTPException
from sqlalchemy import Column, Float, Integer, String, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import declarative_base

ROOT = Path(__file__).resolve().parents[1]
Base = declarative_base()


class Loan(Base):
    __tablename__ = "loan_applications"
    id = Column(String, primary_key=True)
    user_id = Column(String)
    lifecycle_status = Column(String)


class Emi(Base):
    __tablename__ = "repayments"
    id = Column(String, primary_key=True)
    application_id = Column(String)
    emi_number = Column(Integer)
    emi_amount = Column(Float)
    payment_amount = Column(Float)
    payment_status = Column(String)
    payment_reference = Column(String)
    payment_method = Column(String)
    payment_date = Column(String)


@pytest.fixture
def service(monkeypatch):
    async def close(db, loan, **kwargs):
        loan.lifecycle_status = "CLOSED"
        await db.flush()

    models = NS(LoanApplication=Loan, Repayment=Emi, LoanPrediction=Emi,
                AuditAction=NS(EMI_PAYMENT_SUCCESS="paid"))
    lifecycle = NS(sync_repayment=AsyncMock(side_effect=close), require_status=Mock(),
                   REPAYMENT_STATUSES=("DISBURSED",))
    with monkeypatch.context() as patch:
        patch.setitem(sys.modules, "app", NS(models=models, lifecycle=lifecycle))
        patch.setitem(sys.modules, "app.services.audit", NS(log_audit=AsyncMock()))
        spec = importlib.util.spec_from_file_location(
            "settlement_test", ROOT / "backend/app/services/repayment_settlement.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return module


def test_receipt_race_and_rollback(service, tmp_path):
    async def run():
        engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'synthetic.db'}")
        sessions = async_sessionmaker(engine)
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            await conn.exec_driver_sql((ROOT / "database/migrations/repayment_receipts.sql").read_text())
        async with sessions.begin() as db:
            for i in ("a", "b"):
                db.add(Loan(id=i, user_id="test", lifecycle_status="DISBURSED"))
                db.add(Emi(id=i, application_id=i, emi_number=1, emi_amount=25, payment_status="DUE"))

        async def pay(target="a", key="k", method="UPI", customer="test", ref=None):
            async with sessions() as db:
                return await service.settle(db, customer, NS(repayment_id=target,
                    payment_method=method, payment_reference=ref), key)

        try:
            first, second = await asyncio.gather(pay(), pay())
            assert first["payment_reference"] == second["payment_reference"]
            service.log_audit.assert_awaited_once()
            service.lifecycle.sync_repayment.assert_awaited_once()
            for kwargs in [dict(target="b"), dict(method="CARD"), dict(key="other"),
                           dict(target="b", key="other", ref=first["payment_reference"]),
                           dict(customer="other")]:
                with pytest.raises(HTTPException) as err:
                    await pay(**kwargs)
                assert err.value.status_code == (403 if "customer" in kwargs else 409)

            service.log_audit.side_effect = RuntimeError("audit unavailable")
            with pytest.raises(RuntimeError):
                await pay("b", "fresh")
            async with sessions() as db:
                assert (await db.get(Emi, "b")).payment_status == "DUE"
                assert await db.scalar(text("SELECT count(*) FROM repayment_receipts")) == 1
                service.log_audit.side_effect = None
                body = NS(application_id="b", emi_number=1, amount=24,
                          payment_method="UPI", payment_reference="synthetic")
                with pytest.raises(HTTPException):
                    await service.settle(db, "test", body)
                body.amount = 25
                result = await service.settle(db, "test", body)
                assert result == await service.settle(db, "test", body)
        finally:
            await engine.dispose()
    asyncio.run(run())


@pytest.mark.parametrize("state", ["40001", "40P01", "55P03", "23503"])
def test_transaction_retry_budget(service, state):
    cause = Exception()
    cause.sqlstate = state
    error = OperationalError("statement", {}, cause)
    service._settle_once = AsyncMock(side_effect=error)
    db = AsyncMock()
    transient = state != "23503"
    with pytest.raises(HTTPException if transient else OperationalError) as err:
        asyncio.run(service.settle(db, "test", None))
    assert db.rollback.await_count == (3 if transient else 1)
    if transient:
        assert err.value.status_code == 503
    db.commit.assert_not_awaited()
