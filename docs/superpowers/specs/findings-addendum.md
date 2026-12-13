# Findings addendum (after the v2 design freeze)

Findings from task A1 (walkthrough of ranking → transcript upload → analysis). Each has one owner workstream.

| # | Finding | Sev | Owner | Status |
|---|---|---|---|---|
| F15 | Candidate page header shows score **0** while the resume-fit card below shows 84. | high (trust) | C | open |
| F16 | Candidate tabs (Overview, Resume, Interviews, Analysis, Activity) and the transcript upload input have no accessible name. | med | C | open (with F11) |
| F17 | An uploaded-transcript interview shows notetaker copy ("Add a meeting link to use the notetaker…", "recording notice… has not been sent yet"), which does not apply. | low | C | open |
| F18 | Analysis empty state says it "needs a speaker mapped to the candidate" even when the speaker label equals the candidate's name and analysis runs fine. | low | C | open |
| F19 | Analysis does not start automatically after a transcript upload; the recruiter must click "Run analysis". | med | B | open (auto-run when resume + candidate speaker exist) |

## What worked on the first real run (2026-12-13)
- Rubric suggestion from the JD: 7 sensible criteria, two must-haves, nice-to-haves weighted lowest.
- Saving the rubric auto-queued ranking; 8 resumes scored in ≈ 40 s; order matched the labelled tiers exactly.
- Evidence: every criterion shows verbatim resume quotes with reasoning; "AI suggestion — final decision by your team" shown.
- Transcript upload: speakers and timestamps parsed; analysis caught both planted contradictions; 6/6 claim verdicts correct, each cited to transcript lines; in-app notification on completion.
- Cost: ≈ $0.002 for the whole run (parse, embed, rubric, rank, analysis) on z-ai/glm-5.3-flash via OpenRouter.
