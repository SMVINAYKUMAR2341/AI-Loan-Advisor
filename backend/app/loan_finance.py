"""Financial annexures for the pre-disbursement agreement."""
from datetime import date
from decimal import Decimal

from app.disbursement import Terms, build_emi_schedule, money


def _effective_apr(net, rows):
    """Solve for the monthly discount factor, then compound for one year."""
    low, high = Decimal(0), Decimal(1)
    for _ in range(96):
        factor = (low + high) / 2
        present = Decimal(0)
        for row in reversed(rows):
            present = (present + row.emi) * factor
        if present < net:
            low = factor
        else:
            high = factor
    return (high ** -12 - 1) * 100


def finance(amount, rate, months, emi, fee) -> tuple[list[tuple[str, str, str]], float]:
    principal, fee, emi = money(amount), money(fee or 0), money(emi)
    net = principal - fee
    rate = Decimal(str(rate))
    if not (0 <= fee < principal and rate.is_finite() and rate >= 0
            and emi > 0 and int(months) == months and months > 0):
        raise ValueError("Invalid loan terms or non-positive net disbursement")
    terms = Terms(principal, fee, net, rate, int(months), emi)
    # Only month numbers are disclosed until the payout date is known.
    rows = build_emi_schedule(terms, date(2000, 1, 1))
    total = sum(row.emi for row in rows)
    apr = _effective_apr(net, rows)
    body = "\n".join([
        f"Sanctioned principal (INR): {principal:.2f}",
        f"Processing fee withheld (INR): {fee:.2f}",
        f"Net disbursement (INR): {net:.2f}",
        f"Annual interest on reducing balance: {rate:f}%",
        f"Effective APR: {apr:.2f}%",
        "APR compounds the monthly return on net proceeds over 12 months.",
        "It includes the processing fee and assumes all payments are on time.",
        f"Monthly instalments: {len(rows)}",
        f"First instalment (INR): {rows[0].emi:.2f}",
        f"Final instalment (INR): {rows[-1].emi:.2f}",
        f"Total interest (INR): {total - principal:.2f}",
        f"Total borrowing cost including fee (INR): {total - net:.2f}",
        f"Total payable in instalments (INR): {total:.2f}",
        "The first payment falls due one month after disbursement.",
        "Payment dates follow the payout day, or month-end for shorter months.",
    ])
    pages = [("Key Facts Statement (KFS)", body,
              "Check net proceeds, APR and repayments. The fee is deducted once.")]
    header = f"{'Month':>5} {'EMI':>17} {'Principal':>17} {'Interest':>17} {'Balance':>17}"
    for start in range(0, len(rows), 16):
        group = rows[start:start + 16]
        lines = [header]
        for row in group:
            lines.append(f"{row.number:5} {row.emi:17.2f} {row.principal:17.2f} "
                         f"{row.interest:17.2f} {row.outstanding:17.2f}")
        pages.append((f"Amortization (INR) - months {start + 1} to {group[-1].number}",
                      "\n".join(lines),
                      "Balance is principal remaining after each monthly payment."))
    if any(len(line) > 78 for page in pages for field in page for line in field.splitlines()):
        raise ValueError("Loan figures exceed agreement column width")
    return pages, float(total)
