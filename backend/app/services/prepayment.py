"""Servicing projections and immutable schedule snapshots. Never accept a browser assertion of cleared funds."""
from datetime import date
from decimal import Decimal
from hashlib import sha256
import json

from sqlalchemy import JSON, Column, ForeignKey, Integer, String
from app import models
from app.services.emi_schedule import formula_emi, money


class Revision(models.Base):
    __tablename__ = "sandbox_schedule_revisions"
    id = Column(Integer, primary_key=True)
    application_id = Column(ForeignKey("loan_applications.id"), nullable=False, index=True)
    quote_id = Column(String(64), unique=True, nullable=False)
    before = Column(JSON, nullable=False)
    after = Column(JSON, nullable=False)
    receipt = Column(JSON, nullable=False)


def version(data):
    return sha256(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()


def _amount(value):
    number = Decimal(str(value))
    if not number.is_finite() or number < 0 or number != money(number):
        raise ValueError("Invalid monetary amount")
    return money(number)


def snapshot(rows):
    return [[str(r.id), r.emi_number, r.due_date.isoformat(),
             *[str(_amount(v)) for v in (r.principal_component, r.interest_component,
                                         r.outstanding_principal, r.emi_amount)]]
            for r in rows]


def quote(loan_id, terms, rows, started: date, today: date, amount=None, *,
          revised=None, settlements=()):
    """Estimate current-period interest pro rata over actual days in this EMI period."""
    rate = terms.annual_rate
    if not rate.is_finite() or rate < 0 or started > today or not rows:
        raise ValueError("Invalid agreement or disbursement")
    balance = _amount(terms.principal)
    if revised is not None and snapshot(rows) != revised:
        raise ValueError("Schedule differs from archived revision")
    previous = period_start = started
    pending, history = [], []
    for i, row in enumerate(rows, 1):
        principal, interest, closing, emi = map(_amount, (
            row.principal_component, row.interest_component, row.outstanding_principal, row.emi_amount))
        extra = str(row.id) in settlements
        if (row.emi_number != i or not row.due_date or row.due_date < previous
                or (row.due_date == previous and not extra and previous == period_start)
                or (extra and row.payment_status != "PAID")
                or principal <= 0 or emi != principal + interest or closing != balance - principal
                or (revised is None and (interest != money(balance * rate / 1200)
                    or (i < len(rows) and emi != terms.emi))) or row.late_fee):
            raise ValueError("Schedule or charges require reconciliation")
        history.append([row.id, i, row.due_date, principal, interest, closing, row.payment_status])
        if row.payment_status == "PAID":
            if pending or _amount(row.payment_amount or 0) != emi or row.due_date > today:
                raise ValueError("Reconcile payment history first")
            started = row.due_date
            if not extra:
                period_start = started
        elif (row.payment_status == "DUE" and row.due_date >= today and not row.payment_amount
              and not row.payment_reference and not row.payment_date):
            pending.append((i, row.due_date, emi, interest))
        else:
            raise ValueError("Resolve overdue, partial or pending payments first")
        previous, balance = row.due_date, closing
    if balance or not pending or (revised is None and len(rows) != terms.tenure_months):
        raise ValueError("No complete active schedule available")
    first, due, regular, _ = pending[0]
    outstanding = _amount(rows[first-1].principal_component) + _amount(rows[first-1].outstanding_principal)
    days = (due-period_start).days
    if days <= 0:
        raise ValueError("Invalid interest period")
    elapsed = Decimal((today-started).days) / days
    remaining = Decimal((due-today).days) / days
    accrued = pending[0][3] if today == due else money(outstanding * rate / 1200 * elapsed)
    current_interest = sum(item[3] for item in pending)
    base = version([loan_id, terms, history, period_start])
    result = dict(application_id=str(loan_id), schedule_version=base, as_of=today.isoformat(),
                  principal=outstanding, accrued_interest=accrued, foreclosure=outstanding + accrued,
                  remaining_interest=current_interest, remaining_months=len(pending),
                  current_emi=regular, estimates_only=True, options=[])
    if amount is not None:
        amount = _amount(amount)
        if not 0 < amount < outstanding:
            raise ValueError("Enter a positive principal payment below the outstanding balance")
        reduced = outstanding - amount
        # Discount the first, already partly accrued period before computing
        # a level payment. Otherwise long loans can finish several months early.
        monthly = rate / 1200
        equivalent = reduced * (1 + monthly * remaining) / (1 + monthly)
        for mode, payment in (("lower_emi", formula_emi(equivalent, rate, len(pending))),
                              ("shorter_term", regular)):
            balance = reduced
            schedule = []
            total = accrued
            for number, day, _, _ in pending:
                fraction = remaining if number == first else Decimal(1)
                interest = money(balance * rate / 1200 * fraction)
                principal = balance if number == len(rows) else min(balance, payment - interest)
                if principal <= 0:
                    if mode == "lower_emi":
                        break
                    raise ValueError("Payment leaves too small a balance for this schedule")
                balance -= principal
                total += interest
                schedule.append(dict(number=number + 1, due_date=day.isoformat(), emi=principal + interest,
                                     principal=principal, interest=interest, outstanding=balance))
                if not balance:
                    break
            if mode == "lower_emi" and (balance or len(schedule) != len(pending)):
                continue
            result["options"].append(dict(mode=mode, emi=schedule[0]["emi"], months=len(schedule),
                savings=current_interest-total, schedule=schedule,
                version=version([base, today, amount, mode, schedule])))
        result.update(prepayment=amount, payable_now=amount+accrued)
    result["quote_id"] = version(result)
    return result


def verified_revision(current, quote_id, mode, reference, lookup_cleared):
    """Pure settlement preparation, never a posting. Caller must regenerate current under
    loan lock and use a trusted ledger lookup, never request data. Persist the receipt
    uniquely and archive both versions atomically before changing active obligations.
    """
    if current["quote_id"] != quote_id or not reference.strip():
        raise ValueError("Missing reference or stale quote")
    option = next((o for o in current["options"] if o["mode"] == mode), None)
    if mode != "foreclosure" and option is None:
        raise ValueError("Invalid settlement option")
    expected = current["payable_now"] if option else current["foreclosure"]
    receipt = lookup_cleared(reference)
    if (not receipt or receipt.get("status") != "CLEARED" or receipt.get("currency") != "INR"
            or receipt.get("reference") != reference or receipt.get("quote_id") != quote_id
            or receipt.get("application_id") != current["application_id"] or receipt.get("mode") != mode
            or receipt.get("effective_date") != current["as_of"] or receipt.get("allocated") is not False
            or receipt.get("reconciled") is not True or receipt.get("terms_approved") is not True
            or receipt.get("amount") is None or _amount(receipt["amount"]) != expected):
        raise ValueError("Cleared payment does not match approved quote")
    return dict(reference=reference, previous_version=current["schedule_version"],
                version=option["version"] if option else version([quote_id, mode]),
                schedule=option["schedule"] if option else [], principal=expected-current["accrued_interest"],
                interest=current["accrued_interest"], foreclosure=option is None)
