# Findings addendum (after the v2 design freeze)

Findings from task A1 (walkthrough of ranking → transcript upload → analysis). Each has one owner workstream.

| # | Finding | Sev | Owner | Status |
|---|---|---|---|---|
| F15 | Candidate page header shows score **0** while the resume-fit card below shows 84. | high (trust) | C | open |
| F16 | Candidate tabs (Overview, Resume, Interviews, Analysis, Activity) and the transcript upload input have no accessible name. | med | C | open (with F11) |
| F17 | An uploaded-transcript interview shows notetaker copy ("Add a meeting link to use the notetaker…", "recording notice… has not been sent yet"), which does not apply. | low | C | open |
| F18 | Analysis empty state says it "needs a speaker mapped to the candidate" even when the speaker label equals the candidate's name and analysis runs fine. | low | C | open |
| F19 | Analysis does not start automatically after a transcript upload; the recruiter must click "Run analysis". | med | B | open (auto-run when resume + candidate speaker exist); the e2e clicks it and marks the step |
| F20 | A ranked candidate card has no link to the candidate's profile; the recruiter has to go through Candidates and find them by name. | med | C | **fixed** ("View profile" on non-blind cards; e2e uses it) |
| F22 | Blind review masks names on ranking cards and dashboards, but `GET /candidates/{id}` and the Candidates list return the full identity, so a blind reviewer can open the profile and see it. | high (fairness claim) | C | **fixed** (fix/blind-review-identity-leak): list, by-role and detail masked until this user reveals; resume text 403 `identity_hidden`; profile page shows a logged Reveal |
| F21 | axe (wcag2a/aa) on the golden path: `aria-pressed` on the Settings link (critical), account menu and citation chips whose names omit their visible text, match-colour text under 4.5:1. | high (a11y) | A | **fixed** (fix/a11y-axe-findings); e2e now fails on any serious/critical |

F16 note: axe does not flag the candidate tabs or the transcript input (both have names in the DOM). The earlier report came from the Chrome accessibility snapshot reading icon ligature text; confirm with a screen reader before closing.

## What worked on the first real run (2026-12-13)
- Rubric suggestion from the JD: 7 sensible criteria, two must-haves, nice-to-haves weighted lowest.
- Saving the rubric auto-queued ranking; 8 resumes scored in ≈ 40 s; order matched the labelled tiers exactly.
- Evidence: every criterion shows verbatim resume quotes with reasoning; "AI suggestion — final decision by your team" shown.
- Transcript upload: speakers and timestamps parsed; analysis caught both planted contradictions; 6/6 claim verdicts correct, each cited to transcript lines; in-app notification on completion.
- Cost: ≈ $0.002 for the whole run (parse, embed, rubric, rank, analysis) on z-ai/glm-5.3-flash via OpenRouter.
