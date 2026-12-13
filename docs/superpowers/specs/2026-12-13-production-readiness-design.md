# Intervue v1: from "feature-complete" to "a recruiter would pay for it"

Status: **v2, revised after three reviews (scope, design, implementation readiness)** · 2026-12-13 ·
Integration branch: `integration/prod-readiness`

## 1. Intent

Intervue has most of the spec's code (M0–M7, most of M10; 123 endpoints, ~880 backend tests) but until today
had never been used end to end by a person, never run against real services and never been hosted. It is the
project the owner will host and defend in mid-level AI-engineer interviews, and it should be good enough that a
recruiter would talk about it, and possibly pay.

This phase therefore adds almost no features. It makes one hiring loop **work, stay honest, be measured and
be live**:

> sign up → create a role → bring candidates in (PDF/DOCX/ZIP, **CSV**) → ranked shortlist with evidence →
> interview (transcript upload on the hosted demo; Meet bot locally) → cited analysis → summary card →
> compare → decide.

**Success:**
1. A visitor opens the public URL, clicks "Try the demo", and walks the loop on a seeded workspace in under
   5 minutes without help.
2. Every number on screen and in the README (scores, cost, latency, eval metrics) is real and labelled with
   what it was measured on.
3. Two or three outside people (ideally one recruiter) complete the loop unassisted, and their friction is
   logged. *Owner arranges the people; Claude prepares the script.*

## 2. Findings from the hands-on run

Each finding has exactly one owner workstream. The list below is frozen for this plan; findings made after
2026-12-13 go into `docs/superpowers/specs/findings-addendum.md`.

| # | Finding | Sev | Owner | Status |
|---|---|---|---|---|
| F1 | Create role failed ("Failed to fetch"): Next `/api` proxy strips trailing slashes → FastAPI 307 to an internal URL. Tests called the backend directly. | blocker | A | **fixed** `fix/collection-routes-trailing-slash` |
| F2 | Worker restart left a job `running`; feature locked behind 409 for up to 1 h. | blocker | A | **fixed** `fix/stale-job-lock` (+ `-followup`: queued jobs 2 h, running per kind, transcription 4 h, finished jobs never reopened) |
| F3 | Invalid OpenAI key: 3 silent retries, endless spinner, raw provider error. | blocker | A | **partly fixed** `fix/ai-provider-errors` (401/403/404 → readable, non-retryable). Remaining: explicit `LLM_PROVIDER`, `/readyz` AI check, job `error_code` + Retry in UI. |
| F4 | Raw Pydantic messages shown to users. | med | C | open |
| F5 | `POST /auth/register` 10.3 s. Target p95 < 1 s locally. | med | A | open |
| F6 | Fake copy ("Start AI Sourcing") and a skills card that was never saved. | high | C | **fixed** `fix/role-form-honest-copy` |
| F7 | After upload, "0 scored of 0": `schedule_rank` no-ops without a rubric, and rubric suggestions are never saved. | high | B | open (decision §6.3) |
| F8 | Embedding cost recorded as 0 through OpenRouter. | med | A | **fixed** `fix/ai-cost-tracking` |
| F9 | No CSV import. | high | B | open (§6.2) |
| F10 | Empty states without actions; no first-run path. | med | C | open (→ demo workspace, §6.5) |
| F11 | Sidebar nav links have no accessible name. | med | C | open |
| F12 | `/` redirects to login; no public landing page. | high | H | open |
| F13 | Ephemeral JWT keys: every restart/deploy logs everyone out. | med | G | fixed locally in `.env`; deploy must set keys (G checklist) |
| F14 | Resume parse ≈ 8 s each on GLM-flash; one queue for everything. | med | E (measure), G (queues) | open |

The walkthrough of ranking, transcript upload, analysis, summary card, compare and settings is **task A1**,
not done yet; it may add findings to the addendum.

## 3. Goals, non-goals, anti-goals

**Goals:** the success criteria in §1, plus: a browser e2e test (Playwright, stub LLM, axe checks) guards the
golden path in CI so F1-class bugs cannot come back.

**Non-goals:** Zoom bot, Jitsi, Stripe billing, new ATS integrations, mobile, AI interviewer, a column-mapping
UI for CSV (until a real file needs it), Lighthouse score targets.

**Anti-goals:** any claim we cannot show (accuracy %, "bias-free", compliance badges, logos); anything on the
hosted demo that looks working but is unverified; a public demo that a visitor can use to burn the AI budget.

## 4. Constraints

- Hosting: Oracle free VM unavailable → GCP e2-micro (1 GB) for API + worker + Redis, Vercel (Hobby) for the
  frontend, Neon (free) for Postgres, Cloudflare R2 for files, OpenRouter for LLM + embeddings. This deviates
  from SPEC §3.3 ("no Vercel"); SPEC §3.3, M0.6 and §12 get amended in the same PR (SPEC §11 rule 6).
- AI spend: ≈ $5 for development and evals; the public demo has its own hard daily cap (§6.5).
- Owner-only steps: account creation, payment, 2FA, inviting outside testers.
- Git: feature branch per change → `--no-ff` merge into `integration/prod-readiness`; conventional commits;
  no AI attribution.

## 5. Approaches considered

1. **Harden in place, golden path first (chosen).** Every fix is a concrete story: found in a real run → root
   cause → failing test → fix.
2. **Cut scope hard** (delete Teams, calendar, Greenhouse). Rejected: throws away tested code. Instead, one env
   switch hides unverified integrations on the hosted build (§6.6).
3. **New features first.** Rejected: more untested surface on a loop that does not work end to end yet.

## 6. Design decisions

### 6.1 Order and dependencies

```
A0 stub LLM ─► A golden path (A1 walkthrough, blockers, e2e+axe in CI)
                 └─► G-lite thin deploy + demo guardrails ─► E minimal evals ─► B intake ─► C honesty/UX ─► H story
F (Meet bot, local only, time-boxed) runs independently whenever the owner can host a call.
```
Hosting moves early because both blockers so far came from real runtime conditions (proxy, worker restart),
not from code under test. Accessibility is part of A's e2e (axe), not its own workstream.

| WS | Done when |
|---|---|
| A0 | OpenAI-compatible stub service (`services/llm-stub/`) selected via `LLM_BASE_URL`: deterministic 1536-d embeddings, schema-valid outputs per `response_format` whose evidence quotes are copied from the input (so quote verification keeps them), model names `fake/*`. No production code path changes. |
| A | A1 walkthrough done; F3 remainder and F5 fixed; Playwright golden path (register → org → role → upload 3 PDFs → rubric → rank → transcript `.txt` upload → analysis → summary card → compare) runs against `next build && next start` + compose (no transcriber), axe 0 serious/critical; CI job on push to `integration/**` and PRs; one Postgres-backed pytest job in CI. |
| G | Public URL; `/readyz` green including DB and AI-provider check; demo guardrails (§6.5) live; persistent JWT keys; SPEC amended. |
| E | `backend/tests/evals/` + `pytest -m eval`; `docs/EVALS.md` with numbers and a baseline (§6.7). |
| B | CSV import (§6.2) and rubric drafting (§6.3). |
| C | F4, F10, F11 fixed; banned-string check in CI (§6.6). |
| H | Landing page with "Try the demo"; README rewrite (live link, architecture, numbers, trade-offs, known limits); 3–5 min demo video including the Meet bot. |
| F | Bot joins a real Meet hosted by the owner from the local stack; transcript → analysis. Time-boxed to one session of fixes; the outcome (works / blocked by Google) goes in the README either way. |

### 6.2 CSV import (B)
- **Scope:** fixed header template, auto-mapped by header name: `name, email` (required), `phone`,
  `linkedin_url`, `resume_url` (optional). Max 500 rows (same cap as file intake). A template download link
  sits next to the drop zone. No mapping UI.
- **Entry point:** the role's Ranking drop zone only (accepts `.csv` with PDFs/ZIP). A candidate needs a role
  (`Candidate.role_id`, `IntakeBatch.role_id` are required), so there is no role-less import.
- **Flow:** the browser parses the file for an instant preview (row count, first rows, inline errors) → one
  request uploads the file → the server re-parses authoritatively (UTF-8 with BOM, then cp1252 fallback) and
  creates an `intake_batch` → existing progress UI.
- **Per row (reuses Greenhouse import logic, extracted):** the Greenhouse service already does dedupe by email,
  SSRF-checked download, magic-byte check, storage and parse enqueueing. Extract that into
  `candidate_import.import_candidate(role, fields, resume_source)` used by both Greenhouse and CSV.
- **Existing candidates:** matched by email within the org. CSV fields never overwrite existing values; a new
  `resume_url` attaches the resume only if the candidate has none. (The PDF/ZIP drop keeps today's "newer resume
  replaces" behaviour; that is a deliberate difference: a file the recruiter drops is newer by definition, a
  link in a spreadsheet may be stale.)
- **New fields:** `candidates.linkedin_url` (migration); `source="csv"`.
- **Downloads:** new `core/safe_fetch.py`: https only, re-validate every redirect hop (max 3), connect to the
  validated IP, connect/read timeouts, streamed 10 MB cap, magic bytes via `detect_ext`. Google Drive and Dropbox
  share links are rewritten to their direct-download form; anything that returns HTML is reported per row as
  "link not downloadable" (code `unsupported_link`).
- **Row errors:** new table `intake_rows(batch_id, row_no, status, error_code, candidate_id)`; progress and the
  inline error list come from it (the 100-entry `IntakeBatch.errors` cap stays for file intake).

### 6.3 Rubric drafting (B, fixes F7)
Decision: **draft + one-click accept, not auto-save.** A rubric decides how every candidate is scored; the
product's stance is "AI suggests, humans decide", and silently saving an AI rubric would undercut it.
- Creating a role with a job description starts the suggestion automatically.
- The Ranking tab with no rubric shows the draft criteria with **"Use this rubric and rank"** (one click saves
  and triggers the existing debounced rank) and "Edit first".
- A role with no JD shows "Add a job description or criteria to rank".

### 6.4 Errors (A for jobs, C for forms)
- **Jobs:** add `jobs.error_code`. One classifier in `worker/base.py` maps exceptions to codes
  (`ai_provider_error`, `ai_rate_limited`, `ai_bad_output`, `fetch_failed`, `interrupted`, `budget_exceeded`).
  Raw text stays in `ai_runs.error` and the logs. The UI picks text by code and offers Retry except for
  `ai_provider_error` and `budget_exceeded`.
- **Forms:** add Pydantic `type` to each 422 item. `frontend/lib/errors.ts` exports `humanizeError(err)`:
  `DomainError` details are shown as-is (they are already plain English); only `validation_error` types on
  golden-path forms, `http_*` and network failures are mapped. Existing per-feature maps stay and are re-exported.

### 6.5 Demo mode and spend control (G)
- **Access:** the hosted build sets `PUBLIC_SIGNUP=invite`; sign-up needs an invite code (env list). The landing
  page "Try the demo" logs the visitor into a shared **read-mostly demo org** (seeded synthetic data, every AI
  result precomputed and cached, so browsing costs $0). Write actions in the demo org that would call the LLM
  are allowed but capped by the budget below.
- **Budget:** the gateway refuses a call when the org's spend today (from `ai_runs.cost_usd`) exceeds
  `AI_DAILY_BUDGET_USD` (demo org: $0.50; default orgs: $2), raising `budget_exceeded`. A global ceiling
  `AI_GLOBAL_DAILY_BUDGET_USD` backs it up. F8 is a prerequisite (done).
- **Reset:** a nightly beat task restores the demo org from the seed.
- **One seeding mechanism** (`python -m app.scripts.seed_demo`), used locally, in e2e and on the host.

### 6.6 Hosted build specifics (G)
- Compose: rename `docker-compose.oracle.yml` → `docker-compose.vm.yml` (host-neutral) with env-tunable worker
  concurrency (1 on e2-micro), beat inside the worker (`-B`), `--max-memory-per-child`, a 2 GB swap file
  (documented step), per-container memory limits **measured**, not guessed. `render.yaml`,
  `docker-compose.prod.yml` and `infra/aws/` are marked "unsupported, never deployed" in their headers (kept as
  reference, not deleted).
- Queues: `interactive` (analysis, rubric, rank, notifications) and `bulk` (resume parse, CSV rows). One worker
  consumes `interactive,bulk` with interactive first; bulk fan-out is throttled so interactive work never waits
  behind a 500-file import.
- Neon: beat tasks for unconfigured features (calendar, Greenhouse, bots) are not scheduled; frequent ticks move
  from 30 s to 5 min, so Neon can scale to zero between real traffic. CU-hour estimate goes in DEPLOYMENT.md.
- Interview on the hosted demo: **transcript upload only** (`.txt/.vtt/.srt/.docx`) plus the pre-seeded
  interviews. Audio upload and the bot are hidden there (`HOSTED_FEATURES=core`); they run on the local stack
  and appear in the demo video.
- `HIDE_UNVERIFIED_INTEGRATIONS=true` hides Teams, calendar and Greenhouse on the hosted build. The README lists
  them as "built and unit-tested, not verified against the real service".
- Large uploads (ZIP) go browser → R2 via presigned PUT, bypassing Vercel's proxy body limit.
- Vercel Hobby is non-commercial: fine for a portfolio demo; noted as the first thing to change if anyone pays.
- **Banned strings** (CI grep over `frontend/app` and `frontend/components`, excluding `app/dev/**`):
  `sourcing`, `Start AI Sourcing`, `bias-free`, `guarantee`, `accurate` (as a claim), `compliant`.

### 6.7 Evals (E)
- Fixtures: `backend/tests/evals/fixtures/` with the 8 synthetic resumes (expanded to ≥ 20) and ≥ 6 synthetic
  transcripts, each with a YAML label file (expected relevance tier per role; expected claim verdicts).
- Metrics, each against a baseline:
  - **Ranking:** NDCG@5 and tier agreement vs labels; baseline = embedding similarity only.
  - **Evidence:** % of returned quotes that verify verbatim; % of scores capped for missing evidence.
  - **Claim checks:** accuracy vs labelled verdicts; % downgraded to *unclear*.
  - **Cost and latency:** $ and p50/p95 per candidate per stage, from `ai_runs`.
- Budget ≤ $1 per full eval run. Results in `docs/EVALS.md`, labelled "synthetic data, model X, date".

## 7. Left to the builder
Exact copy; component choices within the M3 library; demo seed content (synthetic only); eval thresholds after
the first baseline.

## 8. Risks
- Google may block guest join from automated browsers → recorded honestly; the demo uses transcript upload.
- 1 GB memory → measure first; fall back to a second free host for the worker if needed.
- Cheap model quality (GLM flash) → evals decide; `MODEL_*` per purpose can override `OPENROUTER_MODEL`.

## 9. Review decisions (what was adopted, what was not)
Adopted: spend control and invite gating; hosted interview path = transcript upload; evals before publishing
numbers; hosting moved earlier; reuse the Greenhouse import and `docker-compose.oracle.yml`; slimmer CSV; F3 as
explicit config + fail fast, not runtime key probing; two queues; finished-job guard; `error_code` on jobs; stub
LLM as a separate OpenAI-compatible service; e2e against a production Next build; findings frozen with owners.
Not adopted: deleting the never-deployed deploy targets (kept, marked unsupported, as reference); dropping the
landing page in favour of only a checklist (the landing page *is* the single first-run path; the checklist is
dropped instead).
