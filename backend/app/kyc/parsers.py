"""Regex-based field parsers for Indian KYC documents and Aadhaar masking."""

import re
from typing import Any

_AADHAAR_FULL_RE = re.compile(r"\b(\d{4})[\s-]?(\d{4})[\s-]?(\d{4})\b")
_PAN_RE = re.compile(r"\b([A-Z]{5}[0-9]{4}[A-Z])\b")
_IFSC_RE = re.compile(r"\b([A-Z]{4}0[A-Z0-9]{6})\b")
_DOB_RE = re.compile(r"\b(\d{2}[/-]\d{2}[/-]\d{4})\b")
_YOB_RE = re.compile(r"(?:Year\s*of\s*Birth|YOB)\s*[:\-]?\s*(\d{4})", re.IGNORECASE)
_GENDER_RE = re.compile(r"\b(MALE|FEMALE|TRANSGENDER)\b", re.IGNORECASE)
_ACCOUNT_LABELED_RE = re.compile(
    r"(?:Account\s*(?:No|Number|#)|A/c\s*(?:No|Number)?)\s*[:\.\-]?\s*(\d{9,18})",
    re.IGNORECASE,
)
_ACCOUNT_FALLBACK_RE = re.compile(r"\b(\d{9,18})\b")


def mask_aadhaar_numbers(text: str) -> str:
    """Mask 12-digit Aadhaar numbers in OCR raw text to ``XXXX XXXX <last4>``."""
    if not text:
        return ""
    return _AADHAAR_FULL_RE.sub(lambda m: f"XXXX XXXX {m.group(3)}", text)


def _clean_lines(text: str) -> list[str]:
    return [re.sub(r"\s+", " ", line).strip() for line in (text or "").splitlines() if line.strip()]


def parse_pan(text: str) -> dict[str, Any]:
    fields: dict[str, Any] = {}
    upper = (text or "").upper()
    pan_match = _PAN_RE.search(upper)
    if pan_match:
        fields["pan_number"] = pan_match.group(1)

    dob_match = _DOB_RE.search(text or "")
    if dob_match:
        fields["dob"] = dob_match.group(1)

    lines = _clean_lines(text)
    for idx, line in enumerate(lines):
        low = line.lower()
        if "father" in low and idx + 1 < len(lines) and "father_name" not in fields:
            candidate = lines[idx + 1]
            if not _PAN_RE.search(candidate.upper()) and not _DOB_RE.search(candidate):
                fields["father_name"] = candidate
        elif ("name" in low and "father" not in low) and idx + 1 < len(lines) and "name" not in fields:
            candidate = lines[idx + 1]
            if not _PAN_RE.search(candidate.upper()) and not _DOB_RE.search(candidate):
                fields["name"] = candidate
    return fields


def parse_aadhaar(text: str) -> dict[str, Any]:
    fields: dict[str, Any] = {}
    aadhaar_match = _AADHAAR_FULL_RE.search(text or "")
    if aadhaar_match:
        fields["aadhaar_last4"] = aadhaar_match.group(3)

    dob_match = _DOB_RE.search(text or "")
    if dob_match:
        fields["dob"] = dob_match.group(1)
    else:
        yob_match = _YOB_RE.search(text or "")
        if yob_match:
            fields["dob"] = yob_match.group(1)

    gender_match = _GENDER_RE.search(text or "")
    if gender_match:
        fields["gender"] = gender_match.group(1).upper()

    lines = _clean_lines(text)
    skip_words = ("government of india", "unique identification", "aadhaar", "dob", "year of birth", "male", "female")
    for line in lines:
        low = line.lower()
        if any(w in low for w in skip_words):
            continue
        if _AADHAAR_FULL_RE.search(line) or _DOB_RE.search(line):
            continue
        if re.match(r"^[A-Za-z][A-Za-z\s\.]{2,50}$", line):
            fields["name"] = line
            break
    return fields


def parse_bank_statement(text: str) -> dict[str, Any]:
    fields: dict[str, Any] = {}
    upper = (text or "").upper()
    ifsc_match = _IFSC_RE.search(upper)
    if ifsc_match:
        fields["ifsc_code"] = ifsc_match.group(1)

    acct_match = _ACCOUNT_LABELED_RE.search(text or "")
    if acct_match:
        fields["account_number"] = acct_match.group(1)
    else:
        fallback = _ACCOUNT_FALLBACK_RE.search(text or "")
        if fallback:
            fields["account_number"] = fallback.group(1)

    holder_match = re.search(
        r"(?:Account[ \t]*Holder(?:[ \t]*Name)?|Customer[ \t]*Name|Name)[ \t]*[:\-][ \t]*([A-Za-z][A-Za-z .'-]{2,60})",
        text or "",
        re.IGNORECASE,
    )
    if holder_match:
        fields["account_holder_name"] = re.sub(r"\s+", " ", holder_match.group(1)).strip()
    return fields


def parse_document_fields(document_type: str, text: str) -> dict[str, Any]:
    """Dispatch field extraction by KYC document type."""
    dtype = (document_type or "").upper()
    if "PAN" in dtype:
        return parse_pan(text)
    if "AADHAAR" in dtype or "AADHAR" in dtype:
        return parse_aadhaar(text)
    if "BANK_STATEMENT" in dtype or "STATEMENT" in dtype:
        return parse_bank_statement(text)
    return {}
