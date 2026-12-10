"""Offline verification suite for DAEDAL #22 — Live Local-Qwen Execution Readiness.

Covers:
  1. #10 cumulative before/after multi-reflection test-output context measurement (0 LLM calls).
  2. CandidateVerificationLedger evaluator identity scoping (Case 1: PASS from A cannot satisfy B).
  3. CandidateVerificationLedger later independent FAIL superseding earlier PASS (Case 2: preserves both).
  4. Mandatory qualify_evaluator() and CandidateVerificationLedger gates in run/resume.
  5. LocalQwenWorkerAdapter command construction, local-only guard, isolation, receipt binding, and non-redispatch.
  6. Real offline 3x/3x/1x WP10 qualification of Track A smoke evaluator and frozen 4-slot smoke preflight.
"""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
from types import SimpleNamespace
from unittest import mock

import pytest

from aider.commands import MAX_COMMAND_OUTPUT_CHARS, Commands, bound_command_output
from aider.io import InputOutput
from scripts.god_trials import cli as god_cli
from scripts.god_trials.evaluators import qualify_evaluator
from scripts.god_trials.evaluators_track_a_smoke import (
    EVALUATOR_ID,
    evaluate_workspace,
    run_track_a_smoke_qualification,
)
from scripts.god_trials.ledger import SlotLedger
from scripts.god_trials.qwen_worker import (
    LocalQwenWorkerAdapter,
    LocalQwenWorkerConfig,
    build_aider_command,
    probe_local_qwen_environment,
)
from scripts.god_trials.schema import load_profile
from scripts.god_trials.verification import (
    CandidateVerificationLedger,
    TestVerificationReceipt,
    compute_candidate_digest,
)


def _init_git_repo(repo_dir: Path, files: dict[str, str]) -> Path:
    repo_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=repo_dir, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo_dir, check=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=repo_dir, check=True)
    for rel, content in files.items():
        target = repo_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo_dir, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo_dir, check=True)
    return repo_dir


# ---------------------------------------------------------------------------
# 1. #10 cumulative before/after multi-reflection test-output measurement (0 LLM calls)
# ---------------------------------------------------------------------------


def test_issue10_cumulative_before_after_test_output_context_reduction(tmp_path):
    """Measure cumulative prompt chars/tokens across 3 consecutive failing test reflections
    WITHOUT inference: pre-#10 (unbounded + duplicated) vs post-#10 (bounded + single reflection)."""
    raw_output = "HEAD-TRACE\n" + ("noise line output\n" * 2200) + "FAILED tests/test_x.py::test_a\n"
    assert len(raw_output) > 35_000

    # Pre-#10 baseline model: unbounded output appended to cur_messages AND sent as reflected_message
    # on every reflection turn (quadratic accumulation across retries).
    pre_cur_history: list[str] = []
    pre_cumulative_chars = 0
    for _ in range(3):
        pre_cur_history.append(raw_output)
        turn_prompt_chars = sum(len(m) for m in pre_cur_history) + len(raw_output)
        pre_cumulative_chars += turn_prompt_chars

    # Post-#10 actual DAEDAL Commands.cmd_test(..., inject=False) + bound_command_output
    io = InputOutput(pretty=False, fancy_input=False, yes=True)
    observed_hooks = []
    coder = SimpleNamespace(
        root=str(tmp_path),
        cur_messages=[],
        test_cmd="pytest",
        test_result_hooks=[object()],
        main_model=SimpleNamespace(token_count=lambda text: len(text) // 4),
        handle_test_result_hooks=observed_hooks.append,
    )
    commands = Commands(io, coder)
    post_cumulative_chars = 0
    with mock.patch("aider.commands.run_cmd", return_value=(1, raw_output)):
        for _ in range(3):
            reflected = commands.cmd_test("pytest", inject=False)
            assert reflected is not None
            assert "HEAD-TRACE" in reflected and "FAILED tests/test_x.py::test_a" in reflected
            assert "characters omitted" in reflected
            assert coder.cur_messages == []
            post_cumulative_chars += len(reflected)

    # Full raw failure evidence preserved in TestRunObservation hooks
    assert len(observed_hooks) == 3
    assert all("FAILED tests/test_x.py::test_a" in h.output for h in observed_hooks)
    # Massive cumulative context reduction (> 85% savings across 3 retries)
    reduction_ratio = 1.0 - (post_cumulative_chars / pre_cumulative_chars)
    assert reduction_ratio > 0.85
    assert post_cumulative_chars < 3 * (MAX_COMMAND_OUTPUT_CHARS + 1000)


# ---------------------------------------------------------------------------
# 2 & 3. Issue #22 Required Regression Cases: Evaluator Scoping & FAIL Supersession
# ---------------------------------------------------------------------------


def test_issue22_case1_pass_from_evaluator_a_cannot_satisfy_evaluator_b(tmp_path):
    """Issue #22 Case 1: A PASS receipt from evaluator A cannot satisfy evaluator B."""
    repo_dir = _init_git_repo(tmp_path / "repo_scope", {"app.py": "val = 1\n"})
    (repo_dir / "app.py").write_text("val = 2\n", encoding="utf-8")
    digest = compute_candidate_digest(repo_dir)

    ledger = CandidateVerificationLedger()
    ledger.record_receipt(
        TestVerificationReceipt(
            receipt_id="rcpt-eval-a-pass",
            candidate_digest=digest,
            source_snapshot_digest="sha256:snap",
            evaluator_id="evaluator-A",
            evaluator_version="1.0",
            command="pytest -k a",
            exit_status=0,
            passed=True,
            verification_kind="independent_check",
            artifact_pointer="logs/a.json",
        )
    )

    status_a = ledger.current_status(repo_dir, evaluator_id="evaluator-A")
    assert status_a["status"] == "VERIFIED_INDEPENDENT"
    assert status_a["is_currently_verified"] is True

    status_b = ledger.current_status(repo_dir, evaluator_id="evaluator-B")
    assert status_b["status"] == "UNVERIFIED_EVALUATOR_MISMATCH"
    assert status_b["is_currently_verified"] is False
    assert status_b["matching_receipt_ids"] == []
    assert status_b["history_count"] == 1


def test_issue22_case2_later_independent_fail_supersedes_earlier_pass_preserving_both(tmp_path):
    """Issue #22 Case 2: A later independent FAIL supersedes an earlier PASS for the same
    candidate and evaluator, while preserving BOTH receipts verbatim in history."""
    repo_dir = _init_git_repo(tmp_path / "repo_super", {"app.py": "val = 1\n"})
    (repo_dir / "app.py").write_text("val = 2\n", encoding="utf-8")
    digest = compute_candidate_digest(repo_dir)

    ledger = CandidateVerificationLedger()
    ledger.record_receipt(
        TestVerificationReceipt(
            receipt_id="rcpt-pass-1",
            candidate_digest=digest,
            source_snapshot_digest="sha256:snap",
            evaluator_id="evaluator-X",
            evaluator_version="1.0",
            command="pytest",
            exit_status=0,
            passed=True,
            verification_kind="independent_check",
            artifact_pointer="logs/pass1.json",
        )
    )
    assert ledger.current_status(repo_dir, evaluator_id="evaluator-X")["is_currently_verified"] is True

    # Later independent FAIL on the EXACT same candidate digest & evaluator!
    ledger.record_receipt(
        TestVerificationReceipt(
            receipt_id="rcpt-fail-2",
            candidate_digest=digest,
            source_snapshot_digest="sha256:snap",
            evaluator_id="evaluator-X",
            evaluator_version="1.0",
            command="pytest",
            exit_status=1,
            passed=False,
            verification_kind="independent_check",
            artifact_pointer="logs/fail2.json",
        )
    )
    after = ledger.current_status(repo_dir, evaluator_id="evaluator-X")
    assert after["status"] == "UNVERIFIED_SUPERSEDED_BY_FAIL"
    assert after["is_currently_verified"] is False
    assert after["superseded_pass_receipt_ids"] == ["rcpt-pass-1"]
    assert after["history_count"] == 2
    assert [r["receipt_id"] for r in after["history"]] == ["rcpt-pass-1", "rcpt-fail-2"]
    assert after["history"][0]["passed"] is True
    assert after["history"][1]["passed"] is False


# ---------------------------------------------------------------------------
# 4. Mandatory qualify_evaluator() gate in run_experiment & resume_experiment
# ---------------------------------------------------------------------------


def test_mandatory_evaluator_qualification_gate_blocks_dispatch(tmp_path):
    """A BLOCKED or missing required qualification report prevents run/resume dispatch (0 slots)."""
    repo_root = Path(__file__).resolve().parents[2]
    smoke_path = repo_root / "scripts" / "god_trials" / "profiles" / "track_a_smoke.json"
    qwen_obs = repo_root / "docs" / "issue-22" / "QWEN_PROVENANCE_OBSERVED.json"
    profile = load_profile(smoke_path)

    blocked_qual = qualify_evaluator(
        evaluator_id=EVALUATOR_ID,
        task_id="track-a-smoke-task-01",
        snapshot_digest="4e34b9c5",
        evaluator_digest="sha256:test",
        run_reference_accept=lambda i: i != 1,  # Flaky 2/3 -> BLOCKED
        run_starter_reject=lambda _i: False,
        run_mutant_reject=lambda _i: False,
    )
    assert blocked_qual.status == "BLOCKED"

    calls = []
    rc, payload = god_cli.run_experiment(
        profile,
        ledger_path=tmp_path / "ledger.jsonl",
        qwen_baseline_path=qwen_obs,
        authorize_live_inference=True,
        worker_adapter=lambda s, p: calls.append(s.slot_id) or {"state": "COMPLETED"},
        qualification_report=blocked_qual,
    )
    assert rc == 2
    assert payload["status"] == "EVALUATOR_QUALIFICATION_BLOCKED"
    assert payload["dispatched_slots"] == 0
    assert calls == []

    rc_req, payload_req = god_cli.run_experiment(
        profile,
        ledger_path=tmp_path / "ledger2.jsonl",
        qwen_baseline_path=qwen_obs,
        authorize_live_inference=True,
        worker_adapter=lambda s, p: calls.append(s.slot_id) or {"state": "COMPLETED"},
        require_qualification=True,
        qualification_report=None,
    )
    assert rc_req == 2
    assert payload_req["status"] == "EVALUATOR_QUALIFICATION_REQUIRED"
    assert calls == []


# ---------------------------------------------------------------------------
# 5. LocalQwenWorkerAdapter offline end-to-end, non-cloud guard & non-redispatch
# ---------------------------------------------------------------------------


def test_local_qwen_worker_adapter_rejects_cloud_and_runs_offline_with_receipts(tmp_path):
    """Verify LocalQwenWorkerConfig fails closed on cloud hosts/concurrency>1, and
    LocalQwenWorkerAdapter executes isolated slots with candidate-digest receipts and non-redispatch."""
    # Reject cloud endpoint
    with pytest.raises(ValueError, match="BLOCKED_LOCAL_QWEN"):
        LocalQwenWorkerConfig(
            endpoint_base_url="https://api.openai.com/v1",
            model_id="qwen/qwen3.6-35b-a3b",
            source_repo_root=str(tmp_path),
            workspace_base_dir=str(tmp_path / "ws"),
        )

    # Reject non-local probe
    probe_cloud = probe_local_qwen_environment("https://api.anthropic.com/v1")
    assert probe_cloud["status"] == "BLOCKED_LOCAL_QWEN"
    assert probe_cloud["live_inference_calls"] == 0

    # Create a small source repo to snapshot
    src_repo = _init_git_repo(
        tmp_path / "src_repo",
        {"aider/commands.py": "def format_output(x):\n    return x\n"},
    )
    src_head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=src_repo, text=True).strip()

    repo_root = Path(__file__).resolve().parents[2]
    smoke_path = repo_root / "scripts" / "god_trials" / "profiles" / "track_a_smoke.json"
    qwen_obs = repo_root / "docs" / "issue-22" / "QWEN_PROVENANCE_OBSERVED.json"
    raw = json.loads(smoke_path.read_text(encoding="utf-8"))
    raw["worker_task_snapshot_rev"] = src_head
    profile = load_profile(smoke_path)
    # Build profile pointing at our disposable src_head
    test_profile_path = tmp_path / "test_smoke.json"
    test_profile_path.write_text(json.dumps(raw), encoding="utf-8")
    test_profile = load_profile(test_profile_path)

    qual = run_track_a_smoke_qualification(snapshot_digest=src_head)
    assert qual.status == "QUALIFIED"
    assert len(qual.runs) == 7

    captured_cmds: list[list[str]] = []

    def fake_subprocess(cmd, cwd, env, timeout):
        captured_cmds.append(list(cmd))
        # Simulate worker writing a valid bound_command_output in the isolated workspace
        (cwd / "aider" / "commands.py").write_text(
            "def bound_command_output(output, limit=8000):\n"
            "    if output is None or len(output) <= limit:\n"
            "        return output\n"
            "    return output[:1000] + '\\n... [omitted] ...\\n' + output[-(limit-1000):]\n",
            encoding="utf-8",
        )
        return subprocess.CompletedProcess(list(cmd), 0, stdout="ok", stderr="")

    cfg = LocalQwenWorkerConfig(
        endpoint_base_url="http://127.0.0.1:1234/v1",
        model_id="qwen/qwen3.6-35b-a3b",
        source_repo_root=str(src_repo),
        workspace_base_dir=str(tmp_path / "workspaces"),
        timeout_seconds=300.0,
        concurrency=1,
    )
    adapter = LocalQwenWorkerAdapter(
        cfg,
        subprocess_runner=fake_subprocess,
        evaluator=lambda slot, ws, prof: evaluate_workspace(ws, task_id=slot.task_id),
    )

    ledger_path = tmp_path / "smoke_run_ledger.jsonl"
    v_ledger = CandidateVerificationLedger()
    rc, res = god_cli.run_experiment(
        test_profile,
        ledger_path=ledger_path,
        qwen_baseline_path=qwen_obs,
        authorize_live_inference=True,
        worker_adapter=adapter,
        qualification_report=qual,
        require_qualification=True,
        verification_ledger=v_ledger,
    )
    assert rc == 0
    assert res["status"] == "COMPLETED"
    assert res["dispatched_slots"] == 4
    assert res["verification_receipts_recorded"] == 4
    assert len(captured_cmds) == 4
    # Verify arm-scoped flags across the 4 Track A arms
    assert any("--no-oracle" in c and "--no-grace" in c and "--no-facts" in c for c in captured_cmds)
    assert any("--oracle" in c and "--no-grace" in c and "--no-facts" in c for c in captured_cmds)
    assert any("--no-oracle" in c and "--grace" in c and "early" in c and "--no-facts" in c for c in captured_cmds)
    assert any("--oracle" in c and "--grace" in c and "early" in c and "--no-facts" in c for c in captured_cmds)

    # Non-redispatch guard on resume: 0 additional slots dispatched!
    rc_res, res_res = god_cli.resume_experiment(
        test_profile,
        ledger_path=ledger_path,
        qwen_baseline_path=qwen_obs,
        authorize_live_inference=True,
        worker_adapter=adapter,
        qualification_report=qual,
        require_qualification=True,
    )
    assert rc_res == 0
    assert res_res["dispatched_slots"] == 0
    assert res_res["skipped_launched_or_completed"] == 4
    assert len(captured_cmds) == 4


# ---------------------------------------------------------------------------
# 6. Frozen 4-slot Track A smoke preflight & real 3x/3x/1x qualification
# ---------------------------------------------------------------------------


def test_frozen_track_a_smoke_profile_and_qualification(capsys):
    """Frozen track_a_smoke.json has 0 UNFROZEN pins, passes preflight & dry-run (0 LLM calls),
    and its real offline evaluator passes 3x/3x/1x WP10 qualification."""
    repo_root = Path(__file__).resolve().parents[2]
    smoke_path = repo_root / "scripts" / "god_trials" / "profiles" / "track_a_smoke.json"
    qwen_obs = repo_root / "docs" / "issue-22" / "QWEN_PROVENANCE_OBSERVED.json"

    rc = god_cli.main(
        ["preflight", "--profile", str(smoke_path), "--qwen-baseline", str(qwen_obs)]
    )
    assert rc == 0
    pre = json.loads(capsys.readouterr().out)
    assert pre["ready_for_authorized_run"] is True
    assert pre["status"] == "DEFERRED_OWNER_APPROVAL"
    assert pre["unfrozen_pins"] == []
    assert pre["blockers"] == []
    assert pre["live_inference_calls"] == 0

    qual = run_track_a_smoke_qualification()
    assert qual.status == "QUALIFIED"
    assert qual.flaky_or_inconsistent is False
    assert len(qual.runs) == 7
