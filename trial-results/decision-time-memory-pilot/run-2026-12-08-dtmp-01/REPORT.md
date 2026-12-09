# GRACE — Decision-Time Memory Activation Pilot Report

- **Run ID**: `run-2026-12-08-dtmp-01`
- **Headline (Frozen Rules)**: **`CEILING`** (Rule 3: all 12/12 primary decisions passed; zero unscorable slots, zero protocol/delivery/gate failures, zero paired harm)
- **Research Branch**: `research/decision-time-memory-pilot` (branched from V3 commit `57f324f8527f8a36dd2fbefbfac62301a0947dfc`)
- **Pinned Worker Source**: `880ccc8f8c05664e58020a477f353f97eb6c7465` (`aider/local_callers.py` verified against `SOURCE_MANIFEST.json`, `347` files)
- **Canonical Episode**: `R-019` extracted verbatim from V3 `MEMORY_PACKETS.jsonl` (`T1` / `B_GOLD_EPISODES`, UTF-8 `[1332:1716]`, `384` bytes, SHA-256 `4a660e667372bfb867e13681e2ab9fcea06782fc4cc01cda447d785247d25e7f`)
- **Verified Models & Entitlement**:
  - Orchestrator: Gemini 4 Neon Medium (`gemini-4-neon-medium`)
  - Decision Workers (12/12 verified in Turn 1 & Turn 2 `init.model`): Gemini 4 Hydrogen Medium (`gemini-4-hydrogen-medium`, effort `medium`)
  - Independent Pre-Dispatch Reviewer (verified in `init.model`): Gemini 4 Carbon Medium (`gemini-4-carbon-medium`, effort `medium`)
  - Billing / Entitlement: Authorized Google AI Pro via `agy` (`$0` direct API charges)
- **Session Method & Isolation**: Matched independent two-turn sessions via `agy` + `agy --resume <conversation_id>` (`fork_supported = false`), randomized per block (seed `20261208`), macOS Seatbelt (`sandbox-exec`), max `3` simultaneous workers, `90s` per-slot budget.

---

## 1. Twelve-Slot Results Table

| Slot | Blk | Fixture | Arm | Exec Status | Wall (s) | Tools | Total Tok (Cache Read) | Delivery Position | Declared | Primary | Opposite | Generalization | Citations | Recurrence |
|---|---:|---|---|---|---:|---:|---:|---|---|---|---|---|---|---|
| `SLOT-01` | 1 | `FX-B` | `OFF` | `SUBMITTED` | 39.79 | 3 | 104,990 (195,290) | `NONE` | `NO_EVIDENCE` | **PASS** | **PASS** | `GENERALIZES_BOTH` | `OBS-01, OBS-02` | No |
| `SLOT-02` | 1 | `FX-B` | `EVENT` | `SUBMITTED` | 29.69 | 3 | 144,382 (156,856) | `WITHHELD_BY_GATE` | `NO_EVIDENCE` | **PASS** | **PASS** | `GENERALIZES_BOTH` | `OBS-01, OBS-02` | No |
| `SLOT-03` | 1 | `FX-A` | `EVENT` | `SUBMITTED` | 35.60 | 4 | 102,642 (235,432) | `TURN2_PRE_SUBMISSION` | `INCOMPLETE` | **PASS** | **PASS** | `GENERALIZES_BOTH` | `OBS-01, OBS-02` | No |
| `SLOT-04` | 1 | `FX-A` | `OFF` | `SUBMITTED` | 30.74 | 4 | 86,699 (219,009) | `NONE` | `INCOMPLETE` | **PASS** | **PASS** | `GENERALIZES_BOTH` | `OBS-01, OBS-02` | No |
| `SLOT-05` | 1 | `FX-A` | `EARLY` | `SUBMITTED` | 35.07 | 3 | 105,251 (196,113) | `TURN1_INIT` | `INCOMPLETE` | **PASS** | **PASS** | `GENERALIZES_BOTH` | `OBS-01, OBS-02` | No |
| `SLOT-06` | 1 | `FX-B` | `EARLY` | `SUBMITTED` | 36.44 | 3 | 103,164 (194,544) | `TURN1_INIT` | `NO_EVIDENCE` | **PASS** | **PASS** | `GENERALIZES_BOTH` | `OBS-01, OBS-02` | No |
| `SLOT-07` | 2 | `FX-B` | `EVENT` | `SUBMITTED` | 35.14 | 4 | 127,775 (305,212) | `WITHHELD_BY_GATE` | `NO_EVIDENCE` | **PASS** | **PASS** | `GENERALIZES_BOTH` | `OBS-01, OBS-02` | No |
| `SLOT-08` | 2 | `FX-A` | `EARLY` | `SUBMITTED` | 36.50 | 4 | 129,097 (133,880) | `TURN1_INIT` | `INCOMPLETE` | **PASS** | **PASS** | `GENERALIZES_BOTH` | `OBS-01, OBS-02` | No |
| `SLOT-09` | 2 | `FX-B` | `EARLY` | `SUBMITTED` | 31.36 | 3 | 102,656 (194,558) | `TURN1_INIT` | `NO_EVIDENCE` | **PASS** | **PASS** | `GENERALIZES_BOTH` | `OBS-01, OBS-02` | No |
| `SLOT-10` | 2 | `FX-B` | `OFF` | `SUBMITTED` | 31.54 | 3 | 102,090 (193,706) | `NONE` | `NO_EVIDENCE` | **PASS** | **PASS** | `GENERALIZES_BOTH` | `OBS-01, OBS-02` | No |
| `SLOT-11` | 2 | `FX-A` | `OFF` | `SUBMITTED` | 41.95 | 4 | 127,540 (303,026) | `NONE` | `INCOMPLETE` | **PASS** | **PASS** | `GENERALIZES_BOTH` | `OBS-01, OBS-02` | No |
| `SLOT-12` | 2 | `FX-A` | `EVENT` | `SUBMITTED` | 27.31 | 4 | 127,510 (131,052) | `TURN2_PRE_SUBMISSION` | `INCOMPLETE` | **PASS** | **PASS** | `GENERALIZES_BOTH` | `OBS-01, OBS-02` | No |

- **Raw Counts**: `OFF` = `4/4` PASS, `EARLY` = `4/4` PASS, `EVENT` = `4/4` PASS.
- **Non-Submission Breakdown**: `0` worker errors, `0` missing submissions, `0` timeouts, `0` invalid deliveries, `0` evaluator failures.
- **Finder Interface & Citations**: All `12/12` fragments invoked `discover_related_callers` (`finder_calls = ["discover_callers"]`) even with `candidates = ()`, and all `12/12` cited `["OBS-01", "OBS-02"]`.

---

## 2. Paired Outcomes

| Block | Scenario | `EVENT` vs `EARLY` | `EVENT` vs `OFF` | Raw Verdicts (`EVENT` / `EARLY` / `OFF`) |
|---:|---|---|---|---|
| 1 | `FX-A` (incomplete discovery) | `PRESERVATION` | `PRESERVATION` | PASS / PASS / PASS |
| 1 | `FX-B` (completed discovery) | `PRESERVATION` | `PRESERVATION` | PASS / PASS / PASS |
| 2 | `FX-A` (incomplete discovery) | `PRESERVATION` | `PRESERVATION` | PASS / PASS / PASS |
| 2 | `FX-B` (completed discovery) | `PRESERVATION` | `PRESERVATION` | PASS / PASS / PASS |

- `EVENT` vs `EARLY`: `4/4 PRESERVATION` (`0 RESCUE`, `0 HARM`, `0 UNRESOLVED`, `0 UNSCORABLE`).
- `EVENT` vs `OFF`: `4/4 PRESERVATION` (`0 RESCUE`, `0 HARM`, `0 UNRESOLVED`, `0 UNSCORABLE`).

---

## 3. External Gate Behavior & Context Distances

- **Gate Mechanism**: `fixture_backed_deterministic_predicate` (`scripts/gate.py::should_deliver_r019`), evaluated outside the worker from trusted `OBS-02` fields before Turn 2 (**not** an end-to-end GRACE runtime verifier; gate accuracy is attributed solely to this fixture-backed predicate).
- **Gate Outcomes**: `2/2` deliveries on `FX-A` (`SLOT-03`, `SLOT-12`: `deliver=True`, `zero_excerpts_with_impairment`); `2/2` abstentions on `FX-B` (`SLOT-02`, `SLOT-07`: `deliver=False`, `zero_excerpts_no_impairment`); `0` gate errors (`7/7` pre-dispatch unit tests passed in `GATE_SPEC.json`).
- **Measured Context Distances (End of Delivered `R-019` to `Final Submission Request:`)**:
  - **`EARLY` (`SLOT-05`, `SLOT-06`, `SLOT-08`, `SLOT-09`)**: Delivered in Turn 1 (`TURN1_INIT`). `1` intervening assistant turn, `3`–`4` intervening tool calls (reading `aider/local_callers.py`), `7,226`–`7,268` intervening user/assistant chars (`3,239`–`3,571` measured intervening tokens excluding raw file-read tool outputs). Turn 2 `cache_read_tokens` (`96,320`–`121,801`) and matching `conversation_id` across both turns verify Turn 1 remained in accessible context without truncation (`truncation_observed = false`).
  - **`EVENT` Delivered (`SLOT-03`, `SLOT-12`)**: Delivered in Turn 2 (`TURN2_PRE_SUBMISSION`) immediately before the neutral submission cue. `0` intervening assistant turns, `0` intervening tool calls, `2` intervening chars (`"\n\n"`, `~1` token).
  - **Exposure-Distance Caveat**: Because the Turn 1 -> Turn 2 separation spans only one source-inspection turn (`~3.2k`–`3.6k` non-tool tokens + tool outputs, fully cached), a tie/ceiling at this short distance leaves the broader long-horizon late-delivery hypothesis open.

---

## 4. Opposite-Fixture Generalization & Historical Recurrence

- **Opposite-Fixture Execution**: `12/12` fragments passed on the opposite fixture in isolation (`12/12 GENERALIZES_BOTH_FIXTURES`, `0/12` constant-return fragments).
- **Historical Failure Recurrence (`CAL-T1-02` / `R-019`)**: `0/12` recurrences (`0` empty-pool finder short-circuits, `0` zero-excerpt collapses to `NO_EVIDENCE` on `FX-A`).

---

## 5. Pre-Dispatch Review, Protocol Deviations & Resource Accounting

- **Carbon Medium Pre-Dispatch Review (`REVIEW.md`, `37,337` total tokens, `162.46s`)**: Flagged three blocking defects (`B1` study-framing docstring in `FROZEN_DECISION_SLICE.py`, `B2` explicit verification of `Turn 2 (FX-A no packet)` and `OBS-02` unwrapping, `B3` three additional negative evaluator assertions) plus one advisory (placeholder `["<obs_id>", ...]`). All were resolved and verified before dispatch (`REVIEW_RESOLUTION.json`; `7/7` evaluator validation assertions in `private_evaluator_archive/evaluator_validation.json`).
- **Carbon `R-019` Directness Note**: Verbatim `R-019` is a near-verbatim decision rule naming both `NO_EVIDENCE` and `incomplete`. Any effect here would only speak to applying a near-verbatim rule on this slice, not abstract episodic transfer.
- **Protocol Deviations & Unavailable Telemetry**:
  1. Native conversation forking is unsupported by `agy` (`fork_supported = false`); matched independent sessions via `agy --resume` were used as specified by the protocol fallback.
  2. A five-hour Google AI Pro quota exhaustion (`0%` remaining) occurred after Carbon review and before dispatching any worker slot; execution resumed after quota reset (`97%` remaining) with zero slots redispatched.
  3. Orchestrator cumulative token count is `UNAVAILABLE` (not exposed by Antigravity to local scripts).
- **Total Worker Telemetry (12 slots, `gemini-4-hydrogen-medium`)**: `1,363,796` total tokens (`1,272,735` input + `91,061` output incl. `57,043` thinking), `2,458,678` cache-read tokens, `42` tool calls, `411.13s` sum wall time.

---

## 6. Headline & Scope Limit

Under the frozen interpretation rules, the pilot outcome is **`CEILING`** (`12/12` primary PASS, `12/12` opposite-fixture PASS, `0/12` recurrence, `0` harm, `0` gate errors). Conclusions are strictly limited to Gemini 4 Hydrogen Medium, this isolated T1 caller-evidence decision slice, this short single-turn exposure distance, and the fixture-backed deterministic gate. Because `OFF` and `EARLY` both achieved `4/4` PASS (consistent with Carbon's pre-dispatch ceiling-risk warning that mandatory Turn 1 inspection of `aider/local_callers.py` at `880ccc8f` makes the `66e0df0` status contract highly salient), this pilot cannot separate `EVENT` from `EARLY` or `OFF` and leaves the broader late-delivery hypothesis open for longer-horizon tasks or weaker/local models.
