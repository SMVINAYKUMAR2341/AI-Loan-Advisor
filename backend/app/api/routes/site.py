import asyncio

from fastapi import Response
from sqlalchemy import text

from app import aggregates
from app import pricing
from app.core.settings import get_settings
from app.database import get_db
from datetime import datetime
from fastapi import APIRouter
from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession
from app import database
from app import schemas


router = APIRouter()


@router.head("/", include_in_schema=False)
@router.get("/", operation_id="read_root__get")
def read_root():
    return {"message": "Loan Advisor API is running", "version": "1.0.0"}


@router.head("/livez", include_in_schema=False)
@router.get("/livez")
async def liveness(response: Response):
    response.headers["Cache-Control"] = "no-store"
    return {"status": "ok"}


async def database_available(db: AsyncSession) -> bool:
    # Bound both pool checkout and execution, including during overload.
    try:
        result = await asyncio.wait_for(db.execute(text("SELECT 1")), timeout=3)
        return result.scalar() == 1
    except Exception:
        return False


@router.head("/readyz", include_in_schema=False)
@router.get("/readyz")
async def readiness(response: Response, db: AsyncSession = Depends(get_db)):
    response.headers["Cache-Control"] = "no-store"
    if await database_available(db):
        return {"status": "ready", "database": "connected"}
    response.status_code = 503
    response.headers["Retry-After"] = "5"
    return {"status": "not_ready", "database": "disconnected"}


@router.head("/health", include_in_schema=False)
@router.get("/health", operation_id="health_check_health_get")
async def health_check(db: AsyncSession = Depends(get_db)):
    # Keep the legacy response status for existing dashboard clients.
    connected = await database_available(db)
    return {
        "status": "healthy" if connected else "unhealthy",
        "database": "connected" if connected else "disconnected",
        "timestamp": datetime.now().isoformat(),
        **({} if connected else {"error": "Database unavailable"}),
    }


@router.get("/site/config", response_model=schemas.SiteConfig)
async def get_site_config():
    """Lender identity, grievance officer and time estimates from Settings (null when
    unset), the interest rate range of the prediction pricing (app/pricing.py) and
    the processing fee percent. Public: the landing page, signup and dashboard read it.
    """
    config = get_settings()
    lowest_rate, highest_rate = pricing.rate_range()
    return schemas.SiteConfig(
        lender=schemas.SiteLender(
            name=config.lender_name,
            cin=config.lender_cin,
            rbi_registration=config.lender_rbi_registration,
            address=config.lender_address,
        ),
        grievance_officer=schemas.SiteGrievanceOfficer(
            name=config.grievance_officer_name,
            email=config.grievance_officer_email,
            phone=config.grievance_officer_phone,
        ),
        time_estimates=schemas.SiteTimeEstimates(
            review=config.time_estimate_review,
            disbursement=config.time_estimate_disbursement,
        ),
        rate_range=schemas.SiteRateRange(min=lowest_rate, max=highest_rate),
        processing_fee_percent=config.processing_fee_percent,
    )


@router.get("/site/stats", response_model=schemas.SiteStats)
async def get_site_stats(db: AsyncSession = Depends(database.get_db)):
    """Landing page figures from the database: applications processed (with a credit
    decision) and the amount disbursed (disbursements that are not FAILED).
    Public; recomputed at most every 5 minutes (app/aggregates.py).
    """
    return schemas.SiteStats(**await aggregates.landing_stats(db))
