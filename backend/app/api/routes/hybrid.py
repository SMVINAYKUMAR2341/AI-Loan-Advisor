"""Versioned publication, including explicit suspension via enabled=false."""
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.exc import IntegrityError

from app import database
from app.core import auth
from app.services import hybrid
from app.services.audit import log_audit

router = APIRouter(prefix="/admin/hybrid", tags=["Hybrid approval"])


def view(row):
    return dict(product=row.product, version=row.version, published_by=row.published_by,
                published_at=row.published_at, **row.rules)


@router.get("/rules")
async def rules(admin=Depends(auth.require_permission("system.configure")),
                db=Depends(database.get_db)):
    return [view(row) if (row := await hybrid.latest(db, product))
            else dict(product=product, version=0, enabled=False)
            for product in hybrid.PRODUCTS]


@router.post("/rules")
async def publish(body: hybrid.Publish, request: Request,
                  admin=Depends(auth.require_permission("system.configure", fresh=True)),
                  db=Depends(database.get_db)):
    current = await hybrid.latest(db, body.product)
    if body.expected_version != (current.version if current else 0):
        raise HTTPException(409, "Rules changed. Refresh before publishing.")
    row = hybrid.Publication(product=body.product, version=body.expected_version + 1,
                             published_by=str(admin.id), published_at=hybrid.uw.now(),
                             rules=body.model_dump(exclude={"product", "expected_version"}))
    db.add(row)
    try:
        await db.flush()
    except IntegrityError as exc:
        # Concurrent publishers compete for the same (product, version).
        await db.rollback()
        raise HTTPException(409, "Rules changed. Refresh before publishing.") from exc
    result = view(row)
    await log_audit(db, admin.id, "HYBRID_RULE_PUBLISHED", "hybrid_rules", body.product,
                    metadata=result, request=request, actor_type="admin")
    await db.commit()
    return result
