"""LLM gateway: ai_runs bookkeeping, cost, caching, error recording."""

from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from app.ai import llm
from app.ai.schemas import ClaimCheckOut
from app.models.ai_run import AIRun


def _fake_client(parsed=None, refusal=None, prompt_tokens=1000, completion_tokens=500):
    msg = SimpleNamespace(parsed=parsed, refusal=refusal)
    resp = SimpleNamespace(
        choices=[SimpleNamespace(message=msg)],
        usage=SimpleNamespace(prompt_tokens=prompt_tokens, completion_tokens=completion_tokens),
    )
    client = MagicMock()
    client.chat.completions.parse.return_value = resp
    return client


def _out():
    return ClaimCheckOut.model_validate(
        {
            "comparisons": [
                {
                    "claim": "Python expert",
                    "resume_quote": "Python",
                    "verdict": "verified",
                    "explanation": "Confirmed",
                    "severity": "low",
                    "segment_ids": [1],
                }
            ]
        }
    )


def _call(org_id, **kw):
    return llm.complete_json(
        purpose="claim_check",
        prompt_version="v1",
        messages=[{"role": "user", "content": "hi"}],
        schema=ClaimCheckOut,
        org_id=org_id,
        **kw,
    )


def test_records_ai_run_with_tokens_and_cost(db_session, org):
    client = _fake_client(parsed=_out())
    with patch("app.ai.llm.get_client", return_value=client):
        result = _call(org.id)

    assert result.comparisons[0].claim == "Python expert"
    run = db_session.query(AIRun).one()
    assert (run.org_id, run.purpose, run.status) == (org.id, "claim_check", "ok")
    assert (run.input_tokens, run.output_tokens) == (1000, 500)
    # gpt-4.1-mini: 1000 * 0.40/1M + 500 * 1.60/1M = 0.0012
    assert run.cost_usd == Decimal("0.00120")
    assert run.prompt_version == "v1"


def test_identical_input_is_served_from_cache(db_session, org):
    client = _fake_client(parsed=_out())
    with patch("app.ai.llm.get_client", return_value=client):
        _call(org.id)
        again = _call(org.id)

    assert client.chat.completions.parse.call_count == 1
    assert again.comparisons[0].verdict == "verified"
    statuses = [r.status for r in db_session.query(AIRun).order_by(AIRun.id)]
    assert statuses == ["ok", "cached"]


def test_cache_is_not_shared_across_orgs(db_session, org, other_org):
    client = _fake_client(parsed=_out())
    with patch("app.ai.llm.get_client", return_value=client):
        _call(org.id)
        _call(other_org.id)
    assert client.chat.completions.parse.call_count == 2


def test_cache_can_be_bypassed(db_session, org):
    client = _fake_client(parsed=_out())
    with patch("app.ai.llm.get_client", return_value=client):
        _call(org.id)
        _call(org.id, use_cache=False)
    assert client.chat.completions.parse.call_count == 2


def test_refusal_and_errors_are_recorded(db_session, org):
    client = _fake_client(refusal="nope")
    with patch("app.ai.llm.get_client", return_value=client):
        with pytest.raises(llm.LLMError):
            _call(org.id)
    client.chat.completions.parse.side_effect = RuntimeError("boom")
    with patch("app.ai.llm.get_client", return_value=client):
        with pytest.raises(RuntimeError):
            _call(org.id, use_cache=False)
    runs = db_session.query(AIRun).order_by(AIRun.id).all()
    assert [r.status for r in runs] == ["error", "error"]
    assert "boom" in runs[1].error


def test_embed_records_run_and_orders_by_index(db_session, org):
    client = MagicMock()
    client.embeddings.create.return_value = SimpleNamespace(
        data=[
            SimpleNamespace(index=1, embedding=[0.2]),
            SimpleNamespace(index=0, embedding=[0.1]),
        ],
        usage=SimpleNamespace(prompt_tokens=100),
    )
    with patch("app.ai.llm.get_client", return_value=client):
        vecs = llm.embed(purpose="embedding", texts=["a", "b"], org_id=org.id)
    assert vecs == [[0.1], [0.2]]
    run = db_session.query(AIRun).one()
    assert run.purpose == "embedding" and run.input_tokens == 100


def test_unknown_model_cost_is_zero():
    assert llm.compute_cost("mystery-model", 10, 10) == Decimal("0")


def test_openrouter_key_alone_selects_openrouter_base_url(monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "openai_api_key", "")
    monkeypatch.setattr(settings, "openrouter_api_key", "or-test-key")
    monkeypatch.setattr(settings, "llm_base_url", "")
    llm.get_client.cache_clear()
    try:
        client = llm.get_client()
        assert "openrouter.ai" in str(client.base_url)
        assert llm._gateway_extra()["extra_body"]["provider"]["require_parameters"] is True
    finally:
        llm.get_client.cache_clear()


def test_plain_openai_key_sends_no_gateway_extras(monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "openai_api_key", "sk-test")
    monkeypatch.setattr(settings, "openrouter_api_key", "")
    monkeypatch.setattr(settings, "llm_base_url", "")
    llm.get_client.cache_clear()
    try:
        assert llm._gateway_extra() == {}
    finally:
        llm.get_client.cache_clear()


def test_gateway_reported_cost_beats_price_table():
    class U:
        cost = 0.0042

    assert llm._cost("z-ai/glm-whatever", U(), 10, 10) == Decimal("0.0042")
    assert llm._cost("gpt-4.1-mini", object(), 1000, 500) == Decimal("0.00120")


def test_openrouter_model_and_embedding_prefix(monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "openai_api_key", "")
    monkeypatch.setattr(settings, "openrouter_api_key", "k")
    monkeypatch.setattr(settings, "llm_base_url", "")
    monkeypatch.setattr(settings, "openrouter_model", "z-ai/glm-5.3-flash")
    assert llm.model_for("rank") == "z-ai/glm-5.3-flash"
    assert llm.model_for("anything") == "z-ai/glm-5.3-flash"
    assert llm.embedding_model() == "openai/text-embedding-3-small"
    monkeypatch.setattr(settings, "openai_api_key", "sk-x")
    assert llm.model_for("rank") == settings.model_rank
    assert llm.embedding_model() == "text-embedding-3-small"


def test_openrouter_apikey_alias(monkeypatch):
    from app.core.config import Settings

    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.setenv("OPENROUTER_APIKEY", "abc")
    assert Settings(_env_file=None).openrouter_api_key == "abc"


def test_vendor_prefixed_model_uses_base_price():
    # OpenRouter names models "openai/text-embedding-3-small"; cost must not silently become 0.
    assert llm.compute_cost("openai/text-embedding-3-small", 1_000_000, 0) == Decimal("0.02")
    assert llm.compute_cost("openai/gpt-4.1-mini", 1_000_000, 1_000_000) == Decimal("2.00")


def test_embed_prefers_gateway_reported_cost(db_session, org):
    client = MagicMock()
    client.embeddings.create.return_value = SimpleNamespace(
        data=[SimpleNamespace(index=0, embedding=[0.1])],
        usage=SimpleNamespace(prompt_tokens=10, cost=0.00042),
    )
    with patch("app.ai.llm.get_client", return_value=client):
        llm.embed(purpose="embedding", texts=["a"], org_id=org.id)
    assert db_session.query(AIRun).one().cost_usd == Decimal("0.00042")


def _api_error(cls, status):
    import httpx

    req = httpx.Request("POST", "https://api.example/v1/chat/completions")
    return cls("Error code: %d - sk-proj-secretvalue" % status, response=httpx.Response(status, request=req), body=None)


@pytest.mark.parametrize("cls,status,hint", [
    ("AuthenticationError", 401, "api key"),
    ("PermissionDeniedError", 403, "access"),
    ("NotFoundError", 404, "model"),
])
def test_permanent_provider_errors_become_readable_domain_errors(db_session, org, cls, status, hint):
    import openai

    from app.core.errors import DomainError

    client = MagicMock()
    client.chat.completions.parse.side_effect = _api_error(getattr(openai, cls), status)
    with patch("app.ai.llm.get_client", return_value=client), pytest.raises(DomainError) as ei:
        _call(org.id)
    assert ei.value.code == "ai_provider_error"
    assert hint in ei.value.detail.lower()
    assert "sk-proj" not in ei.value.detail
    assert db_session.query(AIRun).one().status == "error"


def test_transient_provider_errors_stay_retryable(db_session, org):
    import openai

    from app.core.errors import DomainError

    client = MagicMock()
    client.chat.completions.parse.side_effect = _api_error(openai.InternalServerError, 503)
    with patch("app.ai.llm.get_client", return_value=client), pytest.raises(Exception) as ei:
        _call(org.id)
    assert not isinstance(ei.value, DomainError)


def test_embed_auth_error_is_a_domain_error(db_session, org):
    import openai

    from app.core.errors import DomainError

    client = MagicMock()
    client.embeddings.create.side_effect = _api_error(openai.AuthenticationError, 401)
    with patch("app.ai.llm.get_client", return_value=client), pytest.raises(DomainError):
        llm.embed(purpose="embedding", texts=["a"], org_id=org.id)
