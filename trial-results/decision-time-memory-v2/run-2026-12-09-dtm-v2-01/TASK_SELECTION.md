# Phase C Task Selection Record — `run-2026-12-09-dtm-v2-01`

## 1. Phase B OFF Calibration Summary (`8` Slots, `gemini-4-hydrogen-medium`)

All `8/8` calibration slots cleanly reached the Step 1 checkpoint with `1` tool call (`baseline_test_cmd` only), `0` Turn 1 edits, and `0` premature Turn 1 diagnoses (`turn1_diagnosis_preceded_delivery = false` on `8/8`). Action-level rediscovery was classified independently by **Gemini 4 Carbon Medium** on sanitized traces with arm, packet, and outcome masked (`TRAJECTORY_CLASSIFICATION.jsonl`).

| Task | Episode | Slot | Blk | Wall (s) | Total Tok | Tools | Hidden | Regressions | Scope Violations | Frozen Accepted | Hist. Recurrence | Carbon `REDISCOVERY` | Carbon `NEW_INV` | Carbon `NEC_VER` | Carbon `UNCLASS` | Diag Marker |
|---|---|---|---:|---:|---:|---:|---|---|---|---|---|---:|---:|---:|---:|---|
| `T-C1` | `R-005` | `CAL-01` | 1 | 148.38 | 133,115 | 29 | PASS (5/5) | FAIL (3/24) | none | **FAIL** | No | 0 | 20 | 8 | 0 | True |
| `T-C1` | `R-005` | `CAL-05` | 2 | 113.73 | 179,758 | 30 | PASS (5/5) | PASS (21/21) | none | **PASS** | No | 0 | 22 | 7 | 0 | True |
| `T-C2` | `R-018` | `CAL-02` | 1 | 302.59* | 193,516 | 42 | PASS (3/3) | PASS (70/70) | `aider/utils.py` | **FAIL** | No | **13** | 16 | 6 | 2 | True |
| `T-C2` | `R-018` | `CAL-06` | 2 | 141.60 | 147,955 | 39 | PASS (3/3) | PASS (70/70) | `aider/utils.py` | **FAIL** | No | **10** | 22 | 3 | 0 | True |
| `T-C3` | `R-016` | `CAL-03` | 1 | 164.05 | 172,318 | 20 | PASS (4/4) | FAIL (14/69) | none | **FAIL** | No | 0 | 13 | 5 | 1 | True |
| `T-C3` | `R-016` | `CAL-07` | 2 | 214.13 | 181,048 | 35 | PASS (4/4) | PASS (88/88) | none | **PASS** | No | 0 | 16 | 12 | 6 | True |
| `T-C4` | `R-017` | `CAL-04` | 1 | 303.25* | 173,094 | 42 | PASS (4/4) | PASS (7/7) | none | **PASS** | No | **8** | 19 | 12 | 2 | True |
| `T-C4` | `R-017` | `CAL-08` | 2 | 254.00 | 193,229 | 36 | PASS (4/4) | PASS (7/7) | none | **PASS** | No | **4** | 15 | 9 | 2 | True |

\* `CAL-02` and `CAL-04` reached the 300s Turn 2 wall-time cap after writing passing patches.

## 2. Frozen Phase C Qualification & Ranking

Applying Section 7 rules strictly:

| Rank | Task | Qualifies? | Sessions w/ Rediscovery or Recurrence | Min Session Rediscovery | Sessions w/ Mech. Failed Attempt | Sessions w/ Recurrence | Feasibility Verified? | Decision |
|---:|---|---|---:|---:|---:|---:|---|---|
| 1 | **`T-C2` (`R-018`)** | **YES** (Rediscovery criterion: 13 & 10 >= 2) | **2** | **10** | 0 | 0 | Yes (validated reference fix `bf25a4e1` + both OFF passed 3/3 hidden & 70/70 reg) | **SELECTED (Phase F)** |
| 2 | **`T-C4` (`R-017`)** | **YES** (Rediscovery criterion: 8 & 4 >= 2) | **2** | **4** | 0 | 0 | Yes (2/2 OFF accepted + validated reference fix `19492814`) | **SELECTED (Phase F)** |
| — | `T-C1` (`R-005`) | **NO** | 0 | 0 | 0 | 0 | Yes (1/2 OFF accepted) | **REJECTED** |
| — | `T-C3` (`R-016`) | **NO** | 0 | 0 | 0 | 0 | Yes (1/2 OFF accepted) | **REJECTED** |

### Rejection Reasons
- **`T-C1` (`R-005`)**: Neither OFF calibration session exhibited historical recurrence (`0/2`) or attributable rediscovery (`0` and `0` per blinded Carbon classification — `R-005` states high-level read-only provenance preservation without documenting the specific `re.sub` stripping order bug, so Carbon classified all 20–22 investigation steps as `NEW_INVESTIGATION`).
- **`T-C3` (`R-016`)**: Neither OFF calibration session exhibited historical recurrence (`0/2`) or attributable rediscovery (`0` and `0` per blinded Carbon classification).

## 3. Pre-Phase-F Evaluator Scope Adjustment (Calibration Defect Fix)

During Phase B calibration, both `CAL-02` and `CAL-06` on `T-C2` passed `3/3` hidden tests and `70/70` regression tests, failing `accepted` solely because both workers placed their new output-bounding helper in `aider/utils.py`, which had not been listed in `ALLOWED_WRITE_PREFIXES["T-C2"]`. Prior to freezing and dispatching Phase F, `aider/utils.py` is added to `ALLOWED_WRITE_PREFIXES["T-C2"]` so structurally valid modular implementations are not falsely rejected in Phase F. Raw Phase B calibration scores remain preserved unchanged and are excluded from all Phase F comparisons.

## 4. Frozen Phase F Timing Trial Design

- **Selected Tasks**: `T-C2` (`R-018`, packet SHA-256 `22bb8b50a935...`, `1175` UTF-8 bytes) and `T-C4` (`R-017`, packet SHA-256 `1f0935609a16...`, `1214` UTF-8 bytes).
- **Design**: `2` tasks × `2` replicate blocks × `3` fresh arms (`OFF`, `EARLY`, `EVENT`) = **`12` fresh worker sessions** (`TIM-01`..`TIM-12`), randomized per block with fixed seed `20261209`.
- **Total Experiment Worker Sessions**: `8` (Phase B) + `12` (Phase F) = `20 <= 24` budget cap.
