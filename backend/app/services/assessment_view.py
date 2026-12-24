"""Read current submitted assessment without overwriting the original prediction row."""
from types import SimpleNamespace


def assessed_terms(loan):
    """Offer acceptance changes the live principal and term after scoring."""
    features = getattr(loan, "features_json", None) or {}
    details = (features.get("revision_prediction") or {}).get("loan_details") or {}
    return (details.get("amount", features.get("loan_amount", loan.loan_amount)),
            details.get("duration_months", features.get("loan_duration", loan.loan_duration)))


def current_prediction(loan, original):
    result = (getattr(loan, "features_json", None) or {}).get("revision_prediction")
    if not result or original is None:
        return original
    return SimpleNamespace(
        id=original.id, application_id=loan.id,
        approval_probability=result["approval_probability"],
        ml_probability=result.get("ml_probability"),
        decision=result["decision"], decision_reason=result["decision_reason"],
        interest_rate=result["interest_rate"]["annual"], emi=result["emi"]["monthly"],
        total_repayment=result["emi"]["total_repayment"], total_interest=result["emi"]["total_interest"],
        credit_score_band=result["credit_score"]["display"], credit_rating=result["credit_score"]["rating"],
        shap_summary=result.get("explanations", []), model_version=result.get("model_version") or "unknown",
    )
