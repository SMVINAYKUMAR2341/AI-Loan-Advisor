"""Canonical model categories and payment metrics. No score or lending thresholds."""
from typing import Annotated
from pydantic import BeforeValidator

PURPOSES = {"PERSONAL", "MEDICAL", "EDUCATION", "VENTURE", "HOMEIMPROVEMENT", "DEBTCONSOLIDATION"}


MANUAL_PURPOSES = {"HOME", "VEHICLE", "WEDDING"}


def canonical_purpose(value: str) -> str:
    if not isinstance(value, str):
        raise ValueError("Select a supported loan purpose")
    key = "".join(value.upper().split()).replace("_", "").replace("-", "")
    if key == "BUSINESS":
        key = "VENTURE"
    if key not in PURPOSES | MANUAL_PURPOSES:
        raise ValueError("Select a supported loan purpose")
    return key


LoanPurpose = Annotated[str, BeforeValidator(canonical_purpose)]


def obligations(income: float, debt: float, emi: float) -> dict:
    """Ratios are percentages. Missing income must never imply zero debt burden."""
    if income <= 0 or debt < 0 or emi < 0:
        raise ValueError("Positive income and non-negative payments required")
    return {
        "monthly_income": income,
        "annual_income": income * 12,
        "debt_to_income_ratio": round(100 * debt / income, 2),
        "emi_to_income_ratio": round(100 * emi / income, 2),
        "foir": round(100 * (debt + emi) / income, 2),
        "remaining": round(income - debt - emi, 2),
    }

