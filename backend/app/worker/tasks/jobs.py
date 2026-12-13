from app.worker.base import session_scope
from app.services import job_service
from app.worker.celery_app import celery_app


@celery_app.task(name="jobs.reap_stale")
def reap_stale_task() -> int:
    """Fail jobs whose worker died so their features unlock (see job_service.stale_after)."""
    with session_scope() as db:
        return job_service.reap_stale(db)
