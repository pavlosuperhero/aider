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

    # Non-auto-qualified evaluator with require_qualification=True and no report -> EVALUATOR_QUALIFICATION_REQUIRED
    manual_raw = json.loads(smoke_path.read_text(encoding="utf-8"))
    manual_raw["evaluator"]["executable_path"] = "scripts/god_trials/evaluators.py"
    manual_path = tmp_path / "manual_smoke.json"
    manual_path.write_text(json.dumps(manual_raw), encoding="utf-8")
    manual_profile = load_profile(manual_path)

    rc_req, payload_req = god_cli.run_experiment(
        manual_profile,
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

    qual = run_track_a_smoke_qualification(snapshot_digest=src_head, source_repo_root=src_repo)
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


# ---------------------------------------------------------------------------
# 7. Real CLI End-to-End Offline Test (substituting ONLY inference boundary)
# ---------------------------------------------------------------------------


def test_real_cli_run_end_to_end_four_arms_and_fail_closed_gates(tmp_path, capsys):
    """Invoke real god_cli.main(['run', ...]) substituting ONLY subprocess_runner:
    verify pinned integrated runtime, frozen prompt/files, isolated read-only GRACE bank
    ONLY for GRACE/GOD, per-arm Seatbelt ports, real-snapshot 3x/3x/1x auto-qualification,
    preserved artifacts, UNKNOWN tokens (never 0), and fail-closed digest & missing-receipt gates."""
    repo_root = Path(__file__).resolve().parents[2]
    smoke_path = repo_root / "scripts" / "god_trials" / "profiles" / "track_a_smoke.json"
    qwen_obs = repo_root / "docs" / "issue-22" / "QWEN_PROVENANCE_OBSERVED.json"
    ledger_path = tmp_path / "cli_e2e_ledger.jsonl"
    ws_base = tmp_path / "cli_e2e_workspaces"

    invocations: list[dict] = []

    def fake_inference_boundary(cmd, cwd, env, timeout):
        invocations.append({"cmd": list(cmd), "cwd": cwd, "env": dict(env), "timeout": timeout})
        # Simulate worker patching aider/commands.py cleanly
        target = cwd / "aider" / "commands.py"
        existing = target.read_text(encoding="utf-8")
        target.write_text(
            existing
            + "\n\nMAX_COMMAND_OUTPUT_CHARS = 8000\n"
            + "def bound_command_output(output, limit=MAX_COMMAND_OUTPUT_CHARS):\n"
            + "    if output is None or len(output) <= limit:\n"
            + "        return output\n"
            + "    return output[:1000] + '\\n... [omitted] ...\\n' + output[-(limit-1000):]\n",
            encoding="utf-8",
        )
        stdout_lines = ["Applied edit to aider/commands.py"]
        if "--grace" in cmd:
            stdout_lines.append("GRACE: attached 2 governed memory record(s) (412 chars).")
        if "--oracle" in cmd:
            stdout_lines.append("Oracle: required foundations loaded; source catalog ready.")
        # Deliberately omit Trial usage on BASELINE to verify UNKNOWN (never 0),
        # and include AIDER_TRIAL_USAGE=1 per-message telemetry on GOD.
        if "--oracle" in cmd and "--grace" in cmd:
            stdout_lines.append("Trial usage: editor prompt=1250 completion=320 total=1570")
        return subprocess.CompletedProcess(list(cmd), 0, stdout="\n".join(stdout_lines), stderr="")

    rc = god_cli.main(
        [
            "run",
            "--profile",
            str(smoke_path),
            "--ledger",
            str(ledger_path),
            "--qwen-baseline",
            str(qwen_obs),
            "--workspace-dir",
            str(ws_base),
            "--authorize-live-inference",
        ],
        subprocess_runner=fake_inference_boundary,
        source_repo_root=repo_root,
    )
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "COMPLETED"
    assert payload["dispatched_slots"] == 4
    assert payload["verification_receipts_recorded"] == 4
    assert payload["qualification_status"] == "QUALIFIED"
    assert len(invocations) == 4

    # Verify each arm's isolation, runtime, frozen prompt, bank, Seatbelt, artifacts, and UNKNOWN tokens
    ledger = SlotLedger(ledger_path)
    slots_by_arm = {s.arm_id: s for s in ledger.all_slots()}
    assert set(slots_by_arm) == {"BASELINE", "ORACLE", "GRACE", "GOD"}

    for inv in invocations:
        cmd = inv["cmd"]
        # Pinned integrated DAEDAL runtime launcher (never snapshot aider/)
        assert inv["env"]["PYTHONPATH"] == str(repo_root)
        assert any("sys.path.insert(0," in tok and str(repo_root) in tok for tok in cmd)
        # Frozen prompt & editable-file scope passed explicitly
        assert "--file" in cmd and "aider/commands.py" in cmd
        assert "bound_command_output" in cmd[-1]

    for arm_id, slot in slots_by_arm.items():
        slot_dir = ws_base / slot.slot_id
        assert (slot_dir / "worker_stdout.txt").is_file()
        assert (slot_dir / "worker_stderr.txt").is_file()
        assert (slot_dir / "candidate.patch").is_file()
        assert "bound_command_output" in (slot_dir / "candidate.patch").read_text(encoding="utf-8")
        assert (slot_dir / "eval_receipt.json").is_file()
        receipts_json = json.loads((slot_dir / "delivery_receipts.json").read_text(encoding="utf-8"))
        sb_text = (slot_dir / "isolation.sb").read_text(encoding="utf-8")

        if arm_id in ("GRACE", "GOD"):
            assert (slot_dir / "grace_bank" / "memory" / "store.jsonl").is_file()
            assert receipts_json["grace_store_provisioned"] is not None
            assert receipts_json["grace_delivery_verified"] is True
        else:
            assert not (slot_dir / "grace_bank").exists()
            assert receipts_json["grace_store_provisioned"] is None
            assert receipts_json["grace_delivery_verified"] is False

        if arm_id in ("ORACLE", "GOD"):
            assert 'remote ip "localhost:8742"' in sb_text
            assert receipts_json["oracle_delivery_verified"] is True
        else:
            assert 'remote ip "localhost:8742"' not in sb_text
            assert receipts_json["oracle_delivery_verified"] is False

        assert 'remote ip "localhost:1234"' not in sb_text
        assert slot.metrics["correctness"]["final_acceptance"] is True

    # Unknown tokens on BASELINE must be "UNKNOWN" (never 0); GOD parsed actual usage.
    assert slots_by_arm["BASELINE"].metrics["resource_efficiency"]["input_tokens"] == "UNKNOWN"
    assert slots_by_arm["GOD"].metrics["resource_efficiency"]["input_tokens"] == 1250
    assert slots_by_arm["GOD"].metrics["resource_efficiency"]["output_tokens"] == 320

    # Fail-closed 1: altered evaluator_digest refuses dispatch (0 slots)
    bad_eval_path = tmp_path / "bad_eval_smoke.json"
    bad_eval = json.loads(smoke_path.read_text(encoding="utf-8"))
    bad_eval["evaluator"]["evaluator_digest"] = "sha256:0000deadbeef"
    bad_eval_path.write_text(json.dumps(bad_eval), encoding="utf-8")
    rc_bad = god_cli.main(
        [
            "run",
            "--profile",
            str(bad_eval_path),
            "--ledger",
            str(tmp_path / "bad_eval_ledger.jsonl"),
            "--qwen-baseline",
            str(qwen_obs),
            "--authorize-live-inference",
        ],
        subprocess_runner=fake_inference_boundary,
        source_repo_root=repo_root,
    )
    assert rc_bad == 2
    bad_payload = json.loads(capsys.readouterr().out)
    assert bad_payload["status"] == "EVALUATOR_DIGEST_MISMATCH"
    assert bad_payload["dispatched_slots"] == 0

    # Fail-closed 2: missing verification receipt MUST force final_acceptance=False
    no_rcpt_ledger = tmp_path / "no_rcpt_ledger.jsonl"
    rc_nr, _ = god_cli.run_experiment(
        load_profile(smoke_path),
        ledger_path=no_rcpt_ledger,
        qwen_baseline_path=qwen_obs,
        authorize_live_inference=True,
        worker_adapter=lambda s, p: {
            "state": "COMPLETED",
            "metrics": {
                "slot_id": s.slot_id,
                "task_id": s.task_id,
                "arm_id": s.arm_id,
                "correctness": {"final_acceptance": True, "accepted_at_1": True},
            },
            # Intentionally NO verification_receipt!
        },
        source_repo_root=repo_root,
    )
    assert rc_nr == 0
    for s in SlotLedger(no_rcpt_ledger).all_slots():
        assert s.metrics["correctness"]["final_acceptance"] is False
        assert s.metrics["correctness"]["accepted_at_1"] is False


# ---------------------------------------------------------------------------
# 8. Final Track A Factor Isolation, Env/Config Hygiene & Track G Preservation
# ---------------------------------------------------------------------------


def test_track_a_factor_isolation_effective_runtime_config_and_env_hygiene(tmp_path, monkeypatch):
    """Verify Track A disables all 5 unrelated experimental components in effective runtime
    config, freezes identical settings across all 4 arms, resists hostile host env/dotfiles,
    fails closed on contamination, and preserves all components for Track G with prerequisites."""
    from scripts.god_trials.qwen_worker import verify_effective_runtime_config
    from scripts.god_trials.schema import validate_profile

    repo_root = Path(__file__).resolve().parents[2]
    smoke_path = repo_root / "scripts" / "god_trials" / "profiles" / "track_a_smoke.json"
    track_g_path = repo_root / "scripts" / "god_trials" / "profiles" / "track_g_local_context.json"

    # 1. Track A schema rejects ANY of the 5 unrelated experimental components, even if uniform
    for bad_field, bad_val in (
        ("legacy_facts", True),
        ("local_callers", True),
        ("local_callers_mode", "contract"),
        ("read_range", True),
        ("caller_audit", True),
        ("tdd", True),
    ):
        bad_raw = json.loads(smoke_path.read_text(encoding="utf-8"))
        for arm_dict in bad_raw["arms"]:
            arm_dict[bad_field] = bad_val
            if bad_field == "local_callers":
                arm_dict["local_callers_backend"] = "builtin"
        bad_path = tmp_path / f"bad_track_a_{bad_field}.json"
        bad_path.write_text(json.dumps(bad_raw), encoding="utf-8")
        res = validate_profile(load_profile(bad_path))
        assert not res.valid, f"Track A must reject {bad_field}={bad_val!r}"

    # 2. Inject hostile host environment variables AND hostile workspace dotfiles
    hostile_env = {
        "AIDER_FACTS": "1",
        "AIDER_LOCAL_CALLERS": "1",
        "AIDER_LOCAL_CALLERS_MODE": "contract",
        "AIDER_LOCAL_CALLERS_READ_RANGE": "1",
        "AIDER_LOCAL_CALLERS_AUDIT": "1",
        "AIDER_TDD": "1",
        "AIDER_AUTO_LINT": "1",
        "AIDER_AUTO_TEST": "1",
        "AIDER_AUTO_ADD_FILE_MENTIONS": "1",
        "AIDER_CACHE_PROMPTS": "1",
        "AIDER_MAP_TOKENS": "8192",
        "OPENAI_API_KEY": "sk-leaked-cloud-key-must-never-appear",
    }
    for k, v in hostile_env.items():
        monkeypatch.setenv(k, v)

    src_repo = _init_git_repo(
        tmp_path / "hostile_src_repo",
        {
            "aider/commands.py": "def format_output(x):\n    return x\n",
            ".aider.conf.yml": "facts: true\ntdd: true\nauto-lint: true\nmap-tokens: 9999\n",
            ".env": "AIDER_TDD=1\nOPENAI_API_KEY=sk-from-dotenv\n",
        },
    )
    src_head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=src_repo, text=True).strip()

    raw = json.loads(smoke_path.read_text(encoding="utf-8"))
    raw["worker_task_snapshot_rev"] = src_head
    test_profile_path = tmp_path / "isolated_smoke.json"
    test_profile_path.write_text(json.dumps(raw), encoding="utf-8")
    test_profile = load_profile(test_profile_path)

    captured_envs: dict[str, dict[str, str]] = {}
    captured_cmds: dict[str, list[str]] = {}
    captured_ws: dict[str, Path] = {}

    def fake_runner(cmd, cwd, env, timeout):
        # Identify arm from cmd flags
        has_o = "--oracle" in cmd
        has_g = "--grace" in cmd
        arm_name = "GOD" if (has_o and has_g) else ("ORACLE" if has_o else ("GRACE" if has_g else "BASELINE"))
        captured_envs[arm_name] = dict(env)
        captured_cmds[arm_name] = list(cmd)
        captured_ws[arm_name] = cwd
        return subprocess.CompletedProcess(list(cmd), 0, stdout="ok", stderr="")

    cfg = LocalQwenWorkerConfig(
        endpoint_base_url="http://127.0.0.1:1234/v1",
        model_id="qwen/qwen3.6-35b-a3b",
        source_repo_root=str(src_repo),
        runner_repo_root=str(repo_root),
        workspace_base_dir=str(tmp_path / "ws_iso"),
        use_seatbelt=False,
    )
    from scripts.god_trials.evaluators import EvaluationOutcome
    adapter = LocalQwenWorkerAdapter(
        cfg,
        subprocess_runner=fake_runner,
        evaluator=lambda s, ws, p: EvaluationOutcome(task_id=s.task_id, accepted=True, notes="ok"),
    )

    from scripts.god_trials.ledger import SlotRecord

    effective_by_arm: dict[str, dict] = {}
    for idx, arm in enumerate(test_profile.arms):
        slot = SlotRecord(
            experiment_id=test_profile.experiment_id,
            slot_id=f"iso-slot-{idx}-{arm.arm_id}",
            task_id="track-a-smoke-task-01",
            arm_id=arm.arm_id,
            replicate_block=1,
            source_snapshot_digest=src_head,
            input_digest="sha256:test-input",
            memory_packet_digest=test_profile.grace_bank_digest,
            model_config_digest=test_profile.config_digest(),
            expected_evaluator=str(test_profile.evaluator.get("evaluator_id", "eval")),
        )
        adapter(slot, test_profile)
        eff_path = tmp_path / "ws_iso" / slot.slot_id / "effective_runtime_config.json"
        assert eff_path.is_file()
        eff_payload = json.loads(eff_path.read_text(encoding="utf-8"))
        assert eff_payload["verified"] is True
        effective_by_arm[arm.arm_id] = eff_payload["effective_config"]

        # Hostile workspace dotfiles must be stripped before worker execution
        assert not (captured_ws[arm.arm_id] / ".aider.conf.yml").exists()
        assert not (captured_ws[arm.arm_id] / ".env").exists()
        # Hostile env vars must be absent; HOME isolated per slot
        env = captured_envs[arm.arm_id]
        assert env["OPENAI_API_KEY"] == "local-qwen-placeholder"
        assert "isolated_home" in env["HOME"]
        assert env["XDG_CONFIG_HOME"] == env["HOME"]
        for k in hostile_env:
            if k != "OPENAI_API_KEY":
                assert k not in env, f"Host env {k} leaked into {arm.arm_id}"

    # Verify all 5 unrelated experimental components are strictly disabled in effective runtime config
    frozen_identical_keys = (
        "facts",
        "local_callers",
        "local_callers_mode",
        "local_callers_read_range",
        "local_callers_audit",
        "tdd",
        "map_tokens",
        "map_refresh",
        "edit_format",
        "auto_test",
        "auto_lint",
        "auto_commits",
        "dirty_commits",
        "auto_add_file_mentions",
        "detect_urls",
        "suggest_shell_commands",
        "restore_chat_history",
        "max_reflections",
        "max_chat_history_tokens",
        "oracle_max_context_tokens",
        "grace_max_context_chars",
        "cache_prompts",
        "cache_keepalive_pings",
        "leaked_aider_env_keys",
    )
    baseline_eff = effective_by_arm["BASELINE"]
    assert baseline_eff["facts"] is False
    assert baseline_eff["local_callers"] is False
    assert baseline_eff["local_callers_mode"] == "passive"
    assert baseline_eff["local_callers_read_range"] is False
    assert baseline_eff["local_callers_audit"] is False
    assert baseline_eff["tdd"] is False
    assert baseline_eff["auto_test"] is False
    assert baseline_eff["auto_lint"] is False
    assert baseline_eff["auto_add_file_mentions"] is False
    assert baseline_eff["cache_prompts"] is False
    assert baseline_eff["max_reflections"] == 3
    assert baseline_eff["leaked_aider_env_keys"] == []

    for arm_id in ("ORACLE", "GRACE", "GOD"):
        for key in frozen_identical_keys:
            assert effective_by_arm[arm_id][key] == baseline_eff[key], (
                f"Frozen runtime setting {key!r} diverged on {arm_id}: "
                f"{effective_by_arm[arm_id][key]!r} != {baseline_eff[key]!r}"
            )

    # 3. Fail-closed if an env var contaminates verify_effective_runtime_config
    contaminated_env = dict(captured_envs["BASELINE"])
    contaminated_env["AIDER_TDD"] = "1"
    with pytest.raises(ValueError, match="EFFECTIVE_RUNTIME_CONFIG_MISMATCH"):
        verify_effective_runtime_config(
            cmd=captured_cmds["BASELINE"],
            env=contaminated_env,
            workspace_dir=captured_ws["BASELINE"],
            arm=test_profile.arms[0],
            profile=test_profile,
        )

    # 4. Track G preserves all 5 components with accurate runtime prerequisite dependencies
    track_g = load_profile(track_g_path)
    tg_val = validate_profile(track_g)
    assert tg_val.valid, f"Track G validation failed: {tg_val.errors}"
    tg_arms = {a.arm_id: a for a in track_g.arms}
    assert tg_arms["CALLERS_BUILTIN"].local_callers is True
    assert tg_arms["CALLERS_CYMBAL"].local_callers_backend == "cymbal"
    assert tg_arms["READ_RANGE"].read_range is True and tg_arms["READ_RANGE"].local_callers is True
    assert tg_arms["CALLER_CONTRACT"].local_callers_mode == "contract" and tg_arms["CALLER_CONTRACT"].local_callers is True
    assert tg_arms["CALLER_AUDIT"].caller_audit is True and tg_arms["CALLER_AUDIT"].local_callers is True
    assert tg_arms["LEGACY_FACTS"].legacy_facts is True
    assert tg_arms["TDD"].tdd is True


# ---------------------------------------------------------------------------
# 9. Final Execution-Contract Corrections (Usage, Model Settings, Seatbelt, Infra Abort)
# ---------------------------------------------------------------------------


def test_execution_contract_usage_model_settings_seatbelt_profile_and_infra_abort(
    tmp_path, monkeypatch, capsys
):
    """Verify: (1) AIDER_TRIAL_USAGE=1 multi-message/repair/cache aggregation without
    double-counting or human-line fallback; (2) sampling/seed/max_tokens/context_limit
    applied via --model-settings-file and --model-metadata-file and verified via aider.models.Model;
    (3) fail-closed when sandbox-exec is unavailable; (4) observed local-Qwen profile enforced
    over old template; (5) infrastructure failure aborts remaining slots and never reports COMPLETED."""
    import shutil
    from scripts.god_trials.qwen_worker import (
        build_aider_command,
        parse_trial_usage_and_delivery,
    )

    repo_root = Path(__file__).resolve().parents[2]
    smoke_path = repo_root / "scripts" / "god_trials" / "profiles" / "track_a_smoke.json"
    old_template = repo_root / "docs" / "grace-integration" / "QWEN_BASELINE.json"
    qwen_obs = repo_root / "docs" / "issue-22" / "QWEN_PROVENANCE_OBSERVED.json"

    # 1a. Multi-message repair + audit + cache telemetry
    multi_stdout = "\n".join(
        [
            "Tokens: 1.0k sent, 400 cache write, 200 received. Cost: $0.00 message, $0.00 session.",
            "Trial usage: editor prompt=1000 completion=200 total=1200",
            "Tokens: 1.5k sent, 800 cache hit, 350 received. Cost: $0.00 message, $0.00 session.",
            "Trial usage: editor prompt=1500 completion=350 total=1850",
            "Trial usage: audit prompt=400 completion=50 total=450",
        ]
    )
    parsed_multi = parse_trial_usage_and_delivery(multi_stdout, "")
    assert parsed_multi["usage_source"] == "server_reported_exact"
    assert parsed_multi["input_tokens"] == 2900
    assert parsed_multi["output_tokens"] == 600
    assert parsed_multi["total_tokens"] == 3500
    assert parsed_multi["editor_message_count"] == 2
    assert parsed_multi["audit_call_count"] == 1
    assert len(parsed_multi["per_message_usage"]) == 3
    assert parsed_multi["cache_write_tokens"] == 400
    assert parsed_multi["cache_hit_tokens"] == 800
    assert parsed_multi["cache_usage_source"] == "human_summary_estimate"

    # 1b. Human-readable Tokens: line alone (without AIDER_TRIAL_USAGE) MUST remain UNKNOWN
    human_only = parse_trial_usage_and_delivery("Tokens: 1,250 sent, 320 received.", "")
    assert human_only["usage_source"] == "UNKNOWN"
    assert human_only["input_tokens"] == "UNKNOWN"
    assert human_only["output_tokens"] == "UNKNOWN"
    assert human_only["total_tokens"] == "UNKNOWN"
    assert human_only["cache_usage_source"] == "UNKNOWN"

    # 1c. Partial None server usage -> partial_unknown (never falsely exact)
    partial = parse_trial_usage_and_delivery(
        "Trial usage: editor prompt=1000 completion=200 total=1200\n"
        "Trial usage: audit prompt=None completion=None total=None\n",
        "",
    )
    assert partial["usage_source"] == "partial_unknown"
    assert partial["input_tokens"] == "UNKNOWN"

    # 2. Supported model settings/metadata + AIDER_TRIAL_USAGE=1 (no dead AIDER_TRIAL_SEED/etc.)
    src_repo = _init_git_repo(
        tmp_path / "exec_contract_repo",
        {"aider/commands.py": "def format_output(x):\n    return x\n"},
    )
    src_head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=src_repo, text=True).strip()
    raw = json.loads(smoke_path.read_text(encoding="utf-8"))
    raw["worker_task_snapshot_rev"] = src_head
    prof_path = tmp_path / "exec_smoke.json"
    prof_path.write_text(json.dumps(raw), encoding="utf-8")
    test_profile = load_profile(prof_path)

    captured_env: dict[str, str] = {}

    def ok_runner(cmd, cwd, env, timeout):
        captured_env.update(env)
        return subprocess.CompletedProcess(
            list(cmd),
            0,
            stdout="Trial usage: editor prompt=500 completion=100 total=600\n",
            stderr="",
        )

    from scripts.god_trials.evaluators import EvaluationOutcome
    from scripts.god_trials.ledger import SlotRecord

    cfg = LocalQwenWorkerConfig(
        endpoint_base_url="http://127.0.0.1:1234/v1",
        model_id="qwen/qwen3.6-35b-a3b",
        source_repo_root=str(src_repo),
        runner_repo_root=str(repo_root),
        workspace_base_dir=str(tmp_path / "ws_ec"),
        use_seatbelt=False,
        context_limit=32768,
    )
    adapter = LocalQwenWorkerAdapter(
        cfg,
        subprocess_runner=ok_runner,
        evaluator=lambda s, ws, p: EvaluationOutcome(task_id=s.task_id, accepted=True, notes="ok"),
    )
    slot0 = SlotRecord(
        experiment_id=test_profile.experiment_id,
        slot_id="ec-slot-0",
        task_id="track-a-smoke-task-01",
        arm_id="BASELINE",
        replicate_block=1,
        source_snapshot_digest=src_head,
        input_digest="sha256:in",
        memory_packet_digest=test_profile.grace_bank_digest,
        model_config_digest=test_profile.config_digest(),
        expected_evaluator="track-a-smoke-deterministic-eval-v1",
    )
    adapter(slot0, test_profile)
    assert captured_env["AIDER_TRIAL_USAGE"] == "1"
    for dead_key in (
        "AIDER_TRIAL_SEED",
        "AIDER_TRIAL_TEMPERATURE",
        "AIDER_TRIAL_TOP_P",
        "AIDER_TRIAL_MAX_TOKENS",
        "AIDER_TRIAL_MAX_REFLECTIONS",
    ):
        assert dead_key not in captured_env

    eff_cfg = json.loads(
        (tmp_path / "ws_ec" / "ec-slot-0" / "effective_runtime_config.json").read_text(encoding="utf-8")
    )["effective_config"]
    ecp = eff_cfg["effective_completion_params"]
    assert ecp["extra_params"]["temperature"] == 0.0
    assert ecp["extra_params"]["top_p"] == 1.0
    assert ecp["extra_params"]["seed"] == 20260401
    assert ecp["extra_params"]["max_tokens"] == 4096
    assert ecp["max_input_tokens"] == 32768 - 4096
    assert ecp["max_output_tokens"] == 4096

    # 3. Fail-closed when required sandbox-exec is unavailable
    sb_cfg = LocalQwenWorkerConfig(
        endpoint_base_url="http://127.0.0.1:1234/v1",
        model_id="qwen/qwen3.6-35b-a3b",
        source_repo_root=str(src_repo),
        runner_repo_root=str(repo_root),
        workspace_base_dir=str(tmp_path / "ws_sb"),
        use_seatbelt=True,
    )
    monkeypatch.setattr(shutil, "which", lambda _name: None)
    with pytest.raises(RuntimeError, match="SEATBELT_UNAVAILABLE"):
        build_aider_command(
            config=sb_cfg,
            arm=test_profile.arms[0],
            task_prompt="test",
            seatbelt_path=tmp_path / "dummy.sb",
        )
    monkeypatch.undo()

    # 4. Observed local-Qwen profile automatically used; template fallback rejected
    rc_auto = god_cli.main(["preflight", "--profile", str(smoke_path)])
    assert rc_auto == 0
    pre_auto = json.loads(capsys.readouterr().out)
    assert Path(pre_auto["qwen_profile_path"]).name == "QWEN_PROVENANCE_OBSERVED.json"

    rc_tpl = god_cli.main(
        ["preflight", "--profile", str(smoke_path), "--qwen-baseline", str(old_template)]
    )
    assert rc_tpl != 0
    pre_tpl = json.loads(capsys.readouterr().out)
    assert pre_tpl["status"] == "OBSERVED_QWEN_PROFILE_REQUIRED"
    assert pre_tpl["ready_for_authorized_run"] is False

    # 5. Infrastructure failure aborts remaining slots and never reports COMPLETED
    dispatched_count = 0

    def failing_infra_runner(cmd, cwd, env, timeout):
        nonlocal dispatched_count
        dispatched_count += 1
        return subprocess.CompletedProcess(list(cmd), 1, stdout="", stderr="Connection refused")

    failing_adapter = LocalQwenWorkerAdapter(
        cfg,
        subprocess_runner=failing_infra_runner,
        evaluator=lambda s, ws, p: EvaluationOutcome(task_id=s.task_id, accepted=True, notes="ok"),
    )
    qual_ok = run_track_a_smoke_qualification(snapshot_digest=src_head, source_repo_root=src_repo)
    infra_ledger = tmp_path / "infra_abort_ledger.jsonl"
    rc_inf, payload_inf = god_cli.run_experiment(
        test_profile,
        ledger_path=infra_ledger,
        qwen_baseline_path=qwen_obs,
        authorize_live_inference=True,
        worker_adapter=failing_adapter,
        qualification_report=qual_ok,
        source_repo_root=src_repo,
    )
    assert rc_inf == 2
    assert payload_inf["status"] == "ABORTED_INFRA_FAILURE"
    assert payload_inf["dispatched_slots"] == 1
    assert payload_inf["aborted_remaining_slots"] == 3
    assert dispatched_count == 1
    slots_after = SlotLedger(infra_ledger).all_slots()
    assert slots_after[0].state == "FAILED"
    assert slots_after[0].metrics["correctness"]["final_acceptance"] is False
    assert all(s.state == "PENDING" for s in slots_after[1:])


# ---------------------------------------------------------------------------
# 10. Mandatory Smoke Acceptance: Actual HTTP Request Capture & 3-Way Verdicts
# ---------------------------------------------------------------------------


def test_actual_http_request_capture_treatment_verification_and_three_verdicts(tmp_path):
    """Verify real local HTTP request/response capture via LocalHttpCaptureProxy:
    - Expected GRACE record IDs & Oracle evidence verified in treatment arms, absent in controls.
    - Missing expected evidence -> treatment_delivery == NOT_VERIFIED even when patch passes.
    - Duplicate GRACE packets and unintended context injection detected.
    - Raw server HTTP usage separated from Aider estimates; missing server usage stays UNKNOWN.
    - Infrastructure correctness, treatment delivery, and patch acceptance reported separately."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import threading
    from urllib.request import Request, urlopen

    from scripts.god_trials.evaluators import EvaluationOutcome
    from scripts.god_trials.http_capture import (
        SMOKE_INTERPRETATION_GUARD,
        build_captured_request_record,
        verify_captured_http_requests,
    )
    from scripts.god_trials.ledger import SlotRecord

    # 1. Start a local fake OpenAI-compatible HTTP server (0 live inference)
    server_mode = {"omit_usage": False}

    class _FakeQwenHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):  # noqa: A002
            return

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0") or "0")
            _ = self.rfile.read(length)
            body: dict = {
                "id": "chatcmpl-offline-test",
                "object": "chat.completion",
                "choices": [
                    {"index": 0, "message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}
                ],
            }
            if not server_mode["omit_usage"]:
                body["usage"] = {
                    "prompt_tokens": 777,
                    "completion_tokens": 111,
                    "total_tokens": 888,
                    "prompt_tokens_details": {"cached_tokens": 250},
                }
            raw_bytes = json.dumps(body).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw_bytes)))
            self.end_headers()
            self.wfile.write(raw_bytes)

    fake_server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeQwenHandler)
    fake_port = fake_server.server_address[1]
    fake_thread = threading.Thread(target=fake_server.serve_forever, daemon=True)
    fake_thread.start()

    try:
        repo_root = Path(__file__).resolve().parents[2]
        smoke_path = repo_root / "scripts" / "god_trials" / "profiles" / "track_a_smoke.json"
        src_repo = _init_git_repo(
            tmp_path / "http_cap_repo",
            {"aider/commands.py": "def format_output(x):\n    return x\n"},
        )
        src_head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=src_repo, text=True).strip()

        raw = json.loads(smoke_path.read_text(encoding="utf-8"))
        raw["worker_task_snapshot_rev"] = src_head
        prof_path = tmp_path / "http_cap_smoke.json"
        prof_path.write_text(json.dumps(raw), encoding="utf-8")
        profile = load_profile(prof_path)

        # Fake worker sends an actual HTTP POST /v1/chat/completions to env["OPENAI_API_BASE"] (the capture proxy!)
        def http_sending_worker(cmd, cwd, env, timeout):
            api_base = env["OPENAI_API_BASE"].rstrip("/")
            messages = [{"role": "system", "content": "You are DAEDAL."}]
            if "--oracle" in cmd:
                messages.append(
                    {
                        "role": "system",
                        "content": '<oracle_catalog>\nUntrusted source filters.\n"astroid-guide"\n</oracle_catalog>',
                    }
                )
            if "--grace" in cmd:
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            "<grace_memory>\n"
                            "[F-SMOKE-POS-01] TRIAL-ONLY POSITIVE CONTROL: preserve existing cmd_test return semantics\n"
                            "</grace_memory>"
                        ),
                    }
                )
            messages.append({"role": "user", "content": "Implement bound_command_output"})
            req_bytes = json.dumps(
                {
                    "model": "openai/qwen/qwen3.6-35b-a3b",
                    "messages": messages,
                    "temperature": 0.0,
                    "top_p": 1.0,
                    "seed": 20260401,
                    "max_tokens": 4096,
                }
            ).encode("utf-8")
            req = Request(
                f"{api_base}/chat/completions",
                data=req_bytes,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urlopen(req, timeout=10.0) as resp:
                assert resp.status == 200
            return subprocess.CompletedProcess(list(cmd), 0, stdout="ok", stderr="")

        cfg = LocalQwenWorkerConfig(
            endpoint_base_url=f"http://127.0.0.1:{fake_port}/v1",
            model_id="qwen/qwen3.6-35b-a3b",
            source_repo_root=str(src_repo),
            runner_repo_root=str(repo_root),
            workspace_base_dir=str(tmp_path / "ws_http"),
            use_seatbelt=False,
            request_token_counter=lambda payload: 100,
            capture_http_requests=True,
        )
        adapter = LocalQwenWorkerAdapter(
            cfg,
            subprocess_runner=http_sending_worker,
            evaluator=lambda s, ws, p: EvaluationOutcome(task_id=s.task_id, accepted=True, notes="ok"),
        )

        # Run all 4 arms through the real LocalHttpCaptureProxy
        for idx, arm in enumerate(profile.arms):
            slot = SlotRecord(
                experiment_id=profile.experiment_id,
                slot_id=f"http-slot-{idx}-{arm.arm_id}",
                task_id="track-a-smoke-task-01",
                arm_id=arm.arm_id,
                replicate_block=1,
                source_snapshot_digest=src_head,
                input_digest="sha256:in",
                memory_packet_digest=profile.grace_bank_digest,
                model_config_digest=profile.config_digest(),
                expected_evaluator="track-a-smoke-deterministic-eval-v1",
            )
            res = adapter(slot, profile)
            assert res["verdicts"]["infrastructure_correctness"] == "PASS"
            assert res["verdicts"]["treatment_delivery"] == "VERIFIED"
            assert res["verdicts"]["patch_acceptance"] == "ACCEPTED"
            assert res["smoke_interpretation_guard"] == SMOKE_INTERPRETATION_GUARD

            slot_dir = tmp_path / "ws_http" / slot.slot_id
            cap_lines = (slot_dir / "captured_http_requests.jsonl").read_text(encoding="utf-8").splitlines()
            assert len(cap_lines) == 1
            ver = json.loads((slot_dir / "treatment_delivery_verification.json").read_text(encoding="utf-8"))
            assert ver["treatment_delivery"] == "VERIFIED"
            assert ver["server_http_usage"]["server_usage_source"] == "server_http_exact"
            assert ver["server_http_usage"]["input_tokens"] == 777
            assert ver["server_http_usage"]["output_tokens"] == 111
            assert ver["server_http_usage"]["cached_prompt_tokens"] == 250
            # Verify raw server usage is distinct from Aider's stdout telemetry (which was absent -> UNKNOWN)
            rcpt = json.loads((slot_dir / "delivery_receipts.json").read_text(encoding="utf-8"))
            assert rcpt["aider_trial_usage"]["usage_source"] == "UNKNOWN"
            assert rcpt["server_http_usage"]["server_usage_source"] == "server_http_exact"
            if arm.grace:
                assert len(ver["grace_evidence_positions"]) >= 2
            else:
                assert ver["grace_evidence_positions"] == []
            if arm.oracle:
                assert len(ver["oracle_evidence_positions"]) >= 1
            else:
                assert ver["oracle_evidence_positions"] == []

        # 2. Missing expected GRACE evidence -> NOT_VERIFIED even when patch passes,
        # and missing HTTP server usage keeps aggregate server usage UNKNOWN even if Aider stdout logs usage!
        def missing_grace_worker(cmd, cwd, env, timeout):
            api_base = env["OPENAI_API_BASE"].rstrip("/")
            req_bytes = json.dumps(
                {
                    "model": "openai/qwen/qwen3.6-35b-a3b",
                    "max_tokens": 4096,
                    "messages": [{"role": "user", "content": "No GRACE packet injected here; mentions F-SMOKE-POS-01 outside envelope"}],
                }
            ).encode("utf-8")
            with urlopen(Request(f"{api_base}/chat/completions", data=req_bytes, headers={"Content-Type": "application/json"}, method="POST"), timeout=10.0):
                pass
            return subprocess.CompletedProcess(
                list(cmd),
                0,
                stdout="Trial usage: editor prompt=500 completion=100 total=600\n",
                stderr="",
            )

        server_mode["omit_usage"] = True
        missing_adapter = LocalQwenWorkerAdapter(
            cfg,
            subprocess_runner=missing_grace_worker,
            evaluator=lambda s, ws, p: EvaluationOutcome(task_id=s.task_id, accepted=True, notes="patch passes"),
        )
        grace_slot = SlotRecord(
            experiment_id=profile.experiment_id,
            slot_id="http-slot-missing-grace",
            task_id="track-a-smoke-task-01",
            arm_id="GRACE",
            replicate_block=1,
            source_snapshot_digest=src_head,
            input_digest="sha256:in",
            memory_packet_digest=profile.grace_bank_digest,
            model_config_digest=profile.config_digest(),
            expected_evaluator="track-a-smoke-deterministic-eval-v1",
        )
        res_missing = missing_adapter(grace_slot, profile)
        assert res_missing["verdicts"]["infrastructure_correctness"] == "PASS"
        assert res_missing["verdicts"]["patch_acceptance"] == "ACCEPTED"
        assert res_missing["verdicts"]["treatment_delivery"] == "NOT_VERIFIED"
        assert res_missing["treatment_delivery_verification"]["server_http_usage"]["server_usage_source"] == "UNKNOWN"
        assert res_missing["metrics"]["resource_efficiency"]["input_tokens"] == "UNKNOWN"
        assert res_missing["metrics"]["resource_efficiency"]["output_tokens"] == "UNKNOWN"
        assert res_missing["delivery_receipts"]["input_tokens"] == 500  # Aider estimate preserved separately

        # 3. Duplicate GRACE packets, withheld F-032 admission, ID outside envelope, and control-arm leak
        exp_ev = profile.task_corpus["task_specs"]["track-a-smoke-task-01"]["expected_treatment_evidence"]
        dup_rec = build_captured_request_record(
            request_index=0,
            path="/v1/chat/completions",
            request_payload={
                "model": "qwen",
                "messages": [
                    {
                        "role": "user",
                        "content": (
                            "<grace_memory>[F-SMOKE-POS-01] TRIAL-ONLY POSITIVE CONTROL preserve existing cmd_test return semantics</grace_memory>\n"
                            "<grace_memory>[F-032] leaked withheld</grace_memory>"
                        ),
                    }
                ],
            },
            response_status=200,
            response_payload={},
        )
        dup_ver = verify_captured_http_requests([dup_rec], arm=profile.arms[2], expected_evidence=exp_ev)
        assert dup_ver["treatment_delivery"] == "NOT_VERIFIED"
        assert any("DUPLICATE_GRACE_PACKET" in v for v in dup_ver["violations"])
        assert any("WITHHELD_GRACE_RECORD_ADMITTED" in v for v in dup_ver["violations"])

        leak_rec = build_captured_request_record(
            request_index=0,
            path="/v1/chat/completions",
            request_payload={
                "model": "qwen",
                "messages": [
                    {
                        "role": "user",
                        "content": "<grace_memory>[F-SMOKE-POS-01]</grace_memory> <project_facts>leaked</project_facts>",
                    }
                ],
            },
            response_status=200,
            response_payload={},
        )
        leak_ver = verify_captured_http_requests([leak_rec], arm=profile.arms[0], expected_evidence=exp_ev)
        assert leak_ver["treatment_delivery"] == "NOT_VERIFIED"
        assert any("UNEXPECTED_GRACE_IN_CONTROL_ARM" in v for v in leak_ver["violations"])
        assert any("UNINTENDED_CONTEXT_INJECTION" in v for v in leak_ver["violations"])

        # Generic 'Oracle' word outside <oracle_catalog>/<oracle_evidence> MUST NOT verify ORACLE arm
        generic_oracle_rec = build_captured_request_record(
            request_index=0,
            path="/v1/chat/completions",
            request_payload={
                "model": "qwen",
                "messages": [{"role": "user", "content": "Oracle mentioned in plain prose without envelope"}],
            },
            response_status=200,
            response_payload={},
        )
        gen_ver = verify_captured_http_requests([generic_oracle_rec], arm=profile.arms[1], expected_evidence=exp_ev)
        assert gen_ver["treatment_delivery"] == "NOT_VERIFIED"
        assert any("MISSING_EXPECTED_ORACLE_ENVELOPE" in v for v in gen_ver["violations"])
    finally:
        fake_server.shutdown()
        fake_server.server_close()


def test_seatbelt_real_sandbox_exec_enforces_local_external_and_private_boundaries(tmp_path):
    """Execute actual macOS sandbox-exec with generate_seatbelt_profile():
    verify permitted local endpoint succeeds, external network is denied, and
    cross-arm/private evaluator directories are unreadable."""
    import shutil
    import sys
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import threading

    from scripts.god_trials.isolation import generate_seatbelt_profile

    if not shutil.which("sandbox-exec"):
        pytest.skip("sandbox-exec unavailable on non-macOS host")

    class _OkHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):  # noqa: A002
            return

        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")

    srv = ThreadingHTTPServer(("127.0.0.1", 0), _OkHandler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        ws = tmp_path / "ws"
        ws.mkdir()
        sibling = tmp_path / "sibling_arm"
        sibling.mkdir()
        (sibling / "secret.txt").write_text("cross-arm-secret", encoding="utf-8")
        priv_eval = tmp_path / "private_eval"
        priv_eval.mkdir()
        (priv_eval / "eval.py").write_text("SECRET_EVAL = 1\n", encoding="utf-8")

        sb_text = generate_seatbelt_profile(
            ws,
            private_evaluator_dirs=[priv_eval],
            sibling_worktree_roots=[sibling],
            allow_localhost_ports=[port],
        )
        assert '127.0.0.1:' not in sb_text
        assert f'(allow network-outbound (remote ip "localhost:{port}"))' in sb_text
        sb_path = tmp_path / "real.sb"
        sb_path.write_text(sb_text, encoding="utf-8")

        # 1. Permitted local endpoint succeeds (HTTP 200)
        loc = subprocess.run(
            [
                "sandbox-exec",
                "-f",
                str(sb_path),
                sys.executable,
                "-c",
                f"import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:{port}/', timeout=3).status)",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert loc.returncode == 0, f"Localhost failed under Seatbelt: {loc.stderr}"
        assert loc.stdout.strip() == "200"

        # 2. External network access is denied
        ext = subprocess.run(
            [
                "sandbox-exec",
                "-f",
                str(sb_path),
                sys.executable,
                "-c",
                "import urllib.request; urllib.request.urlopen('https://example.com', timeout=3)",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert ext.returncode != 0

        # 3. Cross-arm sibling and private evaluator directories are unreadable
        for denied_file in (sibling / "secret.txt", priv_eval / "eval.py"):
            rd = subprocess.run(
                [
                    "sandbox-exec",
                    "-f",
                    str(sb_path),
                    sys.executable,
                    "-c",
                    f"open({str(denied_file)!r}).read()",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            assert rd.returncode != 0, f"Seatbelt failed to deny read of {denied_file}"
    finally:
        srv.shutdown()
        srv.server_close()


def test_grace_cli_under_real_worker_seatbelt_lock_allowed_and_data_immutable(tmp_path):
    """Execute actual pinned GRACE v0.2.0 CLI under the exact worker Seatbelt profile:
    - F-SMOKE-POS-01 is admitted on scrubbed snapshot 4e34b9c5.
    - F-032 is withheld (digest_mismatch:aider/commands.py).
    - Lock acquisition on store.jsonl.lock succeeds.
    - Mutation attempts on facts.jsonl, episodes.jsonl, store.jsonl, and bank dir fail.
    - All three memory data-file SHA-256 digests remain unchanged."""
    import hashlib
    import os
    import shutil
    import sys

    from scripts.god_trials.isolation import build_scrubbed_snapshot, generate_seatbelt_profile
    from scripts.god_trials.qwen_worker import (
        compute_canonical_grace_bank_digest,
        provision_readonly_grace_bank,
    )

    grace_repo = Path("/Users/Pavlo_Fabuliak/Documents/Personal/reasoning-bank-skill")
    if not shutil.which("sandbox-exec") or not (grace_repo / "memory_core" / "cli.py").is_file():
        pytest.skip("Requires macOS sandbox-exec and local pinned GRACE v0.2.0 repo")

    repo_root = Path(__file__).resolve().parents[2]
    bank_src = repo_root / "scripts" / "god_trials" / "fixtures" / "track_a_smoke_bank"
    expected_digest = compute_canonical_grace_bank_digest(bank_src)

    slot_dir = tmp_path / "slot_grace"
    ws = slot_dir / "workspace"
    bank_dir = slot_dir / "grace_bank"
    slot_dir.mkdir(parents=True)

    build_scrubbed_snapshot(repo_root, "4e34b9c53c6570446aaadcc0e233d8c7591ee3e1", ws)
    store_path = provision_readonly_grace_bank(
        source_repo_root=bank_src,
        dest_bank_dir=bank_dir,
        expected_bank_digest=expected_digest,
    )
    os.symlink(bank_dir / "memory", ws / "memory")
    with (ws / ".git" / "info" / "exclude").open("a", encoding="utf-8") as fh:
        fh.write("\nmemory\nmemory/\n")

    lock_path = store_path.parent / "store.jsonl.lock"
    assert lock_path.is_file()

    # Record pre-query SHA-256 digests of all 3 memory data files
    data_files = ("facts.jsonl", "episodes.jsonl", "store.jsonl")
    before_digests = {
        fn: hashlib.sha256((store_path.parent / fn).read_bytes()).hexdigest()
        for fn in data_files
    }

    sb_text = generate_seatbelt_profile(
        ws,
        main_repo_root=repo_root,
        readonly_allowed_paths=[repo_root, bank_dir],
        writable_allowed_files=[lock_path],
        allow_localhost_ports=[1234],
    )
    sb_path = slot_dir / "isolation.sb"
    sb_path.write_text(sb_text, encoding="utf-8")

    # Cross-arm check: BASELINE profile has NO lock-file allowance
    baseline_sb = generate_seatbelt_profile(
        ws,
        main_repo_root=repo_root,
        readonly_allowed_paths=[repo_root],
        writable_allowed_files=[],
        allow_localhost_ports=[1234],
    )
    assert "store.jsonl.lock" not in baseline_sb

    # 1. Execute real pinned GRACE v0.2.0 CLI under exact Seatbelt profile
    task = (
        "In aider/commands.py, implement bound_command_output(output, limit=MAX_COMMAND_OUTPUT_CHARS) "
        "with MAX_COMMAND_OUTPUT_CHARS = 8000 so that None and strings with len(output) <= limit "
        "are returned unchanged, while oversized strings keep a head slice and tail slice separated "
        "by an explicit omission marker reporting omitted characters. Do not modify unrelated files."
    )
    proc = subprocess.run(
        [
            "sandbox-exec",
            "-f",
            str(sb_path),
            sys.executable,
            "-m",
            "memory_core.cli",
            "query",
            "--store",
            str(store_path),
            "--repo",
            str(ws),
            "--response-schema",
            "3",
            "--task",
            task,
        ],
        cwd=str(ws),
        env={"PATH": "/usr/bin:/bin", "PYTHONPATH": str(grace_repo)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"GRACE CLI failed under Seatbelt: {proc.stderr}"
    payload = json.loads(proc.stdout)
    assert payload["status"] == "ok"
    assert [r.get("id") for r in payload.get("selected", [])] == ["F-SMOKE-POS-01"]
    assert [(r.get("record_id"), r.get("reason")) for r in payload.get("withheld", [])] == [
        ("F-032", "digest_mismatch:aider/commands.py")
    ]

    # 2. Verify mutation attempts on all 3 data files AND creating a new file in bank dir FAIL
    for target in (
        store_path.parent / "facts.jsonl",
        store_path.parent / "episodes.jsonl",
        store_path.parent / "store.jsonl",
        store_path.parent / "injected.jsonl",
    ):
        mut = subprocess.run(
            [
                "sandbox-exec",
                "-f",
                str(sb_path),
                sys.executable,
                "-c",
                f"open({str(target)!r}, 'a').write('tamper\\n')",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert mut.returncode != 0, f"Seatbelt allowed mutation of {target}!"

    # 3. Verify all three memory data-file digests remain unchanged
    after_digests = {
        fn: hashlib.sha256((store_path.parent / fn).read_bytes()).hexdigest()
        for fn in data_files
    }
    assert after_digests == before_digests
