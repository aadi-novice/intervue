"""Contract test: the real OpenAI SDK, Intervue's real prompts and schemas, against the stub.

Run from backend/ so `app.ai` imports: `python -m pytest ../services/llm-stub/test_app.py`.
"""

import importlib.util
import pathlib

import pytest
from fastapi.testclient import TestClient
from openai import OpenAI

from app.ai.prompts import analysis_v2, claim_check_v2, rank_v1, resume_parse_v1
from app.ai.schemas import ClaimCheckOut, InterviewAnalysisOut, RankOut, ResumeProfileOut, RubricSuggestOut

_spec = importlib.util.spec_from_file_location("llm_stub", pathlib.Path(__file__).with_name("main.py"))
stub = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(stub)

RESUME = """Priya Nair
Senior Backend Engineer, 6 years
- Built Python FastAPI services handling 400 requests per second on PostgreSQL
- Wrote 300 pytest tests and cut CI time from 20 to 6 minutes
"""
TRANSCRIPT = """[#1 0:05 Sam Lee (INTERVIEWER)] Tell me about your API work.
[#2 0:12 Priya Nair (CANDIDATE)] I built FastAPI services on Postgres serving about 400 requests per second.
[#3 1:40 Sam Lee (INTERVIEWER)] And testing?
[#4 1:52 Priya Nair (CANDIDATE)] Around 300 pytest tests, mostly integration."""


@pytest.fixture(scope="module")
def client() -> OpenAI:
    http = TestClient(stub.app)
    return OpenAI(api_key="stub", base_url="http://testserver/v1", http_client=http)


def _parse(client, messages, schema):
    resp = client.chat.completions.parse(model="fake/stub", messages=messages, response_format=schema)
    return resp.choices[0].message.parsed


def test_rank_uses_real_criterion_ids_and_verbatim_evidence(client):
    criteria = [
        {"id": 11, "name": "Python backend", "description": "FastAPI", "must_have": True},
        {"id": 12, "name": "Kubernetes operations", "description": "clusters", "must_have": False},
    ]
    out = _parse(client, rank_v1.build_messages("Backend engineer", criteria, RESUME), RankOut)
    by_id = {c.criterion_id: c for c in out.criteria}
    assert set(by_id) == {11, 12}
    assert by_id[11].score > by_id[12].score
    for c in out.criteria:
        assert all(q in RESUME for q in c.evidence)
        assert c.score < 2 or c.evidence  # the prompt's rule: score >= 2 needs a quote


def test_analysis_cites_only_candidate_segments(client):
    out = _parse(client, analysis_v2.build_messages(RESUME, TRANSCRIPT), InterviewAnalysisOut)
    cited = {i for p in out.strengths + out.weaknesses for i in p.segment_ids} | {m.segment_id for m in out.key_moments}
    assert cited and cited <= {2, 4}


def test_claim_quotes_come_from_resume_not_transcript(client):
    out = _parse(client, claim_check_v2.build_messages(RESUME, TRANSCRIPT), ClaimCheckOut)
    assert out.comparisons
    for c in out.comparisons:
        assert c.resume_quote in RESUME
        assert set(c.segment_ids) <= {2, 4}


def test_resume_profile_takes_name_from_resume_not_prompt(client):
    out = _parse(client, resume_parse_v1.build_messages(RESUME), ResumeProfileOut)
    assert out.basics.full_name == "Priya Nair"


@pytest.mark.parametrize("schema", [ResumeProfileOut, RubricSuggestOut])
def test_other_schemas_validate(client, schema):
    out = _parse(client, [{"role": "user", "content": f"Resume:\n{RESUME}"}], schema)
    assert isinstance(out, schema)


def test_embeddings_float_and_base64_agree_and_track_overlap(client):
    texts = ["python fastapi postgres", "python fastapi postgresql backend", "watercolour painting"]
    vecs = [d.embedding for d in client.embeddings.create(model="fake/embed", input=texts).data]  # SDK asks base64
    raw = TestClient(stub.app).post("/v1/embeddings", json={"input": texts, "encoding_format": "float"}).json()
    assert len(vecs[0]) == stub.DIM
    assert vecs[0] == pytest.approx(raw["data"][0]["embedding"], abs=1e-6)
    dot = lambda a, b: sum(x * y for x, y in zip(a, b))
    assert dot(vecs[0], vecs[1]) > dot(vecs[0], vecs[2])


def test_health():
    assert TestClient(stub.app).get("/healthz").json() == {"status": "ok"}
