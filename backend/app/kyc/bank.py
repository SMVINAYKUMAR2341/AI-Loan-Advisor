"""Preliminary checks only."""

from uuid import uuid4
import re
from difflib import SequenceMatcher
from typing import Any

from app.core.settings import get_settings

IFSC_PATTERN = re.compile(r"^[A-Z]{4}0[A-Z0-9]{6}$")
ACCOUNT_PATTERN = re.compile(r"^\d{9,18}$")

_BANK_NAMES = {
    "HDFC": "HDFC Bank",
    "ICIC": "ICICI Bank",
    "SBIN": "State Bank of India",
    "AXIS": "Axis Bank",
    "KKBK": "Kotak Mahindra Bank",
    "UTIB": "Axis Bank",
    "PUNB": "Punjab National Bank",
    "BARB": "Bank of Baroda",
    "CNRB": "Canara Bank",
    "UBIN": "Union Bank of India",
    "IDFB": "IDFC First Bank",
    "YESB": "Yes Bank",
    "INDB": "IndusInd Bank",
}


def _normalize_name(name: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", (name or "").lower())).strip()


def name_similarity(a: str, b: str) -> float:
    """Return normalized similarity in [0, 1] between two person names."""
    na, nb = _normalize_name(a), _normalize_name(b)
    if not na or not nb:
        return 0.0
    # Preserve all initials while allowing "S. M. Vinay" and "Vinay SM".
    def parts(value):
        words = value.split()
        if len(words) > 1 and len(words[0]) == 1:
            end = 1
            while end < len(words) and len(words[end]) == 1:
                end += 1
            words = ["".join(words[:end]), *words[end:]]
        if len(words) > 1 and len(words[-1]) == 1:
            start = len(words) - 1
            while start and len(words[start - 1]) == 1:
                start -= 1
            words = [*words[:start], "".join(words[start:])]
        return sorted(words)

    if na == nb or parts(na) == parts(nb):
        return 1.0
    seq_ratio = SequenceMatcher(None, na, nb).ratio()
    ta, tb = set(na.split()), set(nb.split())
    if ta and tb:
        overlap = len(ta & tb) / max(len(ta), len(tb))
        return max(seq_ratio, overlap)
    return seq_ratio


def infer_bank_name(ifsc_code: str) -> str:
    prefix = (ifsc_code or "").upper()[:4]
    return _BANK_NAMES.get(prefix, f"{prefix} Bank" if prefix else "Bank")


def verify_bank_deterministic(
    *,
    application_id: str,
    account_number: str,
    ifsc_code: str,
    account_holder_name: str,
    profile_name: str,
) -> dict[str, Any]:
    """Deterministically verify IFSC, account format, and holder-name match."""
    ifsc = (ifsc_code or "").strip().upper()
    acct = (account_number or "").strip()
    threshold = float(get_settings().kyc_name_match_threshold)

    if not IFSC_PATTERN.match(ifsc):
        return {
            "account_verified": False, "preliminary_passed": False,
            "verification_id": None,
            "bank_name": None,
            "name_match_score": 0.0,
            "reason": "Invalid IFSC code format",
        }
    if not ACCOUNT_PATTERN.match(acct):
        return {
            "account_verified": False, "preliminary_passed": False,
            "verification_id": None,
            "bank_name": infer_bank_name(ifsc),
            "name_match_score": 0.0,
            "reason": "Invalid account number format (9-18 digits required)",
        }

    score = name_similarity(account_holder_name, profile_name)
    valid = bool((account_holder_name or "").strip()) and len(account_holder_name) <= 255
    ref = str(uuid4()) if valid else None

    return {
        "account_verified": False,
        "preliminary_passed": valid,
        "name_review_required": score < threshold or not (profile_name or "").strip(),
        "verification_id": ref,
        "bank_name": infer_bank_name(ifsc),
        "name_match_score": round(score, 3),
        "reason": (
            "Preliminary checks passed. Officer verification required."
            if valid else "Enter the account holder’s name as printed on the bank proof (up to 255 characters)."
        ),
    }
