from app.services import pdf_client
from hashlib import sha256
from app import aggregates
from app import lifecycle
from app import reports
from app.services.customer_analysis import snapshot, customer_pdf
from app.core.runtime import logger
from datetime import datetime
from datetime import timezone
from fastapi import APIRouter
from fastapi import Depends
from fastapi import HTTPException
from starlette.concurrency import run_in_threadpool
from fastapi import Request
from fastapi import Response
from fastapi import status
from io import BytesIO
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy.sql import func
from uuid import UUID
from app.core import auth
from app import database
from app import models
import qrcode
from app import schemas


router = APIRouter()


@router.get("/admin/reports/stats", response_model=schemas.AdminDashboardStats)
async def get_admin_reports(
    current_admin: models.AdminUser = Depends(auth.get_current_admin),
    db: AsyncSession = Depends(database.get_db)
):
    """
    Aggregated statistics for the admin Reports page, computed from the stored
    applications, disbursements and repayments (app/aggregates.py).

    ``monthlyTrends`` covers the last aggregates.TREND_MONTHS months (empty when
    they hold no data): applications, disbursement count and amount, and EMIs
    collected per month. ``statusDistribution`` counts the decision derived from
    lifecycle_status. A database error is an error response, never zero figures.
    """
    counts = await aggregates.decision_counts(db)
    total_loans = sum(counts.values())
    active_users = await db.scalar(
        select(func.count()).select_from(models.User).where(models.User.role == "customer")
    )
    return schemas.AdminDashboardStats(
        stats=schemas.ReportStats(
            totalLoans=total_loans,
            approvalRate=aggregates.approval_rate(counts, total_loans),
            totalDisbursed=await aggregates.disbursed_total(db),
            activeUsers=active_users or 0,
            totalCollected=await aggregates.collected_total(db),
        ),
        monthlyTrends=[schemas.MonthlyTrend(**item) for item in await aggregates.monthly_trends(db)],
        statusDistribution=[schemas.StatusDist(**item) for item in aggregates.status_distribution(counts)],
        emiSummary=schemas.EMISummary(**await aggregates.emi_summary(db)),
    )


async def report_response(application, audience, actor_id, preview=False):
    """Authorization and current data lookup must precede even a cache hit."""
    try:
        pdf = await run_in_threadpool(
            reports.render_report_pdf, application, audience=audience, actor_id=actor_id,
        )
    except HTTPException:
        raise
    except Exception:
        logger.error("Loan report generation failed")
        raise HTTPException(status_code=500, detail="The loan report could not be generated.") from None

    disposition = "inline" if preview else "attachment"
    filename = f"Loan_Report_{lifecycle.tracking_ref(application.id)}.pdf"
    return Response(content=pdf, media_type="application/pdf", headers={
        "X-Content-SHA256": sha256(pdf).hexdigest(),
        "Content-Disposition": f'{disposition}; filename="{filename}"',
        "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
    })


@router.get("/loan-application/{application_id}/analysis")
async def get_customer_analysis(
    application_id: UUID,
    response: Response,
    pdf: bool = False,
    current_user: models.User = Depends(auth.get_current_user),
    db: AsyncSession = Depends(database.get_db),
):
    """Return the stored estimate only for the authenticated owner."""
    application = await reports.load_application(db, application_id, user_id=current_user.id, include_terms=False)
    if application is None or application.prediction is None:
        raise HTTPException(status_code=404, detail="Application estimate unavailable")
    data = snapshot(application)
    headers = {"Cache-Control": "private, no-store"}
    if pdf:
        headers["Content-Disposition"] = f'attachment; filename="Estimate-{data["reference"]}.pdf"'
        pdf_bytes = (await run_in_threadpool(pdf_client.request_pdf, "estimate", estimate=data)
                     if pdf_client.enabled() else await run_in_threadpool(customer_pdf, data))
        headers["X-Content-SHA256"] = sha256(pdf_bytes).hexdigest()
        return Response(content=pdf_bytes, media_type="application/pdf", headers=headers)
    response.headers.update(headers)
    return data


@router.get("/loan-application/{application_id}/report")
async def get_loan_report(
    application_id: UUID,
    preview: bool = False,
    current_user: models.User = Depends(auth.get_current_user),
    db: AsyncSession = Depends(database.get_db),
):
    """Download the loan analysis report PDF of one of the customer's own applications.

    401 without a customer token; 404 for an application of another customer.
    """
    application = await reports.load_application(db, application_id, user_id=current_user.id)
    if application is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Application not found")
    if application.prediction is None:
        raise HTTPException(status_code=400, detail="Loan analysis not yet completed for this application")

    return await report_response(application, "owner", current_user.id, preview)


@router.get("/loan-application/{application_id}/report-qr")
async def get_report_qr_code(
    application_id: UUID,
    request: Request,
    current_user: models.User = Depends(auth.get_current_user),
    db: AsyncSession = Depends(database.get_db)
):
    """QR code (PNG) of a link that downloads the report of one of the customer's own applications.

    The link needs no login. Its token is stored hashed in report_qr_tokens and
    expires REPORT_QR_TTL_MINUTES after issue (the ``X-Token-Expiry`` header).
    401 without a customer token; 404 for an application of another customer.
    """
    application = await db.scalar(
        select(models.LoanApplication).where(
            models.LoanApplication.id == application_id,
            models.LoanApplication.user_id == current_user.id,
        )
    )
    if application is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Application not found")

    token, expires_at = await reports.issue_qr_token(db, application, user_id=current_user.id)
    await db.commit()

    # The request's base URL works for localhost, LAN addresses and deployed domains alike.
    # ?ref= shows the tracking reference to people reading the link; the endpoint ignores it.
    base_url = str(request.base_url).rstrip('/')
    shareable_url = f"{base_url}/shared-report/{token}?ref={lifecycle.tracking_ref(application.id)}"

    # Generate QR code - Use version=None for auto-fitting
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_L,
        box_size=10,
        border=4,
    )
    qr.add_data(shareable_url)
    qr.make(fit=True)
    buf = BytesIO()
    qr.make_image(fill_color="black", back_color="white").save(buf, format='PNG')

    return Response(
        content=buf.getvalue(),
        media_type="image/png",
        headers={
            "Cache-Control": "private, no-store",
            "X-Token-Expiry": expires_at.isoformat()
        }
    )


@router.get("/shared-report/{token}")
async def get_shared_report(token: str, db: AsyncSession = Depends(database.get_db)):
    """Download a report through a QR share link (no login).

    404 for an unknown token, 410 once the token has expired or was revoked.
    """
    share = await reports.find_qr_token(db, token)
    if share is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invalid or expired link")
    if share.revoked_at is not None:
        raise HTTPException(status_code=status.HTTP_410_GONE, detail="Link revoked")
    if share.expires_at <= datetime.now(timezone.utc):
        raise HTTPException(status_code=status.HTTP_410_GONE, detail="Link expired")

    application = await reports.load_application(
        db, share.application_id, user_id=share.user_id, include_terms=False,
    )
    if application is None or application.prediction is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Report not available")

    return await report_response(application, "share", share.token_hash)


@router.get("/admin/applications/{application_id}/download-report")
async def admin_download_report(
    application_id: UUID,
    preview: bool = False,
    admin = Depends(auth.require_admin()),
    db: AsyncSession = Depends(database.get_db)
):
    """Download the loan analysis report PDF of an application (admin), named by tracking reference."""
    application = await reports.load_application(db, application_id)
    if application is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Application not found")
    if application.prediction is None:
        raise HTTPException(status_code=400, detail="Loan prediction not yet generated")

    return await report_response(application, "admin", admin.id, preview)
