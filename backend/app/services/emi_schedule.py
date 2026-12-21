"""Shared payout and report arithmetic with no database or runtime settings."""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, ROUND_HALF_UP

from dateutil.relativedelta import relativedelta

_PAISA = Decimal("0.01")


def money(value) -> Decimal:
    """A rupee amount as a Decimal rounded half up to the paisa."""
    return Decimal(str(value)).quantize(_PAISA, rounding=ROUND_HALF_UP)


def rupees(value) -> str:
    return f"Rs.{money(value):,.2f}"


@dataclass(frozen=True)
class Terms:
    """The loan agreement's figures that the payout and its EMI schedule use."""

    principal: Decimal
    processing_fee: Decimal
    net_amount: Decimal  # principal minus processing fee: the amount paid out
    annual_rate: Decimal  # percent per year
    tenure_months: int
    emi: Decimal


@dataclass(frozen=True)
class Instalment:
    number: int
    due_date: date
    emi: Decimal
    principal: Decimal
    interest: Decimal
    outstanding: Decimal  # principal still owed after this instalment


def agreement_terms(agreement) -> Terms:
    principal = money(agreement.loan_amount)
    fee = money(agreement.processing_fee or 0)
    return Terms(
        principal=principal,
        processing_fee=fee,
        net_amount=principal - fee,
        annual_rate=Decimal(str(agreement.interest_rate)),
        tenure_months=int(agreement.tenure_months),
        emi=money(agreement.emi_amount),
    )


def formula_emi(principal: Decimal, annual_rate: Decimal, tenure_months: int) -> Decimal:
    """P * r * (1 + r)^n / ((1 + r)^n - 1), rounded to the paisa; P / n without interest."""
    rate = annual_rate / Decimal(1200)
    if rate == 0:
        return money(principal / tenure_months)
    growth = (1 + rate) ** tenure_months
    return money(principal * rate * growth / (growth - 1))


def build_emi_schedule(terms: Terms, disbursed_on: date) -> list[Instalment]:
    """The instalments of ``terms`` for a loan disbursed on ``disbursed_on`` (module docstring).

    Raises ValueError when the EMI does not repay the principal over the tenure.
    """
    rate = terms.annual_rate / Decimal(1200)
    outstanding = terms.principal
    schedule = []
    for number in range(1, terms.tenure_months + 1):
        interest = money(outstanding * rate)
        if number < terms.tenure_months:
            principal = terms.emi - interest
            if principal <= 0 or principal > outstanding:
                raise ValueError(
                    f"an EMI of {rupees(terms.emi)} does not repay {rupees(terms.principal)} "
                    f"at {terms.annual_rate}% over {terms.tenure_months} months"
                )
        else:
            principal = outstanding
        outstanding -= principal
        schedule.append(Instalment(
            number=number,
            due_date=disbursed_on + relativedelta(months=number),
            emi=principal + interest,
            principal=principal,
            interest=interest,
            outstanding=outstanding,
        ))
    return schedule
