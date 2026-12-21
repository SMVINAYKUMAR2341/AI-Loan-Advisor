"""Exercise the outbox without loading application configuration or opening sockets."""
import asyncio
import runpy
import smtplib
import sys
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from sqlalchemy import Column, String
from sqlalchemy.orm import declarative_base


@pytest.fixture
def worker(monkeypatch):
    services = Path(__file__).resolve().parents[1] / "backend/app/services"
    base = declarative_base()

    class Notification(base):
        __tablename__ = "test_notice"
        message = Column(String, primary_key=True)
        application_id = Column(String)
        user_id = Column(String)
        trigger = Column(String)
        type = Column(String)

    models = NS(Notification=Notification, LoanApplication=object, User=str)
    custody = NS(IST=UTC, ledger=lambda data: data,
                 tracking=lambda *_: [{"completed": False}])
    package = NS(custody=custody)
    app = NS(database=NS(Base=base), lifecycle=NS(CLOSED="closed"),
             models=models, services=package)
    monkeypatch.setitem(sys.modules, "app", app)
    monkeypatch.setitem(sys.modules, "app.services", package)
    monkeypatch.setitem(sys.modules, "app.services.underwriting", NS(Case=dict, read=lambda x: x))
    queue = package.mail_queue = NS(**runpy.run_path(str(services / "mail_queue.py")))
    deliver = runpy.run_path(str(services / "custody_reminders.py"))["deliver"]
    for key in ("HOST", "USER", "PASSWORD", "FROM", "PORT"):
        monkeypatch.setenv("PARTICIPANT_SMTP_" + key, "465" if key == "PORT" else "fake@example.invalid")
    smtp = Mock()
    smtp.send_message.return_value = {}
    monkeypatch.setattr(smtplib, "SMTP_SSL", Mock(return_value=smtp))
    job = queue.Reminder(application_id=uuid4(), owner_id=uuid4(), trigger="RETURN_test",
                         state="pending", attempts=0)
    case = dict(custody_version=1, visits=[])
    rows = {object: NS(user_id=job.owner_id, lifecycle_status="closed"),
            dict: case, str: NS(email="recipient@example.invalid")}
    db = NS(get=AsyncMock(side_effect=lambda model, *a, **kw: rows[model]), add=Mock())

    def step():
        db.scalar = AsyncMock(side_effect=[job, "Synthetic reminder"])
        assert asyncio.run(queue.process_one(db, deliver))

    return step, job, smtp, db, case


def test_retry_then_accept_even_if_quit_fails(worker):
    step, job, smtp, db, _ = worker
    smtp.send_message.side_effect = [smtplib.SMTPDataError(451, b"later"), {}]
    smtp.quit.side_effect = smtplib.SMTPResponseException(421, b"closing")
    before = datetime.now(UTC)
    step()
    assert job.state == "pending" and (job.due - before).total_seconds() >= 60
    db.add.assert_not_called()
    step()
    assert (job.state, job.attempts) == ("sent", 2)
    assert smtp.send_message.call_args.args[0]["To"] == "recipient@example.invalid"
    db.add.assert_called_once()
    assert db.add.call_args.args[0].type == "email"


def test_release_during_backoff(worker):
    step, job, smtp, db, case = worker
    smtp.send_message.side_effect = TimeoutError()
    step()
    case["released"] = True
    step()
    assert (job.state, job.attempts) == ("cancelled", 1)
    smtp.send_message.assert_called_once()
    db.add.assert_not_called()


def test_exhaustion(worker):
    step, job, smtp, db, _ = worker
    smtp.login.side_effect = ConnectionResetError()
    for attempt in range(1, 6):
        before = datetime.now(UTC)
        step()
        assert job.state == ("failed" if attempt == 5 else "pending")
        assert (job.due - before).total_seconds() >= 30 * 2 ** attempt
    assert smtp.close.call_count == 5
    db.add.assert_not_called()
