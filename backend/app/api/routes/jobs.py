
import secrets
from typing import Annotated

from app.core.auth import require_private_access
from app.core.config import settings
from app.core.rate_limit import throttle
from app.db.session import get_db
from app.models.job import Job
from app.schemas.job import (
    JobCreate,
    JobListResponse,
    JobRead,
    WorkMode,
)
from app.schemas.job_refresh import (
    JobRefreshStartResponse,
    JobRefreshStatus,
)
from app.services.job_refresh import (
    refresh_status,
    start_refresh,
)
from app.services.job_search import search_jobs
from fastapi import (
    APIRouter,
    Depends,
    Header,
    HTTPException,
    Path,
    Query,
    status,
)
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

router = APIRouter(
    prefix="/api/v1/jobs",
    tags=["Jobs"],
)


def require_dev_write_key(
    provided_key: Annotated[
        str | None,
        Header(alias="X-Dev-Job-Key"),
    ] = None,
) -> None:
    """Allow job creation only in configured development mode."""

    if settings.app_env.lower() != "development":
        raise HTTPException(
            status_code=403,
            detail="Job writes are disabled outside development",
        )

    if not settings.dev_job_write_key:
        raise HTTPException(
            status_code=503,
            detail="DEV_JOB_WRITE_KEY is not configured",
        )

    if not provided_key or not secrets.compare_digest(
        provided_key, settings.dev_job_write_key
    ):
        raise HTTPException(
            status_code=403,
            detail="Invalid development job write key",
        )


@router.get(
    "",
    response_model=JobListResponse,
)
def list_jobs(
    db: Annotated[Session, Depends(get_db)],
    q: Annotated[
        str | None, Query(max_length=100)
    ] = None,
    company: Annotated[
        str | None, Query(max_length=255)
    ] = None,
    location: Annotated[
        str | None, Query(max_length=255)
    ] = None,
    work_mode: WorkMode | None = None,
    employment_type: Annotated[
        str | None, Query(max_length=50)
    ] = None,
    minimum_salary: Annotated[
        int | None, Query(ge=0)
    ] = None,
    salary_currency: Annotated[
        str | None, Query(pattern=r"^[A-Za-z]{3}$")
    ] = None,
    limit: Annotated[
        int, Query(ge=1, le=100)
    ] = 20,
    # A public list has no reason to page arbitrarily deep: every extra page
    # is a full ordered scan of the job table.
    offset: Annotated[
        int, Query(ge=0, le=10_000)
    ] = 0,
) -> JobListResponse:
    if minimum_salary is not None and not salary_currency:
        raise HTTPException(
            status_code=422,
            detail=(
                "salary_currency is required "
                "with minimum_salary"
            ),
        )

    total, items = search_jobs(
        db=db,
        q=q,
        company=company,
        location=location,
        work_mode=work_mode,
        employment_type=employment_type,
        minimum_salary=minimum_salary,
        salary_currency=salary_currency,
        limit=limit,
        offset=offset,
    )

    return JobListResponse(
        total=total,
        limit=limit,
        offset=offset,
        items=items,
    )


@router.get(
    "/refresh/status",
    response_model=JobRefreshStatus,
)
def job_refresh_status() -> JobRefreshStatus:
    """Report the latest import run and whether one is in progress."""

    return JobRefreshStatus(**refresh_status())


@router.post(
    "/refresh",
    response_model=JobRefreshStartResponse,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[
        Depends(require_private_access),
        # Each run fetches every job source; keep one client from looping it.
        Depends(
            throttle(
                "job_refresh",
                max_requests=10,
                window_seconds=600,
            )
        ),
    ],
)
def trigger_job_refresh(
    max_per_source: Annotated[
        int | None, Query(ge=1, le=500)
    ] = None,
) -> JobRefreshStartResponse:
    """Start importing current listings in the background.

    The request returns immediately; poll the status route to follow the run.
    """

    started, reason, status_payload = start_refresh(
        "manual",
        max_per_source=max_per_source,
    )

    if not started:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "reason": reason,
                # The raw run record holds datetimes that a JSON response
                # cannot encode, which turned this conflict into a 500.
                "status": JobRefreshStatus(**status_payload).model_dump(
                    mode="json"
                ),
            },
        )

    return JobRefreshStartResponse(
        started=True,
        reason=reason,
        status=JobRefreshStatus(**status_payload),
    )


@router.get(
    "/{job_id}",
    response_model=JobRead,
)
def get_job(
    job_id: Annotated[int, Path(ge=1)],
    db: Annotated[Session, Depends(get_db)],
) -> Job:
    job = db.get(Job, job_id)

    if job is None or not job.is_active:
        raise HTTPException(
            status_code=404,
            detail="Job not found",
        )

    return job


@router.post(
    "",
    response_model=JobRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_dev_write_key)],
)
def create_job(
    payload: JobCreate,
    db: Annotated[Session, Depends(get_db)],
) -> Job:
    job = Job(**payload.model_dump(mode="json"))
    db.add(job)

    try:
        db.commit()
        db.refresh(job)

    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail=(
                "Job URL already exists or data conflicts "
                "with a database constraint"
            ),
        ) from None

    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(
            status_code=503,
            detail="Could not save the job",
        ) from None

    return job