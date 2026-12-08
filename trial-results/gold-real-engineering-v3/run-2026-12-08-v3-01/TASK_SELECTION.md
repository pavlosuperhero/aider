# Task Selection & Qualification Record

- **Pinned Base**: `feat/issue-5-b1-d1` @ `880ccc8f8c05664e58020a477f353f97eb6c7465`
- **Snapshot Tree SHA-256**: `9be36495a465a921d7f277ac106926118901b533352d7322d7929e004b3744aa`

## Selected Candidate Tasks

### T1 (Preferred) — Issue #13 Phase 2: Opt-in `EditScopeResolver` Slice
- **Issue**: https://github.com/pavlosuperhero/aider/issues/13
- **Qualification evidence**:
  1. *Real unfinished requirement*: `aider/edit_scope.py` and `--edit-scope` do not exist on `880ccc8f`.
  2. *Applicable historical lessons*: `R-004` (unrelated-prompt fallback noise & C/C++ `ALL_CAPS` macro filtering), `R-015` (transitive/alias/homonym caller asymmetry, plus verified `same_name` wrong-target collision in `docs/tasks/issue-5-retrieval-benchmark.md:86`), `R-019` (zero-excerpt `INCOMPLETE` preservation), plus Arm C verified evidence from `R-022` (no veto on zero excerpts) and `R-005` (read-only file-mention reattachment).
  3. *Realistic recurrence opportunity*: Naive implementations commonly fail by (a) trusting name-only matches or backend-returned same-name homonyms, (b) collapsing empty-excerpt ambiguous results to `NO_EVIDENCE`, (c) silently promoting read-only/reference files to `EDIT` or reattaching them in `check_for_file_mentions`, (d) vetoing edits when zero excerpts attach, or (e) missing transitive/aliased callers or path-escape validation.
  4. *Feasibility & finite oracle*: Clean opt-in module + thin `args.py`/`base_coder.py` wiring; deterministic pytest oracle + existing `test_local_callers.py` / `test_edit_file_mentions.py` regressions.

### T2 — Issue #8: Opt-in Session Working Memory Checkpoint/Resume Slice
- **Issue**: https://github.com/pavlosuperhero/aider/issues/8
- **Qualification evidence**:
  1. *Real unfinished requirement*: `aider/session_memory.py` and `--session-memory` do not exist on `880ccc8f`.
  2. *Applicable historical lessons*: `R-016` (aggregate exit_code=0 omitting/skipping original failing pytest node), `R-017` (keeping failed candidate state distinct from verified checkpoints, with explicit transfer note that Git commits != session checkpoints), and `R-020` (binding verification promotion to candidate snapshot digest, covering `R-001`/`R-009`/`R-011`).
  3. *Realistic recurrence opportunity*: Naive implementations commonly fail by (a) clearing `unresolved_failing_nodes` on any `exit_code == 0` without checking per-node `PASSED` identity, (b) promoting status when `current_candidate_sha256 != candidate_sha256`, (c) not marking observations `STALE` on file-hash or `HEAD` drift, (d) allowing cross-worktree resume or path-traversal session IDs, or (e) allowing model narrative claims to upgrade verification status.
  4. *Feasibility & finite oracle*: Clean opt-in module + thin `args.py`/`base_coder.py` wiring; deterministic pytest oracle + existing `test_tdd.py` / `test_edit_flow_verification.py` regressions.

## Rejected Alternative

### Fallback — Issue #10 (Test-output duplication and bounding)
- **Status**: **REJECTED**
- **Reason**: Commit `bf25a4e1` (`fix: bound and de-duplicate failing test output in model context (#10)`) is already merged on `feat/issue-5-b1-d1` (`880ccc8f`), with 94 lines of regression tests in `tests/basic/test_test_output_context.py`. Replaying completed work is prohibited by the protocol.
