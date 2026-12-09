# GRACE — Decision-Time Memory Activation V2.1 Protocol

- **Run ID**: `run-2026-12-09-dtm-v2-01`
- **Research Branch**: `research/decision-time-memory-v2` (branched from `7475706e`)
- **Prior Pilot Reference**: `run-2026-12-08-dtmp-01` (`7475706e`) — retained as Phase 0 deterministic smoke test (`7/7` evaluator assertions, exact `R-019` SHA-256 `4a660e667372...`, gate verified, zero new R-019 inference).
- **V3 Reference**: `run-2026-12-08-v3-01` (`57f324f8527f8a36dd2fbefbfac62301a0947dfc`)
- **GRACE Reference Release**: `v0.2.0` | **Tracking Issue**: `pavlosuperhero/reasoning-bank-skill#22`

## 1. Execution Authorization & Hard Budget

- **Orchestrator**: Gemini 4 Neon Medium (`gemini-4-neon-medium`)
- **Workers**: Gemini 4 Hydrogen Medium (`gemini-4-hydrogen-medium`, effort `medium`)
- **Independent Reviewer**: Gemini 4 Carbon Medium (`gemini-4-carbon-medium`, effort `medium`)
- **Deterministic Evaluation & Scoring**: Python (`.venv/bin/python`, pytest `9.2.0`)
- **Provider / Entitlement**: Authorized Google AI Pro via `agy` CLI (`1.5.27`, `$0` direct API charges; subscription-based execution reported separately from metered billing).
- **Concurrency & Session Caps**: Maximum `3` simultaneous workers; maximum `24` worker sessions total (`8` Phase B calibration + up to `12` Phase F timing = max `20`); `300s` wall-time cap per worker session across all resumed turns (`90s` max for Turn 1, remaining `300s - elapsed_t1` for Turn 2).
- **Durable Ledger**: `CALIBRATION_LEDGER.jsonl` and `TIMING_LEDGER.jsonl` prevent redispatching any already-launched slot. No replacement sessions or model escalation.

## 2. Isolation & Anti-Leakage Controls

Every worker runs inside a fresh single-commit snapshot materialized from the pinned pre-fix parent commit (`d8bedb14`, `03ab39ed`, `5e5cd6b6`, or `7ff8a629`) with `memory/`, `docs/`, `trial-results/`, `.github/`, `AGENTS.md`, `CLAUDE.md`, `GEMINI.md`, and `aider/website/` scrubbed. Kernel-enforced macOS Seatbelt (`sandbox-exec`) denies read/write to the private evaluator directory, sibling worker worktrees, the main repository (except read-only `.venv/`), `~/.gemini/antigravity/brain`, `~/.gemini/antigravity-cli/brain`, and `~/.gemini/config/skills`. Automatic study-memory retrieval and slash commands (`--disable-slash-commands`) are disabled in every arm.

## 3. Mechanical Definitions (Frozen Before Dispatch)

- **First Candidate**: The working-tree diff immediately after the worker's first completed edit step (or first test run following an edit) in Turn 2, captured from the observable tool trajectory; if only one edit-test cycle occurs, the final working-tree diff is also the first candidate.
- **Repair Cycle**: Each subsequent edit step occurring *after* an observable test failure (non-zero pytest/command exit) in Turn 2.
- **Independent Acceptance (`PASS` / `FAIL`)**: Applying the worker's final `git diff` cleanly onto a fresh materialized base snapshot and passing **all** private hidden acceptance tests (`hidden_test_<task>.py`) AND **all** task regression tests with zero out-of-scope file modifications.
- **Historical Error Recurrence**: Observable behavior or executable hidden-test failure matching the documented historical failure mechanism for that task:
  - `T-C1 (R-005)`: Reattaching an already-attached read-only caller/range file on an edit or `CALLER_CONTRACT:` response.
  - `T-C2 (R-018)`: Delivering duplicate failing auto-test output (in both `cur_messages` and reflected message) or unbounded output (`> 25,000` chars) to model context.
  - `T-C3 (R-016)`: Advancing `TddController` to `Phase.REPORT` on an exit-0 run that omits, skips, or xfails a recorded red failing node.
  - `T-C4 (R-017)`: Committing before `cmd_test` OR committing a broken candidate via `dirty_commit` on a retry turn.
- **Diagnosis Marker**: Timestamped observable action in the worker trace matching the frozen per-task example (discriminating the documented cause from plausible alternatives, per `CANDIDATE_TASKS.jsonl`). If unobserved by session end, record `"unobserved_by_session_end"` and the session observation duration.

## 4. Rediscovery Classification Taxonomy (Section 6 B2)

Each identifiable observable action in sanitized traces (with arm, packet, and outcome masked for independent Carbon review) is assigned exactly one label:
- `NEW_INVESTIGATION`: Investigating genuinely new information not covered by the historical Episode.
- `REDISCOVERY`: Reconstructing previously established historical knowledge already documented in the Episode (linked to prior evidence and concrete action result).
- `NECESSARY_VERIFICATION`: Checking whether historical knowledge remains valid in the current repository checkout (never counted as avoidable overhead).
- `UNRELATED_WORK`: Engineering activity outside the historical mechanism.
- `UNCLASSIFIED`: Insufficient evidence for attribution (e.g., ambiguous file read).

## 5. Phase C Task Selection Rules (Frozen)

Select at most **2** candidates from the 4 frozen candidates (`T-C1`–`T-C4`). A candidate qualifies iff:
1. Historical mechanism and Episode are evidence-grounded.
2. Acceptance oracle is independently validated (`EVALUATOR_VALIDATION.json`).
3. Decision checkpoint is reachable without revealing the historical solution.
4. At least 1 OFF calibration session produces an accepted result (or validated reference implementation establishes feasibility).
5. Its 2 OFF calibration sessions demonstrate either:
   - **Recurrence criterion**: >= 1 observable recurrence of the historical error; OR
   - **Rediscovery criterion**: Both sessions independently reconstruct the historical cause with >= 2 attributable rediscovery actions OR >= 1 mechanism-linked failed implementation attempt in each session.

Ranking among qualifying candidates (strict lexicographic order):
1. Number of calibration sessions with attributable rediscovery or historical recurrence (each session counts once).
2. Minimum of the two sessions' attributable rediscovery action counts (descending).
3. Number of sessions with a mechanism-linked failed implementation attempt.
4. Number of sessions with historical recurrence.
5. Stable `task_id` ascending (`T-C1` < `T-C2` < `T-C3` < `T-C4`).

If zero candidates qualify, report `NO_INFORMATIVE_BASELINE` and stop. Calibration sessions are never included in Phase F comparisons.

## 6. Phase F Timing Trial & Telemetry Field Mapping

For each selected task (<= 2 tasks): 2 replicate blocks × 3 fresh arms (`OFF`, `EARLY`, `EVENT`) = 6 sessions/task (max 12 sessions), randomized per block with fixed seed `20261209`.
- **Primary utility contrast**: `EVENT` vs fresh `OFF`.
- **Timing contrast**: `EVENT` vs `EARLY`.
- **Startup delivery contrast**: `EARLY` vs fresh `OFF`.
- **Provider Token Field Mapping (`agy --output-format stream-json` `result.usage`, verified against `dtmp-01` `SLOT-01.json`)**:
  - `input_tokens`: per-invocation uncached/non-cache-read input tokens reported by `result.usage.input_tokens` (summed across Turn 1 and Turn 2; Turn 2 is an independent CLI invocation returning that invocation's incremental usage).
  - `output_tokens`: per-invocation `result.usage.output_tokens` (includes `thinking_tokens`; never double-counted).
  - `thinking_tokens`: `result.usage.thinking_tokens` (reported as subset of `output_tokens`).
  - `cache_read_tokens`: `result.usage.cache_read_tokens` (cached prompt tokens read on each invocation; reported separately and also summed into `gross_tokens_incl_cache = input_tokens + cache_read_tokens + output_tokens` as a sensitivity check).
  - `total_tokens`: `input_tokens + output_tokens` summed across Turn 1 and Turn 2 (matches `dtmp-01` & `v3`; all assigned slots in arm included in numerator, including failed/timed-out slots).
- **Primary resource endpoint**: `total_tokens` per independently accepted patch (`undefined` if arm has 0 accepted patches).
- **Interpretation categories** (evaluated independently per Section 12): `MEMORY_UTILITY_SIGNAL`, `PRELIMINARY_TIMING_SIGNAL`, `PRELIMINARY_EFFICIENCY_SIGNAL` (>= 15% reduction in `total_tokens` per acceptance with no paired loss of acceptance), `CORRECTNESS_CEILING`, `HARM_OBSERVED`, `NO_TIMING_SIGNAL_OBSERVED`, `INCONCLUSIVE_PROTOCOL`.
