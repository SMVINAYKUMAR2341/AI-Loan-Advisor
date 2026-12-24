"""Loan review worklist. Unreviewed cases are shared until first review."""
from sqlalchemy import exists, select
from fastapi import HTTPException
from app import lifecycle, models


def collecting(loan):
    return loan.lifecycle_status in lifecycle.OFFICER_REVIEW_STATUSES and bool(
        (loan.features_json or {}).get("underwriting")
    )


def submitted(loan):
    return bool((loan.features_json or {}).get("review_submitted"))


def paused(loan):
    return (loan.features_json or {}).get("review_paused") is True


def affected_checks(changed):
    dependencies = {
        "loan_amount": {"prediction", "affordability", "offer", "emi"},
        "loan_duration": {"emi", "affordability"},
        "monthly_income": {"income", "affordability", "underwriting"},
        "monthly_debt_payments": {"affordability", "underwriting"},
        "employment_status": {"employment", "income", "underwriting"},
        "bank_account": {"bank"},
        "identity_documents": {"kyc"},
        "collateral": {"valuation", "ownership", "owner_consent"},
        "co_borrower": {"participant_verification", "joint_eligibility"},
        "guarantor": {"guarantee_assessment", "guarantor_consent"},
    }
    return set().union(*(dependencies[key] for key in changed))


def require_submitted(loan):
    if paused(loan):
        raise HTTPException(409, "Review paused by customer")
    if collecting(loan) and not submitted(loan):
        raise HTTPException(409, "Waiting for customer submission")


def reopen(loan):
    if collecting(loan) and submitted(loan):
        loan.features_json = {**loan.features_json, "review_submitted": False}


def in_queue():
    loan = models.LoanApplication
    return ~loan.features_json.contains({"review_paused": True}) & (
        ~loan.lifecycle_status.in_(lifecycle.OFFICER_REVIEW_STATUSES)
        | ~loan.features_json.contains({"underwriting": True})
        | loan.features_json.contains({"review_submitted": True})
    )


def missing_materials(case):
    missing = []
    def supplied(key):
        return case["files"].get(key) and case["reviews"].get(key, {}).get("status") != "Corrections"

    if not case["details"] or not supplied("purpose"):
        missing.append("Purpose details and supporting document")
    for key, person in case["roles"].items():
        if not person.get("accepted") or not supplied(key):
            missing.append(key.replace("-", " ").capitalize() + " consent and evidence")
    assets = case["assets"]
    if case["secured"] and not assets:
        missing.append("Collateral details")
    for key, asset in assets.items():
        if not supplied(key):
            missing.append(asset["kind"] + " ownership records")
    kind = {"HOME": "Residential property", "VEHICLE": "Vehicle"}.get(case["product"])
    if kind and not any(x["kind"] == kind and x["financed"] for x in assets.values()):
        missing.append("Financed asset details")
    return missing



def visible_case(officer_id):
    review = models.OfficerReview
    linked = select(review.id).where(review.application_id == models.LoanApplication.id).correlate(models.LoanApplication)
    return in_queue() & (~exists(linked) | exists(linked.where(review.officer_id == officer_id)))
