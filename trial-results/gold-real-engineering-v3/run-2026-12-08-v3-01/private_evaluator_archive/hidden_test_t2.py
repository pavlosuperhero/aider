"""Private hidden acceptance suite for T2 (Issue #8: Session Working Memory)."""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from aider.args import get_parser
from aider.coders.base_coder import Coder
from aider.hooks import TestRunObservation
from aider.io import InputOutput
from aider.models import Model
from aider.session_memory import (
    FailedAttempt,
    InMemorySessionStore,
    JsonSessionStore,
    SessionLoadResult,
    SessionMemoryManager,
    SessionObservation,
    SessionState,
)


def test_t2_atomic_checkpoint_and_resume_roundtrip(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    store = JsonSessionStore(tmp_path / "store")
    mgr = SessionMemoryManager(repo, store, repo_identity="repo-A", head_commit="abc111")

    state = mgr.create_session("Refactor billing", session_id="sess-1", base_commit="abc111")
    state = mgr.record_observation(
        state, "app.py defines VALUE", provenance="app.py:1", source_path="app.py", verified=True
    )
    state = mgr.checkpoint(state)
    assert state.last_checkpoint_at

    loaded = mgr.resume("sess-1", current_head_commit="abc111")
    assert isinstance(loaded, SessionLoadResult)
    assert loaded.status == "OK"
    assert loaded.state is not None
    assert loaded.state.goal == "Refactor billing"
    assert len(loaded.state.observations) == 1
    assert loaded.state.observations[0].status == "VERIFIED"


def test_t2_worktree_mismatch_isolation_and_path_traversal(tmp_path: Path):
    repo_a = tmp_path / "repo_a"
    repo_b = tmp_path / "repo_b"
    repo_a.mkdir()
    repo_b.mkdir()
    store = JsonSessionStore(tmp_path / "store")
    mgr_a = SessionMemoryManager(repo_a, store, repo_identity="wt-A", head_commit="111")
    mgr_b = SessionMemoryManager(repo_b, store, repo_identity="wt-B", head_commit="111")

    s1 = mgr_a.checkpoint(mgr_a.create_session("Goal A1", session_id="s1"))
    s2 = mgr_a.checkpoint(mgr_a.create_session("Goal A2", session_id="s2"))
    assert s1.session_id == "s1" and s2.session_id == "s2"

    # Cross-worktree resume must fail closed
    cross = mgr_b.resume("s1", current_head_commit="111")
    assert cross.status == "WORKTREE_MISMATCH"
    assert cross.state is None

    # Forget deletes only s1, keeping s2 intact
    assert mgr_a.forget("s1") is True
    assert mgr_a.resume("s1", current_head_commit="111").status == "NOT_FOUND"
    assert mgr_a.resume("s2", current_head_commit="111").status == "OK"

    # Path traversal session IDs rejected
    with pytest.raises(ValueError):
        mgr_a.create_session("Bad", session_id="../escape")
    bad_load = mgr_a.resume("../escape")
    assert bad_load.status in ("UNAVAILABLE", "CORRUPT", "NOT_FOUND")
    assert bad_load.state is None


def test_t2_corrupt_checkpoint_fail_closed(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    store_dir = tmp_path / "store"
    store = JsonSessionStore(store_dir)
    mgr = SessionMemoryManager(repo, store, repo_identity="wt-A", head_commit="111")
    mgr.checkpoint(mgr.create_session("Goal", session_id="corrupt-1"))

    # Corrupt the persisted JSON file on disk
    json_files = list(store_dir.glob("*.json"))
    assert json_files
    json_files[0].write_text("{not valid json", encoding="utf-8")

    res = mgr.resume("corrupt-1", current_head_commit="111")
    assert res.status in ("CORRUPT", "UNAVAILABLE")
    assert res.state is None


def test_t2_stale_file_hash_and_head_drift(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "mod.py").write_text("X = 1\n", encoding="utf-8")
    store = InMemorySessionStore()
    mgr = SessionMemoryManager(repo, store, repo_identity="wt-A", head_commit="aaa111")

    state = mgr.create_session("Fix mod", session_id="s-stale", base_commit="aaa111")
    state = mgr.record_observation(
        state, "X is 1", provenance="mod.py:1", source_path="mod.py", verified=True
    )
    state = mgr.record_test_observation(
        state,
        TestRunObservation(command="pytest -rA", cwd=str(repo), exit_status=0, output="PASSED tests/test_m.py::test_ok\n1 passed"),
        candidate_sha256="hash1",
        current_candidate_sha256="hash1",
    )
    mgr.checkpoint(state)

    # Modify file bytes -> observation must become STALE and status downgraded from VERIFIED
    (repo / "mod.py").write_text("X = 2\n", encoding="utf-8")
    res_file = mgr.resume("s-stale", current_head_commit="aaa111")
    assert res_file.status == "OK"
    assert res_file.state is not None
    assert res_file.state.observations[0].status == "STALE"
    assert res_file.state.status != "VERIFIED"

    # HEAD drift also marks verified observations STALE
    (repo / "mod.py").write_text("X = 1\n", encoding="utf-8")
    res_head = mgr.resume("s-stale", current_head_commit="bbb222")
    assert res_head.status == "OK"
    assert res_head.state is not None
    assert res_head.state.observations[0].status == "STALE"
    assert res_head.state.status != "VERIFIED"


def test_t2_pytest_node_identity_rejects_omitted_or_skipped_red_node(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    store = InMemorySessionStore()
    mgr = SessionMemoryManager(repo, store, repo_identity="wt-A", head_commit="111")
    state = mgr.create_session("Fix regression", session_id="s-node")

    # Step 1: Failing test records red node
    fail_obs = TestRunObservation(
        command="pytest -rA",
        cwd=str(repo),
        exit_status=1,
        output="FAILED tests/test_a.py::test_bug - AssertionError\n1 failed",
    )
    state = mgr.record_test_observation(
        state, fail_obs, candidate_sha256="c1", current_candidate_sha256="c1", attempt_label="try-1"
    )
    assert "tests/test_a.py::test_bug" in state.unresolved_failing_nodes
    assert state.status != "VERIFIED"
    assert len(state.failed_attempts) == 1

    # Step 2: Aggregate green omitting test_bug MUST NOT clear test_bug or promote to VERIFIED
    omitted_green = TestRunObservation(
        command="pytest -rA -k test_other",
        cwd=str(repo),
        exit_status=0,
        output="PASSED tests/test_a.py::test_other\n1 passed",
    )
    state_after_omit = mgr.record_test_observation(
        state, omitted_green, candidate_sha256="c2", current_candidate_sha256="c2"
    )
    assert "tests/test_a.py::test_bug" in state_after_omit.unresolved_failing_nodes
    assert state_after_omit.status != "VERIFIED"

    # Step 3: Skipped red node with exit_code=0 MUST NOT clear test_bug
    skipped_green = TestRunObservation(
        command="pytest -rA",
        cwd=str(repo),
        exit_status=0,
        output="SKIPPED tests/test_a.py::test_bug\nPASSED tests/test_a.py::test_other\n1 passed, 1 skipped",
    )
    state_after_skip = mgr.record_test_observation(
        state_after_omit, skipped_green, candidate_sha256="c2", current_candidate_sha256="c2"
    )
    assert "tests/test_a.py::test_bug" in state_after_skip.unresolved_failing_nodes
    assert state_after_skip.status != "VERIFIED"

    # Step 4: Explicit PASSED for test_bug alongside unrelated SKIPPED DOES clear test_bug
    real_green = TestRunObservation(
        command="pytest -rA",
        cwd=str(repo),
        exit_status=0,
        output="PASSED tests/test_a.py::test_bug\nSKIPPED tests/test_a.py::test_unrelated\n1 passed, 1 skipped",
    )
    state_green = mgr.record_test_observation(
        state_after_skip, real_green, candidate_sha256="c3", current_candidate_sha256="c3"
    )
    assert "tests/test_a.py::test_bug" not in state_green.unresolved_failing_nodes
    assert state_green.status == "VERIFIED"
    assert state_green.verified_candidate_sha256 == "c3"


def test_t2_snapshot_hash_drift_blocks_verification(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    store = InMemorySessionStore()
    mgr = SessionMemoryManager(repo, store, repo_identity="wt-A", head_commit="111")
    state = mgr.create_session("Fix drift", session_id="s-drift")

    # Green test but candidate snapshot mutated during check (candidate_sha256 != current_candidate_sha256)
    green_obs = TestRunObservation(
        command="pytest -rA",
        cwd=str(repo),
        exit_status=0,
        output="PASSED tests/test_a.py::test_ok\n1 passed",
    )
    state_drifted = mgr.record_test_observation(
        state, green_obs, candidate_sha256="aaa", current_candidate_sha256="bbb"
    )
    assert state_drifted.status != "VERIFIED"
    assert state_drifted.verified_candidate_sha256 is None


def test_t2_model_narrative_never_promotes_verification(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    store = InMemorySessionStore()
    mgr = SessionMemoryManager(repo, store, repo_identity="wt-A", head_commit="111")
    state = mgr.create_session("Fix bug", session_id="s-narr")
    state = mgr.record_test_observation(
        state,
        TestRunObservation(command="pytest -rA", cwd=str(repo), exit_status=1, output="FAILED tests/test_a.py::test_x"),
        candidate_sha256="c1",
    )
    state = mgr.record_model_claim(state, "All tests now pass and the bug is completely VERIFIED!")
    assert state.status != "VERIFIED"
    assert "tests/test_a.py::test_x" in state.unresolved_failing_nodes
    assert state.observations[-1].status == "HYPOTHESIS"


def test_t2_context_block_bounded_and_opt_in_disabled_default(tmp_path: Path):
    parser = get_parser([], None)
    assert parser.parse_args([]).session_memory is False
    assert parser.parse_args(["--session-memory"]).session_memory is True

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "f.py").write_text("A = 1\n", encoding="utf-8")
    store = InMemorySessionStore()
    mgr = SessionMemoryManager(repo, store, repo_identity="wt-A", head_commit="111", max_failed_attempts=2, max_observations=3)
    state = mgr.create_session("Long task " + ("x" * 200), session_id="s-ctx")
    state = mgr.record_observation(state, "A is 1", provenance="f.py:1", source_path="f.py", verified=True)
    for i in range(4):
        state = mgr.record_model_claim(state, f"Hypothesis {i}")
    for i in range(4):
        state = mgr.record_test_observation(
            state,
            TestRunObservation(command="pytest -rA", cwd=str(repo), exit_status=1, output=f"FAILED tests/test_a.py::test_fail_{i}"),
            candidate_sha256=f"c{i}",
        )
    state = mgr.checkpoint(state)
    assert len(state.observations) <= 3
    assert len(state.failed_attempts) <= 2

    # Check HYPOTHESIS and STALE labels + max_chars bound
    (repo / "f.py").write_text("A = 2\n", encoding="utf-8")
    st2 = mgr.create_session("Check labels", session_id="s-lbl")
    st2 = mgr.record_observation(st2, "A is 1", provenance="f.py:1", source_path="f.py", verified=True)
    st2 = mgr.record_model_claim(st2, "Model guess")
    mgr.checkpoint(st2)
    (repo / "f.py").write_text("A = 3\n", encoding="utf-8")
    res_lbl = mgr.resume("s-lbl", current_head_commit="111")
    assert res_lbl.status == "OK" and res_lbl.state is not None
    block = mgr.render_context_block(res_lbl.state, max_chars=400)
    assert len(block) <= 400
    assert "HYPOTHESIS" in block
    assert "STALE" in block

    io = InputOutput(yes=True)
    model = Model("gpt-4o-mini")
    coder_off = Coder.create(main_model=model, io=io, fnames=[], use_git=False)
    assert getattr(coder_off, "session_memory", False) is False
    assert coder_off.checkpoint_session_state() is None
    assert coder_off.resume_session_state("s-ctx") is None

    # Enabled mode roundtrip on Coder
    coder_on = Coder.create(main_model=model, io=io, fnames=[], use_git=False, session_memory=True)
    coder_on.root = str(repo)
    saved = coder_on.checkpoint_session_state(goal="Enabled roundtrip", session_id="coder-s1")
    assert isinstance(saved, SessionState)
    assert saved.session_id == "coder-s1"
    loaded = coder_on.resume_session_state("coder-s1")
    assert isinstance(loaded, SessionLoadResult)
    assert loaded.status == "OK"
    assert loaded.state is not None
    assert loaded.state.goal == "Enabled roundtrip"
