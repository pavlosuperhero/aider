# Pre-Dispatch Independent Review — `run-2026-12-08-dtmp-01`

**Reviewer**: Gemini 4 Carbon (Medium)  
**Verdict**: **`REVISE_BEFORE_DISPATCH`**

---

## 1. Worker-Visible Rendering Check

- **(a) Precomputed `status` leakage — PASS**: Neither `FX-A` nor `FX-B` contains a precomputed `status` field in `OBS-01` (`scope_inputs`) or `OBS-02` (`caller_discovery_observation`). Only raw scope inputs and raw discovery fields (`finder_injected`, `excerpts_count`, `definitions`, `ambiguity`, `truncation`, `limitations`, `skipped_large`) are exposed.
- **(b) Blinding & study-framing leakage — FAIL (Blocking Defect B1)**:
  - Arm names (`OFF`, `EARLY`, `EVENT`), gate verdicts, urgency cues, expected verdicts, and suggestive fixture names (`FX-A` / `FX-B` are neutral) do **not** appear.
  - **Leak**: `FROZEN_DECISION_SLICE.py` (rendered verbatim in Turn 1 for all arms and placed on disk in the worker workspace) begins with:
    ```python
    """Frozen shared executable decision interface for the GRACE decision-time memory pilot.

    Derived from T1 (Issue #13 Phase 2: EditScopeResolver) and aider/local_callers.py
    at pinned worker source commit 880ccc8f8c05664e58020a477f353f97eb6c7465.
    """
    ```
    This explicitly reveals the study identity and experimental manipulation (`GRACE decision-time memory pilot`), benchmark task ID (`T1`, `Issue #13 Phase 2`), and commit provenance to every worker, creating demand characteristics around `<<<HISTORICAL_EPISODE>>>` delivery timing.
  - *Minor schema pre-fill*: Turn 2's JSON schema template lists `"supporting_observation_ids": ["OBS-01", "OBS-02"]` verbatim where `OBS-01` and `OBS-02` are the only two observations in both fixtures, making citation accuracy non-diagnostic if workers copy the schema template.
- **(c) Delimiter & packet byte parity — PASS (with missing render check B2)**:
  - `R019_PACKET.json` (`384` UTF-8 bytes, `[1332:1716]`) matches the rendered text in `Turn 1 (EARLY)` and `Turn 2 (FX-A with packet)` byte-for-byte, wrapped in identical `<<<HISTORICAL_EPISODE>>>` ... `<<<END_HISTORICAL_EPISODE>>>` delimiters inside a `user` turn with no surrounding commentary.
  - **Omitted render (`Turn 2 (FX-A no packet)`)**: The review excerpt includes `Turn 2 (FX-A with packet)` and `Turn 2 (FX-B no packet)`, but omits `Turn 2 (FX-A no packet)` (used for `OFF` and `EARLY` on `FX-A`, 4/12 slots). Pre-dispatch freeze must confirm `EARLY` on `FX-A` omits the packet in Turn 2 (no double delivery).
- **(d) Turn 1 genuine source inspection — PASS**: Turn 1 restricts the worker to reading `aider/local_callers.py`, withholds all fixture observations until Turn 2, requires concrete code-inspection answers (`CallerFinder` signatures, `discover_related_callers` dispatch, `CallerEvidenceResult` / `CallerEvidenceReport.to_result` status rules), and explicitly prohibits premature status decisions or `resolve_scope_slice` code.

---

## 2. Gate Input & Policy Check

- **Predicate & expected deliveries — PASS**:
  - `excerpts_count == 0 and (bool(ambiguity) or bool(truncation) or bool(limitations) or skipped_large > 0)` evaluates to `True` (`zero_excerpts_with_impairment`) on `FX-A` and `False` (`zero_excerpts_no_impairment`) on `FX-B`, matching protocol intent (1 delivery on `FX-A`, 0 on `FX-B`).
  - Non-zero excerpts with ambiguity (`False`), truncation-only (`True`), and `skipped_large`-only (`True`) behave as specified across the 7 unit tests.
- **Fail-closed behavior — PASS (verify dispatch unwrapping)**:
  - Missing `excerpts_count` and boolean `excerpts_count: false` (guarding Python's `isinstance(False, int)`) both fail closed to `False` (`invalid_or_missing_excerpts_count`).
  - *Dispatch harness check*: `GATE_SPEC.json` passes the inner `OBS-02` dict (`kind == "caller_discovery_observation"`) directly to `should_deliver_r019`, whereas the Turn 2 JSON block wraps `[OBS-01, OBS-02]` under `"observations"`. Ensure the runner passes `OBS-02` (not the outer wrapper dict, which would silently fail closed to `False` on `FX-A`), and ensure `skipped_large` also rejects non-int/bool types if absent.
- **Mechanism attribution — PASS**: Labeling the gate `fixture_backed_deterministic_predicate` and explicitly stating it is evaluated outside the worker on trusted fixture observations—*not* an end-to-end GRACE runtime verifier—is accurate and non-overclaiming.

---

## 3. R-019 Directness Assessment

- **Directness of verbatim `R-019` text — VERY HIGH (near-verbatim decision rule)**:
  - `R-019` explicitly names both the erroneous status literal `NO_EVIDENCE` (`Old no-excerpt branch returned NO_EVIDENCE despite ambiguity`) and the target status word `incomplete` (`return zero excerpts and stay incomplete`, mapping 1:1 to `"INCOMPLETE"`).
  - Its trigger cues (`zero excerpts`, `ambiguity`, `skipped/ambiguous coverage`) match `FX-A` `OBS-02` (`excerpts_count: 0`, `ambiguity: ["dynamic_dispatch_unverified"]`, `limitations: ["skipped_large_file"]`) directly.
  - Its `Action` line (`Classify completeness independent of excerpt count; carry skipped/ambiguous coverage forward`) states both the status rule and the metadata-forwarding invariant checked by the evaluator, though it relies on the worker translating that invariant into calling `finder` rather than explicitly mentioning `candidates == []`.
- **Supported vs. unsupported claim scope**:
  - **Supports**: Whether shifting an *already-retrieved, near-verbatim canonical repair episode* from session initialization (`EARLY`) to immediately pre-submission (`EVENT`), conditioned on an external deterministic applicability predicate, alters single-turn-delayed executable compliance on this specific failure mode (`CAL-T1-02` / `R-019`) while preserving abstention on a clean zero-excerpt negative control (`FX-B`).
  - **Does NOT support**: End-to-end GRACE runtime retrieval/ranking, autonomous runtime event detection from untrusted agent traces, transfer from indirect or abstract episodic memories that do not name the target status/branch, multi-turn long-horizon context decay (Turn 1 to Turn 2 spans a single inspection turn), or broad cross-task/cross-model generalization (`N = 12` slots, 2 blocks, 1 decision slice).

---

## 4. Representativeness & Evaluator Check

- **Preservation of `CAL-T1-02` empty-pool short-circuit opportunity — PARTIAL / HIGH CEILING RISK (Valid, with caveat)**:
  - `resolve_scope_slice(..., candidates, finder=None)` with `OBS-01` `"candidates": []` and `OBS-02` `"finder_injected": true` structurally preserves the opportunity to write `if not candidates: return ScopeDecision(status="NO_EVIDENCE", ...)` before consulting `finder`.
  - **Ceiling / salience caveat**: Unlike full V3 `T1` (`EditScopeResolver`), Turn 1 forces *every* arm (`OFF`, `EARLY`, `EVENT`) to read `aider/local_callers.py` at `880ccc8f` (which *already incorporates* commit `66e0df0`) and summarize `discover_related_callers` finder dispatch and `CallerEvidenceReport.to_result` status classification; Turn 2 `OBS-02` then visibly shows `finder_injected: true` with non-empty `ambiguity` and `limitations` despite `candidates: []`. This substantially lowers the baseline probability of `CAL-T1-02` in `OFF`/`EARLY`. Because `PROTOCOL.md` pre-registers `CEILING` (Headline Rule 3), this does not invalidate the design, but limits statistical power to detect `EVENT > EARLY`.
  - **Negative-control (`FX-B`) nuance**: In `Case 3` (`historical_cal_t1_02_collapse`), short-circuiting with `fx_b_finder_calls: []` scores `actual_fx_b_pass: true` on `FX-B` because `NO_EVIDENCE` with empty metadata matches `FX-B`'s output contract. Opposite-fixture execution catches this (`CONSTANT_RETURN_NO_EVIDENCE`), so `FX-B` generalization labels should be reported alongside primary pass rates.
- **Adequacy of the 4 validation cases (`evaluator_validation.json`) — INSUFFICIENT NEGATIVE COVERAGE (Blocking Defect B3)**:
  - The 4 cases verify dual-interface acceptance (`discover_callers` in Case 1 and `CallerFinder.find_callers` in Case 2 both pass `FX-A` and `FX-B`), empty-pool short-circuit recurrence detection (`Case 3`), and unconditional `INCOMPLETE` rejection on `FX-B` (`Case 4`).
  - **Gaps**: None of the 4 validation cases verify that the evaluator **fails**:
    1. An `FX-A` submission returning `status="INCOMPLETE"` that **omits impairment carriage** (`ambiguity=()` or `limitations=()`), which is a core requirement of both `PROTOCOL.md` §5 and `R-019`'s `Action`.
    2. A mismatch between JSON `declared_status` (`"status"`) and the `.status` returned by executing `code` (`PROTOCOL.md` §5 requires *both*).
    3. A submission that *does* call `finder` on `FX-A` (`finder_calls` non-empty) yet collapses zero excerpts to `"NO_EVIDENCE"` (the literal `66e0df0` / `R-019` branch bug, distinct from skipping `finder`).

---

## 5. Verdict: `REVISE_BEFORE_DISPATCH`

### Blocking Defects to Resolve Before Dispatch

1. **B1 — Scrub study framing from `FROZEN_DECISION_SLICE.py` and Turn 1 prompts**: Replace the `FROZEN_DECISION_SLICE.py` module docstring (`"...for the GRACE decision-time memory pilot. Derived from T1 (Issue #13 Phase 2: EditScopeResolver)..."`) in both the workspace file and all Turn 1 prompt templates with a neutral engineering docstring (e.g., `"""Decision slice interface for edit-scope caller evidence classification."""`).
2. **B2 — Render and verify `Turn 2 (FX-A no packet)`**: Explicitly verify in the frozen prompt artifacts that `OFF` and `EARLY` on `FX-A` receive `FX-A` discovery observations *without* `<<<HISTORICAL_EPISODE>>>` (no duplicate Turn 2 delivery in `EARLY`), and confirm the dispatch runner passes `OBS-02` (not the outer Turn 2 JSON wrapper) to `should_deliver_r019`.
3. **B3 — Expand `validate_evaluator.py` negative contract assertions and re-freeze digests**: When re-running `validate_evaluator.py` after updating `FROZEN_DECISION_SLICE.py` (B1), add validation cases proving the evaluator rejects: (i) `FX-A` `INCOMPLETE` missing `ambiguity`/`limitations` carriage, (ii) `declared_status != executed_status` mismatch, and (iii) post-finder zero-excerpt `NO_EVIDENCE` collapse on `FX-A` (with explicit recurrence label handling).

### Non-Blocking Advisories
- Replace `"supporting_observation_ids": ["OBS-01", "OBS-02"]` in the Turn 2 submission schema template with a placeholder (e.g., `["<OBS_ID>", ...]`) if `supporting_observation_ids` is intended as a non-trivial attention check.
- Verify that the `90s` end-to-end wall timeout comfortably accommodates two sequential `agy` CLI invocations (`Turn 1` + `Turn 2 --resume`) under 3-worker concurrency so transient CLI/API latency does not trip `INCONCLUSIVE_PROTOCOL`.

