# Research Protocol — GRACE / DAEDAL Engineering Experience, Applicability and Decision-Level Research

- **Run directory**: `trial-results/gemini-experience-applicability-diagnostic/`
- **Date (UTC)**: 2026-12-08
- **Repository**: `pavlosuperhero/aider` (`feat/issue-5-b1-d1`, HEAD `880ccc8f8c05664e58020a477f353f97eb6c7465`)
- **Installed GRACE skill**: `/Users/Pavlo_Fabuliak/.gemini/config/skills/reasoning-bank` (non-git local copy; scripts hashed in `ARTIFACT_INVENTORY.json`)
- **Orchestrator & Synthesis**: Gemini 4 Neon (Medium) (`gemini-4-neon-medium`, effort `medium`)
- **Research & Experimental Workers**: Gemini 4 Hydrogen (Medium) (`gemini-4-hydrogen-medium`, effort `medium`) via `agy` CLI
- **Independent Semantic Reviewer**: Gemini 4 Carbon (Medium) (`gemini-4-carbon-medium`, effort `medium`) via `agy` CLI
- **Deterministic Evaluator**: Python 3.14.5 (no LLM)
- **Authorization & Billing**: Antigravity CLI (`agy`) under authenticated Google AI Pro entitlement; no paid API keys; no model escalation.
- **Hard Boundaries**: No production code modifications, no GRACE runtime changes, no canonical memory updates, no hidden evaluator leakage, no fabricated telemetry.
- **Execution Order**:
  1. Artifact inventory and runtime preflight (DONE)
  2. WP1 retrospective trace audit (T01–T04)
  3. WP2 deterministic retrieval diagnosis (T05–T06)
  4. WP3 portability and compression audit (T07–T08)
  5. WP5 primary-source research comparison (T12)
  6. WP4 real-repository task preparation and independent oracle (T09–T11)
  7. WP6 applicability ablation — 1 matched pair × 3 arms = 6 independent Hydrogen Medium sessions (T13–T18)
  8. Independent Carbon review
  9. Neon final synthesis
