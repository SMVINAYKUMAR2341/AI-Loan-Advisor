"""Application UUID identifies an offer stream. Mutations require its current revision."""
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import select

from app import database, lifecycle, models
from app.core import auth
from app.services import offers as terms, underwriting as uw
from app.services.audit import log_audit


def private(response: Response):
    response.headers["Cache-Control"] = "private, no-store"


router = APIRouter(prefix="/api/v1", dependencies=[Depends(private)])
session = Depends(database.get_db)
customer = Depends(auth.get_current_user)
fresh = Depends(auth.require_fresh_auth)
officer = Depends(auth.get_current_review_officer)


def panel_offer(offer):
    """Expose the OfferPanel contract without internal identity or evidence fields."""
    fields = ("version", "status", "minimum", "maximum", "max_emi", "tenures",
              "rate", "fee_percent", "sanction", "participants", "collateral")
    result = {key: offer[key] for key in fields}
    if offer["status"] == "accepted":
        result["selection"] = offer["selection"]
    return result


async def load(db, ident, user=None, *, reading=False):
    query = select(models.LoanApplication).where(models.LoanApplication.id == ident)
    if user:
        query = query.where(models.LoanApplication.user_id == user.id)
    loan = await db.scalar(query.with_for_update().execution_options(populate_existing=True))
    if not loan or not uw.enabled(loan):
        raise HTTPException(404, "Offer unavailable")
    row, case = await uw.fetch(db, loan)
    terms.approved(case)
    if reading and case.get("offer") and case["offer"]["approval"] == case["final"]["at"]:
        return loan, row, case
    allowed = (lifecycle.KYC_VERIFIED, lifecycle.AGREEMENT_ISSUED, lifecycle.AGREEMENT_SIGNED) if user is None else (lifecycle.KYC_VERIFIED,)
    uw.require(loan.lifecycle_status in allowed, "Offer requires verified KYC before payout")
    await terms.unreserved(db, loan)
    if user is not None:
        uw.require(not await draft(db, loan), "Agreement already issued")
        await terms.replaceable(db, loan, case, None)
    return loan, row, case


async def draft(db, loan):
    return await db.scalar(select(models.LoanAgreement).where(
        models.LoanAgreement.application_id == loan.id).with_for_update())


async def archive_agreement(db, loan, row, case, admin):
    agreement = await draft(db, loan)
    if loan.lifecycle_status == lifecycle.AGREEMENT_SIGNED:
        from app.services.agreement_versions import supersede
        await supersede(db, loan, row, case, agreement, admin)
        return
    await terms.replaceable(db, loan, case, agreement)
    if not agreement:
        return
    terms.accepted(loan, case, agreement)
    # Save the complete draft in encrypted history only. No archived text in customer case views.
    case["archived_draft"] = {
        column.name: getattr(agreement, column.name) for column in agreement.__table__.columns
    }
    for field in ("id", "user_id", "application_id", "created_at"):
        case["archived_draft"][field] = str(case["archived_draft"][field])
    uw.save(db, row, case, admin.id, "DraftArchived", str(agreement.id))
    case.pop("archived_draft")
    await db.delete(agreement)
    await db.flush()
    if loan.lifecycle_status == lifecycle.AGREEMENT_ISSUED:
        await lifecycle._append(db, loan, loan.lifecycle_status, lifecycle.KYC_VERIFIED,
                                actor_type="admin", actor_id=admin.id, event_type="OFFER_REVISED",
                                reason="Unsigned draft superseded", details={"id": str(agreement.id)},
                                audit_action=None)


async def persist(db, loan, row, case, actor, action, reason=None):
    offer = case["offer"]
    uw.save(db, row, case, actor.id, action, str(offer["version"]))
    staff = action == "OfferOverride"
    if staff:
        uw.notify(db, loan, loan.user_id, "Your loan offer has changed. Review the new terms.")
    await log_audit(db, actor.id, action, entity_type="loan_offer", entity_id=loan.id,
                    actor_type="admin" if staff else "customer",
                    metadata=dict(version=offer["version"], revision=row.version, reason=reason))
    await db.commit()
    return panel_offer(offer)


@router.post("/offers/{ident}/ensure")
async def ensure(ident: UUID, user=customer, db=session):
    loan, row, case = await load(db, ident, user, reading=True)
    previous = case.get("offer")
    if previous and previous["approval"] == case["final"]["at"]:
        return panel_offer(terms.current(loan, case))
    uw.require(loan.lifecycle_status == lifecycle.KYC_VERIFIED and
               not (previous or {}).get("agreement_id"), "Agreement already issued")
    terms.issue(loan, row, case)
    return await persist(db, loan, row, case, user, "OfferGenerated")


@router.get("/admin/applications/{ident}/offer")
async def inspect_offer(ident: UUID, admin=officer, db=session):
    loan, row, case = await load(db, ident, reading=True)
    if case.get("offer") and case["offer"]["approval"] == case["final"]["at"]:
        return panel_offer(terms.current(loan, case))
    return panel_offer(dict(terms.prepare(loan, row, case), version=row.version, status="proposed"))


@router.post("/admin/applications/{ident}/offer")
async def override(ident: UUID, body: terms.Override, admin=officer, db=session):
    loan, row, case = await load(db, ident)
    previous = case.get("offer")
    uw.require(not any(case.get(k) for k in ("lien", "clearance", "released"))
               and not case.get("custody", {}).get("charges"),
               "Registered security requires separate review")
    if previous and previous["approval"] == case["final"]["at"]:
        terms.current(loan, case, body.version)
        uw.require(previous["status"] in ("issued", "accepted"), "Offer decision is final")
    else:
        uw.require(row.version == body.version, "Refresh the proposed terms")
    # Validate before staging any removal or lifecycle change.
    prepared = terms.prepare(loan, row, case, body)
    await archive_agreement(db, loan, row, case, admin)
    terms.issue(loan, row, case, prepared=prepared)
    return await persist(db, loan, row, case, admin, "OfferOverride", body.reason)


async def selection(db, ident, user, body):
    loan, row, case = await load(db, ident, user)
    offer = terms.current(loan, case, body.version)
    uw.require(offer["status"] == "issued", "Offer already decided")
    return loan, row, case, offer, terms.quote(loan, case, offer, body.amount, body.months)


@router.post("/offers/{ident}/preview")
async def preview(ident: UUID, body: terms.Selection, user=customer, db=session):
    return (await selection(db, ident, user, body))[-1]


@router.post("/offers/{ident}/accept")
async def accept(ident: UUID, body: terms.Selection, user=fresh, db=session):
    loan, row, case, offer, quote = await selection(db, ident, user, body)
    terms.clear_signatures(case)
    case.update({k: quote[k] for k in ("amount", "months", "rate", "emi")})
    # Keep the original model input in features_json and the earlier case revision.
    loan.loan_amount, loan.loan_duration = quote["amount"], quote["months"]
    offer.update(selection=quote, status="accepted", borrower=str(user.id),
                 accepted_at=uw.now(), basis=terms.basis(loan, case))
    for recipient in {person["user"] for person in case["roles"].values() if person.get("user")}:
        uw.notify(db, loan, UUID(str(recipient)), "Review the accepted loan terms in your participation requests before signing.")
    return await persist(db, loan, row, case, user, "OfferAccepted")


@router.post("/offers/{ident}/decline")
async def decline(ident: UUID, body: terms.Revision, user=fresh, db=session):
    loan, row, case = await load(db, ident, user)
    offer = terms.current(loan, case, body.version)
    uw.require(offer["status"] == "issued", "Offer already decided")
    terms.clear_signatures(case)
    offer.update(status="declined", declined_at=uw.now(), borrower=str(user.id))
    return await persist(db, loan, row, case, user, "OfferDeclined")
