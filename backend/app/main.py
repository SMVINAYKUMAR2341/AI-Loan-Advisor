import asyncio
import logging
import os
from contextlib import asynccontextmanager

from app.api.routes import catalog, joint
from app.services.catalog import seed as seed_catalog
from app.api.routes import activity as activity_routes
from app.api.routes import admin as admin_routes
from app.api.routes import agreements as agreements_routes
from app.api.routes import auth as auth_routes
from app.api.routes import chatbot as chatbot_routes
from app.api.routes import customers as customers_routes
from app.api.routes import disbursements as disbursements_routes
from app.api.routes import kyc as kyc_routes
from app.api.routes import loans as loans_routes
from app.api.routes import notifications as notifications_routes
from app.api.routes import predictions as predictions_routes
from app.api.routes import repayments as repayments_routes
from app.api.routes import reports as reports_routes
from app.api.routes import site as site_routes
from app.api.routes import tickets as tickets_routes
from app.core.runtime import settings
from app.core.schema_patches import initialize_database_schema
from sqlalchemy.exc import OperationalError, TimeoutError as PoolTimeout
from fastapi import FastAPI
from fastapi import HTTPException
from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from app import database
from app.database import officer_review_schema
from starlette.types import ASGIApp, Message, Receive, Scope, Send


logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(application: FastAPI):
    try:
        try:
            await startup()
        except Exception as exc:
            if settings.environment != "production":
                raise
            # Startup errors go straight to the ASGI server, outside HTTP handlers.
            raise RuntimeError(f"Service initialization failed ({type(exc).__name__})") from None
        yield
    finally:
        if database.read_engine is not database.engine:
            await database.read_engine.dispose()
        await database.engine.dispose()


class RequestErrorBoundary:
    """Handle unexpected HTTP errors inside CORS, before the server logs raw exceptions."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        started = False

        async def track(message: Message):
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, receive, track)
        except Exception as exc:
            # Never send a second response after streaming or background work starts.
            logger.error("Request failed: route=%s exception=%s",
                         getattr(scope.get("route"), "name", "unknown"), type(exc).__name__)
            if started:
                raise RuntimeError("Request failed after response started") from None
            response = JSONResponse(
                status_code=500,
                headers={"Cache-Control": "no-store"},
                content={
                    "detail": "Unable to complete the request. Check its status before retrying.",
                    "error_code": "INTERNAL_ERROR",
                    "error_type": "InternalError",
                    "message": "Internal error",
                },
            )
            await response(scope, receive, send)


app = FastAPI(title="Loan Advisor API", version="1.0.0", lifespan=lifespan)
app.add_middleware(RequestErrorBoundary)
if os.getenv("LOAN_SMALL_INSTANCE") == "1":
    from app.services.capacity import AgreementDownloads
    app.add_middleware(AgreementDownloads)


app.add_middleware(
    CORSMiddleware,
    allow_origins=list(settings.cors_origins),
    allow_origin_regex=settings.cors_origin_regex,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["*"],
)


@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):
    # CORSMiddleware handles permitted origins. Retain Retry-After and auth challenges.
    content = {"detail": exc.detail, "error_code": getattr(exc, "error_code", "GENERIC_ERROR")}
    content.update(getattr(exc, "response_fields", None) or {})
    headers = dict(exc.headers or {})
    if exc.status_code >= 500:
        headers["Cache-Control"] = "no-store"
    return JSONResponse(status_code=exc.status_code, content=content, headers=headers)


@app.exception_handler(RequestValidationError)
async def request_validation_exception_handler(request: Request, exc: RequestValidationError):
    errors = [{"loc": e["loc"], "msg": e["msg"], "type": e["type"]} for e in exc.errors()]
    return JSONResponse(status_code=422, content={"detail": "Check the submitted fields.", "errors": errors})


@app.exception_handler(PoolTimeout)
@app.exception_handler(OperationalError)
async def temporary_database_error(request: Request, exc: Exception):
    return JSONResponse(status_code=503, headers={"Retry-After": "5", "Cache-Control": "no-store"},
                        content={"detail": "Database temporarily unavailable. Check status before retrying."})


async def startup():
    # Load the in-process model once before serving traffic. Remote workers
    # have their own startup hook and do not need another model on the API.
    if not os.getenv("PREDICTION_SERVICE_URL"):
        from app.ml.loan_advisor import get_advisor
        await asyncio.to_thread(get_advisor)
    # Existing installations retain bootstrap. Managed releases migrate once before rollout.
    if settings.schema_managed_externally:
        from sqlalchemy import text
        async with database.engine.connect() as conn:
            await conn.execute(text("SELECT id FROM loan_applications LIMIT 0"))
    else:
        async with database.engine.begin() as conn:
            await initialize_database_schema(conn)
            await seed_catalog(conn, preview=settings.environment in ("test", "development"))

    # Optional, environment-driven, idempotent admin seeding. No credentials
    # are created unless all DEFAULT_ADMIN_* variables are explicitly set.
    async with database.AsyncSessionLocal() as db:
        await officer_review_schema.ensure_admin_user_from_env(db)


app.include_router(catalog.router)
from app.api.routes import underwriting
app.include_router(underwriting.router)
from app.api.routes import loan_centre
app.include_router(loan_centre.router)
app.include_router(joint.router)
app.include_router(auth_routes.router)
app.include_router(loans_routes.router)
app.include_router(repayments_routes.router)
app.include_router(disbursements_routes.router)
app.include_router(admin_routes.router)
app.include_router(notifications_routes.router)
app.include_router(customers_routes.router)
app.include_router(site_routes.router)
app.include_router(predictions_routes.router)
app.include_router(activity_routes.router)
app.include_router(reports_routes.router)
app.include_router(kyc_routes.router)
app.include_router(agreements_routes.router)
from app.api.routes.instruments import router as instruments_router
app.include_router(instruments_router)
app.include_router(chatbot_routes.router)
app.include_router(tickets_routes.router)
from app.api.routes import revisions, offers, payments, servicing, mandates, hybrid
for module in (revisions, offers, payments, servicing, mandates, hybrid):
    app.include_router(module.router)
