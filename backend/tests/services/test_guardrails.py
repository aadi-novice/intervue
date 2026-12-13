"""Guardrails for a public deployment: daily AI spend caps and invite-only sign-up."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import patch

import pytest

from app.ai import llm
from app.core.config import settings
from app.core.errors import DomainError
from app.models.ai_run import AIRun
from app.models.tenancy import Invitation
from tests.ai.test_llm_gateway import _call, _fake_client, _out


def _spend(db, org_id, usd, when=None):
    r = AIRun(org_id=org_id, purpose="rank", model="m", prompt_version="v", status="ok", cost_usd=Decimal(usd))
    db.add(r)
    db.commit()
    if when:
        r.created_at = when
        db.commit()


class TestAIBudget:
    def test_blocks_the_call_once_the_org_cap_is_reached(self, db_session, org, monkeypatch):
        monkeypatch.setattr(settings, "ai_daily_budget_usd", 0.5)
        _spend(db_session, org.id, "0.50")
        client = _fake_client(parsed=_out())
        with patch("app.ai.llm.get_client", return_value=client), pytest.raises(llm.BudgetExceeded) as e:
            _call(org.id)
        assert isinstance(e.value, DomainError) and e.value.code == "budget_exceeded"
        client.chat.completions.parse.assert_not_called()  # nothing was paid for

    def test_yesterdays_spend_and_other_orgs_do_not_count(self, db_session, org, other_org, monkeypatch):
        monkeypatch.setattr(settings, "ai_daily_budget_usd", 0.5)
        _spend(db_session, org.id, "5", when=datetime.now(UTC) - timedelta(days=1, hours=1))
        _spend(db_session, other_org.id, "5")
        with patch("app.ai.llm.get_client", return_value=_fake_client(parsed=_out())):
            assert _call(org.id).comparisons

    def test_global_cap_covers_all_orgs(self, db_session, org, other_org, monkeypatch):
        monkeypatch.setattr(settings, "ai_daily_budget_usd", 0)
        monkeypatch.setattr(settings, "ai_global_daily_budget_usd", 1.0)
        _spend(db_session, other_org.id, "1.00")
        with patch("app.ai.llm.get_client", return_value=_fake_client(parsed=_out())), pytest.raises(llm.BudgetExceeded):
            _call(org.id)

    def test_cache_hits_are_served_even_over_budget(self, db_session, org, monkeypatch):
        with patch("app.ai.llm.get_client", return_value=_fake_client(parsed=_out())):
            _call(org.id)
        monkeypatch.setattr(settings, "ai_daily_budget_usd", 0.0001)
        _spend(db_session, org.id, "1")
        client = _fake_client(parsed=_out())
        with patch("app.ai.llm.get_client", return_value=client):
            assert _call(org.id).comparisons
        client.chat.completions.parse.assert_not_called()

    def test_embeddings_are_capped_too(self, db_session, org, monkeypatch):
        monkeypatch.setattr(settings, "ai_daily_budget_usd", 0.5)
        _spend(db_session, org.id, "0.5")
        with pytest.raises(llm.BudgetExceeded):
            llm.embed(purpose="resume_embed", texts=["x"], org_id=org.id)


def _register(api, email="new@example.com"):
    return api.post("/auth/register", json={"email": email, "password": "Str0ng-Passw0rd!", "full_name": "New Person"})


class TestSignupMode:
    def test_open_by_default(self, anon_client):
        assert _register(anon_client).status_code == 201

    def test_invite_mode_rejects_strangers(self, anon_client, monkeypatch):
        monkeypatch.setattr(settings, "public_signup", "invite")
        r = _register(anon_client)
        assert r.status_code == 403 and r.json()["code"] == "signup_invite_only"

    def test_invite_mode_admits_a_pending_invitation(self, anon_client, db_session, org, monkeypatch):
        monkeypatch.setattr(settings, "public_signup", "invite")
        db_session.add(Invitation(org_id=org.id, email="Invited@Example.com", role="recruiter", token="t" * 40,
                                  expires_at=datetime.now(UTC) + timedelta(days=3)))
        db_session.commit()
        assert _register(anon_client, "invited@example.com").status_code == 201

    def test_expired_invitation_does_not_count(self, anon_client, db_session, org, monkeypatch):
        monkeypatch.setattr(settings, "public_signup", "invite")
        db_session.add(Invitation(org_id=org.id, email="late@example.com", role="recruiter", token="u" * 40,
                                  expires_at=datetime.now(UTC) - timedelta(minutes=1)))
        db_session.commit()
        assert _register(anon_client, "late@example.com").status_code == 403

    def test_closed_mode(self, anon_client, monkeypatch):
        monkeypatch.setattr(settings, "public_signup", "closed")
        assert _register(anon_client).json()["code"] == "signup_closed"
