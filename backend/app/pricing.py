"""Interest rate pricing of the loan prediction, and the range of rates it gives.

``loan_advisor.InterestRateCalculator.calculate`` prices every prediction with
``annual_rate``, and ``GET /site/config`` shows ``rate_range()``, so the landing
page reads its rates from the same table that prices the loans (bugfix 2.61).
The module has no heavy imports: the public endpoint does not load the ML stack.

Rate per annum = base rate (RBI repo rate + bank spread)
               + credit risk premium (by the average of the credit score band)
               + employment adjustment + tenure adjustment,
clamped to [MIN_RATE, MAX_RATE] and rounded to 2 decimals.

With the table below the rates run from 10.65% (average score 800 or more,
salaried, at most 84 months) to 18.00% (the clamp, reached for example below a
600 average score when not salaried).
"""

from typing import Optional, Sequence, Tuple

# RBI repo rate as of January 2026, and the nationalised bank spread over it.
RBI_REPO_RATE = 6.50
BANK_SPREAD = 4.40
# Base lending rate for personal loans (external benchmark linked rate): 10.90%.
BASE_RATE = RBI_REPO_RATE + BANK_SPREAD

# Credit risk premium: (lowest average credit score, premium), highest band first.
CREDIT_RISK_PREMIUMS: Sequence[Tuple[float, float]] = (
    (800, 0.00),  # Excellent: 10.90%
    (750, 0.60),  # Very good: 11.50%
    (700, 1.60),  # Good: 12.50%
    (650, 2.85),  # Fair: 13.75%
    (600, 4.50),  # 15.40%
)
LOWEST_CREDIT_RISK_PREMIUM = 6.60  # Below 600: 17.50%

# Employment stability: salaried discount, self-employed premium; any other
# status (unemployed) carries the high-risk adjustment.
EMPLOYMENT_ADJUSTMENTS = {"Employed": -0.25, "Self-Employed": 0.50}
OTHER_EMPLOYMENT_ADJUSTMENT = 1.00

# Tenure: (more than this many months, adjustment), longest first. Longer loans
# are a slightly higher risk for the bank; 84 months or less has none.
TENURE_ADJUSTMENTS: Sequence[Tuple[int, float]] = (
    (180, 0.50),  # more than 15 years
    (84, 0.25),   # more than 7 years
)
NO_TENURE_ADJUSTMENT = 0.0

# RBI permissible range for personal loans: best case, and high risk but approved.
MIN_RATE = 10.50
MAX_RATE = 18.00


def credit_risk_premium(average_score: float) -> float:
    for lowest_score, premium in CREDIT_RISK_PREMIUMS:
        if average_score >= lowest_score:
            return premium
    return LOWEST_CREDIT_RISK_PREMIUM


def employment_adjustment(employment_status: Optional[str]) -> float:
    return EMPLOYMENT_ADJUSTMENTS.get(employment_status, OTHER_EMPLOYMENT_ADJUSTMENT)


def tenure_adjustment(loan_duration: int) -> float:
    for longer_than, adjustment in TENURE_ADJUSTMENTS:
        if loan_duration > longer_than:
            return adjustment
    return NO_TENURE_ADJUSTMENT


def clamp(rate: float) -> float:
    """The rate limited to [MIN_RATE, MAX_RATE] and rounded to 2 decimals."""
    return round(max(MIN_RATE, min(MAX_RATE, rate)), 2)


def annual_rate(
    credit_score_band: Sequence[float], employment_status: Optional[str], loan_duration: int
) -> float:
    """Interest rate per annum (percent) for a credit score band ``(low, high, ...)``."""
    average_score = (credit_score_band[0] + credit_score_band[1]) / 2
    rate = (
        BASE_RATE
        + credit_risk_premium(average_score)
        + employment_adjustment(employment_status)
        + tenure_adjustment(loan_duration)
    )
    return clamp(rate)


def rate_range() -> Tuple[float, float]:
    """The lowest and the highest rate ``annual_rate`` gives (percent per annum).

    The credit band, the employment status and the tenure are independent
    inputs, so the extremes are the sums of the smallest and of the largest
    adjustments, clamped like every rate.
    """
    premiums = [premium for _, premium in CREDIT_RISK_PREMIUMS] + [LOWEST_CREDIT_RISK_PREMIUM]
    employment = [*EMPLOYMENT_ADJUSTMENTS.values(), OTHER_EMPLOYMENT_ADJUSTMENT]
    tenure = [adjustment for _, adjustment in TENURE_ADJUSTMENTS] + [NO_TENURE_ADJUSTMENT]
    lowest = BASE_RATE + min(premiums) + min(employment) + min(tenure)
    highest = BASE_RATE + max(premiums) + max(employment) + max(tenure)
    return clamp(lowest), clamp(highest)
