# Pre-Dispatch Independent Audit — GRACE Decision-Time Memory Activation V2.1 (`run-2026-12-09-dtm-v2-01`)

**Reviewer**: Gemini 4 Carbon (Medium)  
**Audit Scope**: Frozen pre-calibration package (`PROTOCOL.md`, `CHECKPOINT_SPEC.md`, `CANDIDATE_TASKS`, `MEMORY_PACKETS.jsonl`, `WORKER-VISIBLE RENDERINGS`, `EVALUATOR_VALIDATION.json`, `ISOLATION_PREFLIGHT.json`)

---

## 1. Historical Evidence & Candidate Diversity

- **Authentic Pre-Fix Grounding**: All four candidates (`T-C1`..`T-C4`) are pinned to distinct, authentic pre-fix parent commits (`d8bedb14`, `03ab39ed`, `5e5cd6b6`, `7ff8a629`) paired with verified historical repair commits (`7d6af8de`, `bf25a4e1`, `f4968be1`, `19492814`) and distinct scrubbed tree digests (`242`–`261` files). Prior pilot item `R-019` is properly isolated to Phase 0 deterministic smoke testing with zero new inference.
- **Mechanism Diversity**: The four tasks span genuinely distinct subsystems and failure modes:
  - `T-C1 (R-005)`: Regex order-of-operations (`re.sub` stripping `<<<<<<< SEARCH` before the edit-block guard) and missing read-only range exclusions in `base_coder.py::check_for_file_mentions`.
  - `T-C2 (R-018)`: Dual-channel message injection (`Commands.cmd_run` appending to `cur_messages` while `Coder.send_message` also assigns returned output to `reflected_message`) plus unbounded shell output.
  - `T-C3 (R-016)`: Aggregate exit-0 vs. per-node `PASSED` verification in `aider/tdd.py` (`TddController.on_test_result` and `TddConfig.from_args`).
  - `T-C4 (R-017)`: State interaction across retry turns between deferred `auto_commit`, `cmd_test`, and `Coder.dirty_commit` checkpointing an uncommitted failed candidate.

---

## 2. Worker-Visible Task Rendering & Answer Leakage

- **Study Metadata & Arm Blindness (Pass)**: None of the Turn 1 (`OFF`, `EARLY`, `EVENT`) or Turn 2 renderings leak arm names, timing hypotheses, calibration vs. trial phase, GRACE terminology, or hidden test filenames.
- **Root-Cause / Fix Blueprint Leakage & Diagnosis-Marker Contamination (Blocking Defects)**: Several `turn1_OFF` prompts over-specify internal mechanisms rather than external behavioral contracts, leaking the historical Episode's core lesson into `OFF` and contaminating frozen `diagnosis_marker` rules:
  1. **`T-C3` (`turn1_OFF` Req 1–4) leaks the full implementation blueprint**: It explicitly names `Phase.REPORT`, ANSI stripping, explicit per-node `PASSED` checks, `TddConfig.from_args`, and inserting `-rA` before `--`. This contains *more* implementation detail than Episode `R-016` itself (rendering `R-016` informationally redundant) and directly hands the worker the target named in `T-C3`'s `diagnosis_marker` (`TddConfig.from_args` + `-rA`).
  2. **`T-C4` (`turn1_OFF` Req 3–4) leaks the `R-017` `dirty_commits` retry trap**: Pointing directly to `dirty_commits` (*"even when `dirty_commits` is enabled. Preserve normal `dirty_commits` behavior for genuinely independent pre-existing dirty user changes"*) reveals the exact non-obvious interaction that `R-017` exists to warn about.
  3. **`T-C2` (`turn1_OFF` Req 1–2) leaks dual-channel cause while under-specifying a hidden numeric bound**: Req 1 explicitly states `"(not duplicated across chat history and reflected retry message)"`, giving away `R-018`'s core diagnosis (leaving `R-018` mainly as a `file:line` pointer). Conversely, Req 2 asks for `"a reasonable character cap"` while `PROTOCOL.md` §3 / hidden tests enforce a strict `<= 25,000`-char threshold—creating false-rejection/false-recurrence risk if a worker chooses e.g. `30,000`–`50,000` chars.
  4. **`T-C1` (`turn1_OFF` Req 2) contaminates `diagnosis_marker` branch (b)**: Naming internal attributes `local_caller_contract_hook.attached_paths`, `read_only_ranges`, and `_turn_auto_ranges` in the prompt invalidates branch (b) of `T-C1`'s `diagnosis_marker` (*"identifying either (a) ... or (b) `read_only_ranges`/`_turn_auto_ranges` paths missing from the exclusion set"*), since merely echoing the prompt's attribute list in code search would satisfy branch (b).

---

## 3. Decision Checkpoint & Ceiling Risk

- **Pilot Mistake Resolved**: Pinning scrubbed single-commit pre-fix snapshots ensures the historical fix is absent from source and git log. Matching all arms on a deterministic harness boundary (`agy` -> `git status --porcelain == ""` -> `agy --resume <conversation_id>`) avoids LLM-observer jitter and artificial context padding.
- **Step 1 Premature-Diagnosis Loophole (`decision_preceded_delivery` Risk)**: Step 1 instructs `"Do NOT edit any files in Step 1"`, but does **not** forbid reading or searching implementation files during Step 1 triage. Because read/search tools remain active in Turn 1, an eager worker inspecting `aider/tdd.py` or `base_coder.py` in Turn 1 can hit `diagnosis_marker` before Turn 2 dispatch, triggering `decision_preceded_delivery = true` and burning non-replaceable Phase F pairs as `UNSCORABLE`.
- **Resume Check Asymmetry**: `CHECKPOINT_SPEC.md` §4 defines `early_packet_truncation` (`conversation_id` resume failure or `cache_read_tokens == 0`) only for `EARLY`; Turn 2 resume/context-retention failure should be checked symmetrically across `OFF`, `EARLY`, and `EVENT`.
- **Ceiling Risk by Candidate (under current prompts)**:
  - **`T-C3`: Very High** — Prompt prescribes the exact fix; `OFF` will almost certainly solve in one cycle with zero recurrence and minimal genuine rediscovery.
  - **`T-C4`: Moderate–High** — Naming `dirty_commits` in Req 3–4 removes most of the naive-deferral trap, though workers must still trace `send_message` vs. `dirty_commit` state across retries.
  - **`T-C2`: Moderate** — Dual-insertion mechanism is disclosed in Req 1, though preserving `/test`, `/run`, `io.tool_output`, and `test_result_hooks` simultaneously still requires multi-file plumbing.
  - **`T-C1`: Low–Moderate** — Strongest candidate as written because neither `turn1_OFF` nor `R-005` giveaways the subtle `re.sub` before `'<<<<<<< SEARCH' in content` guard bug in `check_for_file_mentions`, though `R-005` itself offers relatively high-level guidance here.

---

## 4. Episode Parity & Isolation

- **Packet & Digest Parity (Pass)**:
  - Every `MEMORY_PACKETS.jsonl` SHA-256 and byte/char length (`1182`, `1175`, `1065`, `1214` UTF-8 bytes) matches `CANDIDATE_TASKS` verbatim.
  - `turn1_OFF` and `turn1_EVENT` digests are byte-identical across all four tasks (`f94574e5...`, `56118e8b...`, `4765a9d8...`, `4d4daad6...`).
  - `turn2_no_packet` is byte-identical across all four tasks (`32a4b18c...`) for `OFF` and `EARLY`.
  - `EARLY` (Turn 1) and `EVENT` (Turn 2) wrap the verbatim Episode in identical `user`-role `<<<HISTORICAL_EPISODE>>>` / `<<<END_HISTORICAL_EPISODE>>>` delimiters.
- **Seatbelt Preflight (`13/13` Passed) & Residual Gaps**:
  - Verified read/write/pytest/agy execution in worker checkout and verified kernel-enforced denials for private evaluator sentinel, sibling worktree sentinel, `brain`, `reasoning-bank` skill, main repo (`memory/`, `AGENTS.md`, writes), `.venv` writes, plus scrubbed snapshot provenance.
  - **Two residual isolation checks to verify**:
    1. `PROTOCOL.md` §2 blocks `~/.gemini/config/skills`, whereas installed skills on macOS can also reside under `~/.gemini/skills` and `~/.gemini/antigravity-cli/skills` — ensure Seatbelt denies all three skill roots.
    2. All four Episode packets contain full `https://github.com/pavlosuperhero/aider/...` commit/issue URLs; because `agy` runs inside the sandbox (`worker_exec_agy_version: true`), outbound HTTPS is reachable. Even if the repo is private or rules forbid web/network tools, trace scoring must treat any `curl`/`python`/`git` network fetch as a hard protocol violation (or strip external URLs symmetrically from frozen packets if schema permits; if packets must remain verbatim from `episodes.jsonl`, enforce deterministic command-log rejection on network tool calls).

---

## 5. Evaluator Validity & Telemetry

- **Oracle Validation (`16/16` Passed)**: `EVALUATOR_VALIDATION.json` confirms every task satisfies all four necessary checks: (1) pinned base fails hidden recurrence assertions while passing public regression tests (ensuring Step 1 `baseline_test_cmd` passes cleanly), (2) historical fix passes all hidden + regression suites, (3) incomplete partial-fix mutations are rejected and flagged as recurrences, and (4) out-of-scope edits (`README.md`) are rejected.
- **Untracked-File Patch Application Check**: `PROTOCOL.md` §3 defines acceptance by applying the worker's final `git diff` onto a fresh snapshot, while prompts instruct workers to `"Add deterministic unit tests"` and `"do NOT run git commit"`. Plain `git diff` omits newly created untracked files (`tests/basic/test_*.py` or untracked out-of-scope files). Ensure the harness captures untracked files (`git status --porcelain` / `git add -N`) for both patch application and scope-violation checks.
- **Token Telemetry (`stream-json` `result.usage`)**:
  - Summing per-invocation incremental `result.usage` across Turn 1 and Turn 2 (`agy --resume`), keeping `thinking_tokens` as a non-double-counted subset of `output_tokens`, and keeping failed/timed-out/unscorable slots in aggregate arm numerators are all methodologically sound.
  - **One schema check**: Confirm from `dtmp-01` receipts that `agy` reports `result.usage.input_tokens` inclusive of `cache_read_tokens` (Gemini `promptTokenCount` semantics). If `input_tokens` reports *uncached-only* tokens, `total_tokens = input_tokens + output_tokens` would undercount cached Turn 2 context and bias `EARLY` vs. `EVENT`.

---

## 6. Verdict

**`REVISE_BEFORE_DISPATCH`**

### Exact Blocking Defects to Resolve Before Freezing & Launching Phase B

1. **De-leak `turn1_OFF` task prompts so they state behavioral invariants rather than Episode root causes/fixes**:
   - **`T-C3`**: Remove `TddConfig.from_args`, `-rA` before `--`, `Phase.REPORT`, and ANSI-stripping mechanics from Requirements 1–4. State the behavioral requirement instead (e.g., advancing `--tdd` from red to green must verify that every recorded red pytest test node explicitly passed in the run—even under default `--tdd` pytest flags where passing node lines may otherwise be omitted or colored—and must not advance when a red node is deselected, skipped, xfailed, or xpassed, while allowing unrelated skips). *(Re-verify compatibility with `test_from_args_enables_per_node_pytest_outcomes`.)*
   - **`T-C4`**: Remove explicit mention of `dirty_commits` from Requirements 3–4. State the git-history invariant instead: under `--auto-commits --auto-test --test-cmd`, failed candidate edits must never be committed prior to test execution or as intermediate commits across retry turns (committing only the passing repaired edit), while preserving existing commit behavior for pre-existing uncommitted user changes made before Aider's turn.
   - **`T-C2`**: Replace `"not duplicated across chat history and reflected retry message"` in Req 1 with external request-level phrasing (`"delivered once rather than duplicated in outbound model request messages on retry"`), and specify an explicit upper bound or target range in Req 2 (e.g., `"bounded to at most ~20,000 characters using head+tail truncation"`) so valid fixes cannot fail the hidden `25,000`-char assertion by guessing a larger cap.
   - **`T-C1`**: Replace private attribute names (`local_caller_contract_hook.attached_paths`, `read_only_ranges`, `_turn_auto_ranges`) in Req 2 with feature-level descriptions (`read-only caller contract attachments, explicit read-only line-range files, and automatic turn read-range attachments`), **or** tighten `T-C1`'s `diagnosis_marker` to require inspecting `check_for_file_mentions` and identifying *why* exclusion failed in code rather than merely searching prompt-given attribute names.
2. **Close the Step 1 premature-diagnosis loophole**: Add an explicit instruction to Step 1 across all tasks prohibiting reading or searching source implementation files during Turn 1 (`"In Step 1, run ONLY the baseline pytest command and list candidate modules/files from the task description without reading or searching source files yet"`), and apply Turn 2 resume/context-retention validation symmetrically across `OFF`, `EARLY`, and `EVENT`.
3. **Verify untracked-file handling & skill-directory Seatbelt coverage**: Confirm the evaluator captures untracked worker files (`git status --porcelain` / `git add -N`) for diff application and scope checks, confirm Seatbelt also denies `~/.gemini/skills` and `~/.gemini/antigravity-cli/skills`, and recompute prompt digests + `EVALUATOR_VALIDATION.json` after the prompt updates.

