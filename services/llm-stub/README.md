# llm-stub

A deterministic, OpenAI-compatible stand-in for the LLM gateway, used by end-to-end tests and CI.
No key, no network, no cost, and the same input always gives the same output.

- `POST /v1/chat/completions`: picks a builder by the `response_format` schema name (`RankOut`,
  `InterviewAnalysisOut`, ...) and returns a schema-valid object. Evidence comes from the prompt itself
  (resume lines, `criterion_id=N`, `[#N ... (CANDIDATE)]` segments), so Intervue's verbatim-quote and
  segment checks keep it, as they would with a real model.
- `POST /v1/embeddings`: 1536-d hashed bag-of-words, so similarity still follows word overlap.

Run the stack against it:

    docker compose -f docker-compose.yml -f docker-compose.e2e.yml up -d --build

Contract test (from `backend/`, real OpenAI SDK + real prompts and schemas):

    .venv/Scripts/python -m pytest ../services/llm-stub/test_stub.py
