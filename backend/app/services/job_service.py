from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

from app.core.errors import Conflict
from app.core.redact import scrub
from app.models.job import Job

ACTIVE = ("queued", "running")
INTERRUPTED = "Interrupted: the background worker stopped before finishing. Please try again."

TERMINAL = ("completed", "failed")

# How long a *running* job may go without an update before we assume its worker died (restart,
# deploy, OOM). Redis only re-delivers a lost task after its visibility timeout (1 h by default), so
# without this a dead job keeps its feature locked behind a 409 for that long.
_RUNNING_STALE_AFTER = {
    "rank": timedelta(minutes=45),
    "intake": timedelta(minutes=45),
    "export": timedelta(minutes=60),
    # waits on the external transcriber: CPU Whisper runs ~1x real time on calls up to 3 h
    "transcription": timedelta(hours=4),
}
_RUNNING_STALE_DEFAULT = timedelta(minutes=15)
# A *queued* job's message is still in Redis: it is waiting (e.g. behind a bulk import on a one-slot
# worker), not lost. Only give up after Redis would have re-delivered it.
_QUEUED_STALE_AFTER = timedelta(hours=2)


def stale_after(kind: str, status: str = "running") -> timedelta:
    if status == "queued":
        return _QUEUED_STALE_AFTER
    return _RUNNING_STALE_AFTER.get(kind, _RUNNING_STALE_DEFAULT)


def _is_stale(job: Job, now: datetime) -> bool:
    updated = job.updated_at if job.updated_at.tzinfo else job.updated_at.replace(tzinfo=UTC)
    return now - updated > stale_after(job.kind, job.status)


def _interrupt(db: Session, job: Job) -> None:
    set_status(db, job.id, "failed", error=INTERRUPTED)


def create(
    db: Session, org_id: int, kind: str, entity_type: str, entity_id: int,
    requested_by: int | None = None,
) -> Job:
    """Create a queued job; 409 if an identical job is already queued/running (and not stale)."""
    active = (
        db.query(Job)
        .filter(
            Job.org_id == org_id,
            Job.kind == kind,
            Job.entity_type == entity_type,
            Job.entity_id == entity_id,
            Job.status.in_(ACTIVE),
        )
        .first()
    )
    if active and _is_stale(active, datetime.now(UTC)):
        _interrupt(db, active)
        active = None
    if active:
        raise Conflict(f"{kind} is already {active.status}", "job_in_progress")
    job = Job(
        org_id=org_id, kind=kind, entity_type=entity_type, entity_id=entity_id,
        requested_by_user_id=requested_by,
    )
    db.add(job)
    db.commit()
    db.refresh(job)
    return job


def latest(db: Session, org_id: int, kind: str, entity_type: str, entity_id: int) -> Job | None:
    return (
        db.query(Job)
        .filter(
            Job.org_id == org_id,
            Job.kind == kind,
            Job.entity_type == entity_type,
            Job.entity_id == entity_id,
        )
        .order_by(Job.id.desc())
        .first()
    )


def latest_for_candidate_interviews(db: Session, org_id: int, candidate_id: int) -> Job | None:
    """Newest analysis job across all of the candidate's interviews."""
    from app.models.interview import Interview

    ids = db.query(Interview.id).filter(
        Interview.org_id == org_id, Interview.candidate_id == candidate_id
    )
    return (
        db.query(Job)
        .filter(
            Job.org_id == org_id,
            Job.kind == "analysis",
            Job.entity_type == "interview",
            Job.entity_id.in_(ids),
        )
        .order_by(Job.id.desc())
        .first()
    )


def _announce(db: Session, job: Job) -> None:
    """Tell the requester a long-running job finished or failed (in-app)."""
    from app.services import notification_service as ns

    if not job.requested_by_user_id:
        return
    ok = job.status == "completed"
    if job.kind == "analysis":
        ns.notify(db, job.org_id, job.requested_by_user_id, "analysis",
                  "Interview analysis is ready" if ok else "Interview analysis failed",
                  None if ok else job.error, f"/interviews/{job.entity_id}?tab=analysis")
    elif job.kind == "rank":
        r = job.result or {}
        ns.notify(db, job.org_id, job.requested_by_user_id, "ranking",
                  "Ranking finished" if ok else "Ranking failed",
                  f"{r.get('scored', 0)} candidates scored" if ok else job.error,
                  f"/roles/{job.entity_id}?tab=ranking")
    elif job.kind == "export":
        ns.notify(db, job.org_id, job.requested_by_user_id, "export",
                  "Your data export is ready" if ok else "Your data export failed",
                  None if ok else job.error, "/settings?tab=privacy")


def set_status(
    db: Session, job_id: int, status: str, error: str | None = None, result: dict | None = None
) -> bool:
    """Move a job to `status`. A finished job is never re-opened (e.g. by a late, re-delivered task
    after the reaper failed it): returns False and leaves it untouched."""
    job = db.get(Job, job_id)
    if job is None:
        return False
    previous = job.status
    if previous in TERMINAL and status not in TERMINAL:
        return False
    job.status = status
    job.error = scrub(error) if error else None
    if result is not None:
        job.result = result
    db.commit()
    if status in TERMINAL and previous != status:
        _announce(db, job)
    return True


def reap_stale(db: Session) -> int:
    """Fail every queued/running job whose worker has evidently died. Returns how many."""
    now = datetime.now(UTC)
    stale = [j for j in db.query(Job).filter(Job.status.in_(ACTIVE)).all() if _is_stale(j, now)]
    for job in stale:
        _interrupt(db, job)
    return len(stale)
