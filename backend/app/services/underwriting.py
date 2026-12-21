"""Encrypted, versioned underwriting records. The loan row serializes mutations."""

import json
from datetime import UTC, datetime

from app import database, lifecycle, models
from app.core.crypto import decrypt_text, encrypt_text
from app.services.affordability import obligations
from app.services.security_policy import PRODUCTS, policy
from fastapi import HTTPException
from sqlalchemy import Column, ForeignKey, Integer, String, Text, select
from sqlalchemy.dialects.postgresql import UUID


class Draft(database.Base):
    __tablename__ = "underwriting_drafts"
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), primary_key=True)
    payload = Column(Text, nullable=False)


class Case(database.Base):
    __tablename__ = "underwriting_cases"
    application_id = Column(UUID(as_uuid=True), ForeignKey("loan_applications.id"), primary_key=True)
    version = Column(Integer, nullable=False)
    payload = Column(Text, nullable=False)


class Record(database.Base):
    __tablename__ = "underwriting_history"
    application_id = Column(UUID(as_uuid=True), ForeignKey("loan_applications.id"), primary_key=True)
    version = Column(Integer, primary_key=True)
    payload = Column(Text, nullable=False)


class Recipient(database.Base):
    __tablename__ = "underwriting_recipients"
    application_id = Column(UUID(as_uuid=True), ForeignKey("loan_applications.id"), primary_key=True)
    slot = Column(String(60), primary_key=True)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), index=True, nullable=False)


class Evidence(database.Base):
    __tablename__ = "underwriting_evidence"
    id = Column(UUID(as_uuid=True), primary_key=True)
    application_id = Column(
        UUID(as_uuid=True), ForeignKey("loan_applications.id"), nullable=False, index=True
    )
    payload = Column(Text, nullable=False)


def now():
    return datetime.now(UTC).isoformat()


def require(condition, message):
    if not condition:
        raise HTTPException(409, message)


def save(db, row, data, actor, action, target=""):
    row.version += 1
    data["history"].append({"action": action, "target": target, "actor": str(actor), "at": now()})
    row.payload = encrypt_text(json.dumps(data, allow_nan=False))
    db.add(Record(application_id=row.application_id, version=row.version, payload=row.payload))


def notify(db, loan, recipient, message):
    db.add(
        models.Notification(
            user_id=recipient,
            application_id=loan.id,
            type="UNDERWRITING",
            trigger="SECURITY_UPDATE",
            message=f"Application {lifecycle.tracking_ref(loan.id)}: {message}",
        )
    )


def create(db, loan, intake, result):
    product = loan.loan_purpose
    rules = policy(product).model_dump()
    roles = {}
    if intake.role != "individual":
        roles[intake.role] = {"spouse": intake.spouse}
    if rules["guarantor"]:
        roles.setdefault("guarantor", {"spouse": False})
    data = {
        "custody_version":1,
        "submitted":intake.model_dump(),
        "policy": rules,
        "product": product,
        "secured": rules["collateral"] or intake.secured,
        "details": intake.details,
        "debts": [d.model_dump() for d in intake.debts],
        "document": PRODUCTS[product][1],
        "roles": roles,
        "assets": {},
        "files": {},
        "reviews": {},
        "amount": loan.loan_amount,
        "months": loan.loan_duration,
        "rate": result["interest_rate"]["annual"],
        "emi": result["emi"]["monthly"],
        "history": [],
    }
    row = Case(application_id=loan.id, version=0)
    db.add(row)
    save(db, row, data, loan.user_id, "Submitted")


def read(row):
    return json.loads(decrypt_text(row.payload))


def enabled(loan):
    return bool((getattr(loan, "features_json", None) or {}).get("underwriting"))


async def fetch(db, loan):
    row = await db.get(Case, loan.id)
    require(row, "Underwriting record missing")
    return row, read(row)


def verified(data, key):
    return data["reviews"].get(key, {}).get("status") == "Verified"


def assess(loan, d):
    missing = []
    income, debt = float(loan.monthly_income), float(loan.monthly_debt_payments)
    if not verified(d, "purpose"):
        missing.append("Purpose evidence")
    for key, person in d["roles"].items():
        if not (person.get("accepted") and verified(d, key)):
            missing.append(key + " verification")
        elif key == "co-applicant":
            income += person["income"]
            debt += person["debt"]
        elif key == "guarantor" and person["income"] - person["debt"] < d["emi"]:
            missing.append("Guarantor capacity")
    budget = obligations(income, debt, d["emi"])
    if budget["foir"] > d["policy"]["max_foir"]:
        missing.append("Affordability exceeds policy limit")
    net = 0
    for key, asset in d["assets"].items():
        if not verified(d, key):
            missing.append(asset["kind"] + " clearance")
        else:
            net += max(0, d["reviews"][key]["value"] - asset["charges"])
    if d["secured"] and not d["assets"]:
        missing.append("Collateral")
    if (d["secured"] or d["assets"]) and d["amount"] * 100 > net * d["policy"]["max_ltv"]:
        missing.append("Insufficient collateral coverage")
    if d["product"] in ("HOME", "VEHICLE"):
        kinds = {"Vehicle"} if d["product"] == "VEHICLE" else {"Residential property"}
        if not any(a["kind"] in kinds and a["financed"] for a in d["assets"].values()):
            missing.append("Financed asset")
    return {
        "missing": missing,
        "budget": budget,
        "net": net,
        "ltv": round(100 * d["amount"] / net, 2) if net else None,
    }


def outstanding(loan, data):
    pending = assess(loan, data)["missing"]
    if data.get("custody_version") and loan.lifecycle_status not in lifecycle.DISBURSED_STAGES:
        from app.services import custody
        pending.extend(custody.before_final(data))
        pending.extend(custody.unregistered(data))
    if not data.get("final"):
        pending.append("Final officer approval")
    for key, person in data["roles"].items():
        if not person.get("signed"):
            pending.append(key + " signature")
    if data["assets"] and not data.get("lien"):
        pending.append("Security creation")
    return pending


async def ready(db, loan):
    if enabled(loan):
        _, data = await fetch(db, loan)
        require(
            data.get("final") and not assess(loan, data)["missing"],
            "Awaiting final verification and officer approval",
        )
        await verify_bank(db, loan)


async def verify_bank(db, loan):
    bank = await db.scalar(
        select(models.BankAccountDetails).where(models.BankAccountDetails.application_id == loan.id)
    )
    require(bank and bank.is_verified and not bank.requires_reentry, "Verify the payout account")
    require(
        (await lifecycle.load_kyc_evidence(db, loan.id)).required_verified, "Applicant KYC is incomplete"
    )


async def check_editable(db, loan):
    if enabled(loan):
        await lifecycle.lock_status(db, loan)
        _, data = await fetch(db, loan)
        require(not data.get("final"), "KYC and bank details are locked after final approval.")
