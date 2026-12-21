"""Loan application lifecycle: one persisted status, its state machine and its history.

``loan_applications.lifecycle_status`` is the only source of an application's
stage (bugfix 2.1). The stored ML prediction is never changed (2.2), and officer
decisions are appended to ``officer_reviews`` (2.4).

Every stage change goes through ``transition`` (the KYC and repayment syncs call
it too). In the caller's transaction it:

1. locks the application row (``SELECT ... FOR UPDATE``) and reads the status;
2. checks the move against ``TRANSITIONS``; an illegal move raises
   ``InvalidTransition`` (HTTP 409 with ``lifecycle_status``, the current status);
3. sets ``lifecycle_status`` and ``lifecycle_updated_at``;
4. appends a ``docs.lifecycle_events`` row (from, to, actor, reason, time and
   JSONB details);
5. appends a hash-chained ``docs.audit_events`` row for the move through
   ``app.core.audit.append_audit_event``.

It never commits: the caller commits once, so the business write, the status,
its lifecycle event and its audit event commit or roll back together. The first
``SUBMITTED`` event of a new application has no audit row of its own, because
the ``LOAN_APPLIED`` event written in the same transaction records the submission.

States and moves (design: Data Model Changes, "Lifecycle state machine"). The 12
states of bugfix 2.1 plus ``DOCUMENTS_REQUIRED``, where the officer has asked for
more documents before deciding (task 6.1):

    SUBMITTED          -> APPROVED | PENDING_REVIEW | REJECTED   ML decision (system), in the submit transaction
    PENDING_REVIEW     -> APPROVED | REJECTED                    officer decision (admin)
    PENDING_REVIEW     -> DOCUMENTS_REQUIRED                     officer asks for documents (admin)
    DOCUMENTS_REQUIRED -> APPROVED | REJECTED                    officer decision (admin)
    DOCUMENTS_REQUIRED -> DOCUMENTS_REQUIRED                     another document request (status unchanged, event added)
    APPROVED           -> KYC_PENDING                            first KYC document or bank details saved
    KYC_PENDING        -> KYC_SUBMITTED                          every required document type has a current document
    KYC_SUBMITTED      -> KYC_PENDING                            a required document was rejected or removed
    KYC_SUBMITTED      -> KYC_VERIFIED                           every required document type is VERIFIED
    KYC_VERIFIED       -> AGREEMENT_ISSUED                       the loan agreement exists
    AGREEMENT_ISSUED   -> AGREEMENT_SIGNED                       the customer signed it
    AGREEMENT_SIGNED   -> DISBURSED                              the admin disbursed the loan
    DISBURSED          -> REPAYING                               first EMI paid
    REPAYING           -> CLOSED                                 every EMI paid
    REJECTED, CLOSED: final

The KYC and agreement handlers call ``sync_kyc``, which moves the status along
the KYC edges as far as the stored records allow and never makes an illegal
move. Today's customer wizard creates and signs the agreement before the admin
verifies the documents; such an agreement leaves the status where it is, and
the status reaches ``AGREEMENT_ISSUED`` and ``AGREEMENT_SIGNED`` in the
transaction that verifies the last required document.

Responses keep ``decision``, derived from the status by ``decision_for``:
PENDING_REVIEW, DOCUMENTS_REQUIRED and REJECTED as they are, APPROVED for every
approved stage up to AGREEMENT_SIGNED, and DISBURSED from DISBURSED on.

The module imports ``models`` and ``app.core.audit`` inside its functions,
because ``models`` imports the states from here for its CHECK constraint.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterable, Mapping, Optional, Sequence

from fastapi import HTTPException, status as http_status
from sqlalchemy import distinct, false, func, select

from app.core.audit_chain import to_jsonable

# ---------------------------------------------------------------------------
# States
# ---------------------------------------------------------------------------

SUBMITTED = "SUBMITTED"
PENDING_REVIEW = "PENDING_REVIEW"
DOCUMENTS_REQUIRED = "DOCUMENTS_REQUIRED"
APPROVED = "APPROVED"
REJECTED = "REJECTED"
KYC_PENDING = "KYC_PENDING"
KYC_SUBMITTED = "KYC_SUBMITTED"
KYC_VERIFIED = "KYC_VERIFIED"
AGREEMENT_ISSUED = "AGREEMENT_ISSUED"
AGREEMENT_SIGNED = "AGREEMENT_SIGNED"
DISBURSED = "DISBURSED"
REPAYING = "REPAYING"
CLOSED = "CLOSED"

STATES = (
    SUBMITTED,
    PENDING_REVIEW,
    DOCUMENTS_REQUIRED,
    APPROVED,
    REJECTED,
    KYC_PENDING,
    KYC_SUBMITTED,
    KYC_VERIFIED,
    AGREEMENT_ISSUED,
    AGREEMENT_SIGNED,
    DISBURSED,
    REPAYING,
    CLOSED,
)

TRANSITIONS: Mapping[str, frozenset] = {
    SUBMITTED: frozenset({APPROVED, PENDING_REVIEW, REJECTED}),
    PENDING_REVIEW: frozenset({APPROVED, REJECTED, DOCUMENTS_REQUIRED}),
    DOCUMENTS_REQUIRED: frozenset({APPROVED, REJECTED, DOCUMENTS_REQUIRED}),
    APPROVED: frozenset({KYC_PENDING}),
    REJECTED: frozenset(),
    KYC_PENDING: frozenset({KYC_SUBMITTED}),
    KYC_SUBMITTED: frozenset({KYC_PENDING, KYC_VERIFIED}),
    KYC_VERIFIED: frozenset({AGREEMENT_ISSUED}),
    AGREEMENT_ISSUED: frozenset({AGREEMENT_SIGNED}),
    AGREEMENT_SIGNED: frozenset({DISBURSED}),
    DISBURSED: frozenset({REPAYING}),
    REPAYING: frozenset({CLOSED}),
    CLOSED: frozenset(),
}

# Officer decisions and document requests are accepted only in these states.
OFFICER_REVIEW_STATUSES = (PENDING_REVIEW, DOCUMENTS_REQUIRED)
# Targets of an officer decision (PUT /admin/applications/{id}/decision).
OFFICER_DECISIONS = (APPROVED, REJECTED, DOCUMENTS_REQUIRED)
# The ML decision moves SUBMITTED to one of these (thresholds in loan_advisor, bugfix 3.4).
ML_DECISIONS = (APPROVED, PENDING_REVIEW, REJECTED)
# EMIs can be paid in these states.
REPAYMENT_STATUSES = (DISBURSED, REPAYING)

# Derived ``decision`` of API responses.
APPROVED_STAGES = (APPROVED, KYC_PENDING, KYC_SUBMITTED, KYC_VERIFIED, AGREEMENT_ISSUED, AGREEMENT_SIGNED)
DISBURSED_STAGES = (DISBURSED, REPAYING, CLOSED)
DECISIONS = (PENDING_REVIEW, DOCUMENTS_REQUIRED, APPROVED, REJECTED, DISBURSED)

# ML probability thresholds (bugfix 3.4), used by the backfill when no stored decision is usable.
APPROVE_THRESHOLD = 0.65
REVIEW_THRESHOLD = 0.35

# Action of the audit event appended for each move, unless the caller names another.
STATUS_CHANGED_ACTION = "LOAN_STATUS_CHANGED"
# Event type of the backfill rows, and action of the one audit event that reports the backfill.
BACKFILL_EVENT = "BACKFILL"
BACKFILL_REPORT_ACTION = "LIFECYCLE_BACKFILL_REPORT"

assert set(TRANSITIONS) == set(STATES), "every state needs a TRANSITIONS entry"
assert all(target in STATES for targets in TRANSITIONS.values() for target in targets)


def sql_state_list() -> str:
    """The states as a SQL list literal, for the CHECK constraint."""
    return ", ".join(f"'{state}'" for state in STATES)


# ---------------------------------------------------------------------------
# Derived decision
# ---------------------------------------------------------------------------

def decision_for(lifecycle_status: Optional[str], default: Optional[str] = None) -> Optional[str]:
    """The ``decision`` that responses show for a lifecycle status.

    ``default`` is returned for SUBMITTED (no decision yet) and unknown values.
    """
    if lifecycle_status in APPROVED_STAGES:
        return APPROVED
    if lifecycle_status in DISBURSED_STAGES:
        return DISBURSED
    if lifecycle_status in (PENDING_REVIEW, DOCUMENTS_REQUIRED, REJECTED):
        return lifecycle_status
    return default


def credit_decision(lifecycle_status: Optional[str]) -> Optional[str]:
    """The credit decision (APPROVED, PENDING_REVIEW or REJECTED) behind a status, None before the ML decision."""
    if lifecycle_status in APPROVED_STAGES or lifecycle_status in DISBURSED_STAGES:
        return APPROVED
    if lifecycle_status in (PENDING_REVIEW, DOCUMENTS_REQUIRED):
        return PENDING_REVIEW
    if lifecycle_status == REJECTED:
        return REJECTED
    return None


def statuses_for_decision(decision: str) -> tuple:
    """The lifecycle statuses whose derived decision is ``decision``."""
    if decision == APPROVED:
        return APPROVED_STAGES
    if decision == DISBURSED:
        return DISBURSED_STAGES
    if decision in (PENDING_REVIEW, DOCUMENTS_REQUIRED, REJECTED):
        return (decision,)
    return ()


def status_filter(status_column, value: str):
    """Condition for an admin ``status`` filter.

    A decision value (PENDING_REVIEW, DOCUMENTS_REQUIRED, APPROVED, REJECTED,
    DISBURSED) matches every status with that derived decision, as the filter
    on ``loan_predictions.decision`` did; any other lifecycle status matches
    exactly; anything else matches nothing.
    """
    value = (value or "").strip().upper()
    if value in DECISIONS:
        return status_column.in_(statuses_for_decision(value))
    if value in STATES:
        return status_column == value
    return false()


def status_for_ml_decision(decision: Optional[str]) -> str:
    """The status that the ML decision moves SUBMITTED to (an unexpected value goes to an officer)."""
    return decision if decision in ML_DECISIONS else PENDING_REVIEW


def decision_from_probability(ml_probability: Optional[float]) -> Optional[str]:
    """The 3.4 thresholds applied to ``loan_predictions.ml_probability``.

    loan_advisor stores the raw probability times 100 (for example 68.0); a
    value of at most 1 is read as the raw probability itself.
    """
    if ml_probability is None:
        return None
    raw = ml_probability / 100 if ml_probability > 1 else ml_probability
    if raw >= APPROVE_THRESHOLD:
        return APPROVED
    if raw >= REVIEW_THRESHOLD:
        return PENDING_REVIEW
    return REJECTED


# ---------------------------------------------------------------------------
# Errors and checks
# ---------------------------------------------------------------------------

def _or_list(values: Sequence[str]) -> str:
    values = list(values)
    if len(values) <= 1:
        return "".join(values)
    return ", ".join(values[:-1]) + " or " + values[-1]


class InvalidTransition(HTTPException):
    """HTTP 409: the state machine does not allow this move from the current status.

    The body (main.py HTTPException handler) holds ``detail``, ``error_code``
    INVALID_STATE_TRANSITION, ``lifecycle_status`` (the current status) and
    ``requested_status``.
    """

    error_code = "INVALID_STATE_TRANSITION"

    def __init__(
        self,
        current: Optional[str],
        requested: Optional[str] = None,
        *,
        action: Optional[str] = None,
        allowed_from: Optional[Sequence[str]] = None,
    ):
        if action:
            detail = f"Cannot {action}: the loan application is {current}."
        else:
            detail = f"The loan application is {current} and cannot move to {requested}."
        if allowed_from:
            detail += f" This is only possible while it is {_or_list(allowed_from)}."
        super().__init__(status_code=http_status.HTTP_409_CONFLICT, detail=detail)
        self.current_status = current
        self.requested_status = requested
        # Added to the JSON body by the HTTPException handler in main.py.
        self.response_fields = {"lifecycle_status": current, "requested_status": requested}


def can_move(current: Optional[str], to_status: str) -> bool:
    return to_status in TRANSITIONS.get(current, frozenset())


def check_transition(
    current: Optional[str],
    to_status: str,
    *,
    allowed_from: Optional[Sequence[str]] = None,
    action: Optional[str] = None,
) -> None:
    """Raise InvalidTransition unless ``current -> to_status`` is an edge (and ``current`` is in ``allowed_from``)."""
    if to_status not in STATES:
        raise ValueError(f"Unknown lifecycle status {to_status!r}")
    if not can_move(current, to_status) or (allowed_from is not None and current not in allowed_from):
        raise InvalidTransition(current, to_status, action=action, allowed_from=allowed_from)


def require_status(current: Optional[str], allowed: Sequence[str], *, action: str) -> None:
    """Raise InvalidTransition unless ``current`` is one of ``allowed``."""
    if current not in allowed:
        raise InvalidTransition(current, None, action=action, allowed_from=allowed)


# ---------------------------------------------------------------------------
# Writer
# ---------------------------------------------------------------------------

def _models():
    from app import models  # noqa: PLC0415 - models imports this module (STATES)

    return models


def joint_requested(features) -> bool:
    """New explicit requests and legacy co-income both require verification."""
    features = features or {}
    return bool(features.get("joint_requested") or features.get("coapplicant_income"))


def tracking_ref(application_id) -> str:
    return str(application_id)[:8].upper()


async def lock_status(db, application) -> str:
    """Lock the application row until the transaction ends and return its current status."""
    await db.refresh(
        application, attribute_names=["lifecycle_status", "lifecycle_updated_at"], with_for_update=True
    )
    return application.lifecycle_status


async def _append(
    db,
    application,
    from_status: Optional[str],
    to_status: str,
    *,
    actor_type: str,
    actor_id,
    event_type: str,
    reason: Optional[str],
    details: Optional[Mapping[str, Any]],
    audit_action: Optional[str],
):
    """Set the status and append its lifecycle event and (unless ``audit_action`` is None) its audit event."""
    from app.core.audit import append_audit_event  # noqa: PLC0415 - imports models

    models = _models()
    occurred_at = datetime.now(timezone.utc)
    payload = to_jsonable(dict(details or {}))

    application.lifecycle_status = to_status
    application.lifecycle_updated_at = occurred_at
    event = models.LifecycleEvent(
        id=uuid.uuid4(),
        application_id=application.id,
        event_type=event_type,
        from_status=from_status,
        to_status=to_status,
        actor_type=actor_type,
        actor_id=actor_id,
        reason=reason,
        occurred_at=occurred_at,
        payload=payload,
    )
    db.add(event)
    await db.flush()

    if audit_action:
        ref = tracking_ref(application.id)
        if from_status == to_status:
            description = f"Loan application {ref} stays {to_status} ({event_type})"
        else:
            description = f"Loan application {ref} moved from {from_status} to {to_status}"
        await append_audit_event(db, {
            "occurred_at": occurred_at,
            "actor_type": actor_type,
            "actor_id": actor_id,
            "action": audit_action,
            "category": models.AuditAction.get_category(audit_action),
            "severity": "WARNING" if to_status == REJECTED else "INFO",
            "entity_type": "loan_application",
            "entity_id": application.id,
            "description": description,
            "payload": {"metadata": {
                "from_status": from_status,
                "to_status": to_status,
                "event_type": event_type,
                "reason": reason,
                "lifecycle_event_id": str(event.id),
                **payload,
            }},
        })
    return event


async def record_submitted(db, application, *, actor_type: str, actor_id):
    """The first event of a new application: SUBMITTED, with no from status.

    The caller has added and flushed the application. No audit row is
    appended: the caller's LOAN_APPLIED event records the submission.
    """
    return await _append(
        db, application, None, SUBMITTED,
        actor_type=actor_type, actor_id=actor_id, event_type="APPLICATION_SUBMITTED",
        reason="Loan application submitted", details=None, audit_action=None,
    )


async def transition(
    db,
    application,
    to_status: str,
    *,
    actor_type: str,
    actor_id=None,
    event_type: Optional[str] = None,
    reason: Optional[str] = None,
    details: Optional[Mapping[str, Any]] = None,
    audit_action: Optional[str] = STATUS_CHANGED_ACTION,
    allowed_from: Optional[Sequence[str]] = None,
    action: Optional[str] = None,
):
    """Move ``application`` to ``to_status`` in the caller's transaction (see the module docstring).

    ``actor_type`` is "customer" (``actor_id`` a users id), "admin" (an
    admin_users id) or "system" (no id). ``allowed_from`` narrows the states
    this operation accepts, and ``action`` names it in the 409 message.
    Returns the new ``models.LifecycleEvent``.
    """
    current = await lock_status(db, application)
    check_transition(current, to_status, allowed_from=allowed_from, action=action)
    return await _append(
        db, application, current, to_status,
        actor_type=actor_type, actor_id=actor_id, event_type=event_type or to_status,
        reason=reason, details=details, audit_action=audit_action,
    )


# ---------------------------------------------------------------------------
# KYC and agreement stages
# ---------------------------------------------------------------------------

_EPOCH = datetime.min.replace(tzinfo=timezone.utc)

# States that sync_kyc moves from (forward along the KYC edges, or back to KYC_PENDING).
KYC_SYNC_STATES = (APPROVED, KYC_PENDING, KYC_SUBMITTED, KYC_VERIFIED, AGREEMENT_ISSUED)

_KYC_STEP = {
    KYC_PENDING: ("KYC_STARTED", "KYC started: a document or the bank details were saved"),
    KYC_SUBMITTED: ("KYC_SUBMITTED", "Every required KYC document is uploaded and waits for verification"),
    KYC_VERIFIED: ("KYC_VERIFIED", "Every required KYC document is verified"),
    AGREEMENT_ISSUED: ("AGREEMENT_ISSUED", "Loan agreement issued"),
    AGREEMENT_SIGNED: ("AGREEMENT_SIGNED", "Loan agreement signed by the customer"),
}
_KYC_BACK = ("KYC_DOCUMENTS_INCOMPLETE", "A required KYC document was rejected or removed")


def document_code(document_type: Optional[str], codes: Iterable[str]) -> Optional[str]:
    """The required code that ``document_type`` is for: equal to it, or its ``_CODE`` suffix (ID_PROOF_PAN is PAN)."""
    value = (document_type or "").upper()
    matches = [code for code in codes if value == code or value.endswith("_" + code)]
    return max(matches, key=len) if matches else None


def required_documents_state(documents: Iterable[Any], required_codes: Sequence[str]) -> tuple[bool, bool]:
    """(current, verified) for the required document codes.

    ``documents`` have ``id``, ``document_type``, ``verification_status`` and
    ``uploaded_at``. The current document of a code is its latest upload.
    current: every code has one that is not REJECTED; verified: every code's is VERIFIED.
    """
    latest: dict[str, tuple] = {}
    for doc in documents:
        code = document_code(doc.document_type, required_codes)
        if code is None:
            continue
        key = (doc.uploaded_at or _EPOCH, str(doc.id))
        if code not in latest or key > latest[code][0]:
            latest[code] = (key, (doc.verification_status or "PENDING").upper())
    current = all(code in latest and latest[code][1] != "REJECTED" for code in required_codes)
    verified = all(code in latest and latest[code][1] == "VERIFIED" for code in required_codes)
    return current, verified


@dataclass(frozen=True)
class KycEvidence:
    """What the KYC, bank and agreement rows of one application show."""

    has_documents: bool = False
    has_bank_account: bool = False
    required_current: bool = False
    required_verified: bool = False
    agreement_status: Optional[str] = None  # None when there is no agreement

    @property
    def agreement_issued(self) -> bool:
        return self.agreement_status is not None and self.agreement_status != "VOID"

    @property
    def agreement_signed(self) -> bool:
        return self.agreement_status == "SIGNED"


def kyc_path(start: str, evidence: KycEvidence) -> list[str]:
    """The statuses after ``start`` that the evidence allows, following the forward KYC edges in order."""
    path = []
    current = start
    while True:
        if current == APPROVED and (evidence.has_documents or evidence.has_bank_account):
            nxt = KYC_PENDING
        elif current == KYC_PENDING and evidence.required_current:
            nxt = KYC_SUBMITTED
        elif current == KYC_SUBMITTED and evidence.required_verified:
            nxt = KYC_VERIFIED
        elif current == KYC_VERIFIED and evidence.agreement_issued:
            nxt = AGREEMENT_ISSUED
        elif current == AGREEMENT_ISSUED and evidence.agreement_signed:
            nxt = AGREEMENT_SIGNED
        else:
            return path
        path.append(nxt)
        current = nxt


def _required_codes(required_codes: Optional[Sequence[str]]) -> tuple:
    if required_codes is not None:
        return tuple(required_codes)
    from app.core.settings import get_settings  # noqa: PLC0415

    return tuple(get_settings().kyc_required_documents)


async def load_kyc_evidence(db, application_id, required_codes: Optional[Sequence[str]] = None) -> KycEvidence:
    models = _models()
    codes = _required_codes(required_codes)
    documents = (await db.execute(
        select(
            models.KYCDocument.id,
            models.KYCDocument.document_type,
            models.KYCDocument.verification_status,
            models.KYCDocument.uploaded_at,
        ).where(models.KYCDocument.application_id == application_id)
    )).all()
    bank = (await db.execute(
        select(models.BankAccountDetails.id)
        .where(models.BankAccountDetails.application_id == application_id)
        .limit(1)
    )).first()
    agreement = (await db.execute(
        select(models.LoanAgreement.id, models.LoanAgreement.status)
        .where(models.LoanAgreement.application_id == application_id)
        .limit(1)
    )).first()
    current, verified = required_documents_state(documents, codes)
    return KycEvidence(
        has_documents=bool(documents),
        has_bank_account=bank is not None,
        required_current=current,
        required_verified=verified,
        agreement_status=(agreement.status or "PENDING") if agreement is not None else None,
    )


async def sync_kyc(
    db,
    application,
    *,
    actor_type: str,
    actor_id=None,
    trigger: str,
    details: Optional[Mapping[str, Any]] = None,
    required_codes: Optional[Sequence[str]] = None,
) -> list:
    """Move the status along the KYC and agreement edges as far as the stored rows allow.

    Called by every handler that writes KYC documents, bank details or the
    agreement, after its own writes and before its commit. From KYC_SUBMITTED
    it first moves back to KYC_PENDING when a required document is no longer
    current (rejected or removed). It never makes an illegal move, so it never
    raises InvalidTransition, and outside KYC_SYNC_STATES it does nothing.
    Returns the lifecycle events it appended.
    """
    await db.flush()  # the caller's pending writes are part of the evidence
    current = await lock_status(db, application)
    if current not in KYC_SYNC_STATES:
        return []
    evidence = await load_kyc_evidence(db, application.id, required_codes)
    step_details = {"trigger": trigger, **dict(details or {})}

    events = []
    if current == KYC_SUBMITTED and not evidence.required_current:
        event_type, reason = _KYC_BACK
        events.append(await transition(
            db, application, KYC_PENDING, actor_type=actor_type, actor_id=actor_id,
            event_type=event_type, reason=reason, details=step_details,
        ))
        current = KYC_PENDING
    for nxt in kyc_path(current, evidence):
        event_type, reason = _KYC_STEP[nxt]
        events.append(await transition(
            db, application, nxt, actor_type=actor_type, actor_id=actor_id,
            event_type=event_type, reason=reason, details=step_details,
        ))
    return events


# ---------------------------------------------------------------------------
# Repayment stages
# ---------------------------------------------------------------------------

async def emi_progress(db, application_id) -> tuple[int, int]:
    """(EMIs paid, EMIs scheduled), counting each EMI number once."""
    models = _models()
    emi_number = models.Repayment.emi_number
    row = (await db.execute(
        select(
            func.count(distinct(emi_number)).filter(models.Repayment.payment_status == "PAID"),
            func.count(distinct(emi_number)),
        ).where(models.Repayment.application_id == application_id)
    )).one()
    return int(row[0] or 0), int(row[1] or 0)


async def sync_repayment(
    db,
    application,
    *,
    actor_type: str,
    actor_id=None,
    details: Optional[Mapping[str, Any]] = None,
) -> list:
    """After an EMI payment: DISBURSED to REPAYING (first EMI paid) and REPAYING to CLOSED (every EMI paid).

    A one-instalment loan takes both moves in one call. Returns the events appended.
    """
    await db.flush()
    current = await lock_status(db, application)
    paid, scheduled = await emi_progress(db, application.id)
    progress = {"emis_paid": paid, "emis_scheduled": scheduled, **dict(details or {})}
    events = []
    if current == DISBURSED and paid > 0:
        events.append(await transition(
            db, application, REPAYING, actor_type=actor_type, actor_id=actor_id,
            event_type="REPAYMENT_STARTED", reason="First EMI paid", details=progress,
        ))
        current = REPAYING
    if current == REPAYING and scheduled > 0 and paid >= scheduled:
        events.append(await transition(
            db, application, CLOSED, actor_type=actor_type, actor_id=actor_id,
            event_type="LOAN_CLOSED", reason="Every EMI is paid", details=progress,
        ))
    return events


# ---------------------------------------------------------------------------
# Timeline
# ---------------------------------------------------------------------------

async def timeline_events(db, application_id) -> list:
    """The application's lifecycle events, oldest first."""
    models = _models()
    result = await db.execute(
        select(models.LifecycleEvent)
        .where(models.LifecycleEvent.application_id == application_id)
        .order_by(models.LifecycleEvent.occurred_at, models.LifecycleEvent.seq)
    )
    return list(result.scalars().all())


def _iso(value: Optional[datetime]) -> Optional[str]:
    return value.isoformat() if value is not None else None


CUSTOMER_MESSAGES = {
    SUBMITTED: "Your application has been received.",
    PENDING_REVIEW: "Your application is being reviewed. We will let you know if more information is needed.",
    DOCUMENTS_REQUIRED: "Additional information has been requested. Check your notifications for the request.",
    APPROVED: "Review your verification and agreement steps.",
    REJECTED: "See your decision notice or contact support for the reasons and review options.",
    KYC_PENDING: "Complete the outstanding verification steps.",
}


def customer_event_message(event) -> Optional[str]:
    """Only document labels and branch instructions are public, never staff notes."""
    if event.event_type == "DOCUMENTS_REQUESTED" and event.to_status == DOCUMENTS_REQUIRED:
        payload = event.payload or {}
        documents = payload.get("documents_requested")
        if isinstance(documents, list) and documents and all(isinstance(d, str) for d in documents):
            text = "Requested documents: " + ", ".join(documents) + "."
            if payload.get("office_visit_required"):
                text += " Bring the originals to the branch."
            return text
    return CUSTOMER_MESSAGES.get(event.to_status)


def timeline_response(application, events: Iterable[Any], *, for_admin: bool) -> dict:
    """Body of the timeline endpoints. Customers do not see actor ids or event details."""
    items = []
    for event in events:
        item = {
            "event_type": event.event_type,
            "from_status": event.from_status,
            "to_status": event.to_status,
            "actor_type": event.actor_type,
            "reason": event.reason if for_admin else customer_event_message(event),
            "occurred_at": _iso(event.occurred_at),
        }
        if for_admin:
            item = {
                "id": str(event.id),
                "seq": event.seq,
                **item,
                "actor_id": str(event.actor_id) if event.actor_id else None,
                "details": event.payload or {},
            }
        items.append(item)
    return {
        "application_id": str(application.id),
        "tracking_id": tracking_ref(application.id),
        "lifecycle_status": application.lifecycle_status,
        "decision": decision_for(application.lifecycle_status),
        "lifecycle_updated_at": _iso(application.lifecycle_updated_at),
        "events": items,
    }


# ---------------------------------------------------------------------------
# Backfill of applications created before lifecycle_status existed
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class BackfillFacts:
    """Today's fields of one application, read by the startup backfill."""

    prediction_decision: Optional[str]
    ml_probability: Optional[float]
    review_decision: Optional[str]  # latest officer_reviews.final_decision
    kyc: KycEvidence
    kyc_completed: bool  # kyc_status_tracking.overall_status = COMPLETED
    disbursed: bool  # a COMPLETED disbursement exists
    emis_paid: int
    emis_scheduled: int


@dataclass
class BackfillResult:
    status: str
    decision: Optional[str]  # effective credit decision
    decision_source: Optional[str]  # officer_review, prediction, ml_probability or default
    fallback: bool = False  # decision taken from the 3.4 thresholds
    notes: list = field(default_factory=list)  # anomalies, listed in the backfill report


def effective_decision(facts: BackfillFacts) -> tuple[Optional[str], Optional[str], bool, list]:
    """(decision, source, fallback, notes) of an existing application.

    The latest officer review, else the stored decision when it is an ML
    decision or DOCUMENTS_REQUIRED (written by the old document request; the
    officer decides again), else the 3.4 thresholds on the ML probability
    (``fallback``), else PENDING_REVIEW (an officer decides).
    """
    notes = []
    if facts.review_decision in OFFICER_DECISIONS:
        return facts.review_decision, "officer_review", False, notes
    prediction = facts.prediction_decision
    if prediction in ML_DECISIONS or prediction == DOCUMENTS_REQUIRED:
        return prediction, "prediction", False, notes
    if prediction is None:
        return None, None, False, notes
    by_probability = decision_from_probability(facts.ml_probability)
    if by_probability is not None:
        return by_probability, "ml_probability", True, notes
    notes.append(f"loan_predictions.decision is {prediction!r} and there is no ML probability")
    return PENDING_REVIEW, "default", True, notes


def backfill_status(facts: BackfillFacts) -> BackfillResult:
    """The status of an existing application, from today's fields (run once at startup).

    1. Disbursed (a COMPLETED disbursement, or loan_predictions.decision
       DISBURSED): CLOSED when every scheduled EMI is paid, REPAYING when one
       is, otherwise DISBURSED.
    2. No prediction: SUBMITTED.
    3. Effective decision REJECTED, PENDING_REVIEW or DOCUMENTS_REQUIRED: that status.
    4. Effective decision APPROVED: the KYC path from APPROVED (``kyc_path``),
       so a stage is reached only when the stage before it is complete. An
       agreement signed before the documents were verified therefore leaves
       the application at the earlier KYC status; such rows are noted.
    """
    decision, source, fallback, notes = effective_decision(facts)
    result = BackfillResult(status=SUBMITTED, decision=decision, decision_source=source, fallback=fallback, notes=notes)

    if facts.disbursed or facts.prediction_decision == DISBURSED:
        if facts.emis_scheduled > 0 and facts.emis_paid >= facts.emis_scheduled:
            result.status = CLOSED
        elif facts.emis_paid > 0:
            result.status = REPAYING
        else:
            result.status = DISBURSED
        if not facts.disbursed:
            notes.append("loan_predictions.decision is DISBURSED but no COMPLETED disbursement row exists")
        if decision not in (APPROVED, None):
            notes.append(f"disbursed although the credit decision is {decision}")
        return result

    if facts.emis_paid > 0:
        notes.append(f"{facts.emis_paid} EMI(s) marked PAID although the loan was never disbursed; ignored")

    if decision is None:
        result.status = SUBMITTED
        return result

    later_records = []
    if facts.kyc.has_documents or facts.kyc.has_bank_account:
        later_records.append("KYC documents or bank details")
    if facts.kyc.agreement_issued:
        later_records.append(f"a loan agreement ({facts.kyc.agreement_status})")

    if decision in (REJECTED, PENDING_REVIEW, DOCUMENTS_REQUIRED):
        # KYC records here mean the decision changed after an approval; the
        # earlier status is kept, so an officer decides again.
        result.status = decision
        if later_records:
            notes.append(f"{decision} but has " + " and ".join(later_records))
        return result

    path = kyc_path(APPROVED, facts.kyc)
    result.status = path[-1] if path else APPROVED
    reached = (APPROVED, *path)
    if facts.kyc.agreement_issued and AGREEMENT_ISSUED not in reached:
        missing = "not every required KYC document is verified"
        if not facts.kyc.required_current:
            missing = "a required KYC document is missing or rejected"
        notes.append(
            f"loan agreement is {facts.kyc.agreement_status} but {missing}; "
            f"kept at {result.status} until KYC is verified"
        )
    if facts.kyc_completed and KYC_SUBMITTED not in reached:
        notes.append("kyc_status_tracking says COMPLETED but a required KYC document is missing or rejected")
    return result
