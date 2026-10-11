from app.services import job_service
from app.services.greenhouse import service as greenhouse_service
from app.worker.base import session_scope
from app.worker.celery_app import celery_app


@celery_app.task(name="greenhouse.sync_org")
def sync_org_task(org_id: int, job_id: int | None = None) -> dict | None:
    """Import one org's mapped Greenhouse jobs. Errors are stored on the connection (scrubbed);
    the beat sweep retries on its own schedule."""
    with session_scope() as db:
        if job_id:
            job_service.set_status(db, job_id, "running")
        stats = greenhouse_service.sync_org(db, org_id)
        if job_id:
            conn = greenhouse_service.get_connection(db, org_id)
            err = conn.last_error if conn is not None and stats is not None else None
            if stats is None:
                job_service.set_status(db, job_id, "failed", error="Another Greenhouse sync is already running")
            elif err:
                job_service.set_status(db, job_id, "failed", error=err, result=stats)
            else:
                job_service.set_status(db, job_id, "completed", result=stats)
        return stats


@celery_app.task(name="greenhouse.sync_all")
def sync_all_task() -> int:
    """Beat (every 30 min): one sync task per connected org with mapped jobs."""
    with session_scope() as db:
        ids = greenhouse_service.due_org_ids(db)
    for org_id in ids:
        sync_org_task.delay(org_id)
    return len(ids)


@celery_app.task(name="greenhouse.push_note")
def push_note_task(org_id: int, analysis_id: int) -> bool:
    with session_scope() as db:
        return greenhouse_service.push_note(db, org_id, analysis_id)
