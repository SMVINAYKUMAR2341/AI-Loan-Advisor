"""Figures computed from stored applications, disbursements and repayments (bugfix 2.59, 2.60).

The public ``GET /site/stats`` (landing page) and the admin
``GET /admin/dashboard/stats`` and ``GET /admin/reports/stats`` (charts) read
every figure from here:

* An application's stage is ``loan_applications.lifecycle_status`` and its
  decision is derived with ``app.lifecycle.decision_for``. Processed
  applications are the ones past SUBMITTED, that is with a credit decision.
* Disbursed money is the sum of ``disbursements.amount`` (the net amount paid
  out) over the disbursements that are not FAILED.
* Collected money is the sum of the PAID EMIs in ``repayments``
  (``payment_amount``, or the EMI amount for a PAID row without one).
* Months are calendar months in Indian Standard Time, the time zone of the
  disbursement date (``app.disbursement.BUSINESS_TZ``).

Without data the figures are zeros and the lists are empty, never sample values.
"""

from __future__ import annotations

import calendar
import time
from datetime import date, datetime, timezone
from typing import Any, Optional

from sqlalchemy import and_, func, literal_column, not_, or_, select

from app import models
from app.services.review_scope import in_queue
from app import lifecycle
from app.disbursement import BUSINESS_TZ

FAILED = "FAILED"
PAID = "PAID"
OVERDUE = "OVERDUE"

# Months in the admin trend charts, the current month included.
TREND_MONTHS = 6
# The landing figures are public, so they are computed at most once per this many seconds.
LANDING_CACHE_SECONDS = 300
# IANA name of BUSINESS_TZ (UTC+05:30, no daylight saving time), for grouping by month in SQL.
BUSINESS_TZ_NAME = "Asia/Kolkata"

# Order and colours of the decisions in the status distribution charts.
DECISION_ORDER = (
    lifecycle.PENDING_REVIEW,
    lifecycle.DOCUMENTS_REQUIRED,
    lifecycle.APPROVED,
    lifecycle.DISBURSED,
    lifecycle.REJECTED,
    lifecycle.SUBMITTED,
)
DECISION_COLORS = {
    lifecycle.PENDING_REVIEW: "#F59E0B",
    lifecycle.DOCUMENTS_REQUIRED: "#3B82F6",
    lifecycle.APPROVED: "#10B981",
    lifecycle.DISBURSED: "#14B8A6",
    lifecycle.REJECTED: "#EF4444",
}
OTHER_COLOR = "#6B7280"

_landing_cache: Optional[tuple[float, dict[str, Any]]] = None


def _not_failed():
    return models.Disbursement.status.is_distinct_from(FAILED)


def _paid():
    return models.Repayment.payment_status == PAID


def _collected_amount():
    return func.coalesce(models.Repayment.payment_amount, models.Repayment.emi_amount)


def _month_of(column):
    """First moment of the IST calendar month of a timestamptz column.

    The arguments are SQL literals, not parameters, so the same expression in
    SELECT and GROUP BY renders identically.
    """
    return func.date_trunc(
        literal_column("'month'"),
        func.timezone(literal_column(f"'{BUSINESS_TZ_NAME}'"), column),
    )


async def disbursed_total(db) -> float:
    """Amount paid out by the disbursements that are not FAILED."""
    value = await db.scalar(
        select(func.coalesce(func.sum(models.Disbursement.amount), 0)).where(_not_failed())
    )
    return round(float(value or 0), 2)


async def collected_total(db) -> float:
    """Amount of the EMIs paid."""
    value = await db.scalar(
        select(func.coalesce(func.sum(_collected_amount()), 0)).where(_paid())
    )
    return round(float(value or 0), 2)


async def decision_counts(db) -> dict[str, int]:
    """Applications per derived decision; an application without one counts under its status."""
    status = models.LoanApplication.lifecycle_status
    counts: dict[str, int] = {}
    for lifecycle_status, count in (await db.execute(select(status, func.count()).where(in_queue()).group_by(status))).all():
        decision = lifecycle.decision_for(lifecycle_status, lifecycle_status)
        counts[decision] = counts.get(decision, 0) + count
    return counts


def approval_rate(counts: dict[str, int], total: int) -> float:
    """Percent of the applications approved, the disbursed ones included."""
    approved = counts.get(lifecycle.APPROVED, 0) + counts.get(lifecycle.DISBURSED, 0)
    return round(approved / total * 100, 1) if total else 0.0


def status_distribution(counts: dict[str, int]) -> list[dict[str, Any]]:
    """Pie chart slices ``{name, value, color}``, one per decision with applications."""

    def position(decision: str) -> tuple[int, str]:
        rank = DECISION_ORDER.index(decision) if decision in DECISION_ORDER else len(DECISION_ORDER)
        return rank, str(decision)

    return [
        {
            "name": str(decision).replace("_", " ").title(),
            "value": counts[decision],
            "color": DECISION_COLORS.get(decision, OTHER_COLOR),
        }
        for decision in sorted(counts, key=position)
        if counts[decision] > 0
    ]


def trend_window(today: date, months: int = TREND_MONTHS) -> list[tuple[int, int]]:
    """``(year, month)`` of the last ``months`` calendar months, oldest first, ending with today's."""
    window = []
    year, month = today.year, today.month
    for _ in range(months):
        window.append((year, month))
        year, month = (year - 1, 12) if month == 1 else (year, month - 1)
    return window[::-1]


async def monthly_trends(
    db, months: int = TREND_MONTHS, now: Optional[datetime] = None
) -> list[dict[str, Any]]:
    """Per IST month: applications created, disbursements (count and amount) and EMIs collected.

    Items ``{month, applications, disbursements, disbursementCount, emiCollected}``
    (``disbursements`` is an amount), oldest first and ending with the current
    month. The list is empty when every figure in the window is zero.
    """
    now = now or datetime.now(timezone.utc)
    window = trend_window(now.astimezone(BUSINESS_TZ).date(), months)
    start = datetime(window[0][0], window[0][1], 1, tzinfo=BUSINESS_TZ)
    figures = {
        key: {"applications": 0, "disbursements": 0.0, "disbursementCount": 0, "emiCollected": 0.0}
        for key in window
    }

    def add(month_start: datetime, field: str, value) -> None:
        key = (month_start.year, month_start.month)
        if key in figures:
            figures[key][field] += value

    created = models.LoanApplication.created_at
    month = _month_of(created)
    for month_start, count in (
        await db.execute(select(month, func.count()).where(created >= start, in_queue()).group_by(month))
    ).all():
        add(month_start, "applications", count)

    paid_out_at = func.coalesce(models.Disbursement.processed_at, models.Disbursement.created_at)
    month = _month_of(paid_out_at)
    for month_start, count, amount in (
        await db.execute(
            select(month, func.count(), func.coalesce(func.sum(models.Disbursement.amount), 0))
            .where(_not_failed(), paid_out_at >= start)
            .group_by(month)
        )
    ).all():
        add(month_start, "disbursementCount", count)
        add(month_start, "disbursements", float(amount))

    paid_at = models.Repayment.payment_date
    month = _month_of(paid_at)
    for month_start, amount in (
        await db.execute(
            select(month, func.coalesce(func.sum(_collected_amount()), 0))
            .where(_paid(), paid_at >= start)
            .group_by(month)
        )
    ).all():
        add(month_start, "emiCollected", float(amount))

    if not any(value for item in figures.values() for value in item.values()):
        return []
    return [
        {
            "month": calendar.month_abbr[month_number],
            "applications": figures[(year, month_number)]["applications"],
            "disbursements": round(figures[(year, month_number)]["disbursements"], 2),
            "disbursementCount": figures[(year, month_number)]["disbursementCount"],
            "emiCollected": round(figures[(year, month_number)]["emiCollected"], 2),
        }
        for year, month_number in window
    ]


async def emi_summary(db, today: Optional[date] = None) -> dict[str, Any]:
    """EMIs of the stored schedules: paid, due and overdue counts, collected and outstanding amounts.

    An unpaid EMI is overdue when its status is OVERDUE or its due date is
    before today (IST); the other unpaid EMIs are due.
    """
    today = today or datetime.now(BUSINESS_TZ).date()
    repayment = models.Repayment
    paid = _paid()
    unpaid = repayment.payment_status.is_distinct_from(PAID)
    late = or_(repayment.payment_status.is_not_distinct_from(OVERDUE), repayment.due_date < today)
    row = (
        await db.execute(
            select(
                func.count().filter(paid),
                func.count().filter(and_(unpaid, not_(late))),
                func.count().filter(and_(unpaid, late)),
                func.coalesce(func.sum(_collected_amount()).filter(paid), 0),
                func.coalesce(func.sum(repayment.emi_amount).filter(unpaid), 0),
            ).select_from(repayment)
        )
    ).one()
    return {
        "paid": int(row[0] or 0),
        "due": int(row[1] or 0),
        "overdue": int(row[2] or 0),
        "collected": round(float(row[3] or 0), 2),
        "outstanding": round(float(row[4] or 0), 2),
    }


async def landing_stats(db) -> dict[str, Any]:
    """Applications processed and amount disbursed, recomputed at most every LANDING_CACHE_SECONDS.

    Small and zero figures are returned as they are (design: Open Questions 9).
    """
    global _landing_cache
    moment = time.monotonic()
    if _landing_cache is not None and moment - _landing_cache[0] < LANDING_CACHE_SECONDS:
        return dict(_landing_cache[1])
    processed = await db.scalar(
        select(func.count())
        .select_from(models.LoanApplication)
        .where(models.LoanApplication.lifecycle_status != lifecycle.SUBMITTED, in_queue())
    )
    figures = {
        "applications_processed": int(processed or 0),
        "amount_disbursed": await disbursed_total(db),
        "as_of": datetime.now(timezone.utc),
    }
    _landing_cache = (moment, figures)
    return dict(figures)
