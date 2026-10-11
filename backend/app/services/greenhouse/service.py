"""
Greenhouse ATS integration (one-way import, optional note push-back).

* The credential (client id + secret) is Fernet-encrypted in `greenhouse_connections`; no API
  returns it, only "connected" and the last 4 characters of the secret.
* Only Greenhouse jobs an admin mapped to an Intervue role are imported.
* Re-sync is idempotent through `greenhouse_applications` (unique per org + Greenhouse
  application id). Erasing a candidate turns that row into an id-only tombstone, so the
  application is never re-imported.
* Logs and stored errors never contain candidate data: counts only, errors go through `scrub`.

Written against the public Harvest v3 docs; NOT verified against a real Greenhouse account.
"""

import html
import json
import logging
import re
from datetime import UTC, datetime, timedelta

from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import OrgContext
from app.core import crypto, storage
from app.core.errors import DomainError, Invalid, NotFound
from app.core.redact import scrub
from app.models.analysis import Analysis
from app.models.candidate import Candidate
from app.models.integrations import GreenhouseApplication, GreenhouseConnection, GreenhouseJobMap
from app.models.role import Role
from app.schemas.role import RoleCreate
from app.services import audit_service, candidate_service, job_service, role_service
from app.services.greenhouse.client import DownloadTooLarge, GreenhouseClient, GreenhouseError
from app.utils.file_handler import detect_ext

log = logging.getLogger(__name__)

MAX_RESUME_BYTES = 10 * 1024 * 1024  # same cap as resume uploads
SYNC_KIND = "greenhouse_sync"
STALE_SYNC = timedelta(minutes=30)
BATCH = 50  # Harvest v3 caps `ids` style filters at 50
MAX_JOBS = 500
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

# Intervue pipeline stages: applied | screening | interview | offer | hired
def stage_for(status: str | None, stage_name: str | None) -> str:
    """Default Greenhouse -> pipeline mapping (by application status, then stage name)."""
    if (status or "").lower() == "hired":
        return "hired"
    n = (stage_name or "").lower()
    if "offer" in n:
        return "offer"
    if "screen" in n:  # "Recruiter Screen", "Phone Screen"
        return "screening"
    if any(w in n for w in ("interview", "onsite", "on-site", "panel", "assessment", "take home",
                            "take-home", "technical", "reference", "background")):
        return "interview"
    return "applied"


# -- connection --------------------------------------------------------------
def get_connection(db: Session, org_id: int) -> GreenhouseConnection | None:
    return db.query(GreenhouseConnection).filter(GreenhouseConnection.org_id == org_id).first()


def _require(db: Session, org_id: int) -> GreenhouseConnection:
    conn = get_connection(db, org_id)
    if conn is None:
        raise NotFound("Greenhouse is not connected", "greenhouse_not_connected")
    return conn


def status(db: Session, org_id: int) -> dict:
    conn = get_connection(db, org_id)
    if conn is None:
        return {"connected": False}
    maps = db.query(GreenhouseJobMap).filter(GreenhouseJobMap.org_id == org_id).count()
    return {
        "connected": True,
        "hint": "…" + conn.hint if conn.hint else None,
        "sub_user_id": conn.sub_user_id,
        "status": conn.status,
        "last_sync_at": conn.last_sync_at,
        "last_error": conn.last_error,
        "last_stats": conn.last_stats,
        "mapped_jobs": maps,
        "push_enabled": conn.push_enabled,
        "push_user_id": conn.push_user_id,
        "last_push_error": conn.last_push_error,
    }


def _client(conn: GreenhouseConnection) -> GreenhouseClient:
    try:
        cred = json.loads(crypto.decrypt(conn.credentials_enc))
    except (crypto.DecryptionError, ValueError):
        raise Invalid("Stored Greenhouse credentials cannot be read; reconnect Greenhouse", "greenhouse_credentials_unreadable")
    return GreenhouseClient(cred["client_id"], cred["client_secret"], conn.sub_user_id)


def _clean_id(value: str | None, field: str) -> str | None:
    v = (value or "").strip()
    if not v:
        return None
    if not v.isdigit() or len(v) > 20:
        raise Invalid(f"{field} must be the numeric Greenhouse user id", "bad_greenhouse_user_id")
    return v


def connect(db: Session, ctx: OrgContext, client_id: str, client_secret: str, sub_user_id: str | None) -> dict:
    client_id, client_secret = client_id.strip(), client_secret.strip()
    if not client_id or not client_secret:
        raise Invalid("Client id and client secret are required", "greenhouse_credentials_required")
    sub = _clean_id(sub_user_id, "User id")
    gh = GreenhouseClient(client_id, client_secret, sub)
    try:  # cheap validation: obtain a token, then read one job
        gh.list("/jobs", {"per_page": 1}, limit=1)
    finally:
        gh.close()
    conn = get_connection(db, ctx.org_id)
    if conn is None:
        conn = GreenhouseConnection(org_id=ctx.org_id)
        db.add(conn)
    conn.credentials_enc = crypto.encrypt(json.dumps({"client_id": client_id, "client_secret": client_secret}))
    conn.hint = client_secret[-4:]
    conn.sub_user_id = sub
    conn.status, conn.last_error = "idle", None
    conn.connected_by_user_id = ctx.user.id
    audit_service.record(db, ctx, "greenhouse.connected", "org", ctx.org_id)
    db.commit()
    return status(db, ctx.org_id)


def disconnect(db: Session, ctx: OrgContext) -> dict:
    """Removes credentials and job mappings. Imported candidates and the id mapping stay."""
    conn = _require(db, ctx.org_id)
    db.query(GreenhouseJobMap).filter(GreenhouseJobMap.org_id == ctx.org_id).delete(synchronize_session=False)
    db.delete(conn)
    audit_service.record(db, ctx, "greenhouse.disconnected", "org", ctx.org_id)
    db.commit()
    return status(db, ctx.org_id)


def update_settings(db: Session, ctx: OrgContext, push_enabled: bool | None, push_user_id: str | None,
                    set_push_user: bool) -> dict:
    conn = _require(db, ctx.org_id)
    if push_enabled is not None:
        conn.push_enabled = push_enabled
        conn.last_push_error = None
    if set_push_user:
        conn.push_user_id = _clean_id(push_user_id, "Note author user id")
    audit_service.record(db, ctx, "greenhouse.settings_updated", "org", ctx.org_id,
                         push_enabled=conn.push_enabled)
    db.commit()
    return status(db, ctx.org_id)


# -- jobs and mapping --------------------------------------------------------
def _strip_html(s: str | None) -> str:
    s = re.sub(r"(?i)<\s*(br|/p|/li|/div|/h\d)\s*/?>", "\n", s or "")
    s = re.sub(r"(?i)<li[^>]*>", "- ", s)
    s = html.unescape(re.sub(r"<[^>]+>", "", s))
    return re.sub(r"\n{3,}", "\n\n", s).strip()


def list_jobs(db: Session, ctx: OrgContext) -> list[dict]:
    conn = _require(db, ctx.org_id)
    gh = _client(conn)
    try:
        jobs = gh.list("/jobs", {"status": "open"}, limit=MAX_JOBS)
    finally:
        gh.close()
    maps = {m.gh_job_id: m for m in db.query(GreenhouseJobMap).filter(GreenhouseJobMap.org_id == ctx.org_id)}
    out = []
    for j in jobs:
        jid = str(j.get("id"))
        m = maps.get(jid)
        out.append({"id": jid, "name": str(j.get("name") or "")[:200], "status": j.get("status"),
                    "role_id": m.role_id if m else None})
    return out


def _job_detail(gh: GreenhouseClient, gh_job_id: str) -> tuple[str, str]:
    jobs = gh.list("/jobs", {"ids": gh_job_id}, limit=1)
    if not jobs:
        raise NotFound("Greenhouse job not found", "greenhouse_job_not_found")
    name = str(jobs[0].get("name") or "")[:100]
    posts = gh.list("/job_posts", {"job_ids": gh_job_id}, limit=10)
    posts.sort(key=lambda p: (bool(p.get("live")), str(p.get("updated_at") or "")), reverse=True)
    desc = _strip_html(posts[0].get("content")) if posts else ""
    if not desc:
        desc = _strip_html(jobs[0].get("notes"))
    return name, desc


def map_job(db: Session, ctx: OrgContext, gh_job_id: str, role_id: int | None,
            create_role: dict | None) -> dict:
    """Map a Greenhouse job to an existing role, or create the role from the job."""
    conn = _require(db, ctx.org_id)
    gh_job_id = gh_job_id.strip()
    if not gh_job_id.isdigit():
        raise Invalid("Greenhouse job id must be numeric", "bad_greenhouse_job_id")
    job_name = ""
    if create_role is not None:
        gh = _client(conn)
        try:
            name, desc = _job_detail(gh, gh_job_id)
        finally:
            gh.close()
        job_name = name
        role = role_service.create_role(db, ctx, RoleCreate(
            name=(create_role.get("name") or name or f"Greenhouse job {gh_job_id}")[:100],
            experience_level=create_role["experience_level"],
            experience_required_years=create_role["experience_required_years"],
            description=desc or None,
        ))
        role_id = role.id
    else:
        role = role_service.get_role(db, ctx, role_id)  # org-scoped: other orgs' roles are 404
        row = db.query(GreenhouseJobMap).filter(
            GreenhouseJobMap.org_id == ctx.org_id, GreenhouseJobMap.gh_job_id == gh_job_id).first()
        job_name = row.gh_job_name if row else ""
    m = db.query(GreenhouseJobMap).filter(
        GreenhouseJobMap.org_id == ctx.org_id, GreenhouseJobMap.gh_job_id == gh_job_id).first()
    if m is None:
        m = GreenhouseJobMap(org_id=ctx.org_id, gh_job_id=gh_job_id)
        db.add(m)
    m.role_id = role_id
    m.gh_job_name = job_name or m.gh_job_name or ""
    audit_service.record(db, ctx, "greenhouse.job_mapped", "role", role_id, gh_job_id=gh_job_id,
                         created_role=create_role is not None)
    db.commit()
    return {"gh_job_id": gh_job_id, "role_id": role.id}


def unmap_job(db: Session, ctx: OrgContext, gh_job_id: str) -> None:
    _require(db, ctx.org_id)
    n = db.query(GreenhouseJobMap).filter(
        GreenhouseJobMap.org_id == ctx.org_id, GreenhouseJobMap.gh_job_id == gh_job_id
    ).delete(synchronize_session=False)
    if not n:
        raise NotFound("Mapping not found")
    audit_service.record(db, ctx, "greenhouse.job_unmapped", "org", ctx.org_id, gh_job_id=gh_job_id)
    db.commit()


def list_maps(db: Session, ctx: OrgContext) -> list[dict]:
    rows = db.query(GreenhouseJobMap, Role).join(Role, Role.id == GreenhouseJobMap.role_id).filter(
        GreenhouseJobMap.org_id == ctx.org_id).order_by(GreenhouseJobMap.id).all()
    return [{"gh_job_id": m.gh_job_id, "gh_job_name": m.gh_job_name, "role_id": r.id, "role_name": r.name}
            for m, r in rows]


# -- sync --------------------------------------------------------------------
def request_sync(db: Session, ctx: OrgContext):
    conn = _require(db, ctx.org_id)
    if not db.query(GreenhouseJobMap).filter(GreenhouseJobMap.org_id == ctx.org_id).count():
        raise Invalid("Map at least one Greenhouse job to a role first", "no_mapped_jobs")
    job = job_service.create(db, ctx.org_id, SYNC_KIND, "org", ctx.org_id, requested_by=ctx.user.id)
    audit_service.record(db, ctx, "greenhouse.sync_requested", "org", ctx.org_id)
    db.commit()
    from app.worker.tasks.greenhouse import sync_org_task

    sync_org_task.delay(conn.org_id, job.id)
    return job


def due_org_ids(db: Session) -> list[int]:
    """Orgs with a connection and at least one mapped job (beat fan-out)."""
    mapped = {o for (o,) in db.query(GreenhouseJobMap.org_id).distinct()}
    return [o for (o,) in db.query(GreenhouseConnection.org_id) if o in mapped]


def _acquire(db: Session, conn: GreenhouseConnection) -> bool:
    """Atomic claim so beat and a manual sync never overlap (a stale claim expires)."""
    cutoff = datetime.now(UTC) - STALE_SYNC
    res = db.execute(
        update(GreenhouseConnection)
        .where(GreenhouseConnection.id == conn.id)
        .where((GreenhouseConnection.status != "syncing") | (GreenhouseConnection.updated_at < cutoff))
        .values(status="syncing", updated_at=datetime.now(UTC))
        .execution_options(synchronize_session=False)
    )
    db.commit()
    db.refresh(conn)
    return res.rowcount == 1


def _chunks(seq: list, n: int = BATCH):
    for i in range(0, len(seq), n):
        yield seq[i:i + n]


def _first_value(items) -> str:
    for it in items or []:
        v = str((it or {}).get("value") or "").strip()
        if v:
            return v
    return ""


def sync_org(db: Session, org_id: int, gh: GreenhouseClient | None = None) -> dict | None:
    """Import candidates for every mapped job. Returns count stats (None if skipped/overlapping)."""
    conn = get_connection(db, org_id)
    if conn is None or not _acquire(db, conn):
        return None
    stats = dict(jobs=0, applications=0, created=0, linked=0, updated=0, skipped_erased=0,
                 skipped_rejected=0, resumes=0, resume_rejected=0, resume_errors=0)
    own = gh is None
    try:
        gh = gh or _client(conn)
        maps = db.query(GreenhouseJobMap).filter(GreenhouseJobMap.org_id == org_id).all()
        stage_names: dict[str, str] = {}
        for chunk in _chunks([m.gh_job_id for m in maps]):
            for st in gh.list("/job_interview_stages", {"job_ids": ",".join(chunk)}):
                stage_names[str(st.get("id"))] = str(st.get("name") or "")
        for m in maps:
            _sync_job(db, org_id, gh, m, stage_names, stats)
            stats["jobs"] += 1
        conn.last_error, conn.status = None, "ok"
    except DomainError as e:
        db.rollback()
        conn = get_connection(db, org_id)
        conn.last_error, conn.status = scrub(e.detail, 300), "error"
    except Exception as e:  # never leak details of unexpected failures
        db.rollback()
        conn = get_connection(db, org_id)
        conn.last_error, conn.status = f"Unexpected error: {type(e).__name__}", "error"
        log.exception("greenhouse sync failed for org %s", org_id)
    finally:
        if own and gh is not None:
            gh.close()
    conn.last_sync_at = datetime.now(UTC)
    conn.last_stats = stats
    db.commit()
    log.info("greenhouse sync org=%s %s", org_id, stats)
    return stats


def _sync_job(db: Session, org_id: int, gh: GreenhouseClient, m: GreenhouseJobMap,
              stage_names: dict[str, str], stats: dict) -> None:
    apps = gh.list("/applications", {"job_ids": m.gh_job_id})
    apps = [a for a in apps if a.get("id") is not None]
    stats["applications"] += len(apps)
    ids = [str(a["id"]) for a in apps]
    known: dict[str, GreenhouseApplication] = {}
    for chunk in _chunks(ids, 500):
        for row in db.query(GreenhouseApplication).filter(
            GreenhouseApplication.org_id == org_id, GreenhouseApplication.gh_application_id.in_(chunk)
        ):
            known[row.gh_application_id] = row

    def stage_of(a: dict) -> tuple[str, str]:
        name = stage_names.get(str(a.get("job_interview_stage_id") or a.get("stage_id") or ""), "")
        return name, stage_for(a.get("status"), name)

    # 1. existing mappings: follow stage changes (only when Greenhouse's stage changed)
    new_apps = []
    for a in apps:
        row = known.get(str(a["id"]))
        if row is None:
            if str(a.get("status") or "").lower() in ("rejected", "converted"):
                stats["skipped_rejected"] += 1
            else:
                new_apps.append(a)
            continue
        if row.status == "erased":
            stats["skipped_erased"] += 1
            continue
        name, pipeline = stage_of(a)
        key = f"{name}|{a.get('status')}"
        if row.last_stage != key and row.candidate_id:
            cand = db.get(Candidate, row.candidate_id)
            if cand is not None and cand.org_id == org_id:
                cand.status = pipeline
                stats["updated"] += 1
            row.last_stage = key
    db.commit()

    # 2. new applications -> candidates
    cand_ids = sorted({str(a["candidate_id"]) for a in new_apps if a.get("candidate_id") is not None})
    people: dict[str, dict] = {}
    for chunk in _chunks(cand_ids):
        for p in gh.list("/candidates", {"ids": ",".join(chunk)}):
            people[str(p.get("id"))] = p
    for a in new_apps:
        p = people.get(str(a.get("candidate_id")), {})
        email = _first_value(p.get("email_addresses")).lower()
        if not _EMAIL.match(email):
            email = f"greenhouse-{a['id']}@greenhouse.invalid"
        name, pipeline = stage_of(a)
        cand = db.query(Candidate).filter(Candidate.org_id == org_id, Candidate.email == email).first()
        if cand is None:
            full = f"{p.get('first_name') or ''} {p.get('last_name') or ''}".strip()
            phone = _first_value(p.get("phone_numbers"))[:30] or None
            cand = Candidate(
                org_id=org_id, name=(full or "Unknown candidate")[:100], email=email,
                phone=phone,
                role_id=m.role_id, source="greenhouse", status=pipeline,
            )
            db.add(cand)
            kind = "created"
        else:
            kind = "linked"  # same email already in this org: link, do not overwrite
        row = GreenhouseApplication(
            org_id=org_id, gh_application_id=str(a["id"]), status="imported",
            gh_candidate_id=str(a.get("candidate_id")) if a.get("candidate_id") is not None else None,
            gh_job_id=m.gh_job_id, last_stage=f"{name}|{a.get('status')}",
        )
        try:
            db.flush()
            row.candidate_id = cand.id
            db.add(row)
            db.commit()
        except IntegrityError:
            db.rollback()  # concurrent insert of the same application: already handled
            continue
        stats[kind] += 1
        known[row.gh_application_id] = row

    # 3. resumes for candidates that have none yet
    need = []
    for a in apps:
        row = known.get(str(a["id"]))
        if row is None or row.status != "imported" or not row.candidate_id:
            continue
        cand = db.get(Candidate, row.candidate_id)
        if cand is not None and cand.org_id == org_id and not cand.resume_path:
            need.append((row, cand))
    for chunk in _chunks(need):
        by_app: dict[str, list[dict]] = {}
        for att in gh.list("/attachments", {
            "application_ids": ",".join(r.gh_application_id for r, _ in chunk), "type": "resume"
        }):
            by_app.setdefault(str(att.get("application_id")), []).append(att)
        for row, cand in chunk:
            atts = by_app.get(row.gh_application_id)
            if not atts:
                continue
            latest = max(atts, key=lambda x: (str(x.get("created_at") or ""), int(x.get("id") or 0)))
            if str(latest.get("id")) == row.resume_attachment_id:
                continue  # already tried (and permanently rejected) this exact file
            _import_resume(db, org_id, gh, row, cand, latest, stats)


def _import_resume(db: Session, org_id: int, gh: GreenhouseClient, row: GreenhouseApplication,
                   cand: Candidate, att: dict, stats: dict) -> None:
    permanent = False
    try:
        data = gh.download(str(att.get("url") or ""), MAX_RESUME_BYTES)
        if not data:
            raise Invalid("empty attachment", "empty_file")
        ext = detect_ext(data, "resumes")
        if ext is None:
            raise Invalid("attachment is not a PDF or DOCX", "unsupported_file")
    except (DownloadTooLarge, Invalid):
        stats["resume_rejected"] += 1
        permanent = True
    except GreenhouseError as e:
        if e.code == "unsafe_url":
            stats["resume_rejected"] += 1
            permanent = True
        else:
            stats["resume_errors"] += 1  # transient: retried on the next sync
    else:
        key = storage.put(storage.make_key(org_id, "resumes", ext), data, "application/octet-stream")
        cand.resume_path = key
        row.resume_attachment_id = str(att.get("id"))
        db.commit()
        stats["resumes"] += 1
        candidate_service.enqueue_resume_parse(db, org_id, cand.id)
        return
    if permanent:
        row.resume_attachment_id = str(att.get("id"))
        db.commit()


# -- erasure tombstone -------------------------------------------------------
def tombstone_candidate(db: Session, org_id: int, candidate_id: int) -> int:
    """Called inside erase_candidate (same transaction). Keeps only the application id."""
    return db.query(GreenhouseApplication).filter(
        GreenhouseApplication.org_id == org_id, GreenhouseApplication.candidate_id == candidate_id
    ).update(
        {"status": "erased", "candidate_id": None, "gh_candidate_id": None, "gh_job_id": None,
         "last_stage": None, "resume_attachment_id": None, "pushed_analysis_id": None},
        synchronize_session=False,
    )


# -- push-back ---------------------------------------------------------------
def queue_push(db: Session, org_id: int, candidate_id: int, analysis_id: int) -> bool:
    """After an analysis completes. Cheap no-op unless push is on and the candidate came from
    Greenhouse. Never raises."""
    try:
        conn = get_connection(db, org_id)
        if conn is None or not conn.push_enabled:
            return False
        has = db.query(GreenhouseApplication.id).filter(
            GreenhouseApplication.org_id == org_id, GreenhouseApplication.candidate_id == candidate_id,
            GreenhouseApplication.status == "imported").first()
        if has is None:
            return False
        from app.worker.tasks.greenhouse import push_note_task

        push_note_task.delay(org_id, analysis_id)
        return True
    except Exception:
        log.exception("greenhouse push enqueue failed")
        return False


def note_body(a: Analysis) -> str:
    """Scores and summary only; no candidate name/email."""
    return (
        "Intervue AI analysis (AI-generated suggestion; the hiring decision stays with your team)\n"
        f"AI suggestion: {a.hiring_recommendation or 'n/a'}\n"
        f"Technical {a.technical_score}/100, communication {a.communication_score}/100, "
        f"confidence {a.confidence_score}/100\n\n{a.summary}"
    )[:20000]


def push_note(db: Session, org_id: int, analysis_id: int, gh: GreenhouseClient | None = None) -> bool:
    conn = get_connection(db, org_id)
    if conn is None or not conn.push_enabled:
        return False
    a = db.query(Analysis).filter(Analysis.id == analysis_id, Analysis.org_id == org_id).first()
    if a is None:
        return False
    row = db.query(GreenhouseApplication).filter(
        GreenhouseApplication.org_id == org_id, GreenhouseApplication.candidate_id == a.candidate_id,
        GreenhouseApplication.status == "imported").first()
    if row is None or not row.gh_candidate_id or row.pushed_analysis_id == a.id:
        return False
    own = gh is None
    try:
        gh = gh or _client(conn)
        gh.post_note(row.gh_candidate_id, row.gh_application_id, note_body(a), conn.push_user_id)
        row.pushed_analysis_id = a.id
        conn.last_push_error = None
        db.commit()
        return True
    except DomainError as e:
        db.rollback()
        conn = get_connection(db, org_id)
        conn.last_push_error = scrub(e.detail, 300)
        db.commit()
        return False
    finally:
        if own and gh is not None:
            gh.close()

