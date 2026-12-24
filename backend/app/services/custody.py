"""Branch custody ledger. Dates use India time. The encrypted case stores every revision."""

from datetime import date, datetime, timedelta, timezone
from uuid import uuid4

from app import database, lifecycle
from app.services.underwriting import now, require
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from sqlalchemy import Boolean, Column, String
from sqlalchemy.dialects.postgresql import JSONB

IST = timezone(timedelta(hours=5, minutes=30))
METALS = {"Gold", "Silver"}
PROPERTY = {"Residential property", "Commercial property", "Land"}


class Branch(database.Base):
    __tablename__ = "custody_branches"
    code = Column(String(20), primary_key=True)
    address = Column(String(300), nullable=False)
    vault = Column(Boolean, nullable=False)
    active = Column(Boolean, nullable=False)
    holidays = Column(JSONB, nullable=False)


class BranchInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    code: str = Field(pattern=r"^[A-Z0-9_-]{2,20}$")
    address: str = Field(min_length=5, max_length=300)
    vault: StrictBool = False
    active: StrictBool = True
    holidays: list[date] = Field(default_factory=list, max_length=366)


class Move(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)
    action: str
    version: int
    key: str = Field("", max_length=60)
    branch: str = Field("", max_length=20)
    when: datetime | None = None
    note: str = Field("", max_length=500)
    label: str = Field("", max_length=180)
    storage: str = Field("", max_length=100)
    pages: int = Field(1, ge=1, le=9999)
    retain: StrictBool = False
    confirm: StrictBool = False
    bank_delay: StrictBool = False
    gross: float = Field(0, ge=0)
    net: float = Field(0, ge=0)
    carats: float = Field(0, ge=0, le=24)
    file: str = Field("", max_length=4200000)


def local(value):
    return datetime.fromisoformat(value).astimezone(IST).date()


def working(day, holidays):
    return (
        day.weekday() != 6
        and not (day.weekday() == 5 and (day.day - 1) // 7 in (1, 3))
        and day.isoformat() not in holidays
    )


def deadline(start, metal, holidays):
    if not metal:
        return start + timedelta(days=30)
    count = 0
    while count < 7:
        start += timedelta(days=1)
        if working(start, holidays):
            count += 1
    return start


def ledger(d):
    return d.setdefault(
        "custody",
        {
            "visits": [],
            "items": {},
            "inspections": {},
            "charges": {},
            "events": [],
            "delays": {},
            "issued": {},
        },
    )


def physical(a):
    return a["kind"] != "Fixed deposit"


def before_final(d):
    c = ledger(d)
    missing = []
    for label, entry in c.get("originals", {}).items():
        if not entry.get("checked"):
            missing.append(label + " original check")
    if d["assets"]:
        for label in ("Sanction letter", "Key facts statement"):
            if not any(f["label"] == label for f in c["issued"].values()):
                missing.append(label)
    for key, a in d["assets"].items():
        if not physical(a):
            continue
        items = [x for x in c["items"].values() if x["asset"] == key]
        # A verified digital file is sufficient unless the officer requested
        # originals or the pledged item itself must be held by the bank.
        if not items and a["kind"] not in METALS:
            continue
        if key not in c["inspections"]:
            missing.append(a["kind"] + " inspection")
        if not items or any(not x.get("received") for x in items):
            missing.append(a["kind"] + " original verification")
        if a["kind"] in METALS and not any(x.get("retained") for x in items):
            missing.append(a["kind"] + " custody")
        if any(
            x.get("retained") and (not x.get("accepted") or x.get("incident_open") or x.get("returned"))
            for x in items
        ):
            missing.append(a["kind"] + " custody acknowledgement")
    return missing


def unregistered(d):
    return [
        a["kind"] + " security reference" for k, a in d["assets"].items() if k not in ledger(d)["charges"]
    ]


def release_pending(d):
    c = ledger(d)
    return (
        unregistered(d)
        or any(not x.get("removed") for x in c["charges"].values())
        or any(x.get("retained") and not x.get("ack") for x in c["items"].values())
    )


def tracking(loan, d, asof=None):
    if loan.lifecycle_status != lifecycle.CLOSED or not loan.lifecycle_updated_at:
        return []
    start = loan.lifecycle_updated_at.astimezone(IST).date()
    today = asof or datetime.now(IST).date()
    c = ledger(d)
    results = []
    for key, a in d["assets"].items():
        metal = a["kind"] in METALS
        items = [i for i in c["items"].values() if i["asset"] == key and i.get("retained")]
        charge = c["charges"].get(key, {})
        due = deadline(start, metal, c.get("holidays", []))
        dates = [i.get("returned") for i in items]
        if not metal:
            dates.append(charge.get("removed"))
        finished = max(local(t) for t in dates) if dates and all(dates) else None
        end = finished or today
        late = max(0, (end - due).days)
        delay = c["delays"].get(key, {})
        # The duplicate-document extension never excuses late registry satisfaction.
        extension = not metal and any(i.get("incident") for i in items)
        document_days = max(
            (
                max(
                    0,
                    ((local(i["returned"]) if i.get("returned") else today) - due).days
                    - (30 if i.get("incident") else 0),
                )
                for i in items
            ),
            default=0,
        )
        billable = max(
            late if metal else document_days,
            max(0, ((local(charge["removed"]) if charge.get("removed") else today) - due).days)
            if not metal
            else 0,
        )
        results.append(
            {
                "key": key,
                "kind": a["kind"],
                "start": str(start),
                "due": str(due),
                "late": late,
                "days": (due - today).days,
                "completed": str(finished) if finished else None,
                "metal": metal,
                "extension": extension,
                "estimate": 5000 * billable
                if delay.get("bank") and (metal or d["product"] != "VENTURE")
                else None,
                "scope": "Pledged metal"
                if metal
                else "Bank target · confirm applicability"
                if d["product"] == "VENTURE"
                else "Property documents and charges",
                "unclaimed": bool(
                    metal
                    and not finished
                    and today
                    >= start.replace(
                        year=start.year + 2, day=28 if start.month == 2 and start.day == 29 else start.day
                    )
                ),
            }
        )
    return results


def public(c):
    return {
        **c,
        "items": {
            k: {
                f: v
                for f, v in item.items()
                if f not in ("storage", "operator", "heir_proof", "heir_officer")
            }
            for k, item in c["items"].items()
        },
        "events": [{k: v for k, v in e.items() if k != "actor"} for e in c["events"]],
    }


def visit(c, key):
    return next((x for x in reversed(c["visits"]) if x["id"] == key), None)


async def apply(db, loan, d, b, staff, actor, attach):
    c = ledger(d)
    action, k = b.action, b.key
    stamp = now()
    today = local(stamp)
    pre = loan.lifecycle_status in lifecycle.APPROVED_STAGES and not d.get("final")
    closed = loan.lifecycle_status == lifecycle.CLOSED
    require(not d.get("released"), "Security already released")
    asset = d["assets"].get(k)
    item = c["items"].get(k)
    branch = await db.get(Branch, b.branch) if b.branch else None
    note = b.note
    if action in ("Book", "Reschedule", "Confirm", "Visit", "Heir appointment"):
        require(
            pre
            or closed
            or (c.get("originals") and loan.lifecycle_status in lifecycle.OFFICER_REVIEW_STATUSES),
            "Visits open on a branch request, preliminary approval or closure",
        )
        v = visit(c, k)
        if not staff and not closed and action in ("Book", "Reschedule", "Confirm"):
            requested = any(not item.get("checked") for item in c.get("originals", {}).values())
            requested = requested or any(not item.get("received") for item in c["items"].values())
            require(requested or (action != "Book" and v and v["status"] in ("Confirmed", "Proposed")),
                    "Wait for the bank to request originals or propose a visit.")
        if action in ("Book", "Reschedule"):
            require(branch and branch.active and b.when and b.when.tzinfo, "Select a branch and time")
            slot = b.when.astimezone(IST)
            require(
                slot > datetime.fromisoformat(stamp)
                and working(slot.date(), branch.holidays)
                and 9 <= slot.hour < 17,
                "Choose a future branch working day, 09:00–17:00 IST",
            )
            if any(a["kind"] in METALS for a in d["assets"].values()):
                require(branch.vault, "Select an employee-operated vault branch")
            if closed:
                available = {c.get("service")} | {i.get("branch") for i in c["items"].values()}
                require(
                    b.branch in available, "Choose the servicing office or an office holding your documents"
                )
            if action == "Reschedule":
                require(v and v["status"] in ("Proposed", "Confirmed"), "Visit cannot be changed")
                v["status"] = "Rescheduled"
            require(
                not any(x["status"] in ("Proposed", "Confirmed") for x in c["visits"]),
                "Reschedule the existing visit",
            )
            k = str(uuid4())
            c["visits"].append(
                {
                    "id": k,
                    "branch": branch.code,
                    "address": branch.address,
                    "when": slot.isoformat(),
                    "purpose": "Collection" if closed else "Verification",
                    "status": "Proposed",
                    "proposer": "Officer" if staff else "Borrower",
                    "note": note,
                }
            )
        else:
            require(v and v["purpose"] == ("Collection" if closed else "Verification"), "Visit unavailable")
            if action == "Heir appointment":
                require(
                    closed
                    and staff
                    and b.file
                    and b.confirm
                    and v["status"] == "Proposed"
                    and v["proposer"] == "Officer",
                    "Confirm an authorised heir's written appointment request",
                )
                await attach(db, loan, d, k + "-authority", b.file)
                v.update(status="Confirmed", heir=True)
            elif action == "Confirm":
                require(
                    v["status"] == "Proposed" and staff == (v["proposer"] == "Borrower"),
                    "The other party must confirm",
                )
                v["status"] = "Confirmed"
            else:
                require(
                    staff and v["status"] == "Confirmed" and b.confirm and note,
                    "Confirm attendance and enter a visit reference",
                )
                require(
                    local(v["when"]) == today
                    and datetime.fromisoformat(v["when"]) <= datetime.fromisoformat(stamp),
                    "Attendance must be recorded on the scheduled day after the appointment time",
                )
                v.update(status="Attended", attended=stamp, reference=note)
                branch = await db.get(Branch, v["branch"])
                require(branch and branch.active, "Branch inactive")
                if not closed:
                    require(
                        branch.vault or not any(a["kind"] in METALS for a in d["assets"].values()),
                        "Approved vault required",
                    )
                    c["service"] = v["branch"]
                    c["holidays"] = branch.holidays
    elif action in ("Accept receipt", "Acknowledge return"):
        require(not staff and item and b.confirm and item.get("retained"), "Borrower confirmation required")
        if action == "Accept receipt":
            require(pre and not item.get("accepted"), "Receipt unavailable")
            item["accepted"] = stamp
        else:
            require(
                closed and item.get("returned") and not item.get("ack") and not item.get("heir_officer"),
                "Return unavailable",
            )
            item["ack"] = stamp
    else:
        if not staff:
            raise HTTPException(403, "Officer role required")
        require(note, "Enter the officer reference or findings")
        if action == "Request":
            require(
                pre and asset and physical(asset) and b.label,
                "Select a physical asset and list the required original",
            )
            k = str(uuid4())
            c["items"][k] = {"asset": b.key, "label": b.label, "requested": stamp, "instructions": note}
        elif action in ("Inspect", "Receive", "Return", "Check original"):
            purpose = "Collection" if action == "Return" else "Verification"
            v = next(
                (
                    v
                    for v in reversed(c["visits"])
                    if v["purpose"] == purpose
                    and v["status"] == "Attended"
                    and local(v["attended"]) == today
                ),
                None,
            )
            require(v and b.confirm, "Record today's attended visit and confirm the physical check first")
            if action == "Check original":
                entry = c.get("originals", {}).get(b.label)
                require(
                    entry and not entry.get("checked") and not closed and not d.get("final"),
                    "Original not requested",
                )
                entry.update(checked=stamp, branch=v["branch"], reference=note)
            elif action == "Inspect":
                require(pre and asset and k not in c["inspections"], "Inspection unavailable")
                info = {"at": stamp, "findings": note, "branch": v["branch"]}
                if asset["kind"] in METALS:
                    require(
                        b.gross >= b.net > 0 and b.carats > 0 and b.file,
                        "Record purity, weights and the signed assay certificate with image",
                    )
                    await attach(db, loan, d, k + "-assay", b.file)
                    info.update(gross=b.gross, net=b.net, carats=b.carats, value=d["reviews"][k]["value"])
                elif b.file:
                    await attach(db, loan, d, k + "-inspection", b.file)
                c["inspections"][k] = info
            elif action == "Receive":
                require(
                    pre and item and not item.get("received") and item["asset"] in c["inspections"],
                    "Inspect the asset before receiving its original",
                )
                metal = d["assets"][item["asset"]]["kind"] in METALS
                require(not metal or b.retain, "A metal pledge must be retained")
                require(not b.retain or b.storage, "Enter the internal custody reference")
                if b.file:
                    await attach(db, loan, d, k + "-receipt", b.file)
                item.update(
                    received=stamp,
                    condition=note,
                    pages=b.pages,
                    retained=b.retain,
                    storage=b.storage if b.retain else "",
                    branch=v["branch"],
                    received_at_branch=v["branch"],
                    operator=str(actor),
                    receipt=str(uuid4()),
                )
            else:
                require(
                    closed
                    and item
                    and item.get("retained")
                    and not item.get("returned")
                    and not item.get("incident_open"),
                    "Not ready for handover",
                )
                require(item["branch"] == v["branch"], "Transfer to the collection branch first")
                if v.get("heir"):
                    require(b.file, "Attach the signed legal-heir handover and authority review")
                    await attach(db, loan, d, k + "-handover", b.file)
                    item["heir_officer"] = str(actor)
                item.update(returned=stamp, handover=note, heir=bool(v.get("heir")))
        elif action == "Verify heir":
            require(
                closed
                and item
                and item.get("heir_officer")
                and item["heir_officer"] != str(actor)
                and not item.get("ack")
                and b.confirm,
                "A second review officer must verify the signed heir receipt",
            )
            item["ack"] = stamp
        elif action in ("Transfer", "Incident", "Remedy", "Audit"):
            require(
                item and item.get("retained") and not item.get("returned") and b.confirm,
                "Confirm custody and the recorded event",
            )
            if action == "Transfer":
                require(
                    branch and branch.active and b.storage,
                    "Choose the receiving branch and storage reference",
                )
                if d["assets"][item["asset"]]["kind"] in METALS:
                    require(
                        branch.vault
                        and b.label in ("Branch closure", "Branch relocation", "Approved exception"),
                        "Metal transfers require a vault and approved exception",
                    )
                item.update(branch=branch.code, storage=b.storage)
            elif action == "Incident":
                require(not item.get("incident_open"), "Incident already open")
                item.update(incident=stamp, incident_open=True, problem=note)
            elif action == "Remedy":
                require(item.get("incident_open"), "No open incident")
                item.update(incident_open=False, remedy=note)
            else:
                item["audit"] = stamp
        elif action == "Register":
            require(
                asset
                and loan.lifecycle_status == lifecycle.AGREEMENT_SIGNED
                and d.get("final")
                and k not in c["charges"]
                and b.label,
                "Require signed agreement, registry and reference",
            )
            c["charges"][k] = {"registry": b.label, "reference": note, "created": stamp}
        elif action == "Satisfy":
            charge = c["charges"].get(k)
            require(
                closed and charge and not charge.get("removed") and b.confirm,
                "Confirm charge removal after closure",
            )
            charge.update(removed=stamp, satisfaction=note)
        elif action == "Delay":
            require(closed and asset, "Closed loan required")
            c["delays"][k] = {"reason": note, "bank": b.bank_delay, "at": stamp}
        elif action == "Compensation":
            require(
                closed and asset and b.confirm and b.label and b.label.isdigit() and int(b.label) > 0,
                "Record the confirmed payment amount in whole rupees and reference",
            )
            c.setdefault("payments", []).append(
                {"key": k, "at": stamp, "amount": int(b.label), "reference": note}
            )
        elif action == "Issue":
            require(
                b.label
                in (
                    "Sanction letter",
                    "Key facts statement",
                    "Guarantee agreement",
                    "Security agreement",
                    "Charge release",
                )
                and b.file,
                "Select a document and attach the borrower copy",
            )
            if b.label == "Charge release":
                require(closed, "Loan still open")
            else:
                if b.label == "Sanction letter":
                    require(
                        b.confirm, "Confirm the return location and deadline are in the sanction letter"
                    )
                require(
                    loan.lifecycle_status in lifecycle.APPROVED_STAGES, "Pre-disbursement documents only"
                )
            k = str(uuid4())
            await attach(db, loan, d, k, b.file)
            c["issued"][k] = {"label": b.label, "at": stamp, "reference": note}
        else:
            raise HTTPException(422, "Unknown custody action")
    c["events"].append(
        {
            "action": action,
            "key": k,
            "at": stamp,
            "actor": str(actor),
            "branch": b.branch,
            "label": b.label,
            "note": note,
        }
    )
    return k
