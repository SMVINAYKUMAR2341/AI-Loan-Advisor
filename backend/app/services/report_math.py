"""Use the same paisa rounding, closing adjustment and calendar as payout."""
from datetime import date
from decimal import Decimal, InvalidOperation


def number(v):
    try:
        value = Decimal(str(v))
        if value.is_finite() and abs(value) < 10**19:
            return value
    except (InvalidOperation, ValueError):
        pass
    return None


def schedule(principal, annual, months):
    from app.services.emi_schedule import Terms, build_emi_schedule, formula_emi, money
    p, r, n = map(number, (principal, annual, months))
    if None in (p, r, n) or p <= 0 or not 0 <= r <= 100 or not 1 <= n <= 1200 or n != int(n):
        return []
    p, n = money(p), int(n)
    try:
        emi = formula_emi(p, r, n)
        return build_emi_schedule(Terms(p, Decimal(0), p, r, n, emi), date(2000, 1, 1))
    except (ValueError, ArithmeticError):
        return []


def rupees(value):
    from app.services.emi_schedule import money
    if value is None:
        return "Not available"
    v = money(value)
    digits, fraction = f"{abs(v):.2f}".split(".")
    tail, head = digits[-3:], digits[:-3]
    while head:
        tail = head[-2:] + "," + tail
        head = head[:-2]
    return ("-" if v < 0 else "") + "₹" + tail + ("." + fraction if fraction != "00" else "")
