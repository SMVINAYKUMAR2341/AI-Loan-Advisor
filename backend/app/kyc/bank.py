"""Deterministic simulated bank account verification."""

import hashlib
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
    if na == nb:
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
            "account_verified": False,
            "verification_id": None,
            "bank_name": None,
            "name_match_score": 0.0,
            "reason": "Invalid IFSC code format",
        }
    if not ACCOUNT_PATTERN.match(acct):
        return {
            "account_verified": False,
            "verification_id": None,
            "bank_name": infer_bank_name(ifsc),
            "name_match_score": 0.0,
            "reason": "Invalid account number format (9-18 digits required)",
        }

    score = name_similarity(account_holder_name, profile_name) if profile_name else 1.0
    verified = score >= threshold
    digest = hashlib.sha256(f"{application_id}:{acct}:{ifsc}".encode("utf-8")).hexdigest()[:12].upper()
    ref = f"BNK-{digest}" if verified else None

    return {
        "account_verified": verified,
        "verification_id": ref,
        "bank_name": infer_bank_name(ifsc),
        "name_match_score": round(score, 3),
        "reason": (
            "Bank account verified"
            if verified
            else f"Account holder name does not match profile name (score {score:.2f} < {threshold:.2f})"
        ),
    }
