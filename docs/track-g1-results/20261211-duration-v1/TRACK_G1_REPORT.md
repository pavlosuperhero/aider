# Track G.1 — builtin passive local callers

**Verdict: G1_INCONCLUSIVE.** Two experimental worker sessions completed with one local generation each; no retries, repairs, cloud generation or additional trials. Expected caller evidence was eligible and delivered only to CALLERS_BUILTIN. Its original smoke/hidden checks passed; BASELINE passed smoke but failed the hidden caller check. Both original strict acceptance receipts remain REJECTED because startup generated an out-of-scope `.gitignore`. Actual dispatch also departed from the frozen randomized order. No post-hoc acceptance promotion is made.

## Integration, review and preflight

[PR #28](https://github.com/pavlosuperhero/aider/pull/28) merged normally as `f4a73c79995a48e135e3f43a79e8deddb9eb2af5`, with the existing branch retained. Independent read-only agent review approved after all required findings were fixed; no owner approval was impersonated or protection bypassed. Final affected suite18/18passed87.32s. Real Coder.send and normal adapter/CLI tests under actual Seatbelt proved eight forwards including failed upstream, ninth blocked, direct upstream denied, and oversized initial/repair rejection. The final nested paired fake-server preflight passed with zero Qwen generation; references, bytecode, canonical/sibling copies and Git-history paths were denied. Final active workspace/config allowances solved earlier nested import failures; failed preflight evidence remains preserved. See merged `docs/issue-27-gates/FINAL_PREFLIGHT.md` and this bundle's final preflight logs.

## Frozen task and configuration

Original `duration` task from `scripts/local_context_trial/heldout.py`, selected as the first caller-dependent fixture in corpus order for its consumer-unit contract, not prior arm success. Original prompt and smoke/hidden assertions are unchanged. Existing evaluator qualification protocol passed7/7 against two distinct valid implementations, unchanged starters and wrong-unit mutant. Exact original fixture bytes and starter commit are in TASK_SELECTION.json and STARTER.bundle. Hidden tests/reference solutions stayed outside worker-visible workspaces and runtime private paths.

Builtin eligibility retrieved `consumer.py` using parse_duration's result as seconds and multiplying by1000. Actual captured messages verify the read-only caller snapshot and this consumer line in treatment and its absence in baseline. No Oracle/GRACE/Facts/ReadRange/Contract/Audit/TDD context was activated. Both received the same task and editable scope (`api.py`), snapshots, evaluator and runtime settings; local callers were the intended single factor.

Local Qwen3.6-35B-A3B Q4_K_M; temperature0, top_p1, seed20260401; unchanged thinking-enabled template verified without generation. Qwen had unloaded overnight and was restored using original serving context262144/parallel4. Experiment concurrency1; per-slot600-second deadline, eight-generation cap, three reflections;8192 completion is owner-selected provisional headroom, not a calibrated optimum. Every actual request reserved8192 within32768, with real template/tokenizer input maximum24576. Server input counts matched proxy token counts exactly. No silent proxy truncation, budget violation or infrastructure failure occurred. PRE_DISPATCH_FREEZE.json, FROZEN_EXPERIMENT.json, MODEL_PROVENANCE.json and SERVING_PROVENANCE.json retain settings and identities.

## Observed pair

| Arm | Original smoke | Original hidden | Original strict acceptance | Server input | Completion | Reasoning (included) | Worker seconds | Eval overhead seconds |
|---|---|---|---|---:|---:|---:|---:|---:|
| BASELINE | PASS | FAIL | REJECTED | 2104 | 2274 | 2015 | 32.46 | 0.108 |
| CALLERS_BUILTIN | PASS | PASS | REJECTED | 2155 | 1796 | 1539 | 25.04 | 0.084 |

Both finish reasons were `stop`; each made one actual generation and zero repairs. Receipts bind each candidate digest. Reasoning is included in completion, not added twice. Actual requests/responses, raw usage, patches, effective settings, isolation profiles, guard receipts, generated ignore files and independent checks are preserved under `workspaces/<slot_id>/`. `candidate.patch` is the original tracked-only diff. It excludes the startup-created untracked `.gitignore`; exact bytes are preserved in GENERATED_GITIGNORE.txt and UNTRACKED_CANDIDATE_FILES.json beside each patch. Both files hash to `728d8d75e80aabe18881ae12eb67ef02d35335e15f6e2ab630345a0cd5cd693f`. Candidate digests bind the complete state, including that untracked file. Original slot_ledger.jsonl and evaluator receipts are immutable. TRACK_G1_RESULTS.jsonl derives call/usage counts from capture rather than Aider estimates.

## Interpretation and observed failures

**Delivery:** verified, relevant caller evidence in treatment only. **Functional correctness:** observed smoke+hidden results favor CALLERS_BUILTIN in this case. **Strict acceptance:** favors neither (both rejected). **Resources:** treatment used2155+1796=3951 server-reported tokens versus baseline2104+2274=4378; worker time25.04s versus32.46s. These are descriptive observations for one order-confounded pair, not evidence of general savings or effectiveness.

Two protocol deviations prevent a clean calibrated comparison:

1. Frozen intended order was CALLERS_BUILTIN→BASELINE, but actual LAUNCHED timestamps show BASELINE→CALLERS_BUILTIN. `SlotLedger.all_slots()` sorts slot identifiers, overriding profile arm order. The earlier issue progress comment claiming seeded execution was corrected; the intended order is not represented as the actual order.
2. The historical runner initializes `.gitignore` before committing a fixture (`scripts/local_context_trial/run.py`, setup around line1670). This fixture export copied CaseSpec files but omitted that bootstrap policy. Both actual workers auto-created `.gitignore` containing `.aider*`, before model output (stdout records it). The frozen strict scope rejected that extra file. The model-generated edits target only api.py, but the complete candidate includes the startup artifact. Preserve the original scope failures; do not silently exclude the file, rescore acceptance, or claim a verified repair.

The baseline implementation converted minute suffixes to milliseconds (a60000 multiplier), while its consumer expects seconds (a60 multiplier) and then multiplies by1000. The functional difference remains observable: baseline's patch fails the original hidden caller assertion even apart from scope; treatment's passes it. This single result cannot establish general component effectiveness, and the deviations prohibit an accepted-patch success claim.

The ledger's legacy telemetry reports model_calls=0 despite one real capture/guard forward per arm. Raw capture/server usage are authoritative; this discrepancy is preserved. Cache usage is not reported and remains UNKNOWN, rather than copying legacy zero defaults. Fresh isolated worker processes do not force server KV-cache flushing. Runtime caller-discovery overhead is UNKNOWN; the separate eligibility lookup measured about1.34ms, not a runtime overhead comparison. First-attempt independent acceptance is UNKNOWN because independent checks ran on final candidates rather than immediately at first application; the original strict final verdicts remain rejected. Functional checks are reported separately. Energy/cost measurements remain UNKNOWN.

## Preservation and next proposed step

Canonical GRACE memory is unchanged. Historical original smoke39/39, remediation22/22 and output-budget diagnostic79/79 manifest entries verify unchanged. Earlier failed preflight evidence is retained. The SHA-256 manifest seals this report and all selected evidence; disposable worktree/history/cache directories are excluded, with original starter Git objects preserved in STARTER.bundle.

Proposed next step, **not executed**: correct the offline fixture bootstrap to mirror its original committed ignore policy; test that actual dispatch honors the frozen seeded order; validate accounting against HTTP capture. Only then seek owner authorization for a fresh matched pair on the same task/configuration. Do not expand the corpus, run another component or change permanent feature defaults based on this pair.

**Hard stop reached: two experimental sessions, two local generation calls, no slot retries.** No further inference, runtime selection, component enablement/removal, architecture redesign or canonical-memory modification occurred. Dedicated tracking issue: [#27](https://github.com/pavlosuperhero/aider/issues/27); provenance issue: [#26](https://github.com/pavlosuperhero/aider/issues/26).
