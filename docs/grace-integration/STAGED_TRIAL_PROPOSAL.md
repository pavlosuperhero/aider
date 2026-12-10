# WP14 — Staged Future Trial Proposal (Proposal Only — Do Not Execute)

- **Status**: `PROPOSAL_ONLY` (`DEFERRED_OWNER_APPROVAL`; live dispatch **`BLOCKED_UNFROZEN_PINS`** / **`NO_WORKER_ADAPTER_CONFIGURED`**)
- **Dispatched Experimental Worker Sessions**: `0`
- **Machine-Readable Smoke Plan**: `scripts/god_trials/profiles/track_a_smoke.json` (distinct from the general multi-task `scripts/god_trials/profiles/track_a_factorial.json`)
- **Prerequisite**: Owner review and merge of `feat/grace-context-provider` → `main` (PR #21 / Issue #19), plus implementing the separately tracked **local-Qwen live worker adapter** and freezing the `UNFROZEN` task/bank/evaluator pins below.

> **Truthful Platform Capability Notice (`P0.4`)**: PR #21 delivers an **offline** trial platform (`inventory`, `validate`, `plan`, `dry-run`, `preflight`, `score`, `report`) plus injected-adapter testing hooks. No live local-Qwen worker adapter is wired in `scripts/god_trials/cli.py`. Running `python3 -m scripts.god_trials run --profile scripts/god_trials/profiles/track_a_smoke.json --authorize-live-inference` today will fail closed with `BLOCKED_UNFROZEN_PINS` (while pins remain `UNFROZEN`) and `NO_WORKER_ADAPTER_CONFIGURED` (once pins are frozen, until the live local-Qwen adapter is implemented in a separate PR).

## Stage 1 — Smallest Informative Live Validation Step (`track_a_smoke.json`)

| Parameter | Frozen / Tracked Value in `track_a_smoke.json` |
|---|---|
| **Experiment ID** | `god-track-a-smoke-v1` (Track A) |
| **Task Count** | `1` evidence-grounded real-repository task (`track-a-smoke-task-01`) |
| **Arms** | `4` (`BASELINE`: `--no-oracle --no-grace --no-facts`, `ORACLE`: `--oracle --no-grace --no-facts`, `GRACE`: `--no-oracle --grace --grace-mode early --no-facts`, `GOD`: `--oracle --grace --grace-mode early --no-facts`) |
| **Total Slots** | `4` (`1` task × `4` arms × `1` replicate block) |
| **Wall-Time Budget** | `300` seconds per slot (`1,200` seconds / 20 minutes total) |
| **Max Reflections / Slot** | `4` (conservative initial GRACE mode: `early`) |
| **DAEDAL Runner Revision** | `feat/grace-context-provider@d87e5dafcee56bf4c0f45f3895172d3965513302` *(integration-capable)* |
| **Worker Task Snapshot Rev** | `UNFROZEN` *(blocker: `worker_task_snapshot_rev_unfrozen`)* |
| **GRACE Bank Digest** | `UNFROZEN` *(blocker: `grace_bank_digest_unfrozen`)* |
| **Independent Evaluator** | `UNFROZEN` *(blocker: `independent_evaluator_executable_unfrozen`)* |
| **Live Worker Adapter** | Not wired in PR #21 *(blocker: `local_qwen_worker_adapter_unimplemented`)* |
| **Coding Worker Target** | Local Qwen (`Qwen 3.6 35B-A3B` per `QWEN_BASELINE.json`, `concurrency = 1`, zero cloud fallback per GRACE `F-016`) |

### Offline Expansion & Preflight Commands (0 LLM Calls)

```bash
python3 -m scripts.god_trials plan --profile scripts/god_trials/profiles/track_a_smoke.json
python3 -m scripts.god_trials preflight --profile scripts/god_trials/profiles/track_a_smoke.json
python3 -m scripts.god_trials dry-run --profile scripts/god_trials/profiles/track_a_smoke.json
```

## Stopping & Abort Criteria (Once Prerequisites Are Resolved)

1. **Immediate Abort (`BLOCKED_LOCAL_QWEN`)**: Local Qwen endpoint unreachable, wrong model revision/quantization, or context window mismatch. Never fall back to Gemini/Claude/GPT.
2. **Infrastructure Abort**: Any Seatbelt isolation breach, `SlotLedger` digest mismatch, or unhandled provider crash stops the run before the next slot.
3. **Interpretation Guardrail**: A 1-task × 4-arm smoke verifies end-to-end plumbing, delivery receipts, and three-tier accounting only; it is **not** statistical evidence of component utility.
