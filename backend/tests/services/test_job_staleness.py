"""A job whose worker died must not lock its feature forever.

Restarting or crashing the Celery worker leaves the job row `queued`/`running`. Before this fix,
`job_service.create` then answered 409 "already running" until Redis re-delivered the task (one hour
by default), so "Suggest rubric", "Rank now" and analysis were stuck with no way out.
"""

from datetime import UTC, datetime, timedelta

import pytest

from app.core.errors import Conflict
from app.models.job import Job
from app.services import job_service


def _age(db, job: Job, minutes: int) -> None:
    job.updated_at = datetime.now(UTC) - timedelta(minutes=minutes)
    db.commit()


def test_fresh_active_job_still_blocks_a_duplicate(db_session, org):
    job_service.create(db_session, org.id, "rubric_suggest", "role", 1)
    with pytest.raises(Conflict):
        job_service.create(db_session, org.id, "rubric_suggest", "role", 1)


@pytest.mark.parametrize("status", ["queued", "running"])
def test_stale_job_is_failed_and_a_new_one_starts(db_session, org, status):
    old = job_service.create(db_session, org.id, "rubric_suggest", "role", 1)
    old.status = status
    _age(db_session, old, job_service.stale_after("rubric_suggest", status) // timedelta(minutes=1) + 1)

    new = job_service.create(db_session, org.id, "rubric_suggest", "role", 1)

    db_session.refresh(old)
    assert new.id != old.id
    assert old.status == "failed"
    assert "interrupted" in (old.error or "").lower()


def test_long_running_kinds_get_more_time(db_session, org):
    assert job_service.stale_after("rank", "running") > job_service.stale_after("rubric_suggest", "running")
    job = job_service.create(db_session, org.id, "rank", "role", 1)
    job.status = "running"
    _age(db_session, job, 20)  # past the short limit, inside the rank limit
    with pytest.raises(Conflict):
        job_service.create(db_session, org.id, "rank", "role", 1)


def test_reap_stale_fails_only_old_active_jobs(db_session, org):
    stale = job_service.create(db_session, org.id, "analysis", "interview", 1)
    stale.status = "running"
    _age(db_session, stale, 120)
    fresh = job_service.create(db_session, org.id, "analysis", "interview", 2)
    done = job_service.create(db_session, org.id, "analysis", "interview", 3)
    job_service.set_status(db_session, done.id, "completed")
    _age(db_session, done, 120)

    assert job_service.reap_stale(db_session) == 1

    for j in (stale, fresh, done):
        db_session.refresh(j)
    assert (stale.status, fresh.status, done.status) == ("failed", "queued", "completed")


def test_reaper_is_scheduled():
    import app.worker.tasks.jobs  # noqa: F401  (registers the task)
    from app.worker.celery_app import celery_app

    assert "app.worker.tasks.jobs" in celery_app.conf.include
    assert "jobs.reap_stale" in celery_app.tasks
    assert any(e["task"] == "jobs.reap_stale" for e in celery_app.conf.beat_schedule.values())


def test_queued_job_waiting_behind_a_busy_queue_is_not_reaped(db_session, org):
    # A queued task's message is still in Redis; it is slow, not lost. Only reap it after Redis would
    # have re-delivered it (visibility timeout, 1 h).
    job = job_service.create(db_session, org.id, "analysis", "interview", 1)
    _age(db_session, job, 30)
    assert job_service.reap_stale(db_session) == 0
    assert job_service.stale_after("analysis", "queued") > timedelta(hours=1)


@pytest.mark.parametrize("final", ["failed", "completed"])
def test_finished_job_is_never_resurrected(db_session, org, final):
    job = job_service.create(db_session, org.id, "analysis", "interview", 1)
    job_service.set_status(db_session, job.id, final)
    # a late, re-delivered task tries to pick it up again
    assert job_service.set_status(db_session, job.id, "running") is False
    db_session.refresh(job)
    assert job.status == final


def test_transcription_waits_for_a_long_external_run():
    assert job_service.stale_after("transcription", "running") >= timedelta(hours=3)
