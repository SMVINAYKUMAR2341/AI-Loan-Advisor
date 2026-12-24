"""Customer changes to an existing loan. No implicit save on opening the editor."""
from types import SimpleNamespace
from uuid import UUID

from fastapi import APIRouter, Depends, Query

from app.api.routes.underwriting import customer, load, private, session
from app.services import revisions as service
from app.services.audit import log_audit
from app.services.inference import _analyze_loan, run_prediction_with_backpressure
from app.services.underwriting import require

router = APIRouter(prefix="/api/v1/applications/{ident}", dependencies=[Depends(private)])


async def finish(db, loan, action):
    await db.flush()
    result = await service.workflow(db, loan)
    await log_audit(db, loan.user_id, action, "LOAN_APPLICATION", str(loan.id),
                    metadata={"revision": result["revision"]}, actor_type="customer")
    await db.commit()
    return result


@router.get("/workflow")
async def workflow(ident: UUID, user=customer, db=session):
    loan, _, _ = await load(db, ident, user)
    return await service.workflow(db, loan)


@router.put("/draft")
async def save(ident: UUID, body: service.Edit, user=customer, db=session):
    loan, row, case = await load(db, ident, user, True)
    await service.save_draft(db, loan, case, body, row=row)
    return await finish(db, loan, "APPLICATION_DRAFT_SAVED")


@router.delete("/draft")
async def discard(ident: UUID, revision: int = Query(ge=0), user=customer, db=session):
    loan, _, _ = await load(db, ident, user, True)
    await service.discard(db, loan, revision)
    return await finish(db, loan, "APPLICATION_DRAFT_DISCARDED")


@router.post("/submit-changes")
async def submit(ident: UUID, body: service.Edit, user=customer, db=session):
    owner = SimpleNamespace(id=user.id)
    loan, row, case = await load(db, ident, owner)
    features, _ = service.prepare(loan, case, body)
    snapshot = (row.version, loan.lifecycle_status, dict(loan.features_json))
    # Release the read transaction and expire its identity map before inference.
    await db.rollback()
    result = await run_prediction_with_backpressure(_analyze_loan, features)
    loan, row, case = await load(db, ident, owner, True)
    require(snapshot == (row.version, loan.lifecycle_status, dict(loan.features_json)),
            "Application changed during calculation. Reload before submitting.")
    await service.submit(db, loan, row, case, body, result)
    return await finish(db, loan, "APPLICATION_REVISED")
