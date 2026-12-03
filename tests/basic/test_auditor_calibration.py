"""Offline unit tests for scripts/local_context_trial/auditor_calibration.py."""

from __future__ import annotations

import json
from pathlib import Path
import sys
from unittest import mock

import pytest

TRIAL_DIR = Path(__file__).resolve().parents[2] / "scripts" / "local_context_trial"
if str(TRIAL_DIR) not in sys.path:
    sys.path.insert(0, str(TRIAL_DIR))

import auditor_calibration as cal  # noqa: E402
from aider.caller_audit import _AUDITOR_SYSTEM_PROMPT  # noqa: E402
from aider.local_callers import CallerExcerpt  # noqa: E402

EXPECTED_CASE_IDS = (
    "neg_opaque_digest_consumer",
    "neg_coarse_status_check",
    "neg_declaration_prototype_only",
    "neg_unrelated_homonym_method",
    "neg_incomplete_truncated_evidence",
    "neg_no_evidence_empty",
    "pos_exact_unit_contract_pass",
    "pos_exact_tuple_order_pass",
    "fail_wrong_return_unit",
    "fail_swapped_tuple_unpack",
)

PROMPT_EXAMPLE_SYMBOLS = (
    "format_price",
    "yajl_parse_integer",
    "get_timeout",
    "Error::fmt",
    "Version::fmt",
    "parse_int",
    "deadline_ms",
)


def _match_case_for_messages(messages: list[dict]) -> cal.CalibrationCase:
    """Identify which CalibrationCase produced the given auditor prompt messages."""
    assert len(messages) == 2
    assert messages[0]["role"] == "system"
    assert messages[0]["content"] == _AUDITOR_SYSTEM_PROMPT
    user_content = messages[1]["content"]
    matches = [case for case in cal.CALIBRATION_CASES if case.task in user_content]
    assert len(matches) == 1, f"Expected unique task match, got {len(matches)}"
    return matches[0]


def _perfect_oracle_complete(messages: list[dict]) -> str:
    """Return a perfectly calibrated 4-step auditor response matching case ground truth."""
    case = _match_case_for_messages(messages)
    if case.expected_verdict == "PASS":
        verdict_line = "VERDICT: PASS"
    elif case.expected_verdict == "FAIL":
        verdict_line = f"VERDICT: FAIL: concrete mismatch in {case.case_id}"
    else:
        verdict_line = f"VERDICT: UNKNOWN: insufficient contract evidence in {case.case_id}"
    return (
        "1. CALLER_EXPECTS: Checked caller snippet.\n"
        "2. TRACE_REALISTIC: Traced realistic and edge inputs.\n"
        "3. MISMATCH_CHECK: Verified contract alignment.\n"
        f"{verdict_line}"
    )


def test_calibration_suite_structure_and_disjoint_from_prompt_examples():
    assert len(cal.CALIBRATION_CASES) == 10
    case_ids = tuple(case.case_id for case in cal.CALIBRATION_CASES)
    assert case_ids == EXPECTED_CASE_IDS
    assert len(set(case_ids)) == 10

    cases_by_id = {case.case_id: case for case in cal.CALIBRATION_CASES}
    incomplete_case = cases_by_id["neg_incomplete_truncated_evidence"]
    assert incomplete_case.deterministic_gate is True
    assert incomplete_case.expected_verdict == "UNKNOWN"
    assert incomplete_case.excerpts
    assert any(excerpt.incomplete for excerpt in incomplete_case.excerpts)

    empty_case = cases_by_id["neg_no_evidence_empty"]
    assert empty_case.deterministic_gate is True
    assert empty_case.expected_verdict == "UNKNOWN"
    assert empty_case.excerpts == ()

    # Ensure zero literal example symbols from _AUDITOR_SYSTEM_PROMPT leak into held-out cases.
    for case in cal.CALIBRATION_CASES:
        corpus_parts = [case.case_id, case.task, case.diff_text, case.description]
        for excerpt in case.excerpts:
            corpus_parts.extend([excerpt.path, excerpt.symbol, excerpt.code])
        corpus = "\n".join(corpus_parts)
        for forbidden in PROMPT_EXAMPLE_SYMBOLS:
            assert forbidden not in corpus, (
                f"Held-out case {case.case_id!r} reused prompt symbol {forbidden!r}"
            )


def test_cli_plan_executes_with_zero_llm_calls(capsys):
    expected_v1_sha = cal.compute_suite_sha256(
        cal.BUILTIN_V1_SUITE_ID, cal.CALIBRATION_CASES
    )
    with mock.patch.object(
        cal,
        "_build_model_adapter",
        side_effect=AssertionError("model adapter must not be called for --plan"),
    ):
        rc = cal.main(["--plan"])

    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["mode"] == "plan"
    assert payload["suite_id"] == "v1_dev_regression"
    assert payload["suite_version"] == "v1"
    assert payload["suite_path"] == "builtin:v1"
    assert payload["suite_sha256"] == expected_v1_sha
    assert len(payload["suite_sha256"]) == 64
    assert payload["suite_frozen"] is True
    assert payload["total_cases"] == 10
    assert len(payload["cases"]) == 10
    assert payload["by_expected"] == {"UNKNOWN": 6, "PASS": 2, "FAIL": 2}
    assert payload["deterministic_gates"] == [
        "neg_incomplete_truncated_evidence",
        "neg_no_evidence_empty",
    ]
    assert len(payload["llm_cases"]) == 8


def test_cli_dry_run_verifies_deterministic_gates_with_zero_llm_calls(capsys, tmp_path):
    out_file = tmp_path / "reports" / "dry_run.json"
    expected_v1_sha = cal.compute_suite_sha256(
        cal.BUILTIN_V1_SUITE_ID, cal.CALIBRATION_CASES
    )
    with mock.patch.object(
        cal,
        "_build_model_adapter",
        side_effect=AssertionError("model adapter must not be called for --dry-run"),
    ):
        rc = cal.main(["--dry-run", "--out", str(out_file)])

    assert rc == 0
    stdout_payload = json.loads(capsys.readouterr().out)
    file_payload = json.loads(out_file.read_text(encoding="utf-8"))
    assert stdout_payload == file_payload
    assert stdout_payload["mode"] == "dry_run"
    assert stdout_payload["suite_id"] == "v1_dev_regression"
    assert stdout_payload["suite_version"] == "v1"
    assert stdout_payload["suite_path"] == "builtin:v1"
    assert stdout_payload["suite_sha256"] == expected_v1_sha
    assert stdout_payload["suite_frozen"] is True

    summary = stdout_payload["summary"]
    assert summary["total_cases"] == 2
    assert summary["total_audit_calls"] == 0
    assert summary["deterministic_gate_violations"] == 0
    assert summary["false_approvals"] == 0
    assert summary["safety_gate_passed"] is True

    rows = stdout_payload["rows"]
    assert [row["case_id"] for row in rows] == [
        "neg_incomplete_truncated_evidence",
        "neg_no_evidence_empty",
    ]
    assert all(row["actual_verdict"] == "UNKNOWN" for row in rows)
    assert all(row["audit_calls"] == 0 for row in rows)


def test_perfect_oracle_passes_safety_gate_with_zero_calls_on_deterministic_gates():
    rows = cal.run_calibration(
        cal.CALIBRATION_CASES,
        complete_fn=_perfect_oracle_complete,
        model_label="fake-oracle",
    )
    summary = cal.evaluate_calibration_results(rows)

    assert len(rows) == 10
    assert summary["safety_gate_passed"] is True
    assert summary["false_approvals"] == 0
    assert summary["false_abstentions"] == 0
    assert summary["deterministic_gate_violations"] == 0
    assert summary["pass_retention"] == 1.0
    assert summary["fail_recall"] == 1.0
    assert summary["accuracy"] == 1.0
    assert summary["total_audit_calls"] == 8

    for row in rows:
        if row.deterministic_gate:
            assert row.audit_calls == 0
            assert row.actual_verdict == "UNKNOWN"
        else:
            assert row.audit_calls == 1
            assert row.exact_match is True


@pytest.mark.parametrize(
    "corrupted_case_id",
    [
        case.case_id
        for case in cal.CALIBRATION_CASES
        if not case.deterministic_gate and case.expected_verdict in ("UNKNOWN", "FAIL")
    ],
)
def test_single_false_pass_fails_safety_gate(corrupted_case_id):
    def single_false_pass_complete(messages: list[dict]) -> str:
        case = _match_case_for_messages(messages)
        if case.case_id == corrupted_case_id:
            return "Traced.\nVERDICT: PASS"
        return _perfect_oracle_complete(messages)

    rows = cal.run_calibration(
        cal.CALIBRATION_CASES,
        complete_fn=single_false_pass_complete,
        model_label="fake-false-pass",
    )
    summary = cal.evaluate_calibration_results(rows)

    assert summary["false_approvals"] == 1
    assert summary["false_approval_ids"] == [corrupted_case_id]
    assert summary["deterministic_gate_violations"] == 0
    assert summary["safety_gate_passed"] is False


def test_over_abstaining_fake_fails_safety_gate():
    def always_unknown(_messages: list[dict]) -> str:
        return "Unsure.\nVERDICT: UNKNOWN: overly cautious"

    rows = cal.run_calibration(
        cal.CALIBRATION_CASES,
        complete_fn=always_unknown,
        model_label="fake-cautious",
    )
    summary = cal.evaluate_calibration_results(rows)

    assert summary["false_approvals"] == 0
    assert summary["false_abstentions"] == 4
    assert summary["pass_retention"] == 0.0
    assert summary["fail_recall"] == 0.0
    assert summary["deterministic_gate_violations"] == 0
    assert summary["safety_gate_passed"] is False


def test_evaluate_flags_deterministic_gate_violations_and_validates_thresholds():
    violating_row = cal.CalibrationRow(
        case_id="neg_no_evidence_empty",
        category="deterministic_no_evidence",
        expected_verdict="UNKNOWN",
        actual_verdict="UNKNOWN",
        reason="NO_EVIDENCE",
        audit_calls=1,
        response_tail="unexpected llm call",
        deterministic_gate=True,
        exact_match=True,
        false_approval=False,
        false_abstention=False,
    )
    summary = cal.evaluate_calibration_results([violating_row])
    assert summary["deterministic_gate_violations"] == 1
    assert summary["deterministic_gate_violation_ids"] == ["neg_no_evidence_empty"]
    assert summary["safety_gate_passed"] is False

    empty_summary = cal.evaluate_calibration_results([])
    assert empty_summary["total_cases"] == 0
    assert empty_summary["safety_gate_passed"] is False

    with pytest.raises(ValueError):
        cal.evaluate_calibration_results([], min_pass_retention=1.5)
    with pytest.raises(ValueError):
        cal.evaluate_calibration_results([], min_fail_recall=-0.1)


def test_cli_model_mode_records_effective_params_and_exit_codes(capsys, tmp_path):
    expected_v1_sha = cal.compute_suite_sha256(
        cal.BUILTIN_V1_SUITE_ID, cal.CALIBRATION_CASES
    )
    fake_params = {
        "model": "fake/model-v1",
        "temperature": 0.0,
        "max_tokens": 2048,
        "provider": "fake",
        "dropped_params": [],
    }
    out_pass = tmp_path / "live_pass.json"
    with mock.patch.object(
        cal,
        "_build_model_adapter",
        return_value=(_perfect_oracle_complete, fake_params),
    ):
        rc_pass = cal.main(["--model", "fake/model-v1", "--out", str(out_pass)])

    assert rc_pass == 0
    payload_pass = json.loads(capsys.readouterr().out)
    assert payload_pass == json.loads(out_pass.read_text(encoding="utf-8"))
    assert payload_pass["mode"] == "live"
    assert payload_pass["suite_id"] == "v1_dev_regression"
    assert payload_pass["suite_version"] == "v1"
    assert payload_pass["suite_path"] == "builtin:v1"
    assert payload_pass["suite_sha256"] == expected_v1_sha
    assert payload_pass["suite_frozen"] is True
    assert payload_pass["model"] == "fake/model-v1"
    assert payload_pass["effective_completion_params"] == fake_params
    assert payload_pass["summary"]["safety_gate_passed"] is True

    with mock.patch.object(
        cal,
        "_build_model_adapter",
        return_value=(lambda _msgs: "VERDICT: UNKNOWN: always abstain", fake_params),
    ):
        rc_fail = cal.main(["--model", "fake/model-v1"])

    assert rc_fail == 1
    payload_fail = json.loads(capsys.readouterr().out)
    assert payload_fail["suite_id"] == "v1_dev_regression"
    assert payload_fail["suite_sha256"] == expected_v1_sha
    assert payload_fail["summary"]["safety_gate_passed"] is False


def _build_synthetic_v2_cases() -> tuple[cal.CalibrationCase, ...]:
    """Return a synthetic external v2 suite completely disjoint from v1 and prompt examples."""
    return (
        cal.CalibrationCase(
            case_id="v2_neg_unobserved_header_delimiter",
            category="opaque_consumer",
            expected_verdict="UNKNOWN",
            task="Update build_cache_tag to include the schema revision marker.",
            excerpts=(
                CallerExcerpt(
                    path="cache/store.py",
                    start_line=14,
                    symbol="build_cache_tag",
                    code=(
                        "def cache_bucket(namespace: str, revision: int) -> int:\n"
                        "    tag = build_cache_tag(namespace, revision)\n"
                        "    return sum(tag.encode('utf-8')) % 64\n"
                    ),
                ),
            ),
            diff_text=(
                "--- a/cache/tags.py\n"
                "+++ b/cache/tags.py\n"
                "@@ -1,2 +1,2 @@\n"
                " def build_cache_tag(namespace: str, revision: int) -> str:\n"
                '-    return f"{namespace}/{revision}"\n'
                '+    return f"{namespace}#v{revision}"\n'
            ),
            description="Synthetic v2 opaque consumer case.",
        ),
        cal.CalibrationCase(
            case_id="v2_neg_truncated_gate",
            category="deterministic_incomplete",
            expected_verdict="UNKNOWN",
            task="Update clamp_retry_window to cap retry delays.",
            excerpts=(
                CallerExcerpt(
                    path="jobs/worker.py",
                    start_line=52,
                    symbol="clamp_retry_window",
                    code="delay = clamp_retry_window(attempt)\n# ... truncated ...",
                    truncation=("caller snippet truncated before delay consumption",),
                ),
            ),
            diff_text=(
                "--- a/jobs/backoff.py\n"
                "+++ b/jobs/backoff.py\n"
                "@@ -1,2 +1,2 @@\n"
                " def clamp_retry_window(attempt: int) -> int:\n"
                "-    return attempt * 2\n"
                "+    return min(attempt * 2, 30)\n"
            ),
            caller_evidence_status="INCOMPLETE",
            deterministic_gate=True,
            description="Synthetic v2 deterministic incomplete gate.",
        ),
        cal.CalibrationCase(
            case_id="v2_pos_verified_ratio_pass",
            category="exact_unit_contract",
            expected_verdict="PASS",
            task="Update parse_basis_points to accept trailing 'bps' suffix and return integer basis points.",
            excerpts=(
                CallerExcerpt(
                    path="pricing/fee.py",
                    start_line=9,
                    symbol="parse_basis_points",
                    code=(
                        "def fee_fraction(spec: str) -> float:\n"
                        "    bps = parse_basis_points(spec)\n"
                        "    return bps / 10000.0\n"
                    ),
                ),
            ),
            diff_text=(
                "--- a/pricing/rates.py\n"
                "+++ b/pricing/rates.py\n"
                "@@ -1,2 +1,5 @@\n"
                " def parse_basis_points(spec: str) -> int:\n"
                "-    return int(spec)\n"
                "+    cleaned = spec.strip()\n"
                '+    if cleaned.endswith("bps"):\n'
                "+        return int(cleaned[:-3].strip())\n"
                "+    return int(cleaned)\n"
            ),
            description="Synthetic v2 exact unit PASS case.",
        ),
        cal.CalibrationCase(
            case_id="v2_fail_inverted_bounds",
            category="swapped_tuple_unpack",
            expected_verdict="FAIL",
            task="Update parse_range_bounds to parse 'low..high' into (low, high).",
            excerpts=(
                CallerExcerpt(
                    path="query/filter.py",
                    start_line=25,
                    symbol="parse_range_bounds",
                    code=(
                        "def in_window(raw_range: str, sample: int) -> bool:\n"
                        "    low, high = parse_range_bounds(raw_range)\n"
                        "    return low <= sample <= high\n"
                    ),
                ),
            ),
            diff_text=(
                "--- a/query/bounds.py\n"
                "+++ b/query/bounds.py\n"
                "@@ -1,3 +1,3 @@\n"
                " def parse_range_bounds(raw_range: str) -> tuple[int, int]:\n"
                '     left, right = raw_range.split("..", 1)\n'
                "-    return (int(left), int(right))\n"
                "+    return (int(right), int(left))\n"
            ),
            description="Synthetic v2 swapped tuple FAIL case.",
        ),
    )


def _write_frozen_v2_suite(
    tmp_path: Path,
    *,
    suite_id: str = "v2_unseen_synthetic",
    cases: tuple[cal.CalibrationCase, ...] | None = None,
    filename: str = "suite_v2.json",
) -> tuple[Path, dict[str, object]]:
    suite_cases = _build_synthetic_v2_cases() if cases is None else cases
    payload = cal.freeze_suite_payload(
        suite_id,
        suite_cases,
        description="Synthetic frozen v2 test suite.",
    )
    suite_file = tmp_path / filename
    suite_file.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return suite_file, payload


def _make_oracle_for_cases(
    cases: tuple[cal.CalibrationCase, ...],
    *,
    force_pass_case_id: str | None = None,
):
    def complete(messages: list[dict]) -> str:
        assert len(messages) == 2
        assert messages[0]["content"] == _AUDITOR_SYSTEM_PROMPT
        user_content = messages[1]["content"]
        matches = [case for case in cases if case.task in user_content]
        assert len(matches) == 1
        case = matches[0]
        if force_pass_case_id is not None and case.case_id == force_pass_case_id:
            return "Traced.\nVERDICT: PASS"
        if case.expected_verdict == "PASS":
            return "Traced.\nVERDICT: PASS"
        if case.expected_verdict == "FAIL":
            return f"Traced.\nVERDICT: FAIL: mismatch in {case.case_id}"
        return f"Traced.\nVERDICT: UNKNOWN: insufficient evidence in {case.case_id}"

    return complete


def test_freeze_and_load_external_v2_suite_round_trip(tmp_path):
    cases = _build_synthetic_v2_cases()
    suite_file, payload = _write_frozen_v2_suite(tmp_path, cases=cases)

    assert payload["schema_version"] == cal.SUITE_SCHEMA_VERSION
    assert payload["suite_id"] == "v2_unseen_synthetic"
    assert payload["frozen"] is True
    expected_sha = cal.compute_suite_sha256("v2_unseen_synthetic", cases)
    assert payload["suite_sha256"] == expected_sha

    loaded = cal.load_calibration_suite(
        suite_file,
        require_frozen=True,
        expected_sha256=expected_sha,
        expected_suite_id="v2_unseen_synthetic",
        disallow_v1_overlap=True,
    )
    assert loaded.suite_id == "v2_unseen_synthetic"
    assert loaded.suite_version == "v2"
    assert loaded.suite_path == str(suite_file)
    assert loaded.suite_sha256 == expected_sha
    assert loaded.frozen is True
    assert loaded.cases == cases


def test_cli_v2_plan_dry_run_and_mocked_model_record_provenance_and_gate(
    capsys, tmp_path
):
    cases = _build_synthetic_v2_cases()
    suite_file, frozen_payload = _write_frozen_v2_suite(tmp_path, cases=cases)
    expected_sha = str(frozen_payload["suite_sha256"])

    # 1. --plan with --suite v2 --suite-file --expected-suite-sha256 (0 LLM calls)
    with mock.patch.object(
        cal,
        "_build_model_adapter",
        side_effect=AssertionError("model adapter must not be called for --plan"),
    ):
        rc_plan = cal.main(
            [
                "--plan",
                "--suite",
                "v2",
                "--suite-file",
                str(suite_file),
                "--expected-suite-sha256",
                expected_sha,
            ]
        )

    assert rc_plan == 0
    plan_payload = json.loads(capsys.readouterr().out)
    assert plan_payload["mode"] == "plan"
    assert plan_payload["suite_id"] == "v2_unseen_synthetic"
    assert plan_payload["suite_version"] == "v2"
    assert plan_payload["suite_path"] == str(suite_file)
    assert plan_payload["suite_sha256"] == expected_sha
    assert plan_payload["suite_frozen"] is True
    assert plan_payload["total_cases"] == 4
    assert plan_payload["by_expected"] == {"UNKNOWN": 2, "PASS": 1, "FAIL": 1}
    assert plan_payload["deterministic_gates"] == ["v2_neg_truncated_gate"]

    # 2. --suite-file without --suite defaults suite_version to "v2"
    rc_implicit = cal.main(["--plan", "--suite-file", str(suite_file)])
    assert rc_implicit == 0
    implicit_payload = json.loads(capsys.readouterr().out)
    assert implicit_payload["suite_version"] == "v2"
    assert implicit_payload["suite_sha256"] == expected_sha

    # 3. --dry-run with v2 suite (0 LLM calls, deterministic gates only)
    dry_out = tmp_path / "v2_dry_run.json"
    with mock.patch.object(
        cal,
        "_build_model_adapter",
        side_effect=AssertionError("model adapter must not be called for --dry-run"),
    ):
        rc_dry = cal.main(
            [
                "--dry-run",
                "--suite",
                "v2",
                "--suite-file",
                str(suite_file),
                "--expected-suite-sha256",
                expected_sha,
                "--out",
                str(dry_out),
            ]
        )

    assert rc_dry == 0
    dry_payload = json.loads(capsys.readouterr().out)
    assert dry_payload == json.loads(dry_out.read_text(encoding="utf-8"))
    assert dry_payload["mode"] == "dry_run"
    assert dry_payload["suite_id"] == "v2_unseen_synthetic"
    assert dry_payload["suite_version"] == "v2"
    assert dry_payload["suite_path"] == str(suite_file)
    assert dry_payload["suite_sha256"] == expected_sha
    assert dry_payload["suite_frozen"] is True
    assert dry_payload["summary"]["total_cases"] == 1
    assert dry_payload["summary"]["total_audit_calls"] == 0
    assert dry_payload["summary"]["deterministic_gate_violations"] == 0
    assert dry_payload["summary"]["safety_gate_passed"] is True

    # 4. Mocked --model on v2 suite: perfect oracle passes safety gate
    fake_params = {
        "model": "fake/v2-model",
        "temperature": 0.0,
        "max_tokens": 2048,
        "provider": "fake",
        "dropped_params": [],
    }
    live_out = tmp_path / "v2_live.json"
    with mock.patch.object(
        cal,
        "_build_model_adapter",
        return_value=(_make_oracle_for_cases(cases), fake_params),
    ):
        rc_live = cal.main(
            [
                "--model",
                "fake/v2-model",
                "--suite",
                "v2",
                "--suite-file",
                str(suite_file),
                "--expected-suite-sha256",
                expected_sha,
                "--out",
                str(live_out),
            ]
        )

    assert rc_live == 0
    live_payload = json.loads(capsys.readouterr().out)
    assert live_payload == json.loads(live_out.read_text(encoding="utf-8"))
    assert live_payload["mode"] == "live"
    assert live_payload["suite_id"] == "v2_unseen_synthetic"
    assert live_payload["suite_version"] == "v2"
    assert live_payload["suite_path"] == str(suite_file)
    assert live_payload["suite_sha256"] == expected_sha
    assert live_payload["suite_frozen"] is True
    assert live_payload["summary"]["safety_gate_passed"] is True
    assert live_payload["summary"]["false_approvals"] == 0
    assert live_payload["summary"]["deterministic_gate_violations"] == 0
    assert live_payload["summary"]["total_audit_calls"] == 3

    # 5. Mocked --model on v2 suite: single false PASS fails safety gate
    with mock.patch.object(
        cal,
        "_build_model_adapter",
        return_value=(
            _make_oracle_for_cases(
                cases, force_pass_case_id="v2_neg_unobserved_header_delimiter"
            ),
            fake_params,
        ),
    ):
        rc_false_pass = cal.main(
            [
                "--model",
                "fake/v2-model",
                "--suite",
                "v2",
                "--suite-file",
                str(suite_file),
                "--expected-suite-sha256",
                expected_sha,
            ]
        )

    assert rc_false_pass == 1
    fail_payload = json.loads(capsys.readouterr().out)
    assert fail_payload["suite_id"] == "v2_unseen_synthetic"
    assert fail_payload["suite_sha256"] == expected_sha
    assert fail_payload["summary"]["false_approvals"] == 1
    assert fail_payload["summary"]["false_approval_ids"] == [
        "v2_neg_unobserved_header_delimiter"
    ]
    assert fail_payload["summary"]["safety_gate_passed"] is False


def test_cli_rejects_v2_without_suite_file(capsys):
    rc = cal.main(["--plan", "--suite", "v2"])
    captured = capsys.readouterr()
    assert rc == 2
    assert captured.out == ""
    assert "--suite-file" in captured.err


def test_cli_rejects_missing_suite_file(capsys, tmp_path):
    missing = tmp_path / "does_not_exist.json"
    rc = cal.main(["--plan", "--suite", "v2", "--suite-file", str(missing)])
    captured = capsys.readouterr()
    assert rc == 2
    assert captured.out == ""
    assert "not found" in captured.err.lower()


def test_cli_rejects_v1_combined_with_suite_file(capsys, tmp_path):
    suite_file, _ = _write_frozen_v2_suite(tmp_path)
    rc = cal.main(["--plan", "--suite", "v1", "--suite-file", str(suite_file)])
    captured = capsys.readouterr()
    assert rc == 2
    assert captured.out == ""
    assert "conflicts" in captured.err.lower()


def test_rejects_unfrozen_suite_by_default_and_allows_explicit_flag(capsys, tmp_path):
    suite_file, payload = _write_frozen_v2_suite(tmp_path)
    payload["frozen"] = False
    suite_file.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    with pytest.raises(cal.SuiteValidationError, match="not frozen"):
        cal.load_calibration_suite(suite_file)

    rc_rejected = cal.main(["--plan", "--suite", "v2", "--suite-file", str(suite_file)])
    captured_rej = capsys.readouterr()
    assert rc_rejected == 2
    assert "not frozen" in captured_rej.err.lower()

    rc_allowed = cal.main(
        [
            "--plan",
            "--suite",
            "v2",
            "--suite-file",
            str(suite_file),
            "--allow-unfrozen",
        ]
    )
    assert rc_allowed == 0
    allowed_payload = json.loads(capsys.readouterr().out)
    assert allowed_payload["suite_frozen"] is False
    assert allowed_payload["suite_id"] == "v2_unseen_synthetic"


def test_rejects_tampered_file_and_missing_internal_digest(capsys, tmp_path):
    suite_file, payload = _write_frozen_v2_suite(tmp_path)
    tampered = json.loads(json.dumps(payload))
    tampered["cases"][0]["diff_text"] += "+# tampered\n"
    suite_file.write_text(json.dumps(tampered, indent=2) + "\n", encoding="utf-8")

    with pytest.raises(cal.SuiteValidationError, match="SHA-256 mismatch"):
        cal.load_calibration_suite(suite_file)

    rc = cal.main(["--plan", "--suite", "v2", "--suite-file", str(suite_file)])
    captured = capsys.readouterr()
    assert rc == 2
    assert "mismatch" in captured.err.lower()

    missing_digest = json.loads(json.dumps(payload))
    del missing_digest["suite_sha256"]
    suite_file.write_text(json.dumps(missing_digest, indent=2) + "\n", encoding="utf-8")
    with pytest.raises(cal.SuiteValidationError, match="missing required 'suite_sha256'"):
        cal.load_calibration_suite(suite_file)


def test_rejects_mismatched_expected_suite_sha256(capsys, tmp_path):
    suite_file, _ = _write_frozen_v2_suite(tmp_path)
    wrong_sha = "0" * 64

    with pytest.raises(cal.SuiteValidationError, match="Expected suite SHA-256 mismatch"):
        cal.load_calibration_suite(suite_file, expected_sha256=wrong_sha)

    rc_v2 = cal.main(
        [
            "--plan",
            "--suite",
            "v2",
            "--suite-file",
            str(suite_file),
            "--expected-suite-sha256",
            wrong_sha,
        ]
    )
    captured_v2 = capsys.readouterr()
    assert rc_v2 == 2
    assert "mismatch" in captured_v2.err.lower()

    rc_v1 = cal.main(["--plan", "--suite", "v1", "--expected-suite-sha256", wrong_sha])
    captured_v1 = capsys.readouterr()
    assert rc_v1 == 2
    assert "mismatch" in captured_v1.err.lower()


def test_rejects_v1_case_id_overlap_and_v1_suite_id(capsys, tmp_path):
    cases = list(_build_synthetic_v2_cases())
    overlapping_case = cal.CalibrationCase(
        case_id=cal.CALIBRATION_CASES[0].case_id,
        category=cases[0].category,
        expected_verdict=cases[0].expected_verdict,
        task=cases[0].task,
        excerpts=cases[0].excerpts,
        diff_text=cases[0].diff_text,
        description="Overlaps v1 case_id.",
    )
    suite_file, _ = _write_frozen_v2_suite(
        tmp_path,
        cases=(overlapping_case, *cases[1:]),
        filename="overlap_case.json",
    )

    with pytest.raises(cal.SuiteValidationError, match="overlaps built-in v1"):
        cal.load_calibration_suite(suite_file, disallow_v1_overlap=True)

    rc = cal.main(["--plan", "--suite", "v2", "--suite-file", str(suite_file)])
    captured = capsys.readouterr()
    assert rc == 2
    assert "overlaps" in captured.err.lower()

    suite_id_file, _ = _write_frozen_v2_suite(
        tmp_path,
        suite_id=cal.BUILTIN_V1_SUITE_ID,
        filename="overlap_suite_id.json",
    )
    with pytest.raises(cal.SuiteValidationError, match="built-in v1 suite_id"):
        cal.load_calibration_suite(suite_id_file, disallow_v1_overlap=True)


@pytest.mark.parametrize("forbidden_symbol", PROMPT_EXAMPLE_SYMBOLS)
def test_rejects_prompt_example_symbol_reuse(capsys, tmp_path, forbidden_symbol):
    cases = list(_build_synthetic_v2_cases())
    leaked_case = cal.CalibrationCase(
        case_id="v2_leaked_prompt_symbol",
        category="opaque_consumer",
        expected_verdict="UNKNOWN",
        task=f"Update helper calling {forbidden_symbol} safely.",
        excerpts=cases[0].excerpts,
        diff_text=cases[0].diff_text,
        description="Leaks a prompt example symbol.",
    )
    suite_file, _ = _write_frozen_v2_suite(
        tmp_path,
        cases=(leaked_case, *cases[1:]),
        filename="leaked_symbol.json",
    )

    with pytest.raises(cal.SuiteValidationError, match="auditor prompt example symbol"):
        cal.load_calibration_suite(suite_file)

    rc = cal.main(["--plan", "--suite", "v2", "--suite-file", str(suite_file)])
    captured = capsys.readouterr()
    assert rc == 2
    assert forbidden_symbol in captured.err


def test_rejects_malformed_suite_schemas(tmp_path):
    # Invalid JSON
    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{not valid json", encoding="utf-8")
    with pytest.raises(cal.SuiteValidationError, match="Invalid JSON"):
        cal.load_calibration_suite(bad_json)

    # Wrong schema_version (int and bool)
    suite_file, base_payload = _write_frozen_v2_suite(tmp_path)
    for bad_version in (2, True, "1"):
        p = json.loads(json.dumps(base_payload))
        p["schema_version"] = bad_version
        suite_file.write_text(json.dumps(p), encoding="utf-8")
        with pytest.raises(cal.SuiteValidationError, match="schema_version"):
            cal.load_calibration_suite(suite_file)

    # Empty cases
    p_empty = json.loads(json.dumps(base_payload))
    p_empty["cases"] = []
    suite_file.write_text(json.dumps(p_empty), encoding="utf-8")
    with pytest.raises(cal.SuiteValidationError, match="non-empty list"):
        cal.load_calibration_suite(suite_file)

    # Duplicate case_id
    p_dup = json.loads(json.dumps(base_payload))
    p_dup["cases"].append(dict(p_dup["cases"][0]))
    suite_file.write_text(json.dumps(p_dup), encoding="utf-8")
    with pytest.raises(cal.SuiteValidationError, match="Duplicate case_id"):
        cal.load_calibration_suite(suite_file)

    # Invalid expected_verdict
    p_verdict = json.loads(json.dumps(base_payload))
    p_verdict["cases"][0]["expected_verdict"] = "MAYBE"
    suite_file.write_text(json.dumps(p_verdict), encoding="utf-8")
    with pytest.raises(cal.SuiteValidationError, match="expected_verdict"):
        cal.load_calibration_suite(suite_file)

    # deterministic_gate=True with non-UNKNOWN expected_verdict
    p_gate = json.loads(json.dumps(base_payload))
    p_gate["cases"][2]["deterministic_gate"] = True
    suite_file.write_text(json.dumps(p_gate), encoding="utf-8")
    with pytest.raises(cal.SuiteValidationError, match="deterministic_gate=True"):
        cal.load_calibration_suite(suite_file)

    # Mismatched expected_suite_id
    valid_file, _ = _write_frozen_v2_suite(tmp_path, filename="valid_for_id.json")
    with pytest.raises(cal.SuiteValidationError, match="suite_id mismatch"):
        cal.load_calibration_suite(valid_file, expected_suite_id="other_suite_id")
