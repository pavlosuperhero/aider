# GOD Stage 0 local Qwen calibration

**Verdict: BLOCKED.** Zero experimental worker sessions, zero local completion requests, zero automatic retries. Twelve proposed slots remain undispatched. No completion cap is selected and no claims about comparative model performance are supported.

## Why inference did not start

Mandatory preflight is incomplete. The current CLI wires auto-qualification and evaluation specifically to the excluded bound_command_output smoke task. Historical V3 offers two multi-file feature tasks with archived validation at 880ccc8f, rather than a current-runner-qualified corpus spanning all four required roles. No task was silently substituted. The eight-call limit is declared but has no executable consumer; max_reflections and subprocess timeout are different limits. Capture preserves usage but drops choices.finish_reason and response content, reproduced with a synthetic length-terminated response in CAPTURE_CONTRACT_CHECK.json. Combined 32768 input-plus-output capacity and new T4 eligibility remain unverified. Full details: [PREFLIGHT_BLOCKERS.json](PREFLIGHT_BLOCKERS.json).

These are preflight blockers, not observed model failures. The twelve [result rows](CALIBRATION_RESULTS.jsonl) say NOT_DISPATCHED, with UNKNOWN measurements. Do not score them as twelve rejected patches or twelve infrastructure failures.

## Runtime provenance

Non-generative local probes confirm Qwen3.6-35B-A3B, Q4_K_M, llama.cpp, idle, parallel=4, loaded context=262144. Planned experiment concurrency remains one and experiment context cap remains 32768. Larger loaded capacity does not itself enforce the experiment cap. [Runtime model metadata](LMSTUDIO_MODELS.json) distinguishes loaded context from advertised capacity, following the [LM Studio API documentation](https://lmstudio.ai/docs/developer/rest/list).

The local primary GGUF is 21166757728 bytes, SHA-256 4ac6a06bce551257267f49ad2226f8671a22519ccc1a4dde9d5b433d1f2a410d. Projector identity is separately hashed. The server reports 22069769172 aggregate bytes; do not identify that aggregate with primary weights or infer a weight change from this size difference. [Model hash](MODEL_ARTIFACT_DIGEST.json), [projector hash](PROJECTOR_ARTIFACT_DIGEST.json), [embedded template](GGUF_CHAT_TEMPLATE.jinja).

The embedded template includes enable_thinking and preserve_thinking branches. Local model.yaml defaults thinking on and preserveThinking off; the API advertises off/on capability with default on. These support template-level capability, not proof of effective loaded overrides or support for reasoning_effort/thinking_budget/chat_template_kwargs through this endpoint. No thinking settings were changed. [Official Qwen template](https://huggingface.co/Qwen/Qwen3.6-35B-A3B/blob/main/chat_template.jinja) and [LM Studio documented payload](https://lmstudio.ai/docs/developer/openai-compat/chat-completions). Effective thinking controls remain UNKNOWN.

All three generated offline model configurations preserve temperature 0, top_p 1, seed 20260401 and max_input_tokens 32768 while changing only max_tokens. They are configuration-generation checks, not observed server-effective request evidence: [BUDGET_CONFIG_CHECKS.json](BUDGET_CONFIG_CHECKS.json). Fresh sessions are required; inter-slot KV flushing and cached_tokens remain UNKNOWN. No actual token, wall-time or acceptance comparison exists.

## Offline checks

Baseline validate: nine profiles and ten historical registry entries pass, zero inference. Initial outer-sandbox readiness run: five passed, seven failed with socket-bind/nested-Seatbelt permission errors. Retried outside that sandbox to verify the actual checks: **11 passed, 1 failed, 57.47 seconds**. The remaining failure expects literal 127.0.0.1:1234, while isolation.py now emits localhost:1234. Real Seatbelt boundary and GRACE lock/data-immutability tests passed. No code was changed to conceal or repair this failure. [Test output](READINESS_TESTS.txt), [check summary](READINESS_CHECKS.json).

Offline synthetic capture check reproduces loss of server finish_reason=length while retaining raw usage. This provides independent evidence for the measurement blocker without spending a worker session. No repair is claimed. Graft was unavailable on PATH; no structural runtime edits were made.

## Plan, decision and Track G

[CALIBRATION_PLAN.md](CALIBRATION_PLAN.md) specifies tasks by role, controls, qualification gate, decision rule and permitted resource ceiling. [CALIBRATION_PROFILE.json](CALIBRATION_PROFILE.json) deliberately records an incomplete, non-dispatchable design; it is not a frozen executable ExperimentProfile. [EXECUTION_ORDER.json](EXECUTION_ORDER.json) records the twelve-slot seeded proposed order before inference. Corpus, evaluator contracts and final runnable profile still require freezing after readiness work.

[RUNTIME_DECISION.json](RUNTIME_DECISION.json) selects no runtime. Correctness is first: require four independently accepted matched tasks, no budget failures, no regression/scope violations and verified T4 delivery before choosing the lowest adequate cap. The maximum permitted completion ceiling is 917504 across up to 96 calls and 7200 seconds of worker time; these are limits, not observed consumption. Actual resources remain UNKNOWN. Reasoning is included in completion totals.

[TRACK_G_READINESS.json](TRACK_G_READINESS.json) preserves the proposed three-role/eight-arm matrix and prerequisite-aware comparisons, with Oracle and GRACE disabled. A new frozen Track G profile is **deferred**, because the owner's successful-calibration prerequisite is unmet. Tentative Track G budget: 24 slots, at most 192 calls and 14400 worker seconds at proposed eight-call/600-second bounds; selected completion cap and verification overhead UNKNOWN. No Track G dispatch is authorized or performed.

## Preservation and durable handoff

The detached worktree starts at d2563d4d0911d8412af38a8173d4298a53323ae0. The research checkout remains on its original branch. Original smoke/remediation manifests and canonical memory bytes match preservation digests: [PRESERVATION_VERIFICATION.json](PRESERVATION_VERIFICATION.json). The ignored derived memory cache was rebuilt for required retrieval; canonical GRACE data were not edited. No new episode was inserted into the canonical bank, honoring the explicit no-canonical-memory-change requirement; this report preserves the reusable preflight finding.

Resolve P01–P05 with focused verification using the existing harness, qualify four explicit tasks with independent controls, freeze task/evaluator/runtime/order digests, then use a new result directory for any live run within the remaining twelve-session ceiling. A separate thinking-configuration experiment may be proposed only after observed evidence warrants it; none was run.
