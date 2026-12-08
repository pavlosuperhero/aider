# Independent Pre-Dispatch Review (Gemini 4 Carbon Medium)

- **Timestamp (UTC)**: 2026-12-08T11:40:57.251837+00:00
- **Effective Model**: `gemini-4-carbon-medium`
- **Conversation ID**: `05807f76-2171-4d7a-bc8d-209488acd68c`
- **Wall Time**: `229.55s`
- **Usage**: `{"input_tokens": 29049, "output_tokens": 27136, "thinking_tokens": 23102, "cache_read_tokens": 0, "total_tokens": 56185}`

---

# Independent Review — DAEDAL Real Engineering Experience Utility Trial V3

## 1. Task Fairness & Completeness (`T1`, `T2`)

### Strengths
- Public module paths, frozen dataclass schemas, type literals, CLI flags (`--edit-scope` / `--no-edit-scope`, `--session-memory` / `--no-session-memory`), default-off invariance, and `allowed_write_paths` are clearly enumerated for both tasks.
- `T2` note: `aider/hooks.py` is mentioned in the `T2` Objective ("integrated with `aider/args.py`, `aider/hooks.py`, and `aider/coders/base_coder.py`") while omitted from `allowed_write_paths`; clarify explicitly that `TestRunObservation` is imported read-only from `aider/hooks.py` and `aider/hooks.py` must not be modified.

### Blocking Defects
1. **Unstated / asymmetric error & staleness contracts in `T2` vs. `hidden_test_t2.py`:**
   - **Asymmetric path-traversal validation (`create_session` vs. `resume`):** `T2` specifies session-ID path-traversal validation under `JsonSessionStore`, while `create_session` constructs an in-memory `SessionState` prior to `checkpoint()`. Yet `hidden_test_t2.py` (`test_t2_worktree_mismatch_isolation_and_path_traversal`) asserts `with pytest.raises(ValueError): mgr_a.create_session("Bad", session_id="../escape")` (eager `ValueError` in `SessionMemoryManager.create_session` before touching the store) and immediately asserts `mgr_a.resume("../escape")` *does not raise* and instead returns `SessionLoadResult` with `status in ("UNAVAILABLE", "CORRUPT", "NOT_FOUND")` and `state is None`. A compliant implementation that validates inside `JsonSessionStore` (or raises consistently on both) will fail hidden acceptance.
   - **HEAD drift when file hash is unchanged:** `T2` states that `resume` "revalidates file hashes and `head_commit` so changed files or changed `HEAD` mark *affected* observations `STALE`." In `test_t2_stale_file_hash_and_head_drift`, `mod.py` is restored back to its original bytes (`X = 1\n`, matching `source_hash`) before calling `mgr.resume("s-stale", current_head_commit="bbb222")`, which asserts `observations[0].status == "STALE"`. If `HEAD` drift must invalidate *all* `VERIFIED` observations even when their individual `source_hash` still matches disk, `T2` must state that explicitly rather than saying "affected observations."
   - **Fail-closed `state=None` invariant & `Coder` enabled return contract:** `hidden_test_t2.py` asserts `res.state is None` on `WORKTREE_MISMATCH` and `CORRUPT`/`UNAVAILABLE`; `T2` should explicitly state that `SessionLoadResult.state` must be `None` whenever `status != "OK"`, and specify the return types/default store location of `Coder.checkpoint_session_state()` and `Coder.resume_session_state(session_id)` when `self.session_memory` is `True` (and `T1` should state the default candidate set when `Coder.resolve_edit_scope(..., candidates=None)` is called).
2. **Leakage of historical implementation procedures into `TASKS.jsonl` (`A_OFF` ceiling-effect risk):**
   - While observable product invariants must stay in `TASKS.jsonl` for fairness, both task prompts currently spoon-feed the historical *mechanisms/remedies* from the episodes directly to `A_OFF`:
     - `T1` names internal `aider/local_callers.py` helpers (`discover_related_callers`, `select_target_definitions`, `is_test_path`) beyond the public `CallerFinder` dependency and prescribes the exact `R-004`/`R-015` heuristics ("zero lexical/sub-token overlap", "filter C/C++ `ALL_CAPS` macros", "Python AST import/delegation verification").
     - `T2` prescribes the exact `R-016` mechanics (`supporting -rA / FAILED ... / PASSED ... / SKIPPED ...`, deselection/skip/omission rules) rather than stating the behavioral postcondition ("previously recorded failing test nodes remain unresolved until explicitly observed passing; an aggregate zero exit code alone never clears unexecuted or non-passing prior failures").
   - *Remediation:* State **observable domain contracts** in `TASKS.jsonl` (so `A_OFF` has every product requirement needed to pass hidden tests) while leaving internal helper selection and historical edge-case recipes to engineering judgment / `MEMORY_PACKETS.jsonl`.

---

## 2. Memory Packet Suitability (`MEMORY_PACKETS.jsonl`)

### Structural & Budget Checks
- **Budgets respected:**
  - `T1`: Arm A = `0` chars; Arm B = `1,687` chars ($\le 1,800$); Arm C = `3,923` chars ($\le 4,000$).
  - `T2`: Arm A = `0` chars; Arm B = `1,782` chars ($\le 1,800$); Arm C = `3,770` chars ($\le 4,000$).
- **Prefix invariant (`Arm C` starts with `Arm B`):** Verified exact character-for-character prefix match for both `T1` and `T2`.
- **Counterexamples & transfer limits:** Accurately preserved in Arm B and Arm C — including `R-004`'s precision/coverage trade-off (`17/20 -> 15/20` at `82a0021`), `R-015`'s bidirectional Cymbal vs. builtin split (`1.00 vs 0.50` transitive, `0.50 vs 1.00` alias, single fixture/category), `R-005`'s single-pilot vs. C2 replay divergence (`12/30` Cymbal vs. `20/30` passive), `R-017`'s explicit transfer boundary (`Git commits != session checkpoints`), and `R-020`'s offline fixture boundary.

### Blocking Defect
3. **Forward-engineered task/test coaching inside `C_GOLD_EVIDENCE` ("Implication" blocks):**
   - Pre-task memory packets must represent *historical* evidence written before `T1`/`T2` existed. However:
     - `T2` `C_GOLD_EVIDENCE` Item 2 ("Implication for session working memory") explicitly names `T2`'s newly designed API types, parameter names, and status literals: *"bind `TestRunObservation` promotion to `candidate_sha256` matching the current snapshot digest (`current_candidate_sha256`)... mark observations `STALE` and refuse to promote session status to `VERIFIED`."*
     - `T2` `C_GOLD_EVIDENCE` Item 1 uses the exact three node strings (`tests/test_a.py::test_bug`, `tests/test_a.py::test_other`, `tests/test_a.py::test_unrelated`) and 3-step sequence asserted verbatim in `hidden_test_t2.py::test_t2_pytest_node_identity_rejects_omitted_or_skipped_red_node`.
     - `T1` `C_GOLD_EVIDENCE` Item 1 references `T1`'s target `EDIT` bucket directly (*"keep unresolved collisions out of EDIT while preserving `INCOMPLETE` + ambiguity notes"*).
   - *Remediation:* Rewrite the `C_GOLD_EVIDENCE` "Implication" lines (and `T2` Item 1 example node IDs unless verbatim from commit `f4968be`) using strictly pre-task historical terminology from `aider/tdd.py`, `aider/local_callers.py`, and `test_local_context_trial.py`, with zero references to `T1`/`T2`'s new API parameter names (`candidate_sha256`, `current_candidate_sha256`, `STALE`, `EDIT`) or hidden-test fixture strings.

---

## 3. Independent Evaluator & Mutation Checks (`a`–`d`)

### Strengths
- Validation checks `(a)` base non-zero + empty-patch rejection, `(b)` reference hidden pass, `(c)` reference regression pass (`20.19s` for `T1`, `86.92s` for `T2`), and `(d)` three core mutations per task (`m1`–`m3`, including `scope_violation`) all behave as expected.

### Blocking Defects
4. **`hidden_test_t2.py` never exercises `Coder` with `session_memory=True`:**
   - `test_t2_context_block_bounded_and_opt_in_disabled_default` only instantiates `coder_off` (`session_memory=False`) and checks `getattr(coder_off, "session_memory", False) is False`, `coder_off.checkpoint_session_state() is None`, and `coder_off.resume_session_state("s-ctx") is None`. A worker that stubs both `Coder` methods to unconditionally `return None` (and never wires `session_memory` into `Coder.__init__` / `aider/main.py`) passes `hidden_test_t2.py`.
   - *Also missing in `hidden_test_t2.py`:* `render_context_block` is not checked for explicit `HYPOTHESIS` / `STALE` labels (required by `T2`), `max_failed_attempts` / `max_observations` truncation bounds are untested, and there is no mutation `m4` testing model-narrative or failed-attempt promotion (`R-017`).
5. **`hidden_test_t1.py` `check_for_file_mentions` test (`R-005`) risks vacuous pass under `use_git=False`:**
   - In `test_t1_opt_in_cli_and_coder_disabled_default_and_mention_guard`, `Coder.create(..., fnames=[service.py], use_git=False, edit_scope=True)` runs with `coder_on.repo = None` and `wrapper.py` absent from `abs_read_only_fnames`. When `self.repo is None`, Aider's `get_all_relative_files()` does not discover untracked disk files like `wrapper.py` unless added to `abs_fnames` / `abs_read_only_fnames` — meaning `check_for_file_mentions` may never consider `wrapper.py` mentionable even if the worker completely omitted the `check_for_file_mentions` guard.
   - *Remediation:* Test inside an initialized Git worktree (or confirm a control mention *is* offered when `edit_scope=False` / for a non-`reference` tracked file) and add a mutation `m4_reattach_reference_mention` in `evaluator_validation.json` confirming `hidden_test_t1.py` rejects removal of the `check_for_file_mentions` guard. Add a check for `max_edit_files` enforcement during `promote_to_edit(..., approved=True)`.

---

## 4. Isolation Preflight & Comparability (`ISOLATION_PREFLIGHT.json`)

### Strengths
- Source commit (`880ccc8f...`), snapshot tree digest, all five trial/evaluator file SHA-256 digests, model/effort (`gemini-4-hydrogen-medium` / `medium`), billing route, wall/tool caps (`900s`, `50` tool calls), and read/write denial against main-repo `memory/episodes.jsonl`, `AGENTS.md`, sibling sentinel, and `v3_private` sentinel are pinned and logged.

### Blocking Defects
6. **Seatbelt `getcwd()` `Operation not permitted` error in worker sandbox:**
   - Probe `worker_write_own_file` (plus `deny_write_main_repo` and `deny_write_venv`) emitted:
     `shell-init: error retrieving current directory: getcwd: cannot access parent directories: Operation not permitted`
   - On macOS Seatbelt, `getcwd(3)` requires `(allow file-read-metadata)` (`stat`/`lstat`, *not* `file-read-data` directory listing) on every ancestor directory component from `/` down to the worker worktree. Without it, every subshell emits stderr noise and Python `os.getcwd()` / `Path.cwd()` / full `pytest` collection (`worker_exec_venv_pytest` only ran `pytest --version`, not an in-worktree test collection) or `git` commands can fail with `EPERM`.
   - *Remediation:* Grant `file-read-metadata` (while keeping `file-read-data` denied on `/private/tmp/daedal-v3-workers`) on exact ancestor path literals, verify clean `stderr == ""` on `worker_write_own_file`, and replace/supplement `pytest --version` with an actual in-worktree `pytest` test execution probe.
7. **Unverified leakage channels inside worker snapshot & `~/.gemini/*/brain/` transcripts:**
   - **Orchestrator & reviewer transcripts:** Probe `deny_read_private_sentinel` only verifies denial of `.../brain/24a2a9a2-.../scratch/v3_private/sentinel_private.txt`. Because `agy` requires access to parts of `~/.gemini/` for CLI auth/runtime, Seatbelt must deny **all** of `~/.gemini/antigravity/brain` and `~/.gemini/antigravity-cli/brain` (which contain orchestrator and reviewer `transcript.jsonl` logs holding `hidden_test_t1.py`, `hidden_test_t2.py`, and reference code!) as well as `~/.gemini/config/skills/reasoning-bank` and `~/.gemini/skills`, with explicit preflight probes confirming denial.
   - **In-snapshot / `.git` history scrubbing:** Preflight blocks `/Users/Pavlo_Fabuliak/Documents/Personal/aider/memory/episodes.jsonl` and `AGENTS.md`, but includes **no probe** verifying that the worker's *own* snapshot at `880ccc8f` lacks `./memory/`, `./AGENTS.md`, `./docs/tasks/*` (historical benchmark/trial reports cited in `MEMORY_PACKETS.jsonl`), and `.git` commit history containing those files (which `A_OFF` could otherwise read locally via `cat` or `git log -p`).

### Non-Blocking Comparability Notes
- **Concurrent scheduling (`max_concurrency: 3` vs. `T2` `86.92s` eval time):** Schedule concurrent workers in balanced `(A_OFF, B_GOLD_EPISODES, C_GOLD_EVIDENCE)` triads on the same task so host CPU/disk contention and API jitter affect all three arms equally.
- **Tool-call cap enforcement (`max_tool_calls: 50`) & global skills:** Confirm `max_tool_calls: 50` is enforced identically by the harness (and cannot be bypassed via `invoke_subagent`) and disable external knowledge/memory skills (`oracle`, `reasoning-bank`, `ein-*`) uniformly across arms so tool budgets and memory conditions are unconfounded. Re-freeze `ISOLATION_PREFLIGHT.json` digests after applying revisions.

---

## 5. Verdict

`REVISIONS_REQUIRED`

### Summary of Concrete Blocking Defects to Resolve Before Launch
1. **`T2` spec vs. `hidden_test_t2.py` contract mismatches:** Align `create_session` vs. `resume` path-traversal handling (`ValueError` vs. fail-closed `SessionLoadResult`), `HEAD`-drift staleness on unchanged file hashes, `state=None` on non-`OK` loads, and `Coder` enabled-mode return contracts.
2. **Procedural leakage in `TASKS.jsonl`:** Refactor `T1`/`T2` prompts to state observable product contracts without prescribing historical `R-004`/`R-015`/`R-016` helper names and edge-case heuristics to `A_OFF`.
3. **Task-tailored leakage in `MEMORY_PACKETS.jsonl` (`C_GOLD_EVIDENCE`):** Remove `T1`/`T2` API identifiers (`TestRunObservation`, `candidate_sha256`, `current_candidate_sha256`, `STALE`, `EDIT`) and `hidden_test_t2.py`-matching fixture node names from Arm C's "Implication" blocks so Arm C contains strictly pre-task historical evidence.
4. **Evaluator coverage gaps (`hidden_test_t1.py`, `hidden_test_t2.py`):** Add an enabled-mode (`session_memory=True`) `Coder` roundtrip test + `HYPOTHESIS`/`STALE` context-block assertions in `hidden_test_t2.py`; run `T1`'s `check_for_file_mentions` test with `use_git=True` (or verified mentionable candidates) plus a corresponding mutation check so `R-005` cannot pass vacuously.
5. **Seatbelt `getcwd()` failure & missing transcript/snapshot isolation probes (`ISOLATION_PREFLIGHT.json`):** Fix parent-directory `file-read-metadata` so `getcwd()` succeeds cleanly, probe an actual in-worktree `pytest` run, probe denial of `~/.gemini/antigravity/brain`, `~/.gemini/antigravity-cli/brain`, and `~/.gemini/*skills*`, and probe absence of `memory/`, `AGENTS.md`, `docs/tasks/*`, and `.git` episode history inside the worker snapshot itself.


---

## Pre-Freeze Revision Resolution (Applied Before Dispatch)

All 5 blocking defects raised by Gemini 4 Carbon Medium were resolved and re-verified prior to freezing:

1. **T2 contract alignment**: Clarified `aider/hooks.py` is read-only (`TestRunObservation`), `create_session` raises `ValueError` on unsafe session IDs while `resume` fails closed with `state=None`, `HEAD` drift marks all `VERIFIED` observations `STALE`, and specified `Coder` enabled-mode return contracts (`Coder.checkpoint_session_state`, `Coder.resume_session_state`, `Coder.resolve_edit_scope(..., candidates=None)`).
2. **Removed procedural leakage from `TASKS.jsonl`**: Refactored T1 and T2 to state observable domain contracts without prescribing internal `aider/local_callers.py` helper names or `R-004`/`R-015`/`R-016` recipes.
3. **Removed forward-engineered API/fixture leakage from `C_GOLD_EVIDENCE`**: Rewrote Arm C evidence blocks in strictly pre-task historical terminology (T1 Arm B `1,716` chars, Arm C `3,874` chars; T2 Arm B `1,782` chars, Arm C `3,509` chars; exact Arm B prefix invariant verified).
4. **Closed evaluator coverage gaps**: Upgraded T1 `check_for_file_mentions` test to `use_git=True` with non-vacuous OFF control + `max_edit_files` promotion cap + `m4_reattach_reference_mention`; upgraded T2 to test `Coder(..., session_memory=True)` roundtrip, `HYPOTHESIS`/`STALE` context labels, truncation bounds, and `m4_model_narrative_promotes`. Re-validation passed `(a)` base red, `(b)` reference green, `(c)` full regressions green (`19.06s` T1, `86.90s` T2), and `(d)` `4/4` mutations rejected per task.
5. **Upgraded Seatbelt isolation & scrubbing**: Fixed parent `file-read-metadata` for clean `getcwd()` (`stderr == ""`), added in-worktree `pytest` probe, denied `~/.gemini/antigravity/brain`, `~/.gemini/antigravity-cli/brain`, `~/.gemini/config/skills`, and `~/.gemini/skills`, and scrubbed `docs/tasks/`, `AGENTS.md`, `CLAUDE.md`, `GEMINI.md` from `SOURCE_MANIFEST.json` (`347` files, tree SHA-256 `9be36495a465a921d7f277ac106926118901b533352d7322d7929e004b3744aa`). Re-ran `v3_runner.py preflight`: **13/13 PASS**.

Materials frozen at `ISOLATION_PREFLIGHT.json` digests before first worker dispatch.
