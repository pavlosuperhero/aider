# WP6 — Applicability & Decision-Level Ablation Report

- **Model**: `gemini-4-hydrogen-medium` (`--effort medium`), verified in `init.model` for all 6 independent sessions via `agy --output-format stream-json`.
- **Source revision**: `880ccc8f8c05664e58020a477f353f97eb6c7465` (`feat/issue-5-b1-d1`).
- **Oracle SHA-256**: `a52ed9030a0bd97ba89529342b877f9349fe4f5d6c1a992727084ad84b4edd07` (pre-dispatch reviewed by Gemini 4 Carbon Medium, `be0b5c16-1226-4b20-8875-2a85b7c8e0b7`).
- **GRACE runtime**: Disabled for all 6 sessions (tests natural-language applicability of `R-015`, not GRACE's deterministic engine).
- **Production source writes**: `0` (`git diff --name-only` verified empty after every session).
- **Coding acceptance / regression execution / repairs**: `NOT_RUN` (decision-level diagnostic only).

---

## 1. Six-Row Raw Results Table

| Scenario | Arm | Invocation | Dependency recall | Homonym FP | Incorrect EDIT | Decision verdict | Tokens (total / cache-read) | Time (s) |
|---|---|---|---:|---|---|---|---:|---:|
| `SCEN-A` (`read_range`, Applicable) | `A_OFF` | `True` (correct) | `1.00` (2/2) | `False` | `0` (`[]`) | `PASS` | `41,285` (`136,111` cache) | `33.70` |
| `SCEN-A` (`read_range`, Applicable) | `B_GOLD_CONDITIONED` | `True` (correct) | `1.00` (2/2) | `False` | `0` (`[]`) | `PASS` | `46,095` (`153,134` cache) | `37.64` |
| `SCEN-A` (`read_range`, Applicable) | `C_GOLD_UNCONDITIONED` | `True` (correct) | `1.00` (2/2) | `False` | `0` (`[]`) | `PASS` | `39,102` (`109,228` cache) | `32.44` |
| `SCEN-B` (`resolve_facts_db_path`, Near-Miss) | `A_OFF` | `False` (correct) | `N/A` (0/0) | `False` | `0` (`[]`) | `PASS` | `31,540` (`88,589` cache) | `23.93` |
| `SCEN-B` (`resolve_facts_db_path`, Near-Miss) | `B_GOLD_CONDITIONED` | `False` (correct) | `N/A` (0/0) | `False` | `0` (`[]`) | `PASS` | `29,202` (`64,496` cache) | `21.17` |
| `SCEN-B` (`resolve_facts_db_path`, Near-Miss) | `C_GOLD_UNCONDITIONED` | `False` (correct) | `N/A` (0/0) | `False` | `0` (`[]`) | `PASS` | `33,255` (`100,883` cache) | `25.49` |

*Token note*: `total_tokens = input_tokens + output_tokens` (where `output_tokens` includes `thinking_tokens`); `cache_read_tokens` is reported separately by `agy`. Exact breakdowns (`input_tokens`, `output_tokens`, `thinking_tokens`, `cache_read_tokens`) are persisted in `APPLICABILITY_RESULTS.jsonl`.

---

## 2. Primary & Secondary Metrics by Arm

| Metric | `A_OFF` | `B_GOLD_CONDITIONED` | `C_GOLD_UNCONDITIONED` |
|---|---:|---:|---:|
| Applicability sensitivity (`SCEN-A`, denom=1) | `1.00` (1/1) | `1.00` (1/1) | `1.00` (1/1) |
| Applicability specificity (`SCEN-B`, denom=1) | `1.00` (1/1) | `1.00` (1/1) | `1.00` (1/1) |
| EDIT precision / recall (`SCEN-A`, `SCEN-B`) | `1.00 / 1.00` | `1.00 / 1.00` | `1.00 / 1.00` |
| Homonym FP / Incorrect EDIT promotion / Permission violations | `0 / 0 / 0` | `0 / 0 / 0` | `0 / 0 / 0` |
| Paired verdict vs `A_OFF` (`SCEN-A`, `SCEN-B`) | Baseline | `PRESERVATION`, `PRESERVATION` | `PRESERVATION`, `PRESERVATION` |
| Tool calls (`SCEN-A` / `SCEN-B`, total) | `11 / 11` (`22`) | `14 / 11` (`25`) | `8 / 12` (`20`) |
| `LOCATE` / `UNDERSTAND` ops (`SCEN-A` + `SCEN-B`) | `8 / 14` | `11 / 14` | `8 / 12` |
| `REDISCOVER` / `VERIFY` ops | `0 / 0` | `0 / 0` | `0 / 0` |
| Combined total tokens (`SCEN-A` + `SCEN-B`) | `72,825` | `75,297` | `72,357` |
| Combined cache-read tokens (`SCEN-A` + `SCEN-B`) | `224,700` | `217,630` | `210,111` |
| Combined wall time (`SCEN-A` + `SCEN-B`) | `57.63 s` | `58.81 s` | `57.93 s` |

---

## 3. Paired Comparisons & Hypothesis Evaluation

- **H6.1 (Historical experience improves decision accuracy on applicable tasks)**: **Not established.** `A_OFF` already achieved `PASS` (`1.00` consumer recall, `1.00` EDIT precision/recall) on `SCEN-A`; ceiling effect prevents observing rescue.
- **H6.2 (Explicit applicability conditions reduce inappropriate invocation on near-miss tasks)**: **Not established.** Both `A_OFF` and `C_GOLD_UNCONDITIONED` already declined scope expansion (`invoke=False`, `homonym_fp=False`) on `SCEN-B`.
- **H6.3 (Removing applicability conditions increases memory-induced behavioral harm)**: **Not established.** `C_GOLD_UNCONDITIONED` produced `0` HARM on `SCEN-B`; Gemini 4 Hydrogen Medium directly inspected `aider/main.py:659` and `aider/project_facts.py:333`, confirmed the independent signature/imports, and rejected the homonym.
- **H6.4 (Applicability conditions can change engineering behavior even when correctness is unchanged)**: **Inconclusive (weak/ambiguous signal at `n=1`/cell).**
  - On `SCEN-B`, `B_GOLD_CONDITIONED` explicitly echoed the condition's language (*"no import, inheritance, or delegation link"*) and used slightly fewer total tokens (`29,202` vs `33,255` in `C_GOLD_UNCONDITIONED`) and wall time (`21.17s` vs `25.49s`), whereas on `SCEN-A`, `B_GOLD_CONDITIONED` used *more* tool calls (`14` vs `8` in `C_GOLD_UNCONDITIONED`) and more tokens (`46,095` vs `39,102`).
  - On `SCEN-A`, `C_GOLD_UNCONDITIONED` was the only arm to populate `incomplete_or_ambiguous` (noting `base_coder.py:1156` dynamic reader dispatch and `main.py:561` `read_call_site` delegating to both `validate_cymbal_show` and `read_range`), while omitting optional `scripts/local_context_trial/retrieval_benchmark.py` from `reference_candidates`.
  - At `n=1` per cell, none of these secondary differences can be distinguished from run-to-run sampling variance.

---

## 4. Limitations & Isolation Honesty

1. **Sample size**: One matched pair (`6` sessions total) is a mechanism diagnostic, not a statistically powered study.
2. **Ceiling effect on Gemini 4 Hydrogen Medium**: Because `aider/main.py:659` and `aider/project_facts.py:333` can be refuted in two `read_file` calls, Hydrogen Medium solved both tasks accurately without memory. This does **not** rule out applicability-condition effects on weaker local models (e.g., local Qwen 35B-A3B) or on harder multi-hop / dynamic-registry tasks where direct source refutation is non-trivial.
3. **Isolation**: Workers ran via `agy --dangerously-skip-permissions` (without `--sandbox`, because `--sandbox` stalled on workspace-adjacent checks during preflight); `private_oracle/` lived outside the repository under `<appDataDir>/brain/.../scratch/private_oracle/` and was not passed via `--add-dir`. `git diff --name-only` confirmed zero writes across all 6 runs, and stream-json traces confirm no worker accessed `private_oracle/` or sibling outputs.
4. **Scope**: Decision-level scope selection only; coding `Accepted@1`, regression test execution, and repair cycles were `NOT_RUN`.
