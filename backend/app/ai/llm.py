"""
LLM gateway. EVERY model call in the app goes through here.

- structured outputs validated with Pydantic (no regex-parsing JSON)
- one `ai_runs` row per call (org, purpose, model, tokens, cost, latency, prompt_version)
- identical input (org + purpose + prompt_version + model + messages) is served from cache
"""

import hashlib
import json
import logging
import time
from datetime import UTC, datetime
from decimal import Decimal
from functools import lru_cache
from typing import TypeVar

from pydantic import BaseModel

from app.core.config import settings
from app.core.errors import DomainError
from app.core.redact import scrub
from app.db import session as db_session
from app.models.ai_run import AIRun

log = logging.getLogger(__name__)
OPENROUTER_URL = "https://openrouter.ai/api/v1"
T = TypeVar("T", bound=BaseModel)

# USD per 1M tokens (input, output). Unknown models are recorded with cost 0 + a warning.
PRICING: dict[str, tuple[Decimal, Decimal]] = {
    "gpt-4.1": (Decimal("2.00"), Decimal("8.00")),
    "gpt-4.1-mini": (Decimal("0.40"), Decimal("1.60")),
    "gpt-4.1-nano": (Decimal("0.10"), Decimal("0.40")),
    "gpt-4o": (Decimal("2.50"), Decimal("10.00")),
    "gpt-4o-mini": (Decimal("0.15"), Decimal("0.60")),
    "text-embedding-3-small": (Decimal("0.02"), Decimal("0")),
    "text-embedding-3-large": (Decimal("0.13"), Decimal("0")),
}

PURPOSE_MODEL = {
    "resume_parse": lambda: settings.model_resume_parse,
    "rank": lambda: settings.model_rank,
    "rubric_suggest": lambda: settings.model_rank,
}


def model_for(purpose: str) -> str:
    if settings.openrouter_model and _using_openrouter():
        return settings.openrouter_model
    return PURPOSE_MODEL.get(purpose, lambda: settings.model_analysis)()


def _using_openrouter() -> bool:
    base = settings.llm_base_url or (
        OPENROUTER_URL if not settings.openai_api_key and settings.openrouter_api_key else ""
    )
    return "openrouter.ai" in base


def embedding_model() -> str:
    m = settings.embedding_model
    return f"openai/{m}" if _using_openrouter() and "/" not in m else m


class LLMError(Exception):
    pass


class AIProviderError(DomainError):
    """The AI provider rejected the request in a way retrying cannot fix (bad key, no access, bad model)."""

    status, code = 502, "ai_provider_error"


_PERMANENT = {
    401: "The AI provider rejected the API key. Check OPENAI_API_KEY / OPENROUTER_API_KEY.",
    403: "The AI provider denied access for this key (no access to the model or region).",
    404: "The configured AI model was not found at the provider. Check the MODEL_* / OPENROUTER_MODEL settings.",
}


class BudgetExceeded(DomainError):
    """The daily AI spend cap is reached; retrying today will not help."""

    status, code = 429, "budget_exceeded"


def _spent_today(org_id: int | None) -> Decimal:
    from sqlalchemy import func

    day_start = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    s = db_session.SessionLocal()
    try:
        q = s.query(func.coalesce(func.sum(AIRun.cost_usd), 0)).filter(AIRun.created_at >= day_start)
        if org_id is not None:
            q = q.filter(AIRun.org_id == org_id)
        return Decimal(str(q.scalar() or 0))
    finally:
        s.close()


def check_budget(org_id: int) -> None:
    """Raise BudgetExceeded before a paid call once today's spend reaches a cap."""
    if settings.ai_daily_budget_usd > 0 and _spent_today(org_id) >= Decimal(str(settings.ai_daily_budget_usd)):
        raise BudgetExceeded(
            f"Your organization reached today's AI limit (${settings.ai_daily_budget_usd:.2f}). It resets at 00:00 UTC."
        )
    if settings.ai_global_daily_budget_usd > 0 and _spent_today(None) >= Decimal(str(settings.ai_global_daily_budget_usd)):
        raise BudgetExceeded("This deployment reached today's AI limit. It resets at 00:00 UTC.")


def _permanent(e: Exception) -> AIProviderError | None:
    """Map provider errors that will not improve on retry to a readable, secret-free domain error."""
    status = getattr(e, "status_code", None)
    if status in _PERMANENT:
        return AIProviderError(_PERMANENT[status])
    return None


@lru_cache
def get_client():
    from openai import OpenAI

    api_key = settings.openai_api_key or settings.openrouter_api_key
    if not api_key:
        raise LLMError("OPENAI_API_KEY (or OPENROUTER_API_KEY) is not configured")
    base_url = settings.llm_base_url or (
        OPENROUTER_URL if not settings.openai_api_key and settings.openrouter_api_key else None
    )
    return OpenAI(api_key=api_key, base_url=base_url, max_retries=2, timeout=120)


def _is_openrouter() -> bool:
    return "openrouter.ai" in str(get_client().base_url)


def _gateway_extra_embed() -> dict:
    return {"extra_body": {"usage": {"include": True}}} if _is_openrouter() else {}


def _gateway_extra() -> dict:
    """OpenRouter: only route to providers that honour json_schema, and return the real cost."""
    if not _is_openrouter():
        return {}
    body: dict = {"provider": {"require_parameters": True}, "usage": {"include": True}}
    if settings.llm_reasoning_effort:
        body["reasoning"] = {"effort": settings.llm_reasoning_effort}
    return {"extra_body": body}


def compute_cost(model: str, input_tokens: int, output_tokens: int) -> Decimal:
    # Gateways prefix the vendor ("openai/gpt-4.1-mini"); the price is the vendor's.
    price = PRICING.get(model) or PRICING.get(model.rsplit("/", 1)[-1])
    if price is None:
        log.warning("No pricing for model %s; cost recorded as 0", model)
        return Decimal("0")
    return (
        Decimal(input_tokens) * price[0] + Decimal(output_tokens) * price[1]
    ) / Decimal(1_000_000)


def _cost(model: str, usage, in_t: int, out_t: int) -> Decimal:
    """Prefer the gateway-reported cost (OpenRouter `usage.cost`) over our static price table."""
    reported = getattr(usage, "cost", None) if usage is not None else None
    if isinstance(reported, (int, float)):
        return Decimal(str(reported))
    return compute_cost(model, in_t, out_t)


def cache_key(org_id: int, purpose: str, prompt_version: str, model: str, payload) -> str:
    raw = json.dumps(
        [org_id, purpose, prompt_version, model, payload], sort_keys=True, ensure_ascii=False
    )
    return hashlib.sha256(raw.encode()).hexdigest()


def _record(**fields) -> None:
    # Own session so cost data survives a rolled-back caller transaction.
    s = db_session.SessionLocal()
    try:
        s.add(AIRun(**fields))
        s.commit()
    except Exception:  # never let bookkeeping break the feature
        log.exception("failed to record ai_run")
        s.rollback()
    finally:
        s.close()


def _cached(org_id: int, key: str) -> dict | None:
    s = db_session.SessionLocal()
    try:
        row = (
            s.query(AIRun)
            .filter(
                AIRun.org_id == org_id,
                AIRun.cache_key == key,
                AIRun.status == "ok",
                AIRun.result.isnot(None),
            )
            .order_by(AIRun.id.desc())
            .first()
        )
        return row.result if row else None
    finally:
        s.close()


def complete_json(
    *,
    purpose: str,
    prompt_version: str,
    messages: list[dict],
    schema: type[T],
    org_id: int,
    temperature: float = 0.2,
    use_cache: bool = True,
    job_id: int | None = None,
    candidate_id: int | None = None,
) -> T:
    model = model_for(purpose)
    key = cache_key(org_id, purpose, prompt_version, model, messages)
    if use_cache:
        hit = _cached(org_id, key)
        if hit is not None:
            _record(
                org_id=org_id, purpose=purpose, model=model, prompt_version=prompt_version,
                status="cached", cache_key=key, job_id=job_id, candidate_id=candidate_id, input_tokens=0, output_tokens=0, cost_usd=0,
                latency_ms=0,
            )
            return schema.model_validate(hit)

    check_budget(org_id)
    started = time.perf_counter()
    try:
        resp = get_client().chat.completions.parse(
            model=model, messages=messages, response_format=schema, temperature=temperature,
            max_completion_tokens=settings.llm_max_output_tokens, **_gateway_extra(),
        )
        msg = resp.choices[0].message
        if msg.refusal:
            raise LLMError(f"Model refused: {msg.refusal}")
        parsed = msg.parsed
        if parsed is None:
            raise LLMError("Model returned no parsable output")
    except Exception as e:
        _record(
            org_id=org_id, purpose=purpose, model=model, prompt_version=prompt_version,
            status="error", error=scrub(str(e)), cache_key=key, job_id=job_id, candidate_id=candidate_id, input_tokens=0, output_tokens=0,
            cost_usd=0, latency_ms=int((time.perf_counter() - started) * 1000),
        )
        if (perm := _permanent(e)) is not None:
            raise perm from e
        raise

    usage = resp.usage
    in_t, out_t = (usage.prompt_tokens, usage.completion_tokens) if usage else (0, 0)
    _record(
        org_id=org_id, purpose=purpose, model=model, prompt_version=prompt_version,
        status="ok", cache_key=key, job_id=job_id, candidate_id=candidate_id, input_tokens=in_t, output_tokens=out_t,
        cost_usd=_cost(model, usage, in_t, out_t),
        latency_ms=int((time.perf_counter() - started) * 1000),
        result=parsed.model_dump(mode="json"),
    )
    return parsed


def embed(
    *, purpose: str, texts: list[str], org_id: int, job_id: int | None = None
) -> list[list[float]]:
    """Embed texts (batched). Records one ai_run for the batch."""
    model = embedding_model()
    check_budget(org_id)
    started = time.perf_counter()
    try:
        resp = get_client().embeddings.create(model=model, input=texts, **_gateway_extra_embed())
    except Exception as e:
        _record(
            org_id=org_id, purpose=purpose, model=model, prompt_version="-", status="error", job_id=job_id,
            error=scrub(str(e)), input_tokens=0, output_tokens=0, cost_usd=0,
            latency_ms=int((time.perf_counter() - started) * 1000),
        )
        if (perm := _permanent(e)) is not None:
            raise perm from e
        raise
    in_t = resp.usage.prompt_tokens if resp.usage else 0
    _record(
        org_id=org_id, purpose=purpose, model=model, prompt_version="-", status="ok", job_id=job_id,
        input_tokens=in_t, output_tokens=0, cost_usd=_cost(model, resp.usage, in_t, 0),
        latency_ms=int((time.perf_counter() - started) * 1000),
    )
    return [d.embedding for d in sorted(resp.data, key=lambda d: d.index)]
