"""Borrower-visible security annexures. Never serialize whole underwriting records."""

from datetime import datetime
from math import isfinite
import re
from textwrap import wrap
from unicodedata import category, normalize

_KINDS = ("Residential property", "Commercial property", "Land", "Vehicle",
          "Gold", "Silver", "Fixed deposit", "Other")
_OWNERS = ("Self", "Joint", "Spouse", "Parent", "Third party")


def _text(value):
    """Keep a field on one logical line, including across packet splitlines()."""
    if not isinstance(value, str):
        return ""
    value = normalize("NFC", value)
    plain = "".join(" " if category(c)[0] == "C" else c for c in value)
    return " ".join(plain.split()).translate(str.maketrans("<>", "[]"))


def _date(value):
    if not isinstance(value, str):
        return ""
    try:
        return datetime.fromisoformat(value).isoformat(sep=" ", timespec="seconds")
    except ValueError:
        return ""


def _flag(value):
    return "Yes" if value is True else "No" if value is False else ""


def _number(value):
    if type(value) in (int, float) and 0 <= value < 1e24 and isfinite(value):
        return str(value)
    return ""


def _fields(*pairs):
    return [f"{name}: {value}" for name, value in pairs if value]


def _add(pages, title, rows, review):
    # Limit the frozen title/body/review triples for the single-section renderer.
    lines = [line for row in rows for line in wrap(row, 76, break_on_hyphens=False)]
    for start in range(0, len(lines), 10):
        part = title if not start else f"{title} ({start // 10 + 1})"
        pages.append((part, "\n".join(lines[start:start + 10]),
                      review if start + 10 >= len(lines) else "Continued on the next section."))


def _shared(case, key):
    person = (case.get("roles") or {}).get(key) or {}
    if case.get("disclosure_required") or "issued_participants" in case or person.get("signed_snapshot"):
        from app.services.underwriting import participant_current
        if not person or not participant_current(case, key):
            return None
        if "issued_participants" in case and case["issued_participants"].get(key) != person["signed_snapshot"]:
            return None
    signed = person.get("signed")
    if (person.get("share_agreement") is True and not person.get("declined") and not person.get("sharing_declined")
            and (signed is True or _date(signed))
            and (case.get("reviews") or {}).get(key, {}).get("status") == "Verified"):
        return person
    return None


def security_pages(case: dict | None) -> list[tuple[str, str, str]]:
    """Return printable fields only. Ink and original files travel separately."""
    if not case:
        return []
    pages = []
    custody = case.get("custody") or {}
    files = case.get("files") or {}
    reviews = case.get("reviews") or {}

    def participant(key, title, capacity, obligation):
        person = _shared(case, key)
        if not person:
            return
        if person.get("spouse") is True:
            capacity += " (spouse)"
        rows = _fields(
            ("Capacity", capacity), ("Name", _text(person.get("name"))),
            ("Relationship", _text(person.get("relationship"))),
            ("Employment", _text(person.get("employment"))),
            ("Monthly income INR", _number(person.get("income"))),
            ("Monthly debt INR", _number(person.get("debt"))),
        )
        for label, field, pattern in (("Aadhaar", "aadhaar_last4", "[0-9]{4}"),
                                       ("PAN", "pan_last4", "[0-9]{3}[A-Za-z]")):
            suffix = person.get(field)
            if isinstance(suffix, str) and re.fullmatch(pattern, suffix):
                rows.append(f"{label} ending: ****{suffix.upper()}")
        docs = [name for name, suffix in (("identity", ""), ("income", "-income"))
                if files.get(key + suffix)]
        rows += _fields(("Verified evidence", ", ".join(docs)),
                        ("Verified on", _date(reviews[key].get("at"))),
                        ("Signed on", _date(person.get("signed"))))
        if person.get("signed_snapshot"):
            rows.append("Disclosure: " + _text(person.get("sharing_consent")))
            # _shared validated this statement against the current participant terms.
            rows.append("Signed undertaking: " + _text(person["signed_terms"]))
        else:
            # Historical packets never interpolate unverified free-form statements.
            rows.append(obligation)
            rows += _fields(("Principal INR", _number(case.get("amount"))),
                            ("Annual rate (%)", _number(case.get("rate"))),
                            ("Months", _number(case.get("months"))),
                            ("Monthly EMI INR", _number(case.get("emi"))))
        _add(pages, title, rows, "Signed in the participant portal. Agreement sharing authorised.")

    participant("co-applicant", "Joint repayment undertaking", "Co-applicant",
                "I agree to joint repayment of this loan.")
    participant("guarantor", "Guarantee and surety", "Guarantor",
                "I guarantee repayment of outstanding principal and contractual interest "
                "if the borrower defaults.")

    for index, (key, asset) in enumerate(sorted((case.get("assets") or {}).items()), 1):
        kind = asset.get("kind") if asset.get("kind") in _KINDS else "Unspecified"
        owner = asset.get("owner") if asset.get("owner") in _OWNERS else "Unspecified"
        ref = f"Security {index} ({kind})"
        review = reviews.get(key) or {}
        inspection = custody.get("inspections", {}).get(key) or {}
        charge = custody.get("charges", {}).get(key) or {}
        owner_key = key + "-owner"
        name = ""
        if owner == "Self" and owner_key not in (case.get("roles") or {}):
            name = _text(asset.get("owner_name"))
        elif person := _shared(case, owner_key):
            name = _text(person.get("name")) or _text(asset.get("owner_name"))
        rows = [ref] + _fields(
            ("Asset reference", _text(key)),
            ("Description", _text(asset.get("description"))),
            ("Ownership", owner), ("Owner", name),
            ("Asset address", _text(asset.get("address"))),
            ("Registration", _text(asset.get("registration"))),
            ("Chassis", _text(asset.get("chassis"))), ("Engine", _text(asset.get("engine"))),
            ("Financed asset", _flag(asset.get("financed"))),
            ("Declared value INR", _number(asset.get("value"))),
            ("Prior charges INR", _number(asset.get("charges"))),
        )
        count = sum(bool(files.get(key + suffix)) for suffix in ("", "-extra-1", "-extra-2", "-extra-3"))
        if count:
            rows.append(f"Collateral evidence files: {count}")
        status = review.get("status")
        rows.append("Review: " + (status if status in ("Verified", "Rejected", "Corrections") else "Pending"))
        if status == "Verified":
            rows += _fields(
                ("Valuation reviewed", _date(review.get("at"))),
                ("Reviewed value INR", _number(review.get("value"))),
                ("Ownership confirmed", _flag(review.get("ownership"))),
                ("Legal clearance", _flag(review.get("legal"))),
                ("Valuation evidence", "Recorded" if files.get(key + "-valuation") else ""),
            )
        rows += _fields(
            ("Inspected", _date(inspection.get("at"))),
            ("Inspection branch", _text(inspection.get("branch"))),
            ("Findings", _text(inspection.get("findings"))),
            ("Inspection evidence", "Recorded" if inspection and files.get(key + "-inspection") else ""),
            ("Registry", _text(charge.get("registry"))),
            ("Security reference", _text(charge.get("reference")) or "Pending"),
            ("Registered", _date(charge.get("created"))),
            ("Removed", _date(charge.get("removed"))),
            ("Satisfaction reference", _text(charge.get("satisfaction"))),
        )
        if kind in ("Gold", "Silver"):
            assay = [ref] + _fields(
                ("Gross weight (g)", _number(inspection.get("gross"))),
                ("Net weight (g)", _number(inspection.get("net"))),
                ("Purity (carats)", _number(inspection.get("carats"))),
                ("Assessed value INR", _number(inspection.get("value"))),
                ("Assay certificate", "Recorded" if files.get(key + "-assay") else "Pending"),
            )
            _add(pages, f"Metal assay {index}", assay,
                 "Compare the item and deductions with the assay certificate before acceptance.")
        _add(pages, f"Collateral schedule {index}", rows,
             "Check title, prior claims and applicable owner consents against the originals.")
        participant(owner_key, f"Owner consent {index}", "Security owner",
                    f"I consent to pledge {ref} as identified in the collateral schedule.")

        items = sorted((k, v) for k, v in custody.get("items", {}).items() if v.get("asset") == key)
        for n, (ident, item) in enumerate(items, 1):
            state = "Requested"
            if item.get("returned"):
                state = "Returned"
            elif item.get("received"):
                state = "Retained" if item.get("retained") else "Received for inspection only"
            inventory = [f"{ref}, item {n}. Status: {state}"] + _fields(
                ("Inventory reference", _text(ident)),
                ("Item", _text(item.get("label"))),
                ("Requested", _date(item.get("requested"))),
                ("Instructions", _text(item.get("instructions"))),
                ("Pages", _number(item.get("pages"))),
                ("Condition", _text(item.get("condition"))),
                ("Received", _date(item.get("received"))),
                ("Receiving branch", _text(item.get("received_at_branch"))),
                ("Current branch", _text(item.get("branch"))),
                ("Retained", _flag(item.get("retained"))),
                ("Receipt reference", _text(item.get("receipt"))),
                ("Signed receipt", "Recorded" if item.get("received") and files.get(ident + "-receipt") else ""),
                ("Receipt accepted", _date(item.get("accepted"))),
                ("Incident recorded", _date(item.get("incident"))),
                ("Open incident", _flag(item.get("incident_open"))),
                ("Returned", _date(item.get("returned"))),
                ("Released to heir", _flag(item.get("heir"))),
                ("Return acknowledged", _date(item.get("ack"))),
            )
            _add(pages, f"Custody record {index}.{n}", inventory,
                 "Keep the receipt. Reconcile each original and its condition before acknowledging return.")
    return pages
