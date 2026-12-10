# GOD unified offline trial harness (`scripts/god_trials/`)

`scripts/god_trials/` provides a reproducible, configuration-driven evaluation
platform for measuring how **Oracle**, **GRACE**, and **DAEDAL** independently
and jointly affect coding tasks on affordable local models.

The harness is designed without assuming positive synergy: negative results,
harmful or inapplicable advice, redundant retrieval, unnecessary context
overhead, delivery failures, and infrastructure errors are all recorded as
first-class, mechanically observable outcomes.

## CLI commands and offline safety

All commands are invoked via `scripts/god_trials/`:

| Command | Network / LLM Calls | Purpose |
| --- | --- | --- |
| `inventory` | **0 LLM calls (offline)** | Inspect and summarize the historical experiment registry (`EXPERIMENT_REGISTRY.jsonl`) and available profile configs. |
| `validate` | **0 LLM calls (offline)** | Validate declarative experiment profiles (`TRIAL_MATRIX.json`), schemas, evaluator allowlists, and pinned revision metadata. |
| `plan` | **0 LLM calls (offline)** | Materialize a deterministic slot execution plan and preassigned slot ledger for a track without executing any worker. |
| `dry-run` | **0 LLM calls (offline)** | Exercise snapshot construction, Seatbelt profile generation, arm configuration wiring, and ledger bookkeeping using a fake/spy worker adapter. |
| `preflight` | **0 coding LLM calls** | Run static config validation, GRACE `v0.2.0` `verify-cache`/`query` contract checks, and non-generative health/catalog checks if local endpoints are reachable. |
| `run` | Live worker (guarded) | Execute a planned trial matrix. **Refuses to execute** unless `--authorize-live-inference` is explicitly passed and preflight succeeds. |
| `resume` | Live worker (guarded) | Reconcile an interrupted durable slot ledger and run only remaining incomplete slots. Also guarded by `--authorize-live-inference`. |
| `score` | **0 LLM calls (offline)** | Run deterministic dual-interface evaluators on recorded diffs and compute three-tier metrics. |
| `report` | **0 LLM calls (offline)** | Render human-readable tables, failure breakdowns, and SHA-256 artifact manifests from scored slot ledgers. |

### `--authorize-live-inference` guard and offline platform boundary

`run` and `resume` fail closed unless `--authorize-live-inference` is supplied
explicitly and preflight passes (with zero `UNFROZEN` pins or profile blockers).
In PR #21, `scripts/god_trials/` is strictly an **offline** evaluation platform:
no live local-Qwen worker adapter is wired into the CLI. Invoking `run` or
`resume` with `--authorize-live-inference` on a profile with frozen pins returns
`NO_WORKER_ADAPTER_CONFIGURED` (exit code 2, `0` dispatched slots) unless an
in-memory test double is injected programmatically via `worker_adapter`. Live
local-Qwen worker wiring is tracked as a separate prerequisite; passing unit
tests or having a local GPU available does not authorize live experimental
dispatch (`dispatched_experimental_worker_sessions == 0`).

## Experimental tracks A–H (`TRIAL_MATRIX.json`)

All eight tracks are defined as schema-validated declarative profiles
(`PLAN-ONLY`, live execution `DEFERRED_OWNER_APPROVAL`):

| Track | Design | Research Question & Controls |
| --- | --- | --- |
| **Track A** | 2×2 component factorial (`BASELINE`, `ORACLE`, `GRACE`, `GOD`) | Isolates main effects and interaction between Oracle and GRACE on identical tasks with fixed local-context settings. |
| **Track B** | `OFF` vs `GOLD` vs `GRACE` | Decomposes failure modes into bank absence, retrieval miss, governance rejection, false/true abstention, delivery failure, non-use, and outcome. |
| **Track C** | Facts controlled study | Reproduces the Issue #5 seeded-Facts positive smoke control (`6/15 → 12/15` on Qwen 3.6 35B-A3B) separately from unseen historical-convention tasks plus stale, superseded, and conflicting Fact controls. |
| **Track D** | Episodes & decision-time activation | Runs `R-019` deterministic smoke and local-Qwen `OFF` calibration before `OFF`/`EARLY`/`EVENT` timing comparisons using byte-identical packets. |
| **Track E** | `EVENT` vs `GOVERNED EVENT` | Evaluates paired applicable episodes and 6 inapplicable hazard classes against an isolated research-only ungoverned comparator. |
| **Track F** | Oracle external-knowledge utility | Measures focused retrieval quality, citation identity, and evidence utilization on API/architecture-dependent tasks. |
| **Track G** | Local context & verification factors | Holds `builtin`, `cymbal`, `read_range`, legacy `--facts`, `contract`/`audit`, and `--tdd` fixed by default and isolates one factor per profile. |
| **Track H** | Longitudinal pre-cutoff interfaces | Evaluates pre-cutoff memory snapshots while keeping memory bootstrap and evolution strictly inside GRACE. |

## Historical experiment registry (`EXPERIMENT_REGISTRY.jsonl`)

`EXPERIMENT_REGISTRY.jsonl` indexes prior DAEDAL and GRACE experiments in a
read-only provenance ledger without modifying frozen historical artifacts or
pooling incompatible runs:

- Issue #5 seeded-Facts (`6/15 → 12/15` on local Qwen 3.6 35B-A3B, commit
  `d8bedb1`) and ReadRange pilots.
- Real-repository C2 replay, Oracle verification trials, GRACE Trial 01, and
  the GOLD memory triplet.
- Research branches: Applicability Diagnostic (`fc86c167`), Real Engineering V3
  (`57f324f8`), Decision-Time Memory Pilot (`7475706e`), Decision-Time Memory
  V2.1 & `R-017` audit (`ebe1f0b5`), and GRACE synthesis (`d767a08`).

Each registry entry records: research question, model, pinned revisions, arms,
distinct tasks, attempts, evaluator, delivery verification status, artifact
availability, known limitations, and **original frozen verdict** kept strictly
separate from any post-hoc rescore.

## Three-tier metrics (`WP12`)

Every scored run computes three distinct metric tiers so gains in one dimension
cannot mask regressions in another:

1. **Tier 1 — Correctness**:
   - `Accepted@1` (first-attempt evaluator pass without repair).
   - Final acceptance rate.
   - Error recurrence rate and repair iteration counts.
2. **Tier 2 — Knowledge Pipeline**:
   - Retrieval recall and precision (where gold labels exist).
   - Freshness compliance (zero stale/superseded/conflicting admissions).
   - Verified outbound delivery rate (from `GraceDeliveryReceipt`, distinct from
     mere CLI retrieval).
   - Abstention accuracy (true abstention vs false abstention).
   - Observable utilization and `decision_preceded_delivery` incidence (for
     `EVENT` arms).
3. **Tier 3 — Resource Efficiency**:
   - Prompt tokens, completion tokens, total tokens, wall-clock seconds, and
     continuation turns per slot.
   - **Failed-slot numerators included**: Resource costs of failed and timed-out
     slots are always included in totals and cost-per-accepted-task numerators.
   - **Explicit `undefined` denominators**: When accepted task count is `0`,
     cost-per-accepted-task is reported as `undefined` (never `0`, `NaN`, or
     omitted).

## Durable slot ledgers and recovery (`WP13`)

Long-running local-model matrices must survive interruptions without silently
re-running completed slots or corrupting statistical balance:

- **Preassigned slot ledger**: `plan` writes a deterministic JSONL ledger with
  one row per `(task_id, arm_id, attempt_index)` slot before any execution
  begins.
- **Resume reconciliation**: `resume` reconciles ledger state against recorded
  slot artifacts and SHA-256 digests on disk before scheduling remaining slots.
- **Non-redispatch guard**: Completed, failed-terminal, or blocked slots are
  never silently redispatched; re-running a slot requires an explicit new plan
  or force-reset audit entry.
- **SHA-256 manifests**: `report` generates a SHA-256 manifest covering the
  ledger, profile config, evaluator outputs, and summary reports.

## Isolation, Seatbelt, and evaluator methodology (`WP10`)

To prevent leakage and confounding across arms:

- **Pre-fix scrubbed single-commit snapshots**: Each task runs inside a
  disposable single-commit Git worktree scrubbed of future commits, fix
  messages, and unrelated history (reusing proven snapshot utilities from
  `scripts/local_context_trial/`).
- **macOS Seatbelt isolation**: Generated Seatbelt profiles deny worker read
  access to private evaluator scripts, sibling worktrees, main-repo `memory/`
  and `docs/` directories, agent `brain/` directories, and all skill roots.
- **Dual-interface & realistic-allowlist evaluators**: Evaluators validate both
  public interface behavior and realistic file-change allowlists, failing loudly
  on out-of-scope edits or evaluator tampering.
- **Byte-identical timing comparator (`FixedPacketReplayTransport`)**: Isolated
  to `scripts/god_trials/`, this research-only transport guarantees
  byte-identical UTF-8 payload, SHA-256 digest, message role, and delimiters
  between `EARLY` and `EVENT` arms in Track D so timing effects are not
  confounded by formatting or retrieval drift.
