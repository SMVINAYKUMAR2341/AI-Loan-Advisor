from app.services.assessment_view import current_prediction
from app.services import pdf_client
from hashlib import sha256
from app import aggregates
from app import lifecycle
from app import reports
from app.services.customer_analysis import snapshot, customer_pdf
from app.core.runtime import logger
from datetime import datetime, timedelta
from sqlalchemy import update
from app.services.audit import log_audit
from app.core.settings import get_settings
from fastapi import Body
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
    current_admin: models.AdminUser = Depends(auth.require_permission("reports.read")),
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


async def record_access(db, application_id, actor_id, action, actor_type="customer", **metadata):
    await log_audit(db, actor_id, action, entity_type="loan_report", entity_id=application_id,
                    actor_type=actor_type, metadata=metadata)
    await db.commit()


async def report_response(db, application, audience, actor_id, preview=False):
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
    digest = sha256(pdf).hexdigest()
    await record_access(db, application.id, actor_id, "REPORT_PREVIEW" if preview else "REPORT_DOWNLOAD",
                        "admin" if audience == "admin" else "customer", pdf_sha256=digest, version="1-" + digest)
    return Response(content=pdf, media_type="application/pdf", headers={
        "X-Content-SHA256": digest,
        "X-Report-Version": "1-" + digest,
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
    explain: bool = False,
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
        await record_access(db, application.id, current_user.id, "ESTIMATE_DOWNLOAD",
                            pdf_sha256=headers["X-Content-SHA256"])
        return Response(content=pdf_bytes, media_type="application/pdf", headers=headers)
    prediction = current_prediction(application, application.prediction)
    analysis = reports._analysis(application)
    analysis.pop("terms", None)
    analysis["credit_score"]["display"] = prediction.credit_score_band
    if data["budget"]:
        analysis["income_analysis"].update(data["budget"])
    analysis["model_version"] = prediction.model_version
    analysis["model_score"] = (prediction.ml_probability
        if (prediction.model_version or "").startswith("xgboost_") else None)
    if (explain and analysis["model_score"] is not None and
            not any("shap_value" in f for f in analysis["explanations"])):
        from app.services.inference import _analyze_loan, run_prediction_with_backpressure
        try:
            features = application.features_json or {}
            inputs = {k: features[k] for k in schemas.LoanApplicationCreate.model_fields
                      if k != "intake" and k in features}
            result = await run_prediction_with_backpressure(_analyze_loan, inputs)
            saved = (features.get("revision_prediction") or {}).get("inference_metadata") or {}
            replay = result.get("inference_metadata") or {}
            if (all(saved.get(k) is None or saved[k] == replay.get(k)
                    for k in ("artifact_id", "feature_schema_version", "raw_class0_score")) and
                    result.get("model_version") == prediction.model_version and
                    result.get("ml_probability") == prediction.ml_probability and
                    result.get("approval_probability") == prediction.approval_probability):
                analysis["recomputed"] = [f for f in result["explanations"] if "shap_value" in f]
        except (HTTPException, ValueError, KeyError, TypeError, RuntimeError, TimeoutError):
            logger.warning("Optional feature explanation unavailable")
    data.update(analysis=analysis, **{key: analysis[key] for key in (
        "approval_probability", "credit_score", "risk", "decision", "decision_reason", "explanations")})
    await record_access(db, application.id, current_user.id, "ESTIMATE_VIEW")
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

    return await report_response(db, application, "owner", current_user.id, preview)


@router.get("/loan-application/{application_id}/report-qr")
async def get_report_qr_code(
    application_id: UUID,
    request: Request,
    current_user: models.User = Depends(auth.get_current_user),
    db: AsyncSession = Depends(database.get_db)
):
    """Create a short-lived proof of report availability. Never grants PDF access."""
    if get_settings().environment == "production" and request.url.scheme != "https":
        raise HTTPException(400, "HTTPS required")
    application = await owned_report(db, application_id, current_user.id, ready=True)
    token, expires_at = await reports.issue_qr_token(db, application, user_id=current_user.id)
    limit = datetime.now(timezone.utc) + timedelta(minutes=15)
    if expires_at > limit:
        expires_at = limit
        await db.execute(update(models.ReportQrToken).where(
            models.ReportQrToken.token_hash == reports.qr_token_hash(token)).values(expires_at=limit))
    url = str(request.url_for("verification_page")) + "#" + token
    png = await run_in_threadpool(make_qr, url)
    await record_access(db, application_id, current_user.id, "REPORT_SHARED", expires_at=expires_at.isoformat())
    return Response(png, media_type="image/png", headers={
        "Cache-Control": "private, no-store", "X-Token-Expiry": expires_at.isoformat()})


def make_qr(url):
    buf = BytesIO()
    qrcode.make(url).save(buf, format="PNG")
    return buf.getvalue()


async def owned_report(db, ident, owner, ready=False):
    loan = models.LoanApplication
    query = select(loan.id).where(loan.id == ident, loan.user_id == owner)
    if ready:
        query = query.join(models.LoanPrediction, models.LoanPrediction.application_id == loan.id)
    row = (await db.execute(query.with_for_update(of=loan))).first()
    if not row:
        raise HTTPException(404, "Report unavailable", headers=PRIVATE)
    return row


@router.delete("/loan-application/{application_id}/report-qr")
async def revoke_report_links(application_id: UUID, current_user=Depends(auth.get_current_user),
                              db: AsyncSession = Depends(database.get_db)):
    await owned_report(db, application_id, current_user.id)
    share = models.ReportQrToken
    result = await db.execute(update(share).where(
        share.application_id == application_id, share.user_id == current_user.id,
        share.revoked_at.is_(None)).values(revoked_at=datetime.now(timezone.utc)))
    await record_access(db, application_id, current_user.id, "REPORT_REVOKED", count=result.rowcount)
    return {"revoked": result.rowcount}


PRIVATE = {"Cache-Control": "private, no-store", "Referrer-Policy": "no-referrer",
           "X-Content-Type-Options": "nosniff"}


@router.get("/verify-report")
async def verification_page():
    # Fragments stay out of HTTP access logs. Remove before making a same-origin request.
    import secrets
    nonce = secrets.token_urlsafe(18)
    policy = f"default-src 'none'; script-src 'nonce-{nonce}'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'"
    return Response(f"""<!doctype html><title>Report verification</title>
<p id="result">Unable to verify this report.</p><script nonce="{nonce}">
const token = location.hash.slice(1);
history.replaceState(null, "", location.pathname);
fetch(location.pathname, {{method:"POST", credentials:"omit", body:token}})
.then(r => r.ok ? r.json() : null).then(data => {{
  if (data?.verified) document.getElementById("result").textContent =
    "A report is available. This does not verify a specific PDF or loan approval.";
}});
</script>""", media_type="text/html", headers={**PRIVATE, "Content-Security-Policy": policy})


@router.post("/verify-report")
async def verify_report(token: str = Body(media_type="text/plain"), db: AsyncSession = Depends(database.get_db)):
    return await get_shared_report(token, db)


@router.get("/shared-report/{token}")
async def get_shared_report(token: str, db: AsyncSession = Depends(database.get_db)):
    """Compatibility path returns only availability, including for legacy links."""
    if not token or len(token) > reports.MAX_QR_TOKEN_LENGTH:
        raise HTTPException(404, "Invalid link", headers=PRIVATE)
    model = models.ReportQrToken
    loan = models.LoanApplication
    share = await db.scalar(select(model).join(
        loan, (loan.id == model.application_id) & (loan.user_id == model.user_id)
    ).join(models.LoanPrediction, models.LoanPrediction.application_id == loan.id).where(
        model.token_hash == reports.qr_token_hash(token)
    ).with_for_update(read=True, of=model))
    if share is None:
        raise HTTPException(404, "Invalid link", headers=PRIVATE)
    now = datetime.now(timezone.utc)
    if share.revoked_at or min(share.expires_at, share.created_at + timedelta(minutes=15)) <= now:
        raise HTTPException(410, "Link unavailable", headers=PRIVATE)
    await record_access(db, share.application_id, None, "REPORT_VERIFIED", "system")
    return Response('{"verified":true}', media_type="application/json", headers=PRIVATE)


@router.get("/admin/applications/{application_id}/download-report")
async def admin_download_report(
    application_id: UUID,
    preview: bool = False,
    admin = Depends(auth.require_permission("reports.read")),
    db: AsyncSession = Depends(database.get_db)
):
    """Download the loan analysis report PDF of an application (admin), named by tracking reference."""
    application = await reports.load_application(db, application_id)
    if application is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Application not found")
    if application.prediction is None:
        raise HTTPException(status_code=400, detail="Loan prediction not yet generated")

    return await report_response(db, application, "admin", admin.id, preview)
