import json
from datetime import UTC, datetime, timedelta

from app.models.candidate import Candidate
from app.models.role import Role
from app.models.tenancy import OAuthAccount, RefreshToken, User
from app.scripts import list_users


def test_reports_users_newest_first_with_activity_and_org_counts(db_session, org, user, monkeypatch, capsys):
    role = Role(org_id=org.id, name="R", experience_level="Mid", experience_required_years=1)
    db_session.add(role)
    db_session.commit()
    db_session.add(Candidate(org_id=org.id, name="C", email="c@example.com", role_id=role.id))
    later = datetime.now(UTC) + timedelta(minutes=5)
    oauth_user = User(email="g@example.com", full_name="Gee", email_verified_at=later, created_at=later)
    db_session.add(oauth_user)
    db_session.commit()
    db_session.add(OAuthAccount(user_id=oauth_user.id, provider="google", provider_user_id="g-1"))
    seen = later + timedelta(hours=1)
    db_session.add(RefreshToken(user_id=oauth_user.id, token_hash="h" * 64, expires_at=seen, created_at=seen))
    db_session.commit()

    rows = list_users.collect(db_session)
    assert [r["email"] for r in rows] == ["g@example.com", user.email]
    g, u = rows
    assert g["auth"] == ["google"] and g["email_verified"] is True and g["orgs"] == []
    assert g["last_activity"] == seen.isoformat(timespec="seconds")
    assert u["auth"] == ["password"] and u["email_verified"] is False and u["last_activity"] is None
    assert u["orgs"] == [{"name": org.name, "role": "admin", "roles": 1, "candidates": 1}]

    monkeypatch.setattr(list_users, "SessionLocal", lambda: db_session)
    assert list_users.main(["--json"]) == 0
    assert [r["email"] for r in json.loads(capsys.readouterr().out)] == ["g@example.com", user.email]


def test_table_output(db_session, user, monkeypatch, capsys):
    monkeypatch.setattr(list_users, "SessionLocal", lambda: db_session)
    assert list_users.main([]) == 0
    out = capsys.readouterr().out
    assert user.email in out and "never" in out and "1 user(s)" in out
