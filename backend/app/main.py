from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.routes.application_follow_ups import (
    router as application_follow_ups_router,
)
from app.api.routes.application_materials import (
    router as application_materials_router,
)
from app.api.routes.application_tracking import (
    router as application_tracking_router,
)
from app.api.routes.candidates import router as candidates_router
from app.api.routes.deployment import (
    router as deployment_router,
)
from app.api.routes.education import router as education_router
from app.api.routes.experience import router as experience_router
from app.api.routes.interviews import router as interviews_router
from app.api.routes.job_explanations import (
    router as job_explanations_router,
)
from app.api.routes.job_matches import router as job_matches_router
from app.api.routes.job_recommendations import (
    router as job_recommendations_router,
)
from app.api.routes.job_workflows import (
    router as job_workflows_router,
)
from app.api.routes.jobs import router as jobs_router
from app.api.routes.notification_recovery import (
    router as notification_recovery_router,
)
from app.api.routes.release_readiness import (
    router as release_readiness_router,
)
from app.api.routes.resume_imports import router as resume_imports_router
from app.api.routes.resumes import router as resumes_router
from app.api.routes.skills import router as skills_router
from app.api.routes.submission_handoffs import (
    router as submission_handoffs_router,
)
from app.core.config import settings
from app.db.session import get_db
from app.services.job_refresh import (
    start_scheduler,
    stop_scheduler,
)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """Run the periodic job refresh while the API is up."""

    start_scheduler()
    try:
        yield
    finally:
        stop_scheduler()


# Tracebacks are useful while developing and are an information leak in a
# deployment, so DEBUG is only honoured in an explicit development mode.
app = FastAPI(
    title=settings.app_name,
    debug=settings.debug and settings.is_development,
    lifespan=lifespan,
    # The interactive schema is a development aid. A deployed API should not
    # advertise every route and payload shape.
    docs_url="/docs" if settings.is_development else None,
    redoc_url="/redoc" if settings.is_development else None,
    openapi_url="/openapi.json" if settings.is_development else None,
)

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Permissions-Policy": "geolocation=(), microphone=(), camera=()",
}

# JSON API responses never load another resource. The interactive docs need
# their own assets, so they are exempt below.
API_CONTENT_SECURITY_POLICY = (
    "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; "
    "form-action 'none'"
)

DOCS_PATHS = ("/docs", "/redoc", "/openapi.json")


@app.middleware("http")
async def add_security_headers(request, call_next):
    """Add browser hardening headers and keep private responses uncached."""

    response = await call_next(request)

    for name, value in SECURITY_HEADERS.items():
        response.headers.setdefault(name, value)

    if not request.url.path.startswith(DOCS_PATHS):
        response.headers.setdefault(
            "Content-Security-Policy",
            API_CONTENT_SECURITY_POLICY,
        )

    if (
        request.headers.get("authorization")
        or request.url.path.startswith("/api/v1/candidates")
    ):
        # Candidate data is per-account and must not sit in a shared cache.
        response.headers["Cache-Control"] = "no-store"

    if not settings.is_development and request.url.scheme == "https":
        response.headers.setdefault(
            "Strict-Transport-Security",
            "max-age=31536000; includeSubDomains",
        )

    return response


app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE", "OPTIONS"],
    allow_headers=[
        "Authorization",
        "Content-Type",
        "X-Dev-Job-Key",
    ],
    expose_headers=["Content-Disposition"],
    max_age=600,
)

# app.include_router(candidates_router)
app.include_router(candidates_router)
app.include_router(skills_router)
app.include_router(experience_router)
app.include_router(education_router)
app.include_router(resumes_router)
app.include_router(resume_imports_router)
app.include_router(jobs_router)
app.include_router(job_matches_router)
app.include_router(job_recommendations_router)
app.include_router(job_explanations_router)
app.include_router(job_workflows_router)
app.include_router(application_materials_router)
app.include_router(application_tracking_router)
app.include_router(submission_handoffs_router)
app.include_router(application_follow_ups_router)
app.include_router(interviews_router)
app.include_router(notification_recovery_router)
app.include_router(deployment_router)
app.include_router(release_readiness_router)

@app.get("/health", tags=["Health"])
def health_check() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/health/db", tags=["Health"])
def database_health_check(
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, str]:
    try:
        db.execute(text("SELECT 1"))
        return {
            "status": "ok",
            "database": "connected",
        }
    except SQLAlchemyError:
        raise HTTPException(
            status_code=503,
            detail={
                "status": "error",
                "database": "unavailable",
            },
        ) from None