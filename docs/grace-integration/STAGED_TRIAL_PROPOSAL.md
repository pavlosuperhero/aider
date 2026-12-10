# WP14 — Staged Future Trial Proposal (Proposal Only — Do Not Execute)

- **Status**: `PROPOSAL_ONLY` (`DEFERRED_OWNER_APPROVAL`)
- **Dispatched Experimental Worker Sessions**: `0`
- **Prerequisite**: Owner review and merge of `feat/grace-context-provider` → `main` (Issue #19).

## Stage 1 — Smallest Informative Live Validation Step (Track A Smoke)

| Parameter | Proposed Frozen Value |
|---|---|
| **Track** | Track A (2×2 component factorial: `BASELINE`, `ORACLE`, `GRACE`, `GOD`) |
| **Task Count** | `1` evidence-grounded real-repository task (pre-fix scrubbed single-commit snapshot) |
| **Arms** | `4` (`A: --no-oracle --no-grace`, `B: --oracle --no-grace`, `C: --no-oracle --grace`, `D: --oracle --grace`; all `--no-facts`) |
| **Replicates** | `1` counterbalanced block (`4` total slots) |
| **Coding Worker** | Local Qwen (`Qwen 3.6 35B-A3B` per `QWEN_BASELINE.json`, `concurrency = 1`, zero cloud fallback per GRACE `F-016`) |
| **Wall-Time Budget** | `<= 20` minutes total (`<= 5` minutes / slot) |
| **Max Reflections / Slot** | `4` (capped; `<= 1` GRACE continuation if event mode tested later) |
| **Explicit Authorization Command** | `python3 -m scripts.god_trials run --profile scripts/god_trials/profiles/track_a_factorial.json --authorize-live-inference` |

## Stopping & Abort Criteria

1. **Immediate Abort (`BLOCKED_LOCAL_QWEN`)**: Local Qwen endpoint unreachable, wrong model revision/quantization, or context window mismatch. Never fall back to Gemini/Claude/GPT.
2. **Infrastructure Abort**: Any Seatbelt isolation breach, `SlotLedger` digest mismatch, or unhandled provider crash stops the run before the next slot.
3. **Interpretation Guardrail**: A 1-task × 4-arm smoke verifies end-to-end plumbing, delivery receipts, and three-tier accounting only; it is **not** statistical evidence of component utility.

## Subsequent Stages (Only After Stage 1 Passes & Separate Owner Sign-Off)

- **Stage 2**: Track C positive calibration smoke (seeded-Facts reproduction) + Track D `R-019` delivery/evaluator smoke.
- **Stage 3**: Multi-task Track A factorial + Track B (`OFF`/`GOLD`/`GRACE`) on unseen pre-cutoff tasks with frozen banks.
- **Stage 4**: Track D/E timing & governed-activation ablations (`OFF`/`EARLY`/`EVENT`/`GOVERNED_EVENT`) and Track F/G/H targeted studies.
