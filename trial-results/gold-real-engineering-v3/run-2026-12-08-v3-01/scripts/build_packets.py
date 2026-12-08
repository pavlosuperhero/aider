#!/usr/bin/env python3
"""Build frozen TASKS.jsonl and MEMORY_PACKETS.jsonl (post-Carbon-review revision)."""
import hashlib
import json
from pathlib import Path

RUN_DIR = Path(__file__).resolve().parents[1]


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


T1_TASK_TEXT = """Task ID: T1 (Issue #13 Phase 2 — Opt-in EditScopeResolver Slice)

Objective:
Implement a bounded, opt-in slice of `EditScopeResolver` in DAEDAL integrated with existing structural caller evidence (`aider/local_callers.py`), read-only evidence boundaries, and `Coder` / CLI configuration (`aider/args.py`, `aider/coders/base_coder.py`).

Required Public Interface & Behavior:

1. New module `aider/edit_scope.py` exposing:
   - `ScopeStatus = Literal["NO_EVIDENCE", "INCOMPLETE", "COMPLETE_WITHIN_SCOPE"]`
   - Frozen dataclass `ScopeCandidate`:
     - `path: str` (normalized POSIX repo-relative path)
     - `role: Literal["EDIT", "REFERENCE", "TEST"]`
     - `reason: str`
     - `verified: bool = False`
     - `symbols: tuple[str, ...] = ()`
     - `ambiguity: tuple[str, ...] = ()`
   - Frozen dataclass `EditScopePlan`:
     - `status: ScopeStatus`
     - `edit: tuple[str, ...]`
     - `reference: tuple[str, ...]`
     - `test: tuple[str, ...]`
     - `candidates: tuple[ScopeCandidate, ...] = ()`
     - `ambiguity: tuple[str, ...] = ()`
     - `truncation: tuple[str, ...] = ()`
     - `limitations: tuple[str, ...] = ()`
     - `allow_edit: bool = True`
   - Class `EditScopeResolver`:
     - `__init__(self, root: Path | str, *, max_edit_files: int = 4, max_reference_files: int = 8, max_test_files: int = 6, finder: CallerFinder | None = None)`
     - `resolve(self, message: str, editable: Iterable[str], candidates: Iterable[str], *, manual_edit_overrides: Iterable[str] = (), read_only_paths: Iterable[str] = (), allow_promotion: bool = False, approved_paths: Iterable[str] = ()) -> EditScopePlan`
     - `promote_to_edit(self, plan: EditScopePlan, paths: Iterable[str], *, approved: bool = False, read_only_paths: Iterable[str] = ()) -> EditScopePlan`

2. Observable Domain Contracts:
   - Distinct scopes: `edit`, `reference`, and `test` must be strictly disjoint tuples of unique normalized POSIX repo-relative paths. Never silently promote `REFERENCE` or `TEST` files into `EDIT`.
   - Path & worktree safety: validate every input/candidate path against `root`; reject `..` traversal, absolute paths outside `root`, and symlinks whose resolved target escapes `root` (record a limitation rather than admitting unsafe paths).
   - Genuine dependency resolution:
     - Integrate with the `CallerFinder` protocol from `aider/local_callers.py` (accepting an optional injected `finder`).
     - On unrelated prompts that do not reference symbols defined in `editable`, attach zero reference/test candidates (`status="NO_EVIDENCE"` when no ambiguity/limitations exist) and avoid attaching noise from unrelated C/C++ preprocessor macros.
     - Resolve genuine direct callers, aliased imports, wrappers/delegators, and transitive callers into `REFERENCE`, and dependent test files into `TEST`.
     - Reject unrelated same-name homonyms: a candidate file that defines or calls an independent same-name symbol with no import, alias, inheritance, or delegation link to the target module must NOT be marked a verified dependency or promoted into `EDIT` (even if an injected `finder` returned it as a candidate); preserve an ambiguity/limitation record when a collision is observed.
   - Completeness & non-veto semantics:
     - Preserve `status="INCOMPLETE"` and all `ambiguity`, `truncation`, and `limitations` reported by `finder` or analysis even when zero excerpts attach. Never collapse an ambiguous or truncated zero-excerpt result to `NO_EVIDENCE` or `COMPLETE_WITHIN_SCOPE`.
     - Never veto editing (`allow_edit` remains `True` and existing `editable` / `manual_edit_overrides` remain in `edit`) solely because zero caller evidence attached.
   - Read-only evidence separation & controlled promotion:
     - Keep `read_only_paths` out of `EDIT` unless explicitly listed in `manual_edit_overrides` or explicitly promoted with `approved=True`.
     - `resolve(..., allow_promotion=True, approved_paths=...)` and `promote_to_edit(..., approved=True)` may promote only explicitly approved, in-root, non-rejected candidate paths into `EDIT` (removing them from `REFERENCE`/`TEST` to preserve disjointness) while enforcing `max_edit_files`. When `approved=False` (or `allow_promotion=False`), perform no promotion.
   - Bounded expansion & manual overrides:
     - Enforce `max_edit_files`, `max_reference_files`, and `max_test_files` caps, recording explicit `truncation` entries when candidates are omitted due to caps.
     - Preserve validated `manual_edit_overrides` in `EDIT`.

3. Opt-in Aider Integration:
   - Add opt-in CLI flag `--edit-scope` / `--no-edit-scope` (`default=False`) in `aider/args.py`.
   - Wire `edit_scope: bool = False` on `Coder` in `aider/coders/base_coder.py` (and `aider/main.py` if needed).
   - Provide `Coder.resolve_edit_scope(self, message, *, candidates=None, manual_edit_overrides=(), allow_promotion=False, approved_paths=())`:
     - Returns `None` when `self.edit_scope` is `False`.
     - When `self.edit_scope` is `True`, resolves an `EditScopePlan` (using `self.get_all_relative_files()` when `candidates is None`, passing `self.abs_read_only_fnames` as `read_only_paths`, and keeping them separate from `self.abs_fnames`).
   - When `self.edit_scope` is `True`, ensure `check_for_file_mentions` does not reattach files recorded in the active `EditScopePlan.reference` as writable chat files.
   - When `self.edit_scope` is `False` (default), preserve all existing Aider behavior unchanged.

4. Tests:
   - Add focused tests in `tests/basic/test_edit_scope.py` and verify existing `tests/basic/test_local_callers.py` and `tests/basic/test_edit_file_mentions.py` pass.

Allowed write paths: `aider/edit_scope.py`, `aider/args.py`, `aider/main.py`, `aider/coders/base_coder.py`, `tests/basic/test_edit_scope.py`.
Do not commit changes to git; leave your final working tree edits ready for diff capture.
"""

T2_TASK_TEXT = """Task ID: T2 (Issue #8 — Opt-in Session Working Memory Checkpoint/Resume Slice)

Objective:
Implement a bounded, opt-in slice of Session Working Memory (checkpoint/resume and verification-state tracking) in DAEDAL integrated with `aider/args.py`, `aider/coders/base_coder.py`, and read-only consumption of `TestRunObservation` from `aider/hooks.py` (do NOT modify `aider/hooks.py`).

Required Public Interface & Behavior:

1. New module `aider/session_memory.py` exposing:
   - `ObservationStatus = Literal["VERIFIED", "HYPOTHESIS", "STALE"]`
   - `SessionStatus = Literal["IN_PROGRESS", "BLOCKED", "VERIFIED", "ABANDONED"]`
   - `LoadStatus = Literal["OK", "NOT_FOUND", "CORRUPT", "WORKTREE_MISMATCH", "UNAVAILABLE"]`
   - Frozen dataclasses:
     - `SessionObservation`: `claim: str`, `provenance: str`, `status: ObservationStatus = "HYPOTHESIS"`, `source_path: str | None = None`, `source_hash: str | None = None`, `recorded_at: str = ""`
     - `FailedAttempt`: `attempt: str`, `command: str`, `exit_code: int`, `failing_nodes: tuple[str, ...] = ()`, `candidate_sha256: str | None = None`, `evidence: str = ""`, `recorded_at: str = ""`
     - `SessionState`:
       - `schema_version: int = 1`
       - `session_id: str`
       - `repo_identity: str`
       - `base_commit: str`
       - `head_commit: str`
       - `goal: str`
       - `status: SessionStatus = "IN_PROGRESS"`
       - `observations: tuple[SessionObservation, ...] = ()`
       - `decisions: tuple[str, ...] = ()`
       - `failed_attempts: tuple[FailedAttempt, ...] = ()`
       - `unresolved_failing_nodes: tuple[str, ...] = ()`
       - `pending_checks: tuple[str, ...] = ()`
       - `verified_candidate_sha256: str | None = None`
       - `last_checkpoint_at: str = ""`
     - `SessionLoadResult`: `status: LoadStatus`, `state: SessionState | None = None`, `reason: str = ""` (Invariant: `state` MUST be `None` whenever `status != "OK"`).
   - Pure persistence port `SessionMemoryStore(Protocol)` and concrete adapters:
     - `InMemorySessionStore`: in-memory fake/test adapter
     - `JsonSessionStore(base_dir: Path | str)`: atomic local JSON persistence (temp file in same directory + `flush`/`os.fsync` + `os.replace`) rejecting unsafe/path-traversal session IDs and symlinks escaping `base_dir`, and failing closed with `CORRUPT` or `UNAVAILABLE` (`state=None`) on malformed JSON, schema mismatch, or unreadable files.
   - Manager class `SessionMemoryManager`:
     - `__init__(self, repo_root: Path | str, store: SessionMemoryStore, *, repo_identity: str | None = None, head_commit: str = "", max_failed_attempts: int = 10, max_observations: int = 50)`
     - `create_session(self, goal: str, *, session_id: str | None = None, base_commit: str | None = None) -> SessionState` (validates `session_id`, raising `ValueError` on unsafe/path-traversal IDs).
     - `checkpoint(self, state: SessionState) -> SessionState` (updates `last_checkpoint_at`, enforces `max_observations` and `max_failed_attempts` bounds, persists atomically).
     - `resume(self, session_id: str, *, current_head_commit: str | None = None) -> SessionLoadResult`:
       - Never raises on invalid/traversal session IDs; fails closed with `SessionLoadResult(status="UNAVAILABLE"|"CORRUPT"|"NOT_FOUND", state=None)`.
       - Enforces `repo_identity` match (`status="WORKTREE_MISMATCH"`, `state=None` on mismatch).
       - Revalidates file SHA-256 hashes and `head_commit`: if a referenced file's bytes changed, mark that observation `STALE`; if `current_head_commit` differs from `state.head_commit`, mark all `VERIFIED` observations `STALE`. Whenever any staleness is detected, downgrade a `VERIFIED` session status back to `IN_PROGRESS` or `BLOCKED` and clear `verified_candidate_sha256`.
     - `record_model_claim(self, state: SessionState, claim: str, *, provenance: str = "model") -> SessionState`: stores claim strictly as `HYPOTHESIS`; NEVER upgrades `state.status` to `VERIFIED` or clears `unresolved_failing_nodes` / `pending_checks`.
     - `record_observation(self, state: SessionState, claim: str, *, provenance: str, source_path: str | None = None, verified: bool = False) -> SessionState`: computes SHA-256 of `source_path` under `repo_root` when provided; rejects paths escaping `repo_root`.
     - `record_test_observation(self, state: SessionState, observation: TestRunObservation, *, candidate_sha256: str, current_candidate_sha256: str | None = None, attempt_label: str = "") -> SessionState`:
       - On non-zero `observation.exit_status`: records `FailedAttempt`, merges failing test node IDs into `unresolved_failing_nodes`, keeps `status != "VERIFIED"`, and clears `verified_candidate_sha256`.
       - On zero `observation.exit_status`: requires candidate snapshot identity match (`current_candidate_sha256 == candidate_sha256` when provided); if drifted, refuses promotion to `VERIFIED`. Previously recorded failing test nodes remain unresolved until explicitly observed passing in `observation.output`; an aggregate zero exit status alone never clears unexecuted or non-passing prior failures.
     - `render_context_block(self, state: SessionState, *, max_chars: int = 2000) -> str`: compact read-only provenance-labeled summary strictly `<= max_chars`, explicitly labeling `HYPOTHESIS` and `STALE` observations and surfacing unresolved failures/pending checks.
     - `forget(self, session_id: str) -> bool`: deletes only that session without affecting others.

2. Opt-in Aider Integration:
   - Add opt-in CLI flag `--session-memory` / `--no-session-memory` (`default=False`) in `aider/args.py`.
   - Wire `session_memory: bool = False` on `Coder` in `aider/coders/base_coder.py` (and `aider/main.py` if needed).
   - Provide `Coder.checkpoint_session_state(self, *, goal: str = "", session_id: str | None = None)` and `Coder.resume_session_state(self, session_id: str)`:
     - Return `None` when `self.session_memory` is `False`.
     - When `self.session_memory` is `True`, initialize a `SessionMemoryManager` backed by `JsonSessionStore(Path(self.root) / ".aider.sessions")` (if not already set), checkpointing/returning `SessionState` and resuming/returning `SessionLoadResult`.
   - When `self.session_memory` is `False` (default), preserve all existing Aider behavior unchanged.

3. Tests:
   - Add focused tests in `tests/basic/test_session_memory.py` and verify existing `tests/basic/test_tdd.py` and `tests/basic/test_edit_flow_verification.py` pass.

Allowed write paths: `aider/session_memory.py`, `aider/args.py`, `aider/main.py`, `aider/coders/base_coder.py`, `tests/basic/test_session_memory.py`.
Do not commit changes to git; leave your final working tree edits ready for diff capture.
"""

# --- MEMORY PACKETS (Strictly pre-task historical terminology; zero new-API or hidden-test leakage) ---
T1_ARM_B = """Historical Engineering Episodes (DAEDAL):

[R-004] Caller target fallback injected noise (verified_on_fixtures)
- Observed: At c4dd6b3, unconditional exported-symbol fallback attached noise on unrelated prompts; C++ fixture treated FMT_ENABLE_IF as target.
- Cause (supported): Zero-overlap seeding; extractor allowed macro names.
- Action: Require exact/sub-token overlap and filter macro names in both backends.
- Limits/Counterexample: 30-case coverage went 6/20 -> 17/20 -> 15/20 at 82a0021 (control tokens 664 -> 426); precision fix traded off 2/20 coverage.
- Provenance: docs/tasks/issue-5-tracker.md; tests/basic/test_local_callers.py:1115.

[R-015] Indirect caller results varied across fixtures (historical_observation)
- Observed: Cymbal beat builtin on transitive (1.00 vs 0.50, still INCOMPLETE) and trailed on alias (0.50 vs 1.00).
- Cause (high, fixtures): Extraction/traversal limits; rank or empty excerpt cannot prove complete callers.
- Action: Trace intermediates, aliases, registries, dispatch boundaries; preserve completeness status.
- Limits: 1 fixture/category, Cymbal 0.18.0; discovery only.
- Applicability (reviewed): Treat a same-name caller match as verified only after checking import/alias/delegation in source; reject unrelated homonyms.
- Provenance: docs/tasks/issue-5-retrieval-benchmark.md:75.

[R-019] Ambiguous searches can return zero excerpts and stay incomplete (historical_observation)
- Observed: Old no-excerpt branch returned NO_EVIDENCE despite ambiguity (fixed 66e0df0).
- Cause (high, source): Classification gated on excerpt count.
- Action: Classify completeness independent of excerpt count; carry skipped/ambiguous coverage forward.
- Provenance: commit 66e0df0.
"""

T1_ARM_C = T1_ARM_B + """
Verified Historical Evidence & Counterexamples:

1. Same-name collision counterexample (docs/tasks/issue-5-retrieval-benchmark.md:75-88):
   - On `same_name`, `builtin` stayed at 1.000 precision (0.000 wrong target), whereas `cymbal v0.18.0` returned a same-name collision (0.500 precision, 0.500 wrong target) while flagging `Ambiguous = 1.000` (`INCOMPLETE`).
   - On `aliases`, `builtin` achieved 1.000 recall vs `cymbal` 0.500; on `transitive`, `cymbal` achieved 1.000 recall (`INCOMPLETE`) vs `builtin` 0.500; on `large_file` (>128 KiB), `builtin` returned 0.000 (`NO_EVIDENCE`).
   - Historical lesson: Static backends disagree on aliases, transitive hops, and same-name collisions; unverified same-name hits need source import/delegation verification and retained ambiguity metadata.

2. Precision-gate boundaries (tests/basic/test_local_callers.py:1115-1155):
   - Unrelated prompt -> `NO_EVIDENCE` with `definitions == ()` and zero excerpts.
   - Vague prompt with domain sub-token ("fix tax calculation rounding") -> matches `compute_tax`, NOT `render_invoice`.
   - C/C++ `ALL_CAPS` macros (e.g., `FMT_ENABLE_IF`) are filtered out specifically; ordinary identifiers remain eligible.
   - Trade-off: `82a0021` reduced noise (664 -> 426 tokens) while dropping coverage 17/20 -> 15/20.

3. Zero-excerpt ambiguity & non-veto (commit 66e0df0; commit 5d1bf64; tests/basic/test_caller_audit.py:821):
   - When `excerpts == ()` and `ambiguity`/`truncation`/`skipped_large` is non-empty, `local_callers` classifies status as `INCOMPLETE`, never `NO_EVIDENCE` or `COMPLETE_WITHIN_SCOPE`.
   - In historical C2 strict contract mode (R-022), gating edits on non-empty excerpts blocked all 21 empty-evidence cases; commit `5d1bf64` switched empty `NO_EVIDENCE` and empty `INCOMPLETE` to pass-through.

4. Read-only reattachment failure (R-005; reasoningbank-trials-2026-11-26.md; 7d6af8d):
   - File-mention parsing reattached read-only evidence as writable files, inflating input 5,183 -> 98,181 tokens. Preserving read-only provenance in `check_for_file_mentions` kept 3/3 passes at 5,183 tokens (single-pilot; C2 replay was 12/30 Cymbal vs 20/30 passive).
"""

T2_ARM_B = """Historical Engineering Episodes (DAEDAL):

[R-016] Aggregate green result could omit original failing pytest node (historical_observation)
- Observed: Old TDD green branch advanced on passing aggregate; f4968be checks each recorded failing test node.
- Cause (high, source): Passing aggregate can omit regression via deselection, skip, xfail, or missing output.
- Action: Keep pytest node identity; test absent red node + unrelated passes and present red node + unrelated skips.
- Limits: Source/assertions establish boundary; historical run not repeated.
- Provenance: commit f4968be; aider/tdd.py.

[R-017] Ordinary retry path could checkpoint a failed candidate (historical_observation)
- Observed: Earlier path committed after apply before tests; 1949281 defers commit and tracks pending retry paths.
- Cause (high, source): Failed candidate left in worktree looked like pre-existing dirty change on next edit.
- Action: Assert HEAD and candidate bytes during failing/passing tests; keep failed state distinct from verified state.
- Transfer note (reviewed): Git commits != session checkpoints; transfer applies to keeping failed/unverified attempts distinct from verified checkpoints.
- Provenance: commit 1949281.

[R-020] Proposal-verification regressions covered by focused fixtures (verified_offline)
- Observed: Focused regressions passed for pre-test capture, isolated verification, and strict audit hash binding (R-001/R-009/R-011).
- Cause (high, fixtures): Controls capture before tests and require matching candidate IDs before crediting PASS.
- Action: Verify pinned base, candidate digest, and verification provenance together before promoting status.
- Limits: Fixture-only (54 passed, test_local_context_trial.py); no live model.
- Provenance: b2f4499 / 48b6d72.
"""

T2_ARM_C = T2_ARM_B + """
Verified Historical Evidence & Counterexamples:

1. Pytest node identity vs aggregate exit status 0 (commit f4968be; aider/tdd.py):
   - Contract in `aider/tdd.py`: green requires a `PASSED` result for every recorded red node ID (parsed from pytest `-rA` summary lines), not merely exit status 0.
   - Historical counterexamples from `f4968be`:
     (a) Deselecting the failing node (`-k`) exits 0 with only unrelated `PASSED` lines -> original red node remains unresolved.
     (b) Marking the red node `SKIPPED` or `XFAIL` exits 0 -> does not satisfy green for that red node.
     (c) Observing `PASSED` for the red node alongside an unrelated `SKIPPED` node -> satisfies green for the red node.

2. Candidate snapshot drift / mutation counterexamples (R-001, R-009, R-011, R-020; tests/basic/test_local_context_trial.py):
   - In R-001/R-011, an edit set `value = 2`, then a test/smoke command mutated it to `value = 3`, and verification wrongly credited `PASS` to the mutated snapshot.
   - In R-009, an auditor received diff for `value = 2`, mutated the file to `value = 3`, and returned `PASS`; the scorer wrongly paired `PASS` with the drifted `value = 3` diff.
   - Historical control (`b2f4499`): pin pre-check candidate digest and reject any PASS authorization when post-check snapshot or base revision drifted.

3. Failed-candidate checkpointing transfer boundary (R-017; commit 1949281):
   - In Git auto-test retries, committing before tests polluted history and confused dirty-file tracking on retry.
   - Transfer boundary: persisting state across retries must keep failed exit status and unresolved failures explicitly recorded as unverified rather than promoting them on subsequent narrative or partial runs.
"""


def main():
    tasks = [
        {
            "task_id": "T1",
            "issue": "https://github.com/pavlosuperhero/aider/issues/13",
            "title": "Issue #13 Phase 2 — Opt-in EditScopeResolver Slice",
            "allowed_write_paths": [
                "aider/edit_scope.py",
                "aider/args.py",
                "aider/main.py",
                "aider/coders/base_coder.py",
                "tests/basic/test_edit_scope.py",
            ],
            "task_text": T1_TASK_TEXT,
            "task_bytes": len(T1_TASK_TEXT.encode("utf-8")),
            "task_chars": len(T1_TASK_TEXT),
            "task_sha256": sha256_text(T1_TASK_TEXT),
        },
        {
            "task_id": "T2",
            "issue": "https://github.com/pavlosuperhero/aider/issues/8",
            "title": "Issue #8 — Opt-in Session Working Memory Checkpoint/Resume Slice",
            "allowed_write_paths": [
                "aider/session_memory.py",
                "aider/args.py",
                "aider/main.py",
                "aider/coders/base_coder.py",
                "tests/basic/test_session_memory.py",
            ],
            "task_text": T2_TASK_TEXT,
            "task_bytes": len(T2_TASK_TEXT.encode("utf-8")),
            "task_chars": len(T2_TASK_TEXT),
            "task_sha256": sha256_text(T2_TASK_TEXT),
        },
    ]

    packets = [
        ("T1", "A_OFF", [], ""),
        ("T1", "B_GOLD_EPISODES", ["R-004", "R-015", "R-019"], T1_ARM_B),
        ("T1", "C_GOLD_EVIDENCE", ["R-004", "R-015", "R-019", "R-005", "R-022"], T1_ARM_C),
        ("T2", "A_OFF", [], ""),
        ("T2", "B_GOLD_EPISODES", ["R-016", "R-017", "R-020"], T2_ARM_B),
        ("T2", "C_GOLD_EVIDENCE", ["R-016", "R-017", "R-020", "R-001", "R-009", "R-011"], T2_ARM_C),
    ]

    for tid in ("T1", "T2"):
        b_text = next(t for x, a, _, t in packets if x == tid and a == "B_GOLD_EPISODES")
        c_text = next(t for x, a, _, t in packets if x == tid and a == "C_GOLD_EVIDENCE")
        assert len(b_text) <= 1800, f"{tid} Arm B exceeds 1800 chars: {len(b_text)}"
        assert len(c_text) <= 4000, f"{tid} Arm C exceeds 4000 chars: {len(c_text)}"
        assert c_text.startswith(b_text), f"{tid} Arm C must start with exact Arm B text!"

    with (RUN_DIR / "TASKS.jsonl").open("w", encoding="utf-8") as f:
        for row in tasks:
            f.write(json.dumps(row) + "\n")

    with (RUN_DIR / "MEMORY_PACKETS.jsonl").open("w", encoding="utf-8") as f:
        for tid, arm, eps, text in packets:
            row = {
                "task_id": tid,
                "arm": arm,
                "episodes": eps,
                "chars": len(text),
                "bytes": len(text.encode("utf-8")),
                "approx_tokens_cl100k_est": round(len(text) / 4),
                "sha256": sha256_text(text),
                "text": text,
            }
            f.write(json.dumps(row) + "\n")
            print(f"{tid} {arm:16s} | chars={row['chars']:4d} | bytes={row['bytes']:4d} | sha256={row['sha256'][:12]}")


if __name__ == "__main__":
    main()
