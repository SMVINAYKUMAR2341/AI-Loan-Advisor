"""Conservative fallback for when the local language model is unavailable.

This is intentionally not a substitute for current lender or scheme data.
"""


import re
import unicodedata


def fallback_response(query: str) -> str:
    text = query.strip().lower()
    if re.fullmatch(r"(?:hello|hi|hey|namaste)[!. ]*", text):
        return "Hello. I can explain loan terms, EMI calculations, and how to use this service. For current rates or scheme eligibility, please check the lender or official scheme source."
    if "emi" in text and any(word in text for word in ("formula", "calculate", "calculation")):
        return "A fixed-rate EMI is calculated from the principal, monthly interest rate, and number of monthly instalments. Share the loan amount, annual rate, and tenure if you want an estimate; confirm the final schedule with the lender."
    if any(word in text for word in ("rate", "interest", "scheme", "subsidy", "eligible", "eligibility")):
        return "I can’t verify current lender rates or scheme eligibility here. Check the lender or official scheme website for current terms; eligibility depends on that provider’s rules and your documents."
    return "I’m unable to reach the local assistant right now. I can help with general loan terms, EMI concepts, or navigating this service. For account-specific help, use the secure support channel."

# Closed, version-controlled sources. Never ingest customer text or uploaded files.
GUIDES = {
    "Products": ("product products loan loans home education vehicle personal", "Compare the loan purpose, tenure, fees and total repayment in the product catalogue. Confirm availability with the lender."),
    "Eligibility": ("eligibility eligible qualify income score credit approval", "Eligibility depends on lender rules and verified information. An estimate is not an approval. Check your application for the review result."),
    "EMI": ("emi emis instalment installment calculate formula", "EMI means Equated Monthly Instalment. For a fixed rate the calculation uses principal, monthly interest rate and number of monthly instalments. Check the lender's schedule."),
    "Repayments": ("repay repayment repayments overdue pay payment payments", "Open Repayments to review the schedule and payment history. If a payment is missing, contact Support before retrying."),
    "Documents": ("document documents upload kyc pan aadhaar", "Check the application checklist for required identity and income evidence. Use the secure document upload, never chat."),
    "Application FAQ": ("status application applications track decision", "Open Loans in your dashboard to check application progress. Only an authorised reviewer can make a lending decision."),
    "Support": ("support agent human ticket help complaint dispute", "Open Support in your dashboard to create a ticket or follow replies. Never send PINs, passwords or OTPs."),
}


def retrieve(query: str) -> list[str]:
    words = set(re.findall(r"[a-z]+", query.lower()))
    scores = {title: len(words.intersection(keys.split())) for title, (keys, _) in GUIDES.items()}
    return [title for title in sorted(scores, key=scores.get, reverse=True) if scores[title]][:2]


_PRIVATE = re.compile(
    r"(?i)(?:\b(?:password|passcode|pin|otp|secret|token|bearer|cvv)\b[ \t]*(?:is\b)?[ :=#-]*\S+)"
    r"|[\w.+-]+@[\w.-]+|\b[a-z]{5}\d{4}[a-z]\b|\b[a-z]{4}0\w{6}\b"
    r"|eyJ[\w-]+\.[\w-]+\.[\w-]+|\+?\d(?:[ .()\t-]*\d){3,}"
)


def redact(value: str) -> str:
    return _PRIVATE.sub("[redacted]", unicodedata.normalize("NFKC", value))
