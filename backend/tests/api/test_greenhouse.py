"""Greenhouse ATS integration: auth, mapping, import, idempotency, privacy. All HTTP is mocked."""

import io
import json
import zipfile
from unittest.mock import patch

import httpx
import pytest
from moto import mock_aws

from app.core import crypto, ssrf, storage
from app.models.analysis import Analysis
from app.models.candidate import Candidate
from app.models.integrations import GreenhouseApplication, GreenhouseConnection, GreenhouseJobMap
from app.models.job import Job
from app.models.role import Role
from app.models.tenancy import AuditLog
from app.services import candidate_service
from app.services.greenhouse import client as ghclient
from app.services.greenhouse import service
from tests.factories import make_candidate, make_role
from tests.greenhouse_helpers import FILES_HOST, PDF, FakeGreenhouse

RealClient = httpx.Client
SECRET = "csecret-ABCD"


@pytest.fixture()
def s3():
    with mock_aws():
        storage.reset_client()
        storage.ensure_bucket()
        yield
    storage.reset_client()


@pytest.fixture(autouse=True)
def public_dns():
    with patch.object(ssrf, "_resolve", return_value=["93.184.216.34"]):
        yield


@pytest.fixture()
def gh():
    fake = FakeGreenhouse()
    fake.valid = ("cid", SECRET)

    def make(*a, **kw):
        return RealClient(transport=httpx.MockTransport(fake.handler), follow_redirects=False)

    with patch("app.services.greenhouse.client.httpx.Client", side_effect=make):
        yield fake


@pytest.fixture()
def sleeps():
    with patch("app.services.greenhouse.client.time.sleep") as s:
        yield s


@pytest.fixture()
def parses():
    with patch.object(candidate_service, "enqueue_resume_parse") as p:
        yield p


@pytest.fixture()
def role(db_session, org):
    return make_role(db_session, org.id, "Backend Engineer")


def connect(client, org, secret=SECRET, **extra):
    return client.put(f"/orgs/{org.id}/greenhouse", json={"client_id": "cid", "client_secret": secret, **extra})


@pytest.fixture()
def linked(client, org, gh, role):
    """Connected + job 101 mapped to `role`."""
    assert connect(client, org).status_code == 200
    r = client.put(f"/orgs/{org.id}/greenhouse/jobs/101/mapping", json={"role_id": role.id})
    assert r.status_code == 200, r.text
    return client


def sync(client, org):
    r = client.post(f"/orgs/{org.id}/greenhouse/sync")
    assert r.status_code == 202, r.text
    return client.get(f"/orgs/{org.id}/greenhouse").json()


# -- connect / auth ------------------------------------------------------------
class TestConnect:
    def test_valid_credentials_are_stored_encrypted_and_only_last4_shown(self, client, org, gh, db_session):
        r = connect(client, org, sub_user_id="42")
        assert r.status_code == 200
        body = r.json()
        assert body["connected"] is True and body["hint"] == "…ABCD" and body["sub_user_id"] == "42"
        assert SECRET not in r.text and "cid" not in r.text
        assert SECRET not in client.get(f"/orgs/{org.id}/greenhouse").text
        row = db_session.query(GreenhouseConnection).one()
        assert SECRET not in row.credentials_enc
        assert json.loads(crypto.decrypt(row.credentials_enc)) == {"client_id": "cid", "client_secret": SECRET}
        assert db_session.query(AuditLog).filter_by(action="greenhouse.connected").count() == 1
        token_call = next(q for q in gh.requests if q.url.host == "auth.greenhouse.io")
        assert b"grant_type=client_credentials" in token_call.content and b"sub=42" in token_call.content
        assert all(q.url.host in ("auth.greenhouse.io", "harvest.greenhouse.io") for q in gh.requests)

    def test_bad_credentials_are_rejected_and_nothing_is_stored(self, client, org, gh, db_session):
        r = connect(client, org, secret="wrong-secret-1234")
        assert r.status_code == 422 and r.json()["code"] == "greenhouse_auth_failed"
        assert "wrong-secret" not in r.text
        assert db_session.query(GreenhouseConnection).count() == 0

    def test_non_numeric_sub_user_is_rejected_before_any_call(self, client, org, gh):
        assert connect(client, org, sub_user_id="abc").status_code == 422
        assert gh.requests == []

    def test_disconnect_removes_credentials_and_mappings_but_keeps_candidates(
        self, linked, org, gh, db_session, parses, s3
    ):
        gh.add_application(1, 11)
        sync(linked, org)
        r = linked.delete(f"/orgs/{org.id}/greenhouse")
        assert r.json()["connected"] is False and r.json()["hint"] is None
        assert db_session.query(GreenhouseConnection).count() == 0
        assert db_session.query(GreenhouseJobMap).count() == 0
        assert db_session.query(Candidate).count() == 1
        assert db_session.query(AuditLog).filter_by(action="greenhouse.disconnected").count() == 1


# -- permissions / isolation -----------------------------------------------------
class TestAccess:
    CALLS = [
        ("get", "", None), ("put", "", {"client_id": "a", "client_secret": "b"}), ("delete", "", None),
        ("patch", "/settings", {"push_enabled": True}), ("get", "/jobs", None), ("get", "/mappings", None),
        ("put", "/jobs/1/mapping", {"role_id": 1}), ("delete", "/jobs/1/mapping", None),
        ("post", "/sync", None), ("get", "/sync", None),
    ]

    @pytest.mark.parametrize("role_name", ["recruiter", "hiring_manager", "interviewer"])
    def test_only_admins_can_use_any_endpoint(self, role_client, org, gh, role_name):
        c = role_client(role_name)
        for method, path, body in self.CALLS:
            r = getattr(c, method)(f"/orgs/{org.id}/greenhouse{path}", **({"json": body} if body else {}))
            assert r.status_code == 403, (method, path, r.status_code)
        assert gh.requests == []

    def test_anonymous_gets_401(self, anon_client, org):
        assert anon_client.get(f"/orgs/{org.id}/greenhouse").status_code == 401

    def test_other_orgs_admin_cannot_see_or_touch_the_connection(self, linked, other_client, org, other_org, gh):
        assert other_client.get(f"/orgs/{org.id}/greenhouse").status_code == 403
        st = other_client.get(f"/orgs/{other_org.id}/greenhouse").json()
        assert st["connected"] is False
        assert other_client.get(f"/orgs/{other_org.id}/greenhouse/mappings").json() == {"mappings": []}
        assert other_client.post(f"/orgs/{other_org.id}/greenhouse/sync").status_code == 404

    def test_cannot_map_a_job_to_another_orgs_role(self, client, org, other_org, gh, db_session):
        connect(client, org)
        foreign = make_role(db_session, other_org.id, "Foreign")
        r = client.put(f"/orgs/{org.id}/greenhouse/jobs/101/mapping", json={"role_id": foreign.id})
        assert r.status_code == 404

    def test_sync_only_touches_own_org(self, linked, other_client, org, other_org, gh, db_session, parses, s3):
        gh.add_application(1, 11)
        sync(linked, org)
        assert db_session.query(Candidate).filter_by(org_id=other_org.id).count() == 0
        assert db_session.query(GreenhouseApplication).filter_by(org_id=other_org.id).count() == 0


# -- jobs + mapping -------------------------------------------------------------
class TestJobs:
    def test_jobs_follow_pagination(self, client, org, gh):
        gh.jobs = [{"id": i, "name": f"Job {i}", "status": "open"} for i in range(1, 8)]
        gh.page_size = 3
        connect(client, org)
        gh.requests.clear()
        jobs = client.get(f"/orgs/{org.id}/greenhouse/jobs").json()["jobs"]
        assert [j["id"] for j in jobs] == [str(i) for i in range(1, 8)]
        assert len([r for r in gh.requests if r.url.path == "/v3/jobs"]) == 3  # pages of 3/3/1
        # cursor requests carry only the cursor
        assert all("per_page" not in str(r.url) for r in gh.requests if "cursor=" in str(r.url))

    def test_create_role_from_job_uses_name_and_description(self, client, org, gh, db_session):
        connect(client, org)
        r = client.put(f"/orgs/{org.id}/greenhouse/jobs/101/mapping", json={
            "create_role": {"experience_level": "Senior", "experience_required_years": 6}})
        assert r.status_code == 200
        role = db_session.get(Role, r.json()["role_id"])
        assert role.name == "Backend Engineer" and role.experience_level == "Senior"
        assert "Build APIs" in role.description and "- Rust" in role.description and "<" not in role.description
        mapping = client.get(f"/orgs/{org.id}/greenhouse/mappings").json()["mappings"]
        assert mapping == [{"gh_job_id": "101", "gh_job_name": "Backend Engineer",
                            "role_id": role.id, "role_name": "Backend Engineer"}]
        assert client.get(f"/orgs/{org.id}/greenhouse/jobs").json()["jobs"][0]["role_id"] == role.id

    def test_exactly_one_of_role_or_create_is_required(self, client, org, gh, role):
        connect(client, org)
        assert client.put(f"/orgs/{org.id}/greenhouse/jobs/101/mapping", json={}).status_code == 422
        r = client.put(f"/orgs/{org.id}/greenhouse/jobs/101/mapping", json={
            "role_id": role.id, "create_role": {"experience_level": "x", "experience_required_years": 1}})
        assert r.status_code == 422

    def test_unmap(self, linked, org, db_session):
        assert linked.delete(f"/orgs/{org.id}/greenhouse/jobs/101/mapping").status_code == 204
        assert linked.delete(f"/orgs/{org.id}/greenhouse/jobs/101/mapping").status_code == 404
        assert db_session.query(GreenhouseJobMap).count() == 0

    def test_sync_needs_a_mapped_job(self, client, org, gh):
        connect(client, org)
        r = client.post(f"/orgs/{org.id}/greenhouse/sync")
        assert r.status_code == 422 and r.json()["code"] == "no_mapped_jobs"


# -- stage mapping --------------------------------------------------------------
@pytest.mark.parametrize("status,stage,expected", [
    ("in_process", "Application Review", "applied"),
    ("in_process", "Recruiter Screen", "screening"),
    ("in_process", "Phone Screen", "screening"),
    ("in_process", "Technical Interview", "interview"),
    ("in_process", "Onsite", "interview"),
    ("in_process", "Take Home Test", "interview"),
    ("in_process", "Offer", "offer"),
    ("in_process", "Something Custom", "applied"),
    ("in_process", None, "applied"),
    ("hired", "Offer", "hired"),
])
def test_default_stage_mapping(status, stage, expected):
    assert service.stage_for(status, stage) == expected


# -- import ---------------------------------------------------------------------
class TestImport:
    def test_imports_candidates_with_stage_resume_and_external_ids(self, linked, org, gh, db_session, parses, s3, role):
        gh.add_application(1, 11, stage_id=1, first="Ann", last="One")
        gh.add_application(2, 12, stage_id=3, first="Bob", last="Two")
        gh.add_application(3, 13, stage_id=4, status="hired", first="Cy", last="Three")
        gh.add_application(4, 14, status="rejected")
        st = sync(linked, org)
        assert st["status"] == "ok" and st["last_error"] is None and st["last_sync_at"]
        assert st["last_stats"]["created"] == 3 and st["last_stats"]["skipped_rejected"] == 1

        cands = {c.name: c for c in db_session.query(Candidate).all()}
        assert set(cands) == {"Ann One", "Bob Two", "Cy Three"}
        assert [cands[n].status for n in ("Ann One", "Bob Two", "Cy Three")] == ["applied", "interview", "hired"]
        ann = cands["Ann One"]
        assert ann.source == "greenhouse" and ann.role_id == role.id and ann.phone == "+1 555 0100"
        assert ann.email == "ann11@example.com"
        assert ann.resume_path.startswith(f"{org.id}/resumes/") and ann.resume_path.endswith(".pdf")
        assert storage.get(ann.resume_path) == PDF
        assert parses.call_count == 3
        ids = {a.gh_application_id: a for a in db_session.query(GreenhouseApplication)}
        assert set(ids) == {"1", "2", "3"} and ids["1"].gh_candidate_id == "11" and ids["1"].status == "imported"
        job = db_session.query(Job).filter_by(kind="greenhouse_sync").one()
        assert job.status == "completed" and job.result["created"] == 3

    def test_resync_is_idempotent_and_only_follows_stage_changes(self, linked, org, gh, db_session, parses, s3):
        gh.add_application(1, 11, stage_id=1)
        sync(linked, org)
        db_session.query(Candidate).update({"status": "offer"})  # recruiter moved them by hand
        db_session.commit()
        st = sync(linked, org)
        assert st["last_stats"]["created"] == 0 and st["last_stats"]["updated"] == 0
        assert db_session.query(Candidate).count() == 1 and db_session.query(GreenhouseApplication).count() == 1
        assert db_session.query(Candidate).one().status == "offer"  # manual move preserved
        assert parses.call_count == 1  # resume not re-downloaded

        gh.apps[0]["job_interview_stage_id"] = 3  # moved in Greenhouse
        st = sync(linked, org)
        assert st["last_stats"]["updated"] == 1
        db_session.expire_all()
        assert db_session.query(Candidate).one().status == "interview"

    def test_pagination_covers_every_application(self, linked, org, gh, db_session, parses, s3):
        for i in range(1, 8):
            gh.add_application(i, 100 + i, first=f"P{i}", last="X")
        gh.page_size = 3
        st = sync(linked, org)
        assert st["last_stats"]["created"] == 7 and db_session.query(Candidate).count() == 7
        assert any("cursor=" in str(r.url) for r in gh.requests)

    def test_existing_candidate_with_same_email_is_linked_not_duplicated(
        self, linked, org, gh, db_session, parses, s3, role
    ):
        mine = make_candidate(db_session, org.id, role.id, "dup@example.com", name="Mine", source="manual")
        gh.add_application(1, 11, email="DUP@example.com")
        st = sync(linked, org)
        assert st["last_stats"]["linked"] == 1 and st["last_stats"]["created"] == 0
        assert db_session.query(Candidate).count() == 1
        db_session.refresh(mine)
        assert mine.source == "manual" and mine.name == "Mine"
        assert db_session.query(GreenhouseApplication).one().candidate_id == mine.id

    def test_missing_email_gets_a_placeholder(self, linked, org, gh, db_session, parses, s3):
        gh.add_application(1, 11)
        gh.people[11]["email_addresses"] = []
        sync(linked, org)
        assert db_session.query(Candidate).one().email == "greenhouse-1@greenhouse.invalid"

    def test_latest_resume_attachment_wins(self, linked, org, gh, db_session, parses, s3):
        gh.add_application(1, 11)
        newer = f"{FILES_HOST}/newer.pdf"
        gh.files[newer] = PDF + b"newer"
        gh.attachments.append({"id": 99, "application_id": 1, "type": "resume", "filename": "n.pdf",
                               "url": newer, "created_at": "2026-10-05T00:00:00Z"})
        sync(linked, org)
        assert storage.get(db_session.query(Candidate).one().resume_path) == PDF + b"newer"

    def test_attachment_redirect_is_followed_without_credentials(self, linked, org, gh, db_session, parses, s3):
        gh.add_application(1, 11)
        orig = gh.handler

        def handler(request):
            if str(request.url) == f"{FILES_HOST}/1/cv.pdf":
                gh.requests.append(request)
                return httpx.Response(302, headers={"Location": f"{FILES_HOST}/real.pdf"})
            return orig(request)

        gh.files[f"{FILES_HOST}/real.pdf"] = PDF
        with patch("app.services.greenhouse.client.httpx.Client",
                   side_effect=lambda *a, **k: RealClient(transport=httpx.MockTransport(handler))):
            sync(linked, org)
        assert db_session.query(Candidate).one().resume_path
        file_calls = [r for r in gh.requests if r.url.host not in ("auth.greenhouse.io", "harvest.greenhouse.io")]
        assert file_calls and all("authorization" not in r.headers for r in file_calls)


# -- attachments that must not be stored -------------------------------------------
class TestBadAttachments:
    def test_wrong_type_is_rejected_candidate_kept_and_not_retried(self, linked, org, gh, db_session, parses, s3):
        gh.add_application(1, 11, resume=b"MZ\x90\x00 not a resume", filename="evil.pdf")
        st = sync(linked, org)
        assert st["last_stats"]["created"] == 1 and st["last_stats"]["resume_rejected"] == 1
        c = db_session.query(Candidate).one()
        assert c.resume_path is None and parses.call_count == 0
        gh.requests.clear()
        st = sync(linked, org)
        assert st["last_stats"]["resume_rejected"] == 0
        assert not [r for r in gh.requests if r.url.host == "files.example-greenhouse-s3.com"]

    def test_oversized_attachment_is_rejected(self, linked, org, gh, db_session, parses, s3):
        gh.add_application(1, 11, resume=PDF + b"0" * 2000)
        with patch.object(service, "MAX_RESUME_BYTES", 1000):
            st = sync(linked, org)
        assert st["last_stats"]["resume_rejected"] == 1
        assert db_session.query(Candidate).one().resume_path is None

    def test_empty_attachment_is_rejected(self, linked, org, gh, db_session, parses, s3):
        gh.add_application(1, 11, resume=b"")
        assert sync(linked, org)["last_stats"]["resume_rejected"] == 1

    def test_private_address_attachment_url_is_refused(self, linked, org, gh, db_session, parses, s3):
        gh.add_application(1, 11)
        gh.attachments[0]["url"] = "https://169.254.169.254/latest/meta-data"
        st = sync(linked, org)
        assert st["last_stats"]["resume_rejected"] == 1
        assert not [r for r in gh.requests if r.url.host == "169.254.169.254"]

    def test_transient_download_failure_is_retried_next_sync(self, linked, org, gh, db_session, parses, s3):
        gh.add_application(1, 11)
        url = gh.attachments[0]["url"]
        data = gh.files.pop(url)  # 404 now
        st = sync(linked, org)
        assert st["last_stats"]["resume_errors"] == 1 and st["status"] == "ok"
        gh.files[url] = data
        st = sync(linked, org)
        assert st["last_stats"]["resumes"] == 1 and db_session.query(Candidate).one().resume_path


# -- rate limits / errors ----------------------------------------------------------
class TestRateLimit:
    def test_429_waits_for_retry_after_then_succeeds(self, linked, org, gh, sleeps, db_session, parses, s3):
        gh.add_application(1, 11)
        gh.throttle, gh.retry_after = 2, "7"
        st = sync(linked, org)
        assert st["status"] == "ok" and db_session.query(Candidate).count() == 1
        assert [c.args[0] for c in sleeps.call_args_list] == [7.0, 7.0]

    def test_retry_after_is_capped(self, linked, org, gh, sleeps, parses, s3):
        gh.throttle, gh.retry_after = 1, "100000"
        sync(linked, org)
        assert sleeps.call_args_list[0].args[0] == ghclient.MAX_WAIT_SECONDS

    def test_garbage_retry_after_uses_default(self, linked, org, gh, sleeps, parses, s3):
        gh.throttle, gh.retry_after = 1, "soon"
        sync(linked, org)
        assert sleeps.call_args_list[0].args[0] == ghclient.DEFAULT_WAIT_SECONDS

    def test_persistent_throttle_is_recorded_as_a_failed_sync(self, linked, org, gh, sleeps, db_session):
        gh.throttle = 1000
        st = sync(linked, org)
        assert st["status"] == "error" and "rate limit" in st["last_error"].lower()
        assert len(sleeps.call_args_list) == ghclient.MAX_RETRIES
        assert db_session.query(Job).filter_by(kind="greenhouse_sync").one().status == "failed"

    def test_revoked_credentials_are_reported_without_leaking_secrets(self, linked, org, gh):
        gh.valid = ("cid", "rotated")
        st = sync(linked, org)
        assert st["status"] == "error" and "rejected" in st["last_error"]
        assert SECRET not in json.dumps(st)

    def test_pagination_link_to_a_foreign_host_is_never_followed(self, linked, org, gh):
        orig = gh.handler

        def handler(request):
            r = orig(request)
            if request.url.path == "/v3/applications":
                r.headers["Link"] = '<https://evil.example.com/v3/applications?cursor=1>; rel="next"'
            return r

        with patch("app.services.greenhouse.client.httpx.Client",
                   side_effect=lambda *a, **k: RealClient(transport=httpx.MockTransport(handler))):
            gh.add_application(1, 11)
            st = sync(linked, org)
        assert st["status"] == "error"
        assert not [r for r in gh.requests if r.url.host == "evil.example.com"]

    def test_overlapping_sync_is_skipped(self, linked, org, gh, db_session):
        conn = db_session.query(GreenhouseConnection).one()
        conn.status = "syncing"
        db_session.commit()
        assert service.sync_org(db_session, org.id) is None


# -- erase tombstone -----------------------------------------------------------------
class TestErase:
    def test_erased_candidates_are_tombstoned_and_never_reimported(self, linked, org, gh, db_session, parses, s3):
        gh.add_application(1, 11, first="Ann", last="One")
        gh.add_application(2, 12, first="Bob", last="Two")
        sync(linked, org)
        ann = db_session.query(Candidate).filter_by(name="Ann One").one()
        r = linked.post(f"/candidates/{ann.id}/erase", json={"confirm": True})
        assert r.status_code == 200

        db_session.expire_all()
        tomb = db_session.query(GreenhouseApplication).filter_by(gh_application_id="1").one()
        assert tomb.status == "erased"
        assert (tomb.candidate_id, tomb.gh_candidate_id, tomb.gh_job_id, tomb.last_stage,
                tomb.resume_attachment_id, tomb.pushed_analysis_id) == (None,) * 6
        live = db_session.query(GreenhouseApplication).filter_by(gh_application_id="2").one()
        assert live.status == "imported" and live.candidate_id

        st = sync(linked, org)
        assert st["last_stats"]["created"] == 0 and st["last_stats"]["skipped_erased"] == 1
        assert db_session.query(Candidate).filter_by(name="Ann One").count() == 0
        assert db_session.query(Candidate).count() == 1

    def test_plain_delete_also_tombstones(self, linked, org, gh, db_session, parses, s3):
        gh.add_application(1, 11)
        sync(linked, org)
        cid = db_session.query(Candidate).one().id
        assert linked.delete(f"/candidates/{cid}").status_code == 204
        db_session.expire_all()
        assert db_session.query(GreenhouseApplication).one().status == "erased"
        sync(linked, org)
        assert db_session.query(Candidate).count() == 0


# -- secrets ---------------------------------------------------------------------------
def test_secret_never_appears_in_exports_or_org_settings(linked, org, gh, db_session, s3, user):
    r = linked.post(f"/orgs/{org.id}/exports", json={})
    assert r.status_code == 202
    key = db_session.query(Job).filter_by(kind="export").one().result["key"]
    z = zipfile.ZipFile(io.BytesIO(storage.get(key)))
    blob = b"".join(z.read(n) for n in z.namelist())
    assert SECRET.encode() not in blob and b"credentials_enc" not in blob
    assert SECRET not in json.dumps(service.status(db_session, org.id), default=str)


def test_no_candidate_pii_in_logs_or_errors(linked, org, gh, db_session, parses, s3, caplog):
    gh.add_application(1, 11, first="Zebulon", last="Quixote", email="zeb@private.example")
    with caplog.at_level("DEBUG"):
        sync(linked, org)
    text = caplog.text + json.dumps(linked.get(f"/orgs/{org.id}/greenhouse").json())
    assert "Zebulon" not in text and "private.example" not in text


# -- push-back ---------------------------------------------------------------------------
class TestPush:
    @pytest.fixture()
    def analysed(self, linked, org, gh, db_session, parses, s3):
        gh.add_application(1, 11, first="Zed", last="Candidate")
        sync(linked, org)
        cand = db_session.query(Candidate).one()
        a = Analysis(org_id=org.id, candidate_id=cand.id, summary="Strong systems thinking.",
                     strengths=[], weaknesses=[], technical_score=82, communication_score=70,
                     confidence_score=75, hiring_recommendation="Yes")
        db_session.add(a)
        db_session.commit()
        return a

    def test_off_by_default_nothing_is_posted(self, analysed, linked, gh, org, db_session):
        assert linked.get(f"/orgs/{org.id}/greenhouse").json()["push_enabled"] is False
        assert service.queue_push(db_session, org.id, analysed.candidate_id, analysed.id) is False
        assert gh.notes == []

    def test_enabled_posts_one_private_note_without_pii(self, analysed, linked, gh, org, db_session):
        r = linked.patch(f"/orgs/{org.id}/greenhouse/settings", json={"push_enabled": True, "push_user_id": "555"})
        assert r.json()["push_enabled"] is True and r.json()["push_user_id"] == "555"
        assert service.queue_push(db_session, org.id, analysed.candidate_id, analysed.id) is True
        assert len(gh.notes) == 1
        n = gh.notes[0]
        assert (n["candidate_id"], n["application_id"], n["user_id"]) == (11, 1, 555)
        assert n["visibility"] == "admin_only" and n["note_type"] == "NOTE"
        assert "82/100" in n["body"] and "Strong systems thinking." in n["body"] and "Yes" in n["body"]
        assert "Zed" not in n["body"] and "example.com" not in n["body"]
        # same analysis is never pushed twice
        service.queue_push(db_session, org.id, analysed.candidate_id, analysed.id)
        assert len(gh.notes) == 1

    def test_failure_is_recorded_and_scrubbed(self, analysed, linked, gh, org, db_session):
        linked.patch(f"/orgs/{org.id}/greenhouse/settings", json={"push_enabled": True})
        gh.note_status = 403
        service.queue_push(db_session, org.id, analysed.candidate_id, analysed.id)
        st = linked.get(f"/orgs/{org.id}/greenhouse").json()
        assert st["last_push_error"] and SECRET not in st["last_push_error"]
        assert db_session.query(GreenhouseApplication).one().pushed_analysis_id is None

    def test_candidates_not_from_greenhouse_are_not_pushed(self, linked, org, gh, db_session, role):
        linked.patch(f"/orgs/{org.id}/greenhouse/settings", json={"push_enabled": True})
        c = make_candidate(db_session, org.id, role.id, "local@example.com")
        assert service.queue_push(db_session, org.id, c.id, 1) is False

    def test_settings_validate_user_id_and_can_clear_it(self, linked, org):
        assert linked.patch(f"/orgs/{org.id}/greenhouse/settings", json={"push_user_id": "x1"}).status_code == 422
        linked.patch(f"/orgs/{org.id}/greenhouse/settings", json={"push_user_id": "9"})
        r = linked.patch(f"/orgs/{org.id}/greenhouse/settings", json={"push_user_id": None})
        assert r.json()["push_user_id"] is None


# -- scheduling -------------------------------------------------------------------------------
def test_beat_schedule_and_due_orgs(linked, org, db_session, other_org):
    from app.worker.celery_app import celery_app

    entry = celery_app.conf.beat_schedule["greenhouse-sync"]
    assert entry["task"] == "greenhouse.sync_all" and entry["schedule"] == 30 * 60.0
    assert service.due_org_ids(db_session) == [org.id]  # other_org has no connection
