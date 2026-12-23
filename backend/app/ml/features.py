"""Lightweight checks shared by the API and inference worker."""
from math import isfinite


class InvalidFeatures(ValueError):
    pass


def validate_features(features):
    for key, default, lower, upper in (
        ("monthly_income", None, 0, 1e12),
        ("loan_amount", None, 0, 1e12),
        ("monthly_debt_payments", 0, 0, 1e12),
        ("coapplicant_income", 0, 0, 1e12),
        ("loan_duration", 60, 1, 360),
        ("age", 30, 18, 100),
        ("experience", 5, 0, 100),
        ("job_tenure", 2, 0, 100),
        ("number_of_dependents", 0, 0, 1e6),
        ("cibil_score", None, 300, 900),
    ):
        value = features.get(key, default)
        if value is None and key in ("coapplicant_income", "cibil_score"):
            continue
        if (type(value) not in (int, float) or not lower <= value <= upper
                or not isfinite(value) or (key in ("monthly_income", "loan_amount") and not value)
                or (upper < 1e12 and int(value) != value)):
            raise InvalidFeatures(key)
    for key, choices in (
        ("education_level", ("Bachelor", "Master", "Associate", "High School", "PhD", "HighSchool", "Doctorate")),
        ("home_ownership_status", ("Rent", "Own", "Mortgage", "Other", "RENT", "OWN", "MORTGAGE", "OTHER")),
        ("previous_loan_defaults", ("No", "Yes")),
    ):
        if features.get(key, choices[0]) not in choices:
            raise InvalidFeatures(key)
