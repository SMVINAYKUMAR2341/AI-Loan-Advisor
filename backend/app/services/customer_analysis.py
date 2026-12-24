"""Read-only customer projection of a saved application. Never invokes inference."""
from app.services.assessment_view import assessed_terms, current_prediction
from app.services.loan_documents import Folio, cash
from app.services.affordability import obligations


def snapshot(application) -> dict:
    amount, months = assessed_terms(application)
    prediction = current_prediction(application, application.prediction)
    income = application.monthly_income
    debt = application.monthly_debt_payments
    emi = prediction.emi
    budget = None
    if income and income > 0 and debt is not None and emi is not None:
        budget = obligations(float(income), float(debt), float(emi))
    features = application.features_json or {}
    return {
        "reference": str(application.id)[:8].upper(),
        "created_at": application.created_at.isoformat(),
        "amount": amount,
        "months": months,
        "rate": prediction.interest_rate,
        "emi": emi,
        "total_interest": prediction.total_interest,
        "total_repayment": prediction.total_repayment,
        "budget": budget,
        "joint": bool(features.get("joint_requested") or features.get("coapplicant_income")),
        "rules_only": prediction.model_version == "rules_only",
    }


def customer_pdf(data: dict) -> bytes:
    """Private payment illustration. No personal IDs, simulated scores or officer notes."""
    pdf = Folio("Application estimate", data["reference"], "Private illustration")
    pdf.start("Submitted    /    " + data["created_at"][:10], "Application estimate")
    pdf.strip([("Requested", cash(data["amount"])), ("Monthly EMI", cash(data["emi"])),
               ("Term", f"{data['months']} months" if data["months"] else "Unavailable")])
    pdf.heading("Projected cost")
    pdf.table([("Estimated annual rate", f"{data['rate']}%" if data["rate"] is not None else "Unavailable"),
               ("Total interest", cash(data["total_interest"])), ("Total repayment", cash(data["total_repayment"]))])
    b = data["budget"]
    if b:
        pdf.heading("Applicant budget at submission")
        pdf.table([("New instalment / income", f"{b['emi_to_income_ratio']}%"),
                   ("All debt payments / income", f"{b['foir']}%"),
                   ("Balance before living expenses", cash(b["remaining"]))])
    notes = []
    if data["joint"]:
        notes.append("Budget ratios use the primary applicant's income and debt only.")
    if data["rules_only"]:
        notes.append("The model was unavailable. These figures use calculation rules only.")
    notes.append("Fees and taxes are excluded. This planning illustration is not a sanction, a lender offer, a credit bureau report or a Key Facts Statement.")
    pdf.paragraph(" ".join(notes), 10, True)
    pdf.check()
    return bytes(pdf.output())
