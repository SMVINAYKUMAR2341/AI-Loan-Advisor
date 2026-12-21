"""Conservative fallback for when the local language model is unavailable.

This is intentionally not a substitute for current lender or scheme data.
"""


def fallback_response(query: str) -> str:
    text = query.strip().lower()
    if any(greeting in text for greeting in ("hello", "hi", "hey", "namaste")):
        return "Hello. I can explain loan terms, EMI calculations, and how to use this service. For current rates or scheme eligibility, please check the lender or official scheme source."
    if "emi" in text and any(word in text for word in ("formula", "calculate", "calculation")):
        return "A fixed-rate EMI is calculated from the principal, monthly interest rate, and number of monthly instalments. Share the loan amount, annual rate, and tenure if you want an estimate; confirm the final schedule with the lender."
    if any(word in text for word in ("rate", "interest", "scheme", "subsidy", "eligible", "eligibility")):
        return "I can’t verify current lender rates or scheme eligibility here. Check the lender or official scheme website for current terms; eligibility depends on that provider’s rules and your documents."
    return "I’m unable to reach the local assistant right now. I can help with general loan terms, EMI concepts, or navigating this service. For account-specific help, use the secure support channel."
