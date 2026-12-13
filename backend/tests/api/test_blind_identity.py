"""Blind review (SPEC M5.8) must hold outside the ranking cards too (F22).

With blind_review on, a candidate's identity stays hidden everywhere until this user reveals it, and the
reveal is the logged step. Without this, opening the profile or the candidate list skipped the reveal.
"""

import pytest

from app.models.resume_profile import ResumeProfile
from tests.factories import make_candidate, make_role


@pytest.fixture()
def cand(db_session, org):
    role = make_role(db_session, org.id, "Backend Engineer")
    c = make_candidate(db_session, org.id, role.id, email="priya@example.com", name="Priya Nair",
                       phone="+91 90000 00000", resume_path=f"orgs/{org.id}/resumes/priya_nair.pdf")
    db_session.add(ResumeProfile(
        candidate_id=c.id, org_id=org.id,
        basics={"full_name": "Priya Nair", "headline": "Backend engineer", "email": "priya@example.com", "phone": "+91"},
        summary="Backend engineer.",
        education=[{"institution": "IIT Bombay", "degree": "B.Tech", "field_of_study": "CS", "start_date": "", "end_date": ""}],
        experience=[{"company": "Fintrail", "designation": "Engineer", "description": "APIs", "technologies": ["Python"]}],
        projects=[{"name": "ledger", "description": "d", "technologies": [], "github": "https://github.com/priyanair", "live_link": ""}],
        skills={"programming_languages": ["Python"]},
        metadata_={},
    ))
    db_session.commit()
    return c


def _blind(client, org):
    assert client.patch(f"/orgs/{org.id}/settings", json={"blind_review": True}).status_code == 200


def _leaks(payload) -> list[str]:
    text = str(payload)
    return [s for s in ("Priya", "priya@example.com", "+91 90000", "IIT Bombay", "github.com/priyanair", "priya_nair")
            if s in text]


def test_detail_is_masked_until_revealed(client, org, cand):
    _blind(client, org)
    body = client.get(f"/candidates/{cand.id}").json()
    assert body["blind"] is True and _leaks(body) == []
    assert body["name"] == f"Candidate #{cand.id}" and body["resume_url"] is None
    assert body["resume_profile"]["experience"][0]["company"] == "Fintrail"  # the evidence stays reviewable

    assert client.post(f"/candidates/{cand.id}/reveal").status_code in (200, 204)
    body = client.get(f"/candidates/{cand.id}").json()
    assert body["blind"] is False and body["name"] == "Priya Nair"


def test_candidate_list_is_masked(client, org, cand):
    _blind(client, org)
    rows = client.get("/candidates").json()
    assert rows and rows[0]["blind"] is True and _leaks(rows) == []


def test_resume_text_needs_reveal(client, org, cand):
    _blind(client, org)
    r = client.get(f"/candidates/{cand.id}/resume-text")
    assert r.status_code == 403 and r.json()["code"] == "identity_hidden"


def test_no_masking_when_blind_review_is_off(client, cand):
    body = client.get(f"/candidates/{cand.id}").json()
    assert body["blind"] is False and body["name"] == "Priya Nair" and body["email"] == "priya@example.com"
