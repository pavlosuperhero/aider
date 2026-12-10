# GOD Stage 0 calibration plan — blocked preflight

Owner request: compare completion caps 4096, 8192 and 16384 on four distinct engineering tasks, with at most twelve experimental worker sessions. Exclude bound_command_output. Preserve historical runs and canonical GRACE memory. No Track G dispatch.

## Design and stopping rule

Use the existing LocalQwenWorkerAdapter, HTTP capture, Seatbelt and candidate-bound independent evaluator infrastructure. No harness redesign. T1–T3 use clean DAEDAL with Oracle, GRACE, Facts, callers, ReadRange, Caller Contract/Audit and TDD disabled. T4 enables only Oracle and GRACE. Within each task freeze the prompt, snapshot, scope, evaluator and evidence across caps. Use temperature 0, top_p 1, seed 20260401, 32768 total context capacity, concurrency 1, 600 seconds/slot, eight calls/slot and three reflections. Preserve the existing thinking configuration identically across all slots; do not send unverified thinking controls.

CALIBRATION_PROFILE.json is a non-dispatchable design document. Corpus and evaluator contracts are NOT frozen: four qualified tasks are unavailable under the existing CLI evaluator boundary. The explicit twelve-slot proposed seeded order is EXECUTION_ORDER.json; freeze its bytes together with task contracts before any future dispatch. No automatic retries or substitutions. Never resume a LAUNCHED/COMPLETED slot by re-dispatching.

## Qualification gate

For each task pin the starter and source digest, exact prompt, editable scope and legitimate companion files, and evaluator executable/version/digest. In fresh isolated snapshots require acceptance of distinct valid references, rejection of unchanged starter and invalid/mutant candidates, and regression/scope checks. Historical V3 EditScopeResolver and Session Working Memory tasks at 880ccc8f have archived validation, but neither proves current-runner qualification; both are multi-file feature work and cannot alone cover this corpus. Do not select solely on known successful worker outcomes. New T4 requires task-specific GRACE eligibility, Oracle evidence, and immutable bank proofs. Smoke qualification does not qualify another task.

## Measurement and classification

Record every actual HTTP request's parameters and response metadata, raw usage, input/completion/reasoning tokens, finish reason, complete/truncated edit status, candidate patch/changed files, evaluator receipt, calls/repairs, worker and verifier time, actual cache fields, and T4 delivery. Non-reasoning output = completion minus reasoning only when both values are present and consistent. Reasoning is included in completion totals. Missing fields are UNKNOWN; Aider estimates must carry a separate label.

Failure categories: OUTPUT_BUDGET_EXHAUSTED, CONTEXT_LIMIT, TIMEOUT, INVALID_EDIT_FORMAT, INCORRECT_PATCH, REGRESSION_FAILURE, SCOPE_VIOLATION, TREATMENT_NOT_VERIFIED, INFRASTRUCTURE_FAILURE. Distinguish an undispatched preflight blocker from an observed worker failure. Preserve failed attempts and original scores. Report matched tasks by budget; do not pool historical sessions.

## Decision rule

A cap is eligible only with independent acceptance on all four tasks, zero output-budget failures, zero regressions or scope violations, verified T4 delivery, and complete infrastructure evidence. Choose the lowest eligible cap. Compare actual token resources and wall time; a larger permitted cap does not imply greater consumption. If dispatched evidence cannot establish adequacy, return CALIBRATION_INCONCLUSIVE. Current verdict is BLOCKED because mandatory preflight has not passed. Any future selected runtime remains provisional, not a statistically established optimum.

## Resource ceiling

12 sessions, at most 96 model calls and 7200 seconds of worker time, plus separately measured evaluation/verification overhead. Completion ceilings at eight calls per task/arm: B4096 131072, B8192 262144, B16384 524288; combined 917504. These are permitted upper bounds, not measurements. Reasoning tokens must not be added again. Input, cache and actual consumption remain UNKNOWN.

## Preflight blockers and next gate

P01: incomplete four-task corpus and evaluator qualification/wiring. P02: eight-call limit is declarative without enforcement. P03: capture loses finish reason and response content. P04: combined 32768 context cap and no truncation unverified. P05: task-specific T4 eligibility and loaded thinking overrides unverified. Details and immutable code links: PREFLIGHT_BLOCKERS.json. Resolve and verify these before freezing a runnable profile. Do not execute a thinking sweep or Track G automatically.

## Grounding

Oracle catalog: 276 indexed documents. Google Prompt Engineering, page 65, passage 90595d98465d965c36f7c6b0 supports recording model/prompt versions, RAG configuration and automated evaluation. TDD with Python, The Subtleties of Functionally Testing External Dependencies, passage 3325fb2a538acf0a1f9d27d5, demonstrates breaking a dependency and restoring it to check the test detects failure. Applied here to qualifying evaluator references and negative controls; neither source establishes this runner is ready.

Official current references: [LM Studio model metadata](https://lmstudio.ai/docs/developer/rest/list), [supported Chat Completions parameters](https://lmstudio.ai/docs/developer/openai-compat/chat-completions), and [Qwen chat template](https://huggingface.co/Qwen/Qwen3.6-35B-A3B/blob/main/chat_template.jinja). API capabilities and an embedded template are distinct from an observed effective request configuration.
