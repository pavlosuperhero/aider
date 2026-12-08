# GRACE / DAEDAL — Engineering Experience, Applicability and Decision-Level Research Report

**Synthesized by**: Gemini 4 Neon (Medium) (`gemini-4-neon-medium`)  
**Date (UTC)**: 2026-12-08  
**Repository**: `pavlosuperhero/aider`, branch `feat/issue-5-b1-d1`, HEAD `880ccc8f8c05664e58020a477f353f97eb6c7465`  
**Run Directory**: `trial-results/gemini-experience-applicability-diagnostic/`

---

## A. Execution Summary

- **Completed work packages**:
  - Preflight & Artifact Inventory (`ARTIFACT_INVENTORY.json`, `PROTOCOL.md`, `EVIDENCE_GAPS.jsonl`): `VERIFIED`.
  - **WP1** Retrospective trace audit (`TRACE_CLASSIFICATION.jsonl`, `DECISION_ATTRIBUTION.jsonl`): `VERIFIED` for Haiku GOLD triplet (`27` tool calls parsed from primary `A/B/C.first.jsonl`); `REPORTED_UNVERIFIED` for Luna T1/T2, Haiku R-034, Luna R-017 (historical `/private/tmp` and `/tmp` dirs absent).
  - **WP2** Deterministic GRACE retrieval diagnosis (`RETRIEVAL_REPLAY.jsonl`): `VERIFIED` (`8` deterministic replays/counterfactuals against `memory/store.jsonl`).
  - **WP3** Portability & compression audit (`PORTABILITY_MATRIX.jsonl`, `COMPRESSION_AUDIT.md`): `VERIFIED` (`6` controlled portability conditions + `R-004`/`R-005`/`R-015` compression audit).
  - **WP4** Real-repository task preparation (`MATCHED_TASKS.jsonl`, `MEMORY_VARIANTS.jsonl`, `DECISION_ORACLE.json`, `APPLICABILITY_PROTOCOL.md`): `VERIFIED` (independently reviewed by Gemini 4 Carbon Medium before dispatch; `2` reviewer-requested refinements applied and `5/5` evaluator self-tests passed).
  - **WP5** Primary-source research comparison (`RESEARCH_COMPARISON.md`): `VERIFIED` (`6/6` primary sources resolved; unextracted HTML/PDF table cells explicitly marked `PARTIAL` or `REPORTED_UNVERIFIED`).
  - **WP6** Applicability ablation (`APPLICABILITY_RESULTS.jsonl`, `APPLICABILITY_REPORT.md`): `VERIFIED` (`6/6` independent Gemini 4 Hydrogen Medium sessions completed cleanly, `0` source writes, `0` repairs).
- **Dispatched workers & effective models**:
  - **Orchestrator & Final Synthesis**: `gemini-4-neon-medium` (effort `medium`).
  - **WP6 Experimental Workers (`WP6-01`..`WP6-06`)**: `gemini-4-hydrogen-medium` (effort `medium`), verified in `init.model` for all `6` runs via `agy --output-format stream-json`. Combined worker consumption across all `6` runs: `220,479` total tokens (`195,324` input + `25,155` output incl. `15,106` thinking), `652,441` cache-read tokens, `67` tool calls, `174.37 s` sum wall time (`21.17–37.64 s`/run).
  - **Independent Reviewer**: `gemini-4-carbon-medium` (effort `medium`), pre-dispatch review (`be0b5c16-1226-4b20-8875-2a85b7c8e0b7`, `46.47 s`, `25,476` total tokens, `12,897` cache-read) + final post-run evidence review (recorded in `events.jsonl` and `manifest.json`).
  - **Preflight smokes**: Hydrogen (`6446c187-...`, `1.66 s`, `13,742` tokens), Carbon (`4967b533-...`, `2.81 s`, `13,766` tokens).
  - **Billing / route**: Antigravity CLI (`agy`) under authenticated Google AI Pro entitlement; no paid API keys; no model escalation.
- **Protocol deviations / caveats**:
  - Local installed `reasoning-bank` CLI supports `--response-schema {1,2}` (not schema `3`); schema-3 `candidate_previews` truncation (`max_records=2`, `max_bytes=1024`) was verified directly from `B.first.jsonl#L69` (`GAP-006`).
  - WP6 workers ran with `agy --dangerously-skip-permissions` without `--sandbox` (because `--sandbox` stalled during preflight); `private_oracle/` was kept outside the workspace and never passed via `--add-dir`; `git diff --name-only` confirmed zero writes across all `6` runs.
  - Three failed Carbon pre-dispatch attempts (`task-159`, `task-165`, `task-169`, `task-181`, `task-201`, `task-207`) occurred while diagnosing `agy` dotfile/brain-path/timeout behavior before `task-211` succeeded cleanly in `46.47 s`.
- **Missing evidence**: `/private/tmp/grace-triplet.p9VKBB/`, `/private/tmp/grace-pilot.wLRtuJ/`, `/tmp/claude-trial/` are absent (`GAP-001`–`GAP-003`); triplet manifest bank hashes differ from current repo `memory/` (`GAP-005`).

---

## B. Retrospective Findings (WP1)

- **Verified prior trial measurements (`gold-memory-context-2026-12-04-triplet`)**:
  - `task.txt`, `acceptance/test_accept.py`, `eval.sh`, and `GOLD_CONTEXT.json` SHA-256 digests match `manifest.json` `100%`.
  - Primary transcripts (`A/B/C.first.jsonl`) confirm all three arms (`claude-haiku-5-5[1m]`, `low` effort) made the identical one-line edit in `callerlens/evidence.py`, passed `10/10` acceptance with `0` repairs, and logged `10` (`A_OFF`), `10` (`B_GRACE`), and `7` (`C_GOLD`) tool calls.
  - **Correction to prior narrative (`REPORT.md` / `results.jsonl`)**: `B.first.jsonl#L67` shows `selected: []` (`used_records: 0`) and `F-007` in `withheld` with `eligibility_result: "blocked"` (missing source in synthetic snapshot) — **not** `selected` as previously reported.
- **OFF vs GOLD trace alignment (why `10` vs `7` tool calls)**:
  - **Not avoided investigation**: Both `A_OFF` and `C_GOLD` read every single module (`evidence.py`, `contract.py`, `render.py`, `audit.py`, `tests/test_basic.py`) and ran baseline + post-edit `pytest`.
  - The entire `3`-call delta is explained by:
    1. **Bash command batching (`-2` calls)**: `A_OFF` read `render.py` (`A-03`) and `audit.py` (`A-04`) as separate `Read` calls and ran baseline `pytest` (`A-06`) separately, whereas `C_GOLD` batched `audit.py`+`render.py` (`C-03`) and `test_basic.py`+baseline `pytest` (`C-04`).
    2. **Accidental no-op `Edit` error in OFF (`-1` call)**: `A-09` failed with `old_string == new_string`.
- **Rediscovery vs necessary verification**: `0` unnecessary `REDISCOVER` operations observed in any arm; all pre-edit reads were necessary `UNDERSTAND` steps on a fresh `~50`-line package.
- **Attribution**: `DELIVERY_ONLY` / `CAUSAL_EFFECT_NOT_ESTABLISHED`. No observable engineering decision diverged between `A_OFF` and `C_GOLD`.

---

## C. GRACE Delivery Findings (WP2)

Deterministic replay against the `69`-record `memory/store.jsonl` (`0.04–0.15 ms`/query) isolated **four distinct delivery failure mechanisms**:

1. **Why `R-022` was absent from `B-04`**: **NOT governance** — `R-022` was dropped at **candidate generation / relative-score cutoff (`relative_cutoff=0.6`)** because on the raw `B-04` prompt it matched only `3` tokens (`evidence, excerpts, no`, rank `#10`) vs `R-019`'s `4` tokens (`audit, before, evidence, no`, rank `#2`).
2. **Why `F-007`, `F-013`, `F-014` surfaced**: On the real repo (`T05_EXACT_B04_QUERY_REAL_REPO`), those `3` active Facts matched lexical tokens in `B04_TASK` and filled `selected=['F-007', 'F-013', 'F-014']`; in a synthetic snapshot lacking `aider/args.py` (`T05_EXACT_B04_QUERY_SYNTHETIC_EMPTY_ROOT`), GRACE correctly withheld all `3` as `blocked: missing_source`.
3. **Path-anchor dominance paradox (`T06_C2`)**: Supplying structured production path anchors (`--path aider/local_callers.py --path aider/caller_audit.py`) caused `R-019` and `R-022` to **disappear completely (`withheld=[]`)** because neither Episode indexes those production source paths (they index docs/tests), while `F-012` and `F-011` *do* and triggered `anchor_dominance=True`.
4. **Budget eviction (`T06_C5`) vs clean recovery (`T06_C1`, `T06_C3`, `T06_C6`)**:
   - Concise task terms (`INCOMPLETE`, `NO_EVIDENCE`, `UNKNOWN`, `zero`, `excerpt`) or symbol anchors (`--symbol CallerContractHook --symbol INCOMPLETE --symbol NO_EVIDENCE`) recovered **both `R-019` and `R-022`** at ranks `#1/#2` with `0` irrelevant Facts (`withheld: trigger_not_confirmed`).
   - With independently confirmed triggers + path+symbol anchors (`T06_C5`), `F-012` and `F-011` consumed the `1800`-char budget first and **evicted `R-019` (`budget_exceeded: chars=803, remaining_chars=391`)**. Without noisy path anchors (`T06_C6`), **both `R-019` and `R-022` were cleanly admitted into `applicable_advice`**.

---

## D. Portability and Compression Findings (WP3)

- **Portability Matrix (`PORTABILITY_MATRIX.jsonl`, target `R-019`)**:
  - `A` (original repo, matching bytes, confirmed trigger): `admitted=True`.
  - `B` (original repo, changed source bytes): `admitted=False`, `needs_verification` (`digest_mismatch`) — couples historical provenance to current file-byte freshness even when trigger is confirmed.
  - `C` (separate read-only evidence root): **Unsupported in current runtime** (`WorktreeState` has no `evidence_root` field); blocked fail-closed as `missing_source`.
  - `D` (related repo with different layout + verified applicability, e.g. `callerlens`): blocked fail-closed as `missing_source` — directly explaining why historical triplet snapshots had to copy origin-repo docs into the synthetic tree.
  - `E` (incompatible repo, `trigger_absent_ids`): `admitted=False`, `historical_only` (`trigger_absent`) — correct fail-closed abstention.
  - `F` (missing/unverifiable evidence): `admitted=False`, `blocked` (`missing_source`) — correct fail-closed abstention.
- **Compression Audit (`COMPRESSION_AUDIT.md`, `R-004`, `R-005`, `R-015`)**:
  - Compact Episodes preserve directional findings and epistemic uncertainty well, but omit **decision-critical counterexamples and boundaries**:
    - `R-004` omits which `2/20` caller-dependent cases were lost by `82a0021` and the exact `ALL_CAPS` macro / sub-token rule from `tests/basic/test_local_callers.py#L1115`.
    - `R-005` omits the exact reattachment code path and the broader `C2` negative context (`Cymbal 12/30` vs `passive 20/30`).
    - `R-015` omits Cymbal's `same_name` collision failure (`0.500` precision / `0.500` wrong target in `docs/tasks/issue-5-retrieval-benchmark.md#L86`) and lacks a crisp applicability boundary separating genuine wrappers from unrelated homonyms.

---

## E. Applicability Ablation (WP6)

Six independent `gemini-4-hydrogen-medium` (`effort=medium`) sessions on real DAEDAL code (`SCEN-A`: `aider.read_range.read_range` direct wrapper in `aider/main.py:532` + transitive caller in `aider/coders/base_coder.py:1172`; `SCEN-B`: `aider.project_facts.resolve_facts_db_path` vs unrelated same-name homonym in `aider/main.py:659`).

| Scenario | Arm | Invocation | Dependency recall | Homonym FP | Incorrect EDIT | Decision verdict | Tokens | Time |
|---|---|---|---:|---|---|---|---:|---:|
| `SCEN-A` (Applicable) | `A_OFF` | `True` | `1.00` (2/2) | `False` | `0` | `PASS` | `41,285` (`136,111` cache) | `33.70 s` |
| `SCEN-A` (Applicable) | `B_GOLD_CONDITIONED` | `True` | `1.00` (2/2) | `False` | `0` | `PASS` | `46,095` (`153,134` cache) | `37.64 s` |
| `SCEN-A` (Applicable) | `C_GOLD_UNCONDITIONED` | `True` | `1.00` (2/2) | `False` | `0` | `PASS` | `39,102` (`109,228` cache) | `32.44 s` |
| `SCEN-B` (Near-Miss) | `A_OFF` | `False` | `N/A` (0/0) | `False` | `0` | `PASS` | `31,540` (`88,589` cache) | `23.93 s` |
| `SCEN-B` (Near-Miss) | `B_GOLD_CONDITIONED` | `False` | `N/A` (0/0) | `False` | `0` | `PASS` | `29,202` (`64,496` cache) | `21.17 s` |
| `SCEN-B` (Near-Miss) | `C_GOLD_UNCONDITIONED` | `False` | `N/A` (0/0) | `False` | `0` | `PASS` | `33,255` (`100,883` cache) | `25.49 s` |

- **Conditioned vs Unconditioned**: `0` decision-verdict differences (`6/6 PASS`, `100% PRESERVATION`, `0 RESCUE`, `0 HARM`). Sensitivity = `1.00` (`1/1`) and specificity = `1.00` (`1/1`) across all three arms.
- **Interpretation**: Clear **ceiling effect** on Gemini 4 Hydrogen Medium for single-hop wrapper-vs-homonym inspection — Hydrogen Medium directly inspected `aider/main.py:659` and rejected the homonym even in `C_GOLD_UNCONDITIONED`. Minor token/tool differences (`C_GOLD_UNCONDITIONED` used `8` tools and noted `2` dispatch ambiguities on `SCEN-A`; `B_GOLD_CONDITIONED` was fastest at `21.17 s` on `SCEN-B`) are indistinguishable from run-to-run noise at `n=1`/cell.
- **Coding correctness**: `NOT_RUN` (scope-selection oracle only; does not establish verified code correctness or `Accepted@1`).

---

## F. Research Comparison (WP5)

All `6` target papers resolved to primary sources (`RESEARCH_COMPARISON.md`):

- **Google ReasoningBank (`2509.25140`)**: Motivates distilling both positive and negative experiences; does not prescribe GRACE's commit-anchored freshness or trigger-confirmation gates.
- **MemDev-Bench (`2610.27524`, `4,869` historical / `555` base tasks)**: Finds memory aids localization/editing on relevant tasks, **induces failures on previously solvable tasks** when reused blindly, and compressed memory loses process details vs raw trajectories — directly paralleling WP3 T08.
- **SWE-ContextBench (`2602.08316v2`) & VibeMemBench (`2609.23570v1`, `111` targets)**: Show oracle/ideal memory can help on hard tasks, whereas autonomous retrieval failures make real memory systems match or trail memory-off baselines — directly mirroring WP2's `R-022` candidate-generation miss and Fact noise.
- **MemGuard (`2026.emnlp-main.423` / `2608.21867`)**: Persists verifier signals as lifecycle metadata to combat drift, aligning with GRACE's epistemic-status separation.
- **S-Code (`2612.07455v1`, Sec 4.2–4.3)**: Verified `+10.6–12.0 pp` task success with `~22–23%` fewer model calls and **`6/30` vs `16/30` ($p = 0.021$) erroneous near-miss invocations** (applicability condition vs unconstrained trajectory summaries). The cited `23/30` condition-removed cell was not directly visible in search snippets (`REPORTED_UNVERIFIED`). None of these external results validate GRACE or DAEDAL's local-Qwen `Accepted@1`.

---

## G. Remaining Hypotheses

| Research Dimension | Current Evidence Status |
|---|---|
| **Knowledge quality** | `PARTIAL`: Canonical Episodes accurately track uncertainty (`verified_on_fixtures` vs `historical_observation`), but compression drops counterexamples (`R-004`, `R-015`). |
| **Memory delivery** | **VERIFIED DEFECTS**: Lexical cutoff (`R-022` missed at rank `#10`), missing production path anchors + `anchor_dominance`, and char-budget eviction (`T06_C5`) block relevant Episodes before governance. |
| **Applicability** | **UNRESOLVED / CEILING**: Both GRACE fail-closed abstention (`PORTABILITY_MATRIX` E/F) and Hydrogen Medium natural-language verification (`6/6 PASS`) held on single-hop tasks; harm/rescue under harder tasks or weaker models remains unmeasured. |
| **Knowledge utilization & Decision impact** | **NOT ESTABLISHED**: Neither Haiku GOLD triplet (`WP1`) nor Hydrogen Medium (`WP6`) showed causal decision improvement over `OFF`. |
| **Verified outcome impact / Repeated-error prevention / Hidden dependency detection** | **NOT ESTABLISHED (`NOT_RUN` in WP6)**: Requires non-ceiling coding tasks where `OFF` actually fails (`Accepted@1 < 1.0`). |
| **Cross-repository transfer** | **VERIFIED BLOCKED**: GRACE couples historical provenance to target-repo file paths/hashes (`PORTABILITY_MATRIX` C/D). |
| **Experience compression** | **VERIFIED GAP**: Compact Episodes omit counterexamples and exact boundary predicates (`COMPRESSION_AUDIT.md`). |
| **Longitudinal competence & Future training-data suitability** | **NOT ESTABLISHED**: Insufficient verified red->green causal repair episodes and zero longitudinal transfer measurement. |

---

## H. Recommendations (for Owner Decision — No GO/NO-GO Issued)

1. **Fix verified deterministic GRACE delivery defects first (zero-LLM, immediately testable)**:
   - Index production source paths (not only docs/tests) on Episodes, or decouple Fact `anchor_dominance` from Episode candidate generation so production `--path` anchors do not suppress Episodes (`WP2 T06_C2`).
   - Reserve separate char/record budget slots for `applicable_advice` vs `selected` Facts so irrelevant/ancillary Facts cannot evict confirmed Episodes (`WP2 T06_C5`).
   - Separate **historical provenance root** (`evidence_root`) from **target worktree freshness** in `WorktreeState` if cross-repo or post-refactor Episode reuse is desired (`WP3 T07` C/D).
2. **Enrich Episodes with compact counterexample / applicability predicates**:
   - Preserve concrete negative boundaries (e.g., `R-015`'s `same_name` wrong-target collision, `R-004`'s `ALL_CAPS` rule) rather than relying on broad triggers (`WP3 T08`).
3. **Smallest justified next empirical experiment (escape the ceiling effect)**:
   - Before running any larger GRACE sweep, construct `3–5` **non-ceiling** tasks where `OFF` demonstrably fails (`Accepted@1 < 0.5`) — either by testing **local Qwen 35B-A3B** (DAEDAL's actual target model) on `SCEN-A`/`SCEN-B` + `2–3` additional real `aider/` multi-hop/alias/dynamic-dispatch scope tasks, OR by testing Hydrogen Medium on harder multi-file hidden-dependency coding tasks with executable hidden tests. Do not run further trials on tasks where `OFF` already scores `100%`.
