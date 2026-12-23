"""Loan review worklist. Unreviewed cases are shared until first review."""
from sqlalchemy import exists, select
from app import models


def visible_case(officer_id):
    review = models.OfficerReview
    linked = select(review.id).where(review.application_id == models.LoanApplication.id).correlate(models.LoanApplication)
    return ~exists(linked) | exists(linked.where(review.officer_id == officer_id))
