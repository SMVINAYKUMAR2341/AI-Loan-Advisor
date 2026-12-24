from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field

from app import database
from app.core import auth
from app.services import mandates, payments

router = APIRouter(prefix="/payments/mandates", dependencies=[Depends(payments.sandbox_only)])
user_dep = Depends(auth.get_current_user)
db_dep = Depends(database.get_db)


class Authorization(BaseModel):
    model_config = ConfigDict(extra="forbid")
    application_id: UUID
    method: Literal["UPI", "BANK"]
    limit_paise: int = Field(strict=True, gt=0, le=9007199254740991)
    consent: bool = Field(strict=True)


@router.get("/{application_id}")
async def status(application_id: UUID, response: Response, user=user_dep, db=db_dep):
    response.headers["Cache-Control"] = "no-store"
    loan = await mandates.owned(db, application_id, user.id, lock=False)
    return await mandates.state(db, loan)


@router.post("")
async def create(body: Authorization, user=user_dep, db=db_dep):

    if not body.consent:
        raise HTTPException(422, "Explicit AutoPay consent required.")
    loan = await mandates.owned(db, body.application_id, user.id)
    await mandates.authorize(db, loan, body.method, body.limit_paise)
    result = await mandates.state(db, loan)
    await db.commit()
    return result


@router.delete("/{application_id}/{mandate_id}")
async def cancel(application_id: UUID, mandate_id: UUID, user=user_dep, db=db_dep):
    loan = await mandates.owned(db, application_id, user.id)
    await mandates.revoke(db, loan, mandate_id)
    result = await mandates.state(db, loan)
    await db.commit()
    return result


@router.post("/{application_id}/{mandate_id}/reserve-due/{repayment_id}")
async def reserve_due(application_id: UUID, mandate_id: UUID, repayment_id: UUID,
                      response: Response, idempotency_key: UUID = Header(),
                      user=user_dep, db=db_dep):
    loan = await mandates.owned(db, application_id, user.id)
    attempt, replay = await mandates.reserve_due(db, loan, mandate_id, repayment_id, idempotency_key)
    if replay:
        response.headers["Idempotent-Replayed"] = "true"
    if attempt.status == "PENDING":
        response.status_code = 202
    result = payments.describe(attempt)
    await db.commit()
    return result
