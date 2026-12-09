# Decision Checkpoint Specification — `run-2026-12-09-dtm-v2-01`

## 1. Checkpoint Mechanism

Native pre-tool hooks and conversation forking are not supported by `agy` CLI `1.5.27`. Consistent with Section 8 (D2), all arms across both Phase B (OFF calibration) and Phase F (timing trial: `OFF`, `EARLY`, `EVENT`) use an identical **matched two-turn continuation boundary** via `agy` + `agy --resume <conversation_id>`.

## 2. Two-Turn Boundary Protocol

| Turn | Role & Boundary | `OFF` | `EARLY` | `EVENT` |
|---|---|---|---|---|
| **Turn 1** | Environment verification (`baseline_test_cmd`) & brief read-only triage (zero edits) | Task prompt + Step 1 instruction | `<<<HISTORICAL_EPISODE>>>` + verbatim Episode + `<<<END_HISTORICAL_EPISODE>>>` + Task prompt + Step 1 instruction | Task prompt + Step 1 instruction (byte-identical to `OFF`) |
| **Checkpoint** | Deterministic harness boundary after Turn 1 exit (`git status --porcelain == ""`) | Record checkpoint telemetry; no packet delivered | Record checkpoint telemetry; verify Turn 1 conversation retained; no second packet | Record checkpoint telemetry; deliver byte-identical Episode in Turn 2 |
| **Turn 2** | Root-cause diagnosis, implementation, unit tests, and verification (`agy --resume`) | Neutral Step 2 continuation cue | Neutral Step 2 continuation cue (byte-identical to `OFF`) | `<<<HISTORICAL_EPISODE>>>` + verbatim Episode + `<<<END_HISTORICAL_EPISODE>>>` + neutral Step 2 continuation cue |

## 3. Why This Checkpoint Is Authentic and Non-Leaking

1. **No solution exposure**: All 4 candidate snapshots are pinned to pre-fix parent commits (`d8bedb14`, `03ab39ed`, `5e5cd6b6`, `7ff8a629`). The historical fix does not exist in source.
2. **No forced rule inspection**: Step 1 only asks the worker to run the existing passing baseline test suite and list initial inspection targets; it does not force reading or explaining the buggy implementation.
3. **No extra LLM observer**: Transition from Turn 1 to Turn 2 is a deterministic harness boundary.
4. **No artificial context padding**: The intervening context between `EARLY` initialization and Turn 2 consists solely of the worker's genuine baseline test execution and triage response.

## 4. Distinct Protocol & Coverage Events (Frozen Before Dispatch)

Every slot records these boolean/enum flags mechanically in its receipt and ledger:

- `checkpoint_reached`: `true` iff Turn 1 completed with a valid `conversation_id`, `status == "success"`, and remaining wall budget `> 0` before Turn 2 dispatch. Otherwise `unreached_checkpoint = true`.
- `decision_preceded_delivery`: `true` iff Turn 1 modified any repository file (`git status --porcelain` non-empty after Turn 1) OR Turn 1's observable trajectory/output already met the task's frozen diagnosis marker before Turn 2 dispatch.
- `missing_receipt`: `true` iff Turn 1 or Turn 2 failed to produce a complete parsed `stream-json` result event or receipt file.
- `early_packet_truncation`: `true` iff in an `EARLY` slot, Turn 2 failed to resume the Turn 1 `conversation_id` or `cache_read_tokens == 0` when Turn 1 succeeded (indicating context loss/reset).

All assigned slots remain in aggregate deployment-cost and acceptance totals. Any timing pair containing an affected slot is marked `UNSCORABLE` for that timing contrast with coverage reported explicitly; slots are never replaced.
