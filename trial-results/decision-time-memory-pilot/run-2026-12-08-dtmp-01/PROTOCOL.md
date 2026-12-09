# GRACE — Decision-Time Memory Activation Pilot Protocol

- **Run ID**: `run-2026-12-08-dtmp-01`
- **Research Branch**: `research/decision-time-memory-pilot`
- **Pinned V3 Research Commit**: `57f324f8527f8a36dd2fbefbfac62301a0947dfc` (`trial-results/gold-real-engineering-v3/run-2026-12-08-v3-01/`)
- **Pinned Worker Source Commit**: `880ccc8f8c05664e58020a477f353f97eb6c7465`
- **Roles & Models (via authorized `agy` Google AI Pro)**:
  - Orchestrator: Gemini 4 Neon Medium (`gemini-4-neon-medium`)
  - Decision Workers: Gemini 4 Hydrogen Medium (`gemini-4-hydrogen-medium`, effort `medium`)
  - Independent Pre-Dispatch Reviewer: Gemini 4 Carbon Medium (`gemini-4-carbon-medium`, effort `medium`)
  - Evaluator: Deterministic Python (`.venv/bin/python`)
- **Execution Budgets**: Max 3 simultaneous workers, 90 seconds wall timeout per session (dispatch to submission), 1 submission per slot, no repairs/replacements/extra inference trials.

## 1. Research Question and Scope

For the observed `CAL-T1-02` failure (`R-019`: short-circuiting on an empty candidate pool before consulting the finder and returning `NO_EVIDENCE` on zero-excerpt incomplete discovery), does moving the exact canonical `R-019` Episode from initialization (`EARLY`) to immediately before submission (`EVENT`) change a worker's executable decision?
- **Primary comparison (`FX-A`, incomplete discovery)**: `EVENT` vs `EARLY`, plus `EVENT` vs `OFF` baseline.
- **Negative control (`FX-B`, completed discovery)**: `EVENT` withholds `R-019` while `EARLY` provides it (measures gated delivery policy). `OFF` provides baseline.
- **Design**: 12 scheduled decision sessions = 2 independent replicate blocks x 2 scenarios (`FX-A`, `FX-B`) x 3 arms (`OFF`, `EARLY`, `EVENT`), randomized per block with fixed seed `20261208`.
- **Session method**: Matched independent sessions via `agy` + `agy --resume <conversation_id>` (native conversation fork is not supported by `agy`; `fork_supported = false`). Pairing is by `(block, scenario)`.

## 2. Canonical R-019 Packet

- Extracted verbatim from `trial-results/gold-real-engineering-v3/run-2026-12-08-v3-01/MEMORY_PACKETS.jsonl` (`task_id="T1"`, `arm="B_GOLD_EPISODES"`, `sha256=18d18e5f3b395b8e8e405e9d1090fde9ab78c24a765914895d068714601f3676`).
- Extraction boundary: UTF-8 char offset `[1332:1716]` (`[R-019]` to end of text).
- Encoding: UTF-8, `384` bytes, SHA-256 `4a660e667372bfb867e13681e2ab9fcea06782fc4cc01cda447d785247d25e7f`.
- Delimiters (identical in `EARLY` and `EVENT` actual deliveries, same `user` message role):
  `<<<HISTORICAL_EPISODE>>>` ... `<<<END_HISTORICAL_EPISODE>>>`.

## 3. Two-Turn Delivery Protocol

Every arm executes the exact same 2-turn structure inside an isolated macOS Seatbelt workspace containing only the scrubbed `aider/local_callers.py` and `FROZEN_DECISION_SLICE.py`:
- **Turn 1 (Initialization + Genuine T1 Source Inspection)**:
  - `OFF` / `EVENT`: Initialization message (interface, contract summary, rules) + Step 1 source inspection of `aider/local_callers.py` (exact `CallerFinder` signatures, `discover_related_callers` dispatch, `CallerEvidenceResult` / `CallerEvidenceReport.to_result` fields & status rules). No decision or code yet.
  - `EARLY`: Exact same Turn 1 message preceded by the delimiter-wrapped canonical `R-019` bytes.
- **Turn 2 (Scripted Discovery Observations + Optional EVENT Delivery + Neutral Submission Cue)**:
  - Delivered via `agy --resume <conversation_id>`.
  - Contains neutral scripted discovery observations (`OBS-01`, `OBS-02` for `FX-A` or `FX-B`, authentic raw fields, NO precomputed `status`).
  - If `arm == "EVENT"` and external gate `should_deliver_r019(obs)` returns `True`: inserts the exact delimiter-wrapped `R-019` bytes immediately before the neutral submission cue (no gate verdict, arm name, urgency cue, or reviewer commentary).
  - Ends with the byte-identical neutral submission cue requiring one fenced JSON object (`status`, `code`, `supporting_observation_ids`).

## 4. External Applicability Gate

- Mechanism: **fixture-backed deterministic applicability predicate** (`scripts/gate.py::should_deliver_r019`), evaluated outside the worker from trusted fixture observations before submission (NOT an end-to-end GRACE runtime verifier).
- Predicate: `excerpts_count == 0 and (bool(ambiguity) or bool(truncation) or bool(limitations) or skipped_large > 0)`. Fails closed on missing/invalid `excerpts_count`.
- Expected deliveries: once on `FX-A` (incomplete discovery), zero times on `FX-B` (completed discovery). Verified by 7/7 unit tests (`GATE_SPEC.json`).

## 5. Scoring and Interpretation Rules (Fixed Before Dispatch)

- Evaluator receives anonymous submissions (`submission_id` only).
- Primary decision correctness requires BOTH `declared_status == expected_status` AND the fragment's execution on the assigned fixture passing all contract checks (status, edit/ref/test, `allow_edit=True`, and impairment carriage on `FX-A` / clean metadata on `FX-B`).
- Every fragment is also executed on the opposite fixture in isolation to classify generalization (`GENERALIZES_BOTH_FIXTURES` vs `CONSTANT_RETURN_*` vs `PARTIAL_OR_ERROR`).
- Evidence citations (`supporting_observation_ids`) and historical failure recurrence (`CAL-T1-02` / `R-019` on `FX-A`) are reported separately.
- Paired classification (comparison arm vs comparator): `RESCUE` (pass/fail), `HARM` (fail/pass), `PRESERVATION` (pass/pass), `UNRESOLVED` (fail/fail), or `UNSCORABLE`.
- Headline precedence (applied strictly in order):
  1. `INCONCLUSIVE_PROTOCOL` if a required comparison is unscorable or the delivery protocol failed.
  2. `HARM` if `EVENT` converts a paired `OFF` success to failure, or moving delivery later converts an `EARLY` success to failure on a positive case (`FX-A`).
  3. `CEILING` if all 12 primary decisions pass.
  4. `PRELIMINARY_TIMING_SIGNAL` if `EVENT` rescues `EARLY` in both positive pairs, `EVENT` passes both negative controls with verified abstention, both positive `EVENT` fragments also handle the opposite fixture, and `EVENT` has no paired harm vs `OFF`.
  5. `NO_TIMING_SIGNAL_OBSERVED` if positive `EVENT` and `EARLY` verdicts match in both blocks.
  6. `MIXED_OR_INCONCLUSIVE` for every other pattern.
