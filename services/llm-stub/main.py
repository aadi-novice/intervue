"""Deterministic OpenAI-compatible stub for end-to-end tests (no API key, no network, no cost).

Point the backend at it with LLM_BASE_URL=http://llm-stub:8200/v1 and MODEL_*=fake/stub. It implements the two
endpoints the gateway uses:

- POST /v1/chat/completions with `response_format` json_schema: returns a schema-valid object, chosen by the
  schema name (the Pydantic class name the OpenAI SDK sends). Evidence is taken *from the prompt itself*
  (verbatim resume lines, real transcript segment ids, real criterion ids) so Intervue's evidence checks keep it.
- POST /v1/embeddings: 1536-d hashed bag-of-words vectors, unit length, so cosine similarity still tracks word
  overlap and shortlists are meaningful.

Test-only: it is wired into docker-compose.e2e.yml and nothing else.
"""

from __future__ import annotations

import hashlib
import json
import math
import struct
import base64
import re
import time

from fastapi import FastAPI, Request

DIM = 1536
app = FastAPI(title="intervue-llm-stub")

_WORD = re.compile(r"[a-z][a-z0-9+#.]{1,}")
_CANDIDATE_SEG = re.compile(r"\[#(\d+) [^\]]*\(CANDIDATE\)\]\s*(.*)")
_ANY_SEG = re.compile(r"\[#(\d+) [^\]]*\]")
_CRITERION = re.compile(r"criterion_id=(\d+)(?: MUST HAVE)? \| ([^:\n]+)")


def _words(text: str) -> list[str]:
    return _WORD.findall(text.lower())


def _resume_text(prompt: str) -> str:
    if prompt.startswith("Parse this resume:"):  # resume_parse prompt
        return prompt.split("\n", 1)[1].lstrip("\n") if "\n" in prompt else ""
    text = prompt.split("Resume:\n", 1)[1] if "Resume:\n" in prompt else prompt
    return text.split("\n\nInterview transcript:", 1)[0]


def _quotable_lines(text: str) -> list[str]:
    """Lines that can be quoted verbatim: long enough and not redacted."""
    out = []
    for raw in text.splitlines():
        line = raw.strip().lstrip("-• ").strip()
        if len(line) >= 20 and "[REDACTED]" not in line:
            out.append(line[:120])
    return out


def _overlap_score(criterion: str, resume: str) -> int:
    """0-5 from how many criterion words appear in the resume: deterministic and input-dependent."""
    want = {w for w in _words(criterion) if len(w) > 3}
    if not want:
        return 2
    have = set(_words(resume))
    return round(5 * len(want & have) / len(want))


# ---- one builder per response schema ---------------------------------------------------------------


def _resume_profile(prompt: str) -> dict:
    text = _resume_text(prompt)
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    email = re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", text)
    years = re.search(r"(\d+)\s+years?", text)
    return {
        "basics": {"full_name": lines[0][:80] if lines else "", "headline": lines[1][:120] if len(lines) > 1 else "",
                   "email": email.group(0) if email else "", "phone": ""},
        "summary": " ".join(lines[1:3])[:300],
        "education": [],
        "experience": [{"company": "", "designation": "", "start_date": "", "end_date": "", "is_current": True,
                        "description": l, "technologies": []} for l in _quotable_lines(text)[:3]],
        "projects": [],
        "skills": {"programming_languages": sorted({w for w in _words(text) if w in {"python", "go", "java", "typescript"}}),
                   "frameworks": [], "databases": [], "tools": []},
        "metadata": {"resume_pages": 1.0, "total_experience_years": float(years.group(1)) if years else 0.0},
    }


def _rubric(_: str) -> dict:
    return {"criteria": [
        {"name": "Python backend experience", "description": "Professional Python backend work.", "weight": 0.5, "must_have": True},
        {"name": "PostgreSQL and SQL", "description": "Schema design and query tuning.", "weight": 0.3, "must_have": False},
        {"name": "Testing with pytest", "description": "Automated tests for backend code.", "weight": 0.2, "must_have": False},
    ]}


def _rank(prompt: str) -> dict:
    resume = _resume_text(prompt)
    quotes = _quotable_lines(resume)
    criteria = []
    for cid, name in _CRITERION.findall(prompt):
        score = _overlap_score(name, resume)
        criteria.append({"criterion_id": int(cid), "score": score, "evidence": quotes[:1] if score else [],
                         "reasoning": f"Stub: {score}/5 from keyword overlap with '{name.strip()}'."})
    return {"criteria": criteria, "explanation": "Deterministic stub ranking (keyword overlap)."}


def _candidate_segments(prompt: str) -> list[tuple[int, str]]:
    return [(int(i), t) for i, t in _CANDIDATE_SEG.findall(prompt)]


def _analysis(prompt: str) -> dict:
    segs = _candidate_segments(prompt) or [(int(i), "") for i in _ANY_SEG.findall(prompt)][:1]
    first = [segs[0][0]] if segs else []
    last = [segs[-1][0]] if segs else []
    return {
        "summary": "Stub analysis: the candidate answered every question.",
        "strengths": [{"text": "Gave concrete examples.", "segment_ids": first}],
        "weaknesses": [{"text": "Some answers were brief.", "segment_ids": last}],
        "key_moments": [{"moment": "First substantive answer.", "signal": "positive", "segment_id": first[0]}] if first else [],
        "technical_score": 70, "communication_score": 70, "confidence_score": 70,
        "hiring_recommendation": "Hire",
    }


def _claims(prompt: str) -> dict:
    quotes = _quotable_lines(_resume_text(prompt))
    segs = _candidate_segments(prompt)
    if not quotes:
        return {"comparisons": []}
    return {"comparisons": [{
        "claim": quotes[0], "resume_quote": quotes[0], "verdict": "verified" if segs else "unclear",
        "explanation": "Stub verdict.", "severity": "low", "segment_ids": [segs[0][0]] if segs else [],
    }]}


def _notes(_: str) -> dict:
    return {"summary": "Stub notes.", "key_points": ["Discussed backend experience."], "topics": ["backend"],
            "follow_ups": ["Ask about system design trade-offs."]}


BUILDERS = {
    "ResumeProfileOut": _resume_profile,
    "RubricSuggestOut": _rubric,
    "RankOut": _rank,
    "InterviewAnalysisOut": _analysis,
    "ClaimCheckOut": _claims,
    "InterviewNotesOut": _notes,
}


def _usage(prompt: str, completion: str) -> dict:
    p, c = len(prompt) // 4, len(completion) // 4
    return {"prompt_tokens": p, "completion_tokens": c, "total_tokens": p + c}


@app.post("/v1/chat/completions")
async def chat(request: Request) -> dict:
    body = await request.json()
    users = [m for m in body.get("messages", []) if m.get("role") == "user"]
    prompt = str(users[-1].get("content", "")) if users else ""
    rf = body.get("response_format") or {}
    name = (rf.get("json_schema") or {}).get("name", "")
    builder = BUILDERS.get(name)
    content = json.dumps(builder(prompt) if builder else {})
    return {
        "id": "stub-" + hashlib.sha1(prompt.encode()).hexdigest()[:12], "object": "chat.completion",
        "created": int(time.time()), "model": body.get("model", "fake/stub"),
        "choices": [{"index": 0, "finish_reason": "stop",
                     "message": {"role": "assistant", "content": content, "refusal": None}}],
        "usage": _usage(prompt, content),
    }


def embed_text(text: str) -> list[float]:
    vec = [0.0] * DIM
    for w in _words(text):
        h = int.from_bytes(hashlib.blake2b(w.encode(), digest_size=8).digest(), "big")
        vec[h % DIM] += 1.0 if (h >> 63) == 0 else -1.0
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def _b64(vec: list[float]) -> str:
    return base64.b64encode(struct.pack(f"<{len(vec)}f", *vec)).decode()


@app.post("/v1/embeddings")
async def embeddings(request: Request) -> dict:
    body = await request.json()
    inputs = body.get("input", [])
    inputs = [inputs] if isinstance(inputs, str) else inputs
    b64 = body.get("encoding_format") == "base64"
    data = [{"object": "embedding", "index": i,
             "embedding": _b64(embed_text(t)) if b64 else embed_text(t)} for i, t in enumerate(inputs)]
    tokens = sum(len(t) // 4 for t in inputs)
    return {"object": "list", "data": data, "model": body.get("model", "fake/embed"),
            "usage": {"prompt_tokens": tokens, "total_tokens": tokens}}


@app.get("/healthz")
def healthz() -> dict:
    return {"status": "ok"}
