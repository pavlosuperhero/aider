"""Unified offline GOD trial harness safety, isolation, and methodology tests.

Verifies all offline CLI subcommands, all 8 Track profiles (A-H), live-inference
refusal guards, arm-confounding detection, EARLY/EVENT byte-parity replay,
workspace scrubbing & macOS Seatbelt isolation, evaluator spec validation,
local-Qwen provenance validation, three-tier cost-per-accepted accounting,
SlotLedger non-redispatch & manifest checks, and historical registry pooling.
Zero LLM calls.
"""

from __future__ import annotations

from dataclasses import replace
import json
from pathlib import Path
import subprocess
from typing import Any

import pytest

from scripts.god_trials import (
    ArmConfig,
    CorrectnessMetrics,
    ExperimentProfile,
    FixedPacketReplayTransport,
    KnowledgePipelineMetrics,
    ReplayPacket,
    ResourceEfficiencyMetrics,
    STATUS_BLOCKED_LOCAL_QWEN,
    STATUS_DEFERRED_OWNER_APPROVAL,
    SlotLedger,
    SlotMetrics,
    SlotRecord,
    aggregate_cost_per_accepted_task,
    aggregate_experiment_metrics,
    build_scrubbed_snapshot,
    check_pooling_compatibility,
    classify_edit_scope,
    detect_arm_confounding,
    generate_seatbelt_profile,
    generate_sha256_manifest,
    list_profile_paths,
    load_profile,
    load_qwen_baseline,
    load_registry,
    main as cli_main,
    resume_experiment,
    run_experiment,
    validate_evaluator_spec,
    validate_profile,
    validate_qwen_provenance,
    validate_registry,
    verify_early_event_parity,
    verify_sha256_manifest,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
PROFILES_DIR = REPO_ROOT / "scripts" / "god_trials" / "profiles"
DOCS_DIR = REPO_ROOT / "docs" / "grace-integration"
QWEN_BASELINE_PATH = DOCS_DIR / "QWEN_BASELINE.json"
REGISTRY_PATH = DOCS_DIR / "EXPERIMENT_REGISTRY.jsonl"

EXPECTED_TRACK_PROFILES = (
    "track_a_factorial.json",
    "track_a_smoke.json",
    "track_b_gold_vs_grace.json",
    "track_c_facts.json",
    "track_d_episodes_timing.json",
    "track_e_governed_event.json",
    "track_f_oracle.json",
    "track_g_local_context.json",
    "track_h_longitudinal.json",
)


class _SpyWorkerAdapter:
    """Test double that counts any attempted worker/LLM dispatch."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def __call__(self, slot: SlotRecord, profile: ExperimentProfile) -> dict[str, Any]:
        self.calls.append((slot.slot_id, profile.experiment_id))
        return {"state": "COMPLETED", "notes": "spy"}


def _make_slot(
    slot_id: str,
    *,
    task_id: str = "task-01",
    arm_id: str = "BASELINE",
    state: str = "PENDING",
    metrics: dict[str, Any] | None = None,
) -> SlotRecord:
    return SlotRecord(
        experiment_id="exp-test-v1",
        slot_id=slot_id,
        task_id=task_id,
        arm_id=arm_id,
        replicate_block=1,
        source_snapshot_digest="a" * 64,
        input_digest="b" * 64,
        memory_packet_digest="c" * 64,
        model_config_digest="d" * 64,
        expected_evaluator="eval-v1",
        state=state,
        metrics=metrics,
    )


def _run_git(repo: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", *args],
        cwd=str(repo),
        capture_output=True,
        text=True,
        check=True,
    )
    return completed.stdout.strip()


# ---------------------------------------------------------------------------
# 1. Offline CLI subcommands (0 outbound LLM/worker calls)
# ---------------------------------------------------------------------------


def test_offline_cli_commands_zero_worker_calls(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    spy = _SpyWorkerAdapter()
    track_a = PROFILES_DIR / "track_a_factorial.json"
    ledger_path = tmp_path / "planned_ledger.jsonl"

    # inventory
    rc = cli_main(
        [
            "inventory",
            "--profiles-dir",
            str(PROFILES_DIR),
            "--registry",
            str(REGISTRY_PATH),
        ],
        worker_adapter=spy,
    )
    assert rc == 0
    inv = json.loads(capsys.readouterr().out)
    assert inv["live_inference_calls"] == 0
    assert inv["profiles_count"] == 9

    # validate
    rc = cli_main(
        [
            "validate",
            "--profiles-dir",
            str(PROFILES_DIR),
            "--qwen-baseline",
            str(QWEN_BASELINE_PATH),
            "--registry",
            str(REGISTRY_PATH),
        ],
        worker_adapter=spy,
    )
    assert rc == 0
    val = json.loads(capsys.readouterr().out)
    assert val["valid"] is True
    assert val["live_inference_calls"] == 0

    # plan (writes SlotLedger)
    rc = cli_main(
        ["plan", "--profile", str(track_a), "--ledger", str(ledger_path)],
        worker_adapter=spy,
    )
    assert rc == 0
    plan_out = json.loads(capsys.readouterr().out)
    assert plan_out["live_inference_calls"] == 0
    assert plan_out["planned_slots"] > 0
    assert ledger_path.is_file()

    # dry-run
    rc = cli_main(["dry-run", "--profile", str(track_a)], worker_adapter=spy)
    assert rc == 0
    dry_out = json.loads(capsys.readouterr().out)
    assert dry_out["live_inference_calls"] == 0
    assert dry_out["dispatched_experimental_worker_sessions"] == 0

    # preflight
    rc = cli_main(
        [
            "preflight",
            "--profile",
            str(track_a),
            "--qwen-baseline",
            str(QWEN_BASELINE_PATH),
        ],
        worker_adapter=spy,
    )
    assert rc == 0
    pre_out = json.loads(capsys.readouterr().out)
    assert pre_out["status"] == STATUS_DEFERRED_OWNER_APPROVAL
    assert pre_out["live_inference_calls"] == 0

    # Populate a scored ledger offline for score & report
    scored_ledger_path = tmp_path / "scored_ledger.jsonl"
    ledger = SlotLedger(scored_ledger_path)
    slot = _make_slot("s-1", arm_id="BASELINE")
    ledger.preassign([slot])
    ledger.transition("s-1", "LAUNCHED")
    ledger.transition(
        "s-1",
        "COMPLETED",
        metrics=SlotMetrics(
            slot_id="s-1",
            task_id="task-01",
            arm_id="BASELINE",
            correctness=CorrectnessMetrics(
                accepted_at_1=True, accepted_within_budget=True, final_acceptance=True
            ),
            resource_efficiency=ResourceEfficiencyMetrics(
                input_tokens=500, output_tokens=100, thinking_tokens=50, model_calls=1, wall_seconds=2.5
            ),
        ).to_dict(),
    )

    # score
    rc = cli_main(["score", "--ledger", str(scored_ledger_path)], worker_adapter=spy)
    assert rc == 0
    score_out = json.loads(capsys.readouterr().out)
    assert score_out["live_inference_calls"] == 0
    assert score_out["scored_slots"] == 1

    # report (json + markdown)
    rc = cli_main(
        [
            "report",
            "--ledger",
            str(scored_ledger_path),
            "--profile",
            str(track_a),
            "--format",
            "json",
        ],
        worker_adapter=spy,
    )
    assert rc == 0
    rep_out = json.loads(capsys.readouterr().out)
    assert rep_out["live_inference_calls"] == 0
    assert rep_out["experiment_id"] == "god-track-a-factorial-v1"

    rc = cli_main(
        [
            "report",
            "--ledger",
            str(scored_ledger_path),
            "--profile",
            str(track_a),
            "--format",
            "markdown",
        ],
        worker_adapter=spy,
    )
    assert rc == 0
    md_out = capsys.readouterr().out
    assert md_out.startswith("# GOD Trial Report")

    assert spy.calls == []


# ---------------------------------------------------------------------------
# 2. All 8 Track profiles pass validate and dry-run with 0 LLM calls
# ---------------------------------------------------------------------------


def test_all_eight_track_profiles_validate_and_dry_run(
    capsys: pytest.CaptureFixture[str],
) -> None:
    profile_paths = list_profile_paths(PROFILES_DIR)
    assert tuple(p.name for p in profile_paths) == EXPECTED_TRACK_PROFILES
    spy = _SpyWorkerAdapter()

    for profile_path in profile_paths:
        rc_val = cli_main(
            [
                "validate",
                "--profile",
                str(profile_path),
                "--qwen-baseline",
                str(QWEN_BASELINE_PATH),
                "--registry",
                str(REGISTRY_PATH),
            ],
            worker_adapter=spy,
        )
        val_payload = json.loads(capsys.readouterr().out)
        assert rc_val == 0, f"{profile_path.name} failed validate: {val_payload}"
        assert val_payload["valid"] is True
        assert val_payload["live_inference_calls"] == 0

        rc_dry = cli_main(["dry-run", "--profile", str(profile_path)], worker_adapter=spy)
        dry_payload = json.loads(capsys.readouterr().out)
        assert rc_dry == 0, f"{profile_path.name} failed dry-run: {dry_payload}"
        assert dry_payload["live_inference_calls"] == 0
        assert dry_payload["dispatched_experimental_worker_sessions"] == 0
        assert dry_payload["planned_slots"] >= 1

    assert spy.calls == []


# ---------------------------------------------------------------------------
# 3. run and resume refuse execution without --authorize-live-inference
# ---------------------------------------------------------------------------


def test_run_and_resume_refuse_without_authorize_flag(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    track_a = PROFILES_DIR / "track_a_factorial.json"
    ledger_path = tmp_path / "refused_ledger.jsonl"
    spy = _SpyWorkerAdapter()

    rc_run = cli_main(
        [
            "run",
            "--profile",
            str(track_a),
            "--ledger",
            str(ledger_path),
            "--qwen-baseline",
            str(QWEN_BASELINE_PATH),
        ],
        worker_adapter=spy,
    )
    run_out = json.loads(capsys.readouterr().out)
    assert rc_run != 0
    assert run_out["status"] == "REFUSED_LIVE_INFERENCE_NOT_AUTHORIZED"
    assert run_out["dispatched_slots"] == 0
    assert spy.calls == []

    rc_res = cli_main(
        [
            "resume",
            "--profile",
            str(track_a),
            "--ledger",
            str(ledger_path),
            "--qwen-baseline",
            str(QWEN_BASELINE_PATH),
        ],
        worker_adapter=spy,
    )
    res_out = json.loads(capsys.readouterr().out)
    assert rc_res != 0
    assert res_out["status"] == "REFUSED_LIVE_INFERENCE_NOT_AUTHORIZED"
    assert res_out["dispatched_slots"] == 0
    assert spy.calls == []

    # Direct API calls also refuse without authorize_live_inference=True
    prof = load_profile(track_a)
    rc_direct, payload_direct = run_experiment(
        prof,
        ledger_path=ledger_path,
        qwen_baseline_path=QWEN_BASELINE_PATH,
        authorize_live_inference=False,
        worker_adapter=spy,
    )
    assert rc_direct != 0
    assert payload_direct["dispatched_slots"] == 0

    rc_direct_res, payload_direct_res = resume_experiment(
        prof,
        ledger_path=ledger_path,
        qwen_baseline_path=QWEN_BASELINE_PATH,
        authorize_live_inference=False,
        worker_adapter=spy,
    )
    assert rc_direct_res != 0
    assert payload_direct_res["dispatched_slots"] == 0
    assert spy.calls == []


# ---------------------------------------------------------------------------
# 4. Arm confounding detection
# ---------------------------------------------------------------------------


def test_detect_arm_confounding_catches_confounded_track_a_and_g_arms() -> None:
    track_a = load_profile(PROFILES_DIR / "track_a_factorial.json")
    assert detect_arm_confounding(track_a) == []

    # Confound Track A: change both oracle=True AND legacy_facts=True in one arm
    confounded_arm = ArmConfig(
        arm_id="ORACLE_PLUS_LEGACY_FACTS",
        description="Confounded arm enabling both oracle and legacy_facts",
        oracle=True,
        grace=False,
        grace_mode="off",
        legacy_facts=True,
    )
    confounded_track_a = replace(track_a, arms=(track_a.arms[0], confounded_arm))
    errors_a = detect_arm_confounding(confounded_track_a)
    assert errors_a
    assert any("legacy_facts" in err for err in errors_a)
    assert validate_profile(confounded_track_a).valid is False

    # Confound Track G: vary 2 factors (tdd + caller_audit) without is_factorial_combination=True
    track_g = load_profile(PROFILES_DIR / "track_g_local_context.json")
    assert detect_arm_confounding(track_g) == []
    baseline_g = next(a for a in track_g.arms if a.is_baseline)
    confounded_g_arm = replace(
        baseline_g,
        arm_id="CONFOUNDED_TDD_AUDIT",
        is_baseline=False,
        is_factorial_combination=False,
        tdd=not baseline_g.tdd,
        caller_audit=not baseline_g.caller_audit,
    )
    confounded_track_g = replace(track_g, arms=(baseline_g, confounded_g_arm))
    errors_g = detect_arm_confounding(confounded_track_g)
    assert errors_g
    assert any("confounded" in err.lower() or "multiple factors" in err.lower() for err in errors_g)


# ---------------------------------------------------------------------------
# 5. FixedPacketReplayTransport + verify_early_event_parity
# ---------------------------------------------------------------------------


def test_fixed_packet_replay_transport_early_event_parity() -> None:
    transport = FixedPacketReplayTransport(
        "Record F-001: retry_billing_charge clamps at 15s.\r\nLine 2.",
        record_ids=("F-001",),
        role="user",
    )
    early_pkt = transport.deliver("EARLY")
    event_pkt = transport.deliver("EVENT")

    parity = verify_early_event_parity(early_pkt, event_pkt)
    assert parity.identical is True
    assert parity.early_sha256 == parity.event_sha256 == transport.sha256
    assert parity.early_byte_length == parity.event_byte_length == len(transport.payload_bytes)
    assert early_pkt.payload_bytes == event_pkt.payload_bytes
    assert early_pkt.role == event_pkt.role == "user"
    assert early_pkt.open_delimiter == event_pkt.open_delimiter
    assert early_pkt.close_delimiter == event_pkt.close_delimiter

    # Chat messages also carry identical role and content
    assert transport.as_chat_message("EARLY") == transport.as_chat_message("EVENT")

    # Detect role mismatch
    bad_role = ReplayPacket(
        mode="EVENT",
        role="system",
        open_delimiter=event_pkt.open_delimiter,
        close_delimiter=event_pkt.close_delimiter,
        payload_bytes=event_pkt.payload_bytes,
        sha256=event_pkt.sha256,
        record_ids=event_pkt.record_ids,
    )
    assert verify_early_event_parity(early_pkt, bad_role).identical is False

    # Detect delimiter mismatch
    bad_delim = ReplayPacket(
        mode="EVENT",
        role=event_pkt.role,
        open_delimiter="<<<ALT_OPEN>>>",
        close_delimiter=event_pkt.close_delimiter,
        payload_bytes=event_pkt.payload_bytes,
        sha256=event_pkt.sha256,
        record_ids=event_pkt.record_ids,
    )
    assert verify_early_event_parity(early_pkt, bad_delim).identical is False

    # Detect raw byte mismatch
    assert verify_early_event_parity(early_pkt.payload_bytes, b"tampered").identical is False


# ---------------------------------------------------------------------------
# 6. Workspace snapshot scrubbing & macOS Seatbelt isolation
# ---------------------------------------------------------------------------


def test_build_scrubbed_snapshot_and_seatbelt_isolation(tmp_path: Path) -> None:
    src_repo = tmp_path / "source_repo"
    src_repo.mkdir()
    _run_git(src_repo, "init", "-q", "-b", "main")
    _run_git(src_repo, "config", "user.name", "Test")
    _run_git(src_repo, "config", "user.email", "test@example.com")

    # Commit 1 (pre-fix state with sensitive paths that must be scrubbed)
    (src_repo / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    (src_repo / "trial-results").mkdir()
    (src_repo / "trial-results" / "leak.json").write_text('{"secret": true}\n', encoding="utf-8")
    (src_repo / "docs" / "tasks").mkdir(parents=True)
    (src_repo / "docs" / "tasks" / "solution_notes.md").write_text("future answer\n", encoding="utf-8")
    (src_repo / "memory").mkdir()
    (src_repo / "memory" / "facts.jsonl").write_text('{"id": "F-1"}\n', encoding="utf-8")
    _run_git(src_repo, "add", "-A")
    _run_git(src_repo, "commit", "-q", "-m", "Pre-fix base commit")
    base_commit = _run_git(src_repo, "rev-parse", "HEAD")

    # Commit 2 (post-fix commit that must NOT appear in the scrubbed snapshot)
    (src_repo / "app.py").write_text("VALUE = 42  # fixed\n", encoding="utf-8")
    _run_git(src_repo, "add", "app.py")
    _run_git(src_repo, "commit", "-q", "-m", "Post-fix commit")

    snapshot_dir = tmp_path / "scrubbed_snapshot"
    result = build_scrubbed_snapshot(src_repo, base_commit, snapshot_dir)

    assert result.source_commit == base_commit
    assert (snapshot_dir / "app.py").read_text(encoding="utf-8") == "VALUE = 1\n"
    assert not (snapshot_dir / "trial-results").exists()
    assert not (snapshot_dir / "docs" / "tasks").exists()
    assert not (snapshot_dir / "memory").exists()
    assert "trial-results" in result.scrubbed_paths
    assert "docs/tasks" in result.scrubbed_paths
    assert "memory" in result.scrubbed_paths
    # Single-commit Git history (no post-fix history)
    assert _run_git(snapshot_dir, "rev-list", "--count", "HEAD") == "1"

    # Seatbelt profile denies private evaluators, sibling worktrees, brain, and skill roots
    fake_home = tmp_path / "fake_home"
    priv_eval = tmp_path / "private_evaluators"
    sibling_wt = tmp_path / "sibling_worktree"
    profile_text = generate_seatbelt_profile(
        workspace_dir=snapshot_dir,
        main_repo_root=src_repo,
        private_evaluator_dirs=[priv_eval],
        sibling_worktree_roots=[sibling_wt],
        home_dir=fake_home,
    )
    assert "(deny network-outbound)" in profile_text
    assert f'(deny file-read* file-write* (subpath "{priv_eval.resolve()}"))' in profile_text
    assert f'(deny file-read* file-write* (subpath "{sibling_wt.resolve()}"))' in profile_text
    assert f'(deny file-read* file-write* (subpath "{(fake_home / ".gemini" / "antigravity" / "brain").resolve()}"))' in profile_text
    assert f'(deny file-read* file-write* (subpath "{(fake_home / ".gemini" / "config" / "skills").resolve()}"))' in profile_text
    assert f'(deny file-read* file-write* (subpath "{(fake_home / ".gemini" / "antigravity" / "builtin" / "skills").resolve()}"))' in profile_text
    assert f'(deny file-read* file-write* (subpath "{(fake_home / ".agents" / "skills").resolve()}"))' in profile_text
    assert f'(deny file-read* file-write* (subpath "{(fake_home / ".claude" / "skills").resolve()}"))' in profile_text
    assert f'(allow file-read* file-write* (subpath "{snapshot_dir.resolve()}"))' in profile_text


# ---------------------------------------------------------------------------
# 7. Evaluator specification validation
# ---------------------------------------------------------------------------


def test_validate_evaluator_spec_enforces_wp10_criteria() -> None:
    valid_spec = {
        "evaluator_id": "wp10-eval-v1",
        "deterministic": True,
        "offline": True,
        "dual_interface_solutions": [
            {"solution_id": "sol-a", "structure_kind": "inline_guard", "expected_pass": True},
            {"solution_id": "sol-b", "structure_kind": "helper_refactor", "expected_pass": True},
        ],
        "historical_failure_mutations": [
            {"mutation_id": "mut-r017", "expected_pass": False},
        ],
        "negative_controls": [
            {"control_id": "noop-empty-patch", "expected_pass": False},
        ],
        "allowlist": {
            "allowed_paths": ["aider/grace.py", "tests/basic/test_grace.py"],
            "legitimate_companion_paths": ["tests/basic/test_grace.py"],
            "sample_valid_solution_paths": ["aider/grace.py", "tests/basic/test_grace.py"],
        },
    }
    res_ok = validate_evaluator_spec(valid_spec)
    assert res_ok.valid is True
    assert res_ok.allowlist_assessment == "valid"

    # Fewer than 2 distinct solutions -> rejected
    one_solution = dict(valid_spec)
    one_solution["dual_interface_solutions"] = [
        {"solution_id": "sol-a", "structure_kind": "inline_guard", "expected_pass": True},
    ]
    assert validate_evaluator_spec(one_solution).valid is False

    # Same structure_kind repeated -> rejected
    duplicate_kind = dict(valid_spec)
    duplicate_kind["dual_interface_solutions"] = [
        {"solution_id": "sol-a", "structure_kind": "inline_guard", "expected_pass": True},
        {"solution_id": "sol-b", "structure_kind": "inline_guard", "expected_pass": True},
    ]
    assert validate_evaluator_spec(duplicate_kind).valid is False

    # Missing mutations & negative controls -> rejected
    no_controls = dict(valid_spec)
    no_controls["historical_failure_mutations"] = []
    no_controls["negative_controls"] = []
    res_no_ctrl = validate_evaluator_spec(no_controls)
    assert res_no_ctrl.valid is False
    assert any("historical_failure_mutations" in e for e in res_no_ctrl.errors)
    assert any("negative_controls" in e for e in res_no_ctrl.errors)

    # Overly narrow allowlist excluding a legitimate companion test file -> rejected
    narrow_spec = dict(valid_spec)
    narrow_spec["allowlist"] = {
        "allowed_paths": ["aider/grace.py"],
        "legitimate_companion_paths": ["tests/basic/test_grace.py"],
        "sample_valid_solution_paths": ["aider/grace.py", "tests/basic/test_grace.py"],
    }
    res_narrow = validate_evaluator_spec(narrow_spec)
    assert res_narrow.valid is False
    assert res_narrow.allowlist_assessment == "overly_narrow"

    scope = classify_edit_scope(
        ["aider/grace.py", "tests/basic/test_grace.py", "README.md"],
        ["aider/grace.py"],
        legitimate_companion_paths=["tests/basic/test_grace.py"],
    )
    assert scope["in_allowlist"] == ["aider/grace.py"]
    assert scope["narrow_allowlist_suspects"] == ["tests/basic/test_grace.py"]
    assert scope["genuine_scope_violations"] == ["README.md"]


# ---------------------------------------------------------------------------
# 8. Local-Qwen provenance validation
# ---------------------------------------------------------------------------


def test_validate_qwen_provenance_deferred_and_blocked_cases() -> None:
    baseline = load_qwen_baseline(QWEN_BASELINE_PATH)
    report = validate_qwen_provenance(baseline)
    assert report.valid is True
    assert report.status == STATUS_DEFERRED_OWNER_APPROVAL
    assert report.live_inference_calls == 0

    # Cloud fallback enabled -> BLOCKED_LOCAL_QWEN
    cloud_fallback = replace(baseline, cloud_fallback_allowed=True)
    rep_cloud = validate_qwen_provenance(cloud_fallback)
    assert rep_cloud.valid is False
    assert rep_cloud.status == STATUS_BLOCKED_LOCAL_QWEN

    # Invalid concurrency (!= 1) -> BLOCKED_LOCAL_QWEN
    bad_conc = replace(baseline, concurrency=4)
    rep_conc = validate_qwen_provenance(bad_conc)
    assert rep_conc.valid is False
    assert rep_conc.status == STATUS_BLOCKED_LOCAL_QWEN

    # Cloud endpoint -> BLOCKED_LOCAL_QWEN
    cloud_ep = replace(baseline, effective_endpoint="https://api.openai.com/v1")
    rep_ep = validate_qwen_provenance(cloud_ep)
    assert rep_ep.valid is False
    assert rep_ep.status == STATUS_BLOCKED_LOCAL_QWEN


# ---------------------------------------------------------------------------
# 9. Three-tier metrics & cost-per-accepted-task accounting
# ---------------------------------------------------------------------------


def test_aggregate_cost_per_accepted_task_includes_failed_slots_and_undefined_zero() -> None:
    # 1 accepted slot + 1 failed slot: failed slot resources MUST be in numerator
    accepted_slot = SlotMetrics(
        slot_id="s-1",
        task_id="t-1",
        arm_id="GRACE",
        correctness=CorrectnessMetrics(accepted_at_1=True, final_acceptance=True),
        knowledge_pipeline=KnowledgePipelineMetrics(knowledge_available=True, observed_utilization=True),
        resource_efficiency=ResourceEfficiencyMetrics(
            input_tokens=1000,
            output_tokens=200,
            thinking_tokens=300,
            model_calls=1,
            tool_calls=2,
            wall_seconds=10.0,
            monetary_cost_usd=None,
        ),
    )
    failed_slot = SlotMetrics(
        slot_id="s-2",
        task_id="t-2",
        arm_id="GRACE",
        correctness=CorrectnessMetrics(accepted_at_1=False, final_acceptance=False, repair_cycles=2),
        resource_efficiency=ResourceEfficiencyMetrics(
            input_tokens=2000,
            output_tokens=400,
            thinking_tokens=500,
            model_calls=3,
            tool_calls=4,
            wall_seconds=20.0,
            monetary_cost_usd=None,
        ),
    )
    # Verify thinking_tokens is tracked separately without double-counting
    assert accepted_slot.resource_efficiency.total_tokens == 1500
    assert failed_slot.resource_efficiency.total_tokens == 2900

    agg = aggregate_cost_per_accepted_task([accepted_slot, failed_slot])
    assert agg is not None
    assert agg["accepted_count"] == 1
    assert agg["failed_slots"] == 1
    assert agg["input_tokens_per_accepted"] == 3000.0
    assert agg["output_tokens_per_accepted"] == 600.0
    assert agg["thinking_tokens_per_accepted"] == 800.0
    assert agg["total_tokens_per_accepted"] == 4400.0
    assert agg["model_calls_per_accepted"] == 4.0
    assert agg["wall_seconds_per_accepted"] == 30.0
    assert agg["monetary_cost_usd_per_accepted"] is None

    # Zero accepted tasks -> None directly, and "undefined" in aggregate_experiment_metrics
    assert aggregate_cost_per_accepted_task([failed_slot]) is None
    exp_summary = aggregate_experiment_metrics([failed_slot])
    assert exp_summary["arms"]["GRACE"]["resource_efficiency"]["cost_per_accepted_task"] == "undefined"


# ---------------------------------------------------------------------------
# 10. SlotLedger non-redispatch guard, resume reconciliation, & SHA-256 manifest
# ---------------------------------------------------------------------------


def test_slot_ledger_non_redispatch_resume_and_manifest(tmp_path: Path) -> None:
    ledger_path = tmp_path / "ledger.jsonl"
    ledger = SlotLedger(ledger_path)
    slots = [
        _make_slot("slot-pending", task_id="t-1"),
        _make_slot("slot-launched", task_id="t-2"),
        _make_slot("slot-completed", task_id="t-3"),
    ]
    ledger.preassign(slots)

    assert ledger.can_dispatch("slot-pending") is True
    assert ledger.can_dispatch("slot-launched") is True
    assert ledger.can_dispatch("slot-completed") is True

    ledger.transition("slot-launched", "LAUNCHED")
    assert ledger.can_dispatch("slot-launched") is False
    with pytest.raises(RuntimeError):
        ledger.transition("slot-launched", "LAUNCHED")

    ledger.transition("slot-completed", "LAUNCHED")
    ledger.transition("slot-completed", "COMPLETED")
    assert ledger.can_dispatch("slot-completed") is False
    with pytest.raises(RuntimeError):
        ledger.transition("slot-completed", "LAUNCHED")

    # Reload from disk and verify resume reconciliation
    reloaded = SlotLedger(ledger_path)
    rec = reloaded.reconcile_for_resume()
    assert rec["dispatchable_pending"] == ["slot-pending"]
    assert rec["blocked_launched_in_flight"] == ["slot-launched"]
    assert rec["completed"] == ["slot-completed"]

    # SHA-256 manifest generation & tamper detection
    art_a = tmp_path / "artifacts" / "a.txt"
    art_b = tmp_path / "artifacts" / "b.txt"
    art_a.parent.mkdir(parents=True, exist_ok=True)
    art_a.write_text("alpha\n", encoding="utf-8")
    art_b.write_text("beta\n", encoding="utf-8")

    manifest = generate_sha256_manifest([art_a, art_b], base_dir=tmp_path)
    assert verify_sha256_manifest(manifest, base_dir=tmp_path)["valid"] is True

    art_a.write_text("tampered\n", encoding="utf-8")
    bad_check = verify_sha256_manifest(manifest, base_dir=tmp_path)
    assert bad_check["valid"] is False
    assert len(bad_check["mismatches"]) == 1

    art_b.unlink()
    missing_check = verify_sha256_manifest(manifest, base_dir=tmp_path)
    assert missing_check["valid"] is False
    assert "artifacts/b.txt" in missing_check["missing"]


# ---------------------------------------------------------------------------
# 11. Historical EXPERIMENT_REGISTRY.jsonl & pooling guard
# ---------------------------------------------------------------------------


def test_experiment_registry_loads_and_blocks_incompatible_pooling() -> None:
    entries = load_registry(REGISTRY_PATH)
    assert len(entries) >= 10

    validation = validate_registry(entries)
    assert validation["valid"] is True
    assert validation["errors"] == []

    # Pooling across heterogeneous historical runs must be blocked
    all_pooling = check_pooling_compatibility(entries)
    assert all_pooling.compatible is False
    assert any("DO NOT POOL" in w for w in all_pooling.warnings)

    # Different models or evaluators explicitly blocked
    run_1 = dict(entries[0])
    run_2 = dict(entries[0])
    run_2["run_id"] = "synthetic-different-model"
    run_2["model"] = "different-model-v2"
    diff_model = check_pooling_compatibility([run_1, run_2])
    assert diff_model.compatible is False
    assert any("different models" in w for w in diff_model.warnings)

    run_3 = dict(entries[0])
    run_3["run_id"] = "synthetic-different-evaluator"
    run_3["evaluator"] = "different-eval-v2"
    diff_eval = check_pooling_compatibility([run_1, run_3])
    assert diff_eval.compatible is False
    assert any("different evaluators" in w for w in diff_eval.warnings)

    # Identical model, evaluator, and pooling_group -> compatible
    run_same = dict(entries[0])
    run_same["run_id"] = "synthetic-same-group"
    assert check_pooling_compatibility([run_1, run_same]).compatible is True
