import contextlib
from dataclasses import replace
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

TRIAL_DIR = Path(__file__).resolve().parents[2] / "scripts" / "local_context_trial"
if str(TRIAL_DIR) not in sys.path:
    sys.path.insert(0, str(TRIAL_DIR))

import heldout  # noqa: E402
import rescore  # noqa: E402
import run  # noqa: E402


class TestLocalContextTrialControls(unittest.TestCase):
    def test_resolve_arm_flags_preserves_existing_defaults(self):
        self.assertEqual(run.resolve_arm_flags("baseline"), ["--no-local-callers"])
        self.assertEqual(
            run.resolve_arm_flags("passive"),
            [
                "--local-callers",
                "--local-callers-mode",
                "passive",
                "--no-local-callers-audit",
            ],
        )
        self.assertEqual(run.resolve_arm_flags("context"), run.resolve_arm_flags("passive"))
        self.assertEqual(
            run.resolve_arm_flags("contract+audit"),
            [
                "--local-callers",
                "--local-callers-mode",
                "contract",
                "--local-callers-audit",
            ],
        )

    def test_resolve_arm_flags_independent_backend_range_and_facts(self):
        flags = run.resolve_arm_flags(
            "baseline",
            backend="graft",
            read_range=True,
        )
        self.assertEqual(
            flags,
            [
                "--no-local-callers",
                "--local-callers-read-range",
                "--local-callers-backend",
                "graft",
            ],
        )

        # Independently disable project facts while keeping passive --local-callers active
        flags_no_facts = run.resolve_arm_flags(
            "passive",
            backend="ast",
            read_range=False,
            facts=False,
            facts_file=".aider.custom.jsonl",
        )
        self.assertEqual(
            flags_no_facts,
            [
                "--local-callers",
                "--local-callers-mode",
                "passive",
                "--no-local-callers-audit",
                "--no-local-callers-read-range",
                "--local-callers-backend",
                "ast",
                "--no-facts",
                "--facts-file",
                ".aider.custom.jsonl",
            ],
        )

        # Independently enable project facts with SQLite DB and override --local-callers
        flags_with_facts = run.resolve_arm_flags(
            "baseline",
            facts=True,
            facts_db=".aider.facts.sqlite3",
            local_callers=True,
        )
        self.assertEqual(
            flags_with_facts,
            [
                "--local-callers",
                "--facts",
                "--facts-db",
                ".aider.facts.sqlite3",
            ],
        )

        flags_lc_off = run.resolve_arm_flags("passive", local_callers=False)
        self.assertEqual(flags_lc_off[0], "--no-local-callers")
        self.assertNotIn("--local-callers", flags_lc_off)

        tag = run.control_tag(
            backend="builtin",
            read_range=True,
            facts=True,
            facts_db=".aider.facts.sqlite3",
            facts_file="custom.jsonl",
            local_callers=False,
        )
        self.assertEqual(
            tag,
            "be-builtin-rr-on-facts-on-fdb-.aider.facts.sqlite3-ffile-custom.jsonl-lc-off",
        )

        with self.assertRaises(ValueError):
            run.resolve_arm_flags("passive", backend="   ")
        with self.assertRaises(ValueError):
            run.resolve_arm_flags("passive", facts_db="  ")
        with self.assertRaises(ValueError):
            run.resolve_arm_flags("passive", facts_file="  ")
        with self.assertRaises(ValueError):
            run.resolve_arm_flags("unknown-arm")

    def test_heldout_control_grid_defaults_and_factorial(self):
        parser = heldout.build_arg_parser()
        default_args = parser.parse_args([])
        self.assertEqual(heldout.resolve_control_grid(default_args, parser), [(None, None, None)])

        grid_args = parser.parse_args(
            [
                "--local-callers-backend",
                "graft,ast",
                "--read-range-modes",
                "off,on",
                "--facts-modes",
                "off,on",
            ]
        )
        grid = heldout.resolve_control_grid(grid_args, parser)
        self.assertEqual(len(grid), 8)
        self.assertIn(("graft", False, False), grid)
        self.assertIn(("ast", True, True), grid)

        single_args = parser.parse_args(
            [
                "--local-callers-backend",
                "graft",
                "--local-callers-read-range",
                "--no-facts",
                "--facts-db",
                ".aider.facts.sqlite3",
                "--facts-file",
                "custom.jsonl",
                "--no-local-callers-override",
            ]
        )
        self.assertEqual(
            heldout.resolve_control_grid(single_args, parser),
            [("graft", True, False)],
        )
        self.assertEqual(single_args.facts_db, ".aider.facts.sqlite3")
        self.assertEqual(single_args.facts_file, "custom.jsonl")
        self.assertIs(single_args.local_callers_override, False)

        # Backwards-compatible alias --no-local-callers-facts maps to local_callers_override
        legacy_lc_args = parser.parse_args(["--facts", "--no-local-callers-facts"])
        self.assertEqual(heldout.resolve_control_grid(legacy_lc_args, parser), [(None, None, True)])
        self.assertIs(legacy_lc_args.local_callers_override, False)


class TestTrialUsageAndOutcomes(unittest.TestCase):
    def test_editor_usage_round_trip_includes_resends(self):
        from aider.coders.base_coder import Coder

        coder = mock.Mock(total_tokens_sent=0, total_tokens_received=0, usage_report="Usage")
        with mock.patch.dict(os.environ, AIDER_TRIAL_USAGE="1"):
            for sent, received in [(640, 45), (810, 28)]:
                coder.message_tokens_sent = sent
                coder.message_tokens_received = received
                Coder.show_usage_report(coder)
        log = "\n".join(call.args[0] for call in coder.io.tool_output.call_args_list)
        usage = run.parse_trial_usage(log)
        self.assertEqual(usage["first_editor_prompt_tokens"], 640)
        self.assertEqual(usage["prompt_tokens"], 1450)
        self.assertEqual(usage["completion_tokens"], 73)

    def test_parse_trial_usage_measured_and_unmeasured(self):
        classic = "\n".join(
            [
                "Local caller evidence: SELECTED",
                "Trial usage: editor 1200",
                "Trial usage: audit 350",
            ]
        )
        parsed = run.parse_trial_usage(classic)
        self.assertTrue(parsed["measured"])
        self.assertEqual(parsed["tokens"], 1550)
        self.assertEqual(parsed["editor_tokens"], 1200)
        self.assertEqual(parsed["audit_tokens"], 350)
        self.assertEqual(parsed["editor_calls"], 1)
        self.assertEqual(parsed["audit_calls"], 1)
        self.assertEqual(parsed["extra_calls"], 1)

        detailed = "\n".join(
            [
                "Trial usage: editor prompt=900 completion=150 total=1050",
                "Trial usage: audit prompt=200 completion=50",
            ]
        )
        parsed_detailed = run.parse_trial_usage(detailed)
        self.assertTrue(parsed_detailed["measured"])
        self.assertEqual(parsed_detailed["tokens"], 1300)
        self.assertIsNone(parsed["first_editor_prompt_tokens"])
        self.assertEqual(parsed_detailed["first_editor_prompt_tokens"], 900)
        self.assertEqual(parsed_detailed["prompt_tokens"], 1100)
        self.assertEqual(parsed_detailed["completion_tokens"], 200)

        partial = "Trial usage: editor 800\nTrial usage: audit None\n"
        parsed_partial = run.parse_trial_usage(partial)
        self.assertFalse(parsed_partial["measured"])
        self.assertIsNone(parsed_partial["tokens"])
        self.assertEqual(parsed_partial["editor_tokens"], 800)
        self.assertIsNone(parsed_partial["audit_tokens"])

    def _run_spec_with_fake_aider(
        self,
        *,
        case_spec: run.CaseSpec,
        arm: str,
        log_content: str,
        edit_fn=None,
        exit_code: int = 0,
        backend: str | None = None,
        read_range: bool | None = None,
        facts: bool | None = None,
        facts_db: str | None = None,
        facts_file: str | None = None,
        local_callers: bool | None = None,
    ) -> tuple[dict, list[str]]:
        captured_cmd: list[str] = []
        real_run = subprocess.run

        def fake_run(cmd, *args, **kwargs):
            if isinstance(cmd, list) and any(
                "runpy.run_module('aider'" in str(part) for part in cmd
            ):
                captured_cmd.extend(cmd)
                stdout = kwargs.get("stdout")
                if stdout is not None:
                    stdout.write(log_content)
                if edit_fn is not None:
                    edit_fn(Path(kwargs["cwd"]))
                return subprocess.CompletedProcess(cmd, exit_code)
            return real_run(cmd, *args, **kwargs)

        with tempfile.TemporaryDirectory(prefix="aider-trial-test-") as tmp:
            output = Path(tmp)
            with mock.patch.object(run.subprocess, "run", side_effect=fake_run):
                result = run.run_spec(
                    output=output,
                    case_spec=case_spec,
                    arm=arm,
                    round_id=0,
                    map_tokens=512,
                    spec="vague",
                    backend=backend,
                    read_range=read_range,
                    facts=facts,
                    facts_db=facts_db,
                    facts_file=facts_file,
                    local_callers=local_callers,
                    metadata={"schema_version": 2, "run_id": "testrun", "git_commit": "abc1234567"},
                )
        return result, captured_cmd

    def test_run_spec_separates_audit_commit_and_hidden_outcomes(self):
        case_spec = heldout.CASE_BY_NAME["duration"]

        # 1. Audit PASS, clean edit applied, hidden PASS
        def fix_duration(repo: Path):
            (repo / "api.py").write_text(
                "def parse_duration(text):\n"
                "    if text.endswith('m'):\n"
                "        return int(text[:-1]) * 60\n"
                "    return int(text)\n"
            )

        ok_res, cmd = self._run_spec_with_fake_aider(
            case_spec=case_spec,
            arm="audit",
            log_content=(
                "required foundations loaded\n"
                "Local caller evidence: SELECTED\n"
                "Local caller audit: PASS\n"
                "Trial usage: editor 1000\n"
                "Trial usage: audit 250\n"
            ),
            edit_fn=fix_duration,
            backend="graft",
            read_range=True,
        )
        self.assertIn("--local-callers-backend", cmd)
        self.assertIn("graft", cmd)
        self.assertIn("--local-callers-read-range", cmd)
        self.assertEqual(ok_res["audit_outcome"], "pass")
        self.assertIs(ok_res["audit_passed"], True)
        self.assertEqual(ok_res["commit_outcome"], "applied")
        self.assertIs(ok_res["commit_passed"], False)
        self.assertEqual(ok_res["commits_added"], 0)
        self.assertEqual(ok_res["hidden_outcome"], "pass")
        self.assertIs(ok_res["hidden_passed"], True)
        self.assertIs(ok_res["smoke_passed"], True)
        self.assertIs(ok_res["passed"], True)
        self.assertIs(ok_res["patch_hidden_passed"], True)
        self.assertIs(ok_res["strict_accepted"], True)
        self.assertIs(ok_res["committed"], False)
        self.assertIs(ok_res["false_approval"], False)
        self.assertEqual(ok_res["tokens"], 1250)
        self.assertIs(ok_res["tokens_measured"], True)
        self.assertEqual(ok_res["editor_tokens"], 1000)
        self.assertEqual(ok_res["audit_tokens"], 250)
        self.assertEqual(ok_res["local_callers_backend"], "graft")
        self.assertIs(ok_res["local_callers_read_range"], True)
        self.assertIs(ok_res["local_callers_enabled"], True)
        self.assertIs(ok_res["local_callers_facts"], True)
        self.assertIsNone(ok_res["project_facts"])
        self.assertEqual(ok_res["facts_backend"], "off")
        self.assertEqual(ok_res["metadata"]["git_commit"], "abc1234567")

        # 2. Audit PASS, clean edit applied, smoke PASS, hidden FAIL -> false_approval
        def wrong_unit(repo: Path):
            (repo / "api.py").write_text(
                "def parse_duration(text):\n"
                "    if text.endswith('m'):\n"
                "        return int(text[:-1])\n"
                "    return int(text)\n"
            )

        bad_hidden, _ = self._run_spec_with_fake_aider(
            case_spec=case_spec,
            arm="audit",
            log_content=(
                "required foundations loaded\n"
                "Local caller evidence: SELECTED\n"
                "Local caller audit: PASS\n"
                "Trial usage: editor 900\n"
                "Trial usage: audit 200\n"
            ),
            edit_fn=wrong_unit,
        )
        self.assertEqual(bad_hidden["audit_outcome"], "pass")
        self.assertIs(bad_hidden["audit_passed"], True)
        self.assertEqual(bad_hidden["commit_outcome"], "applied")
        self.assertIs(bad_hidden["commit_passed"], False)
        self.assertIs(bad_hidden["smoke_passed"], True)
        self.assertIs(bad_hidden["hidden_passed"], False)
        self.assertIs(bad_hidden["passed"], False)
        self.assertIs(bad_hidden["false_approval"], True)
        self.assertIs(bad_hidden["patch_hidden_passed"], False)
        self.assertIs(bad_hidden["strict_accepted"], False)

        # 3. Audit FAIL, no repo edit -> commit_outcome=no_change
        no_edit, _ = self._run_spec_with_fake_aider(
            case_spec=case_spec,
            arm="audit",
            log_content=(
                "required foundations loaded\n"
                "Local caller evidence: SELECTED\n"
                "Local caller audit: FAIL\n"
                "Trial usage: editor 700\n"
                "Trial usage: audit 180\n"
            ),
            edit_fn=None,
        )
        self.assertEqual(no_edit["audit_outcome"], "fail")
        self.assertIs(no_edit["audit_passed"], False)
        self.assertEqual(no_edit["commit_outcome"], "no_change")
        self.assertIs(no_edit["commit_passed"], False)
        self.assertIs(no_edit["hidden_passed"], False)
        self.assertIs(no_edit["passed"], False)

        # 4. Out-of-scope file touched while hidden test passes -> separate outcomes!
        def out_of_scope_fix(repo: Path):
            fix_duration(repo)
            (repo / "extra.py").write_text("# stray file\n")

        oos_res, _ = self._run_spec_with_fake_aider(
            case_spec=case_spec,
            arm="passive",
            log_content=(
                "required foundations loaded\n"
                "Local caller evidence: SELECTED\n"
                "Trial usage: editor 850\n"
            ),
            edit_fn=out_of_scope_fix,
        )
        self.assertEqual(oos_res["audit_outcome"], "not_run")
        self.assertIsNone(oos_res["audit_passed"])
        self.assertEqual(oos_res["commit_outcome"], "out_of_scope")
        self.assertIs(oos_res["commit_passed"], False)
        self.assertIs(oos_res["hidden_passed"], True)
        self.assertIs(oos_res["passed"], False)
        self.assertIs(oos_res["patch_hidden_passed"], False)

        blocked_res, _ = self._run_spec_with_fake_aider(
            case_spec=case_spec,
            arm="contract+audit",
            log_content=(
                "Local caller contract check: NO_EVIDENCE (pass-through)\n"
                "Local caller audit: UNKNOWN\n"
                "Trial usage: editor 850\n"
            ),
            edit_fn=fix_duration,
        )
        self.assertIs(blocked_res["contract_rejected"], False)
        self.assertIs(blocked_res["patch_hidden_passed"], True)
        self.assertIs(blocked_res["strict_accepted"], False)
        self.assertIs(blocked_res["committed"], False)

        rejected_res, _ = self._run_spec_with_fake_aider(
            case_spec=case_spec,
            arm="contract",
            log_content=(
                "Local caller contract check: BLOCKED (enforcement exhausted)\n"
                "Trial usage: editor 850\n"
            ),
        )
        self.assertIs(rejected_res["contract_rejected"], True)

        telemetry = heldout.build_summary([ok_res, blocked_res])["arm_outcomes"]
        self.assertEqual(telemetry["audit"]["strict_accepted"], 1)
        self.assertEqual(telemetry["contract+audit"]["strict_accepted"], 0)
        self.assertEqual(telemetry["contract+audit"]["patch_hidden_passed"], 1)

    def test_p2_4_applied_vs_committed_outcomes(self):
        case_spec = heldout.CASE_BY_NAME["duration"]

        # Direct unit check of classify_commit_outcome
        self.assertEqual(
            run.classify_commit_outcome(0, [" M api.py"], "diff", True, commits_added=0),
            ("applied", False),
        )
        self.assertEqual(
            run.classify_commit_outcome(0, [], "diff", True, commits_added=1),
            ("committed", True),
        )

        # Applied edit with commits_added == 0 -> commit_outcome=="applied", commit_passed is False
        def apply_only(repo: Path):
            (repo / "api.py").write_text(
                "def parse_duration(text):\n"
                "    if text.endswith('m'):\n"
                "        return int(text[:-1]) * 60\n"
                "    return int(text)\n"
            )

        applied_res, _ = self._run_spec_with_fake_aider(
            case_spec=case_spec,
            arm="passive",
            log_content="Trial usage: editor 500\n",
            edit_fn=apply_only,
        )
        self.assertEqual(applied_res["commit_outcome"], "applied")
        self.assertEqual(applied_res["commits_added"], 0)
        self.assertIs(applied_res["commit_passed"], False)
        self.assertIs(applied_res["passed"], True)

        # Real git commit with commits_added == 1 -> commit_outcome=="committed", commit_passed True
        def apply_and_commit(repo: Path):
            apply_only(repo)
            subprocess.run(["git", "add", "api.py"], cwd=repo, check=True, capture_output=True)
            subprocess.run(
                [
                    "git",
                    "-c",
                    "user.name=Trial",
                    "-c",
                    "user.email=trial@localhost",
                    "-c",
                    "commit.gpgsign=false",
                    "commit",
                    "-qm",
                    "fix duration",
                ],
                cwd=repo,
                check=True,
                capture_output=True,
            )

        committed_res, _ = self._run_spec_with_fake_aider(
            case_spec=case_spec,
            arm="passive",
            log_content="Trial usage: editor 500\n",
            edit_fn=apply_and_commit,
        )
        self.assertEqual(committed_res["commit_outcome"], "committed")
        self.assertEqual(committed_res["commits_added"], 1)
        self.assertIs(committed_res["commit_passed"], True)
        self.assertIs(committed_res["committed"], True)
        self.assertIs(committed_res["only_target_modified"], True)
        self.assertIs(committed_res["passed"], True)

        def commit_unrelated_and_apply_target(repo: Path):
            (repo / "consumer.py").write_text(
                (repo / "consumer.py").read_text() + "\n# unrelated edit\n"
            )
            subprocess.run(
                ["git", "add", "consumer.py"], cwd=repo, check=True, capture_output=True
            )
            subprocess.run(
                [
                    "git",
                    "-c",
                    "user.name=Trial",
                    "-c",
                    "user.email=trial@localhost",
                    "-c",
                    "commit.gpgsign=false",
                    "commit",
                    "-qm",
                    "unrelated change",
                ],
                cwd=repo,
                check=True,
                capture_output=True,
            )
            apply_only(repo)

        mixed, _ = self._run_spec_with_fake_aider(
            case_spec=case_spec,
            arm="audit",
            log_content="Local caller audit: PASS\nTrial usage: editor 500\n",
            edit_fn=commit_unrelated_and_apply_target,
        )
        self.assertIs(mixed["committed"], True)
        self.assertIs(mixed["only_target_modified"], False)
        self.assertIs(mixed["strict_accepted"], False)
        self.assertIs(mixed["false_approval"], True)

        # heldout._extract_row_outcomes derives commit_passed from commits_added / commit_outcome
        self.assertIs(
            heldout._extract_row_outcomes(
                {"commit_outcome": "applied", "commit_passed": True, "commits_added": 0}
            )["commit_passed"],
            False,
        )
        self.assertIs(
            heldout._extract_row_outcomes(
                {"commit_outcome": "applied", "commit_passed": True}
            )["commit_passed"],
            False,
        )
        self.assertIs(
            heldout._extract_row_outcomes(
                {"commit_outcome": "committed", "commit_passed": False, "commits_added": 1}
            )["commit_passed"],
            True,
        )
        self.assertIs(
            heldout._extract_row_outcomes({"commit_outcome": "committed"})["commit_passed"],
            True,
        )

    def test_p2_5_missing_completion_recorded_as_error_without_raising(self):
        case_spec = heldout.CASE_BY_NAME["duration"]
        res, _ = self._run_spec_with_fake_aider(
            case_spec=case_spec,
            arm="passive",
            log_content="APIError: provider disconnected before completion\n",
            edit_fn=None,
            exit_code=1,
        )
        self.assertEqual(res["exit"], 1)
        self.assertEqual(res["editor_calls"], 0)
        self.assertEqual(res["commit_outcome"], "error")
        self.assertIs(res["commit_passed"], False)
        self.assertEqual(res["trial_error"], "No editor completion recorded")
        self.assertIs(res["passed"], False)

    def test_build_error_row_preserves_schema_and_controls(self):
        case_spec = heldout.CASE_BY_NAME["duration"]
        row = heldout._build_error_row(
            case_spec=case_spec,
            arm="passive",
            round_id=2,
            spec="explicit",
            model="test-model",
            map_tokens=512,
            backend="cymbal",
            read_range=True,
            facts=True,
            facts_db=".aider.facts.sqlite3",
            facts_file=None,
            local_callers_override=False,
            exc=RuntimeError("boom"),
            elapsed_seconds=1.24,
            workdir=Path("/tmp/work"),
            metadata={"seed": 7},
        )
        self.assertEqual(row["schema_version"], run.SCHEMA_VERSION)
        self.assertEqual(row["case"], "duration")
        self.assertEqual(row["arm"], "passive")
        self.assertEqual(row["round"], 2)
        self.assertIs(row["local_callers_enabled"], False)
        self.assertIs(row["local_callers_facts"], False)
        self.assertEqual(row["facts_backend"], "sqlite")
        self.assertEqual(row["exit"], -1)
        self.assertEqual(row["trial_error"], "RuntimeError: boom")
        self.assertEqual(row["commit_outcome"], "error")
        self.assertIs(row["commit_passed"], False)
        self.assertEqual(row["hidden_outcome"], "error")
        self.assertIs(row["hidden_passed"], False)
        self.assertEqual(row["smoke_outcome"], "error")
        self.assertIs(row["smoke_passed"], False)
        self.assertEqual(row["audit_outcome"], "not_run")
        self.assertIsNone(row["audit_passed"])
        self.assertIs(row["passed"], False)
        self.assertEqual(row["seconds"], 1.2)
        self.assertEqual(row["workdir"], "/tmp/work")
        self.assertEqual(row["metadata"], {"seed": 7})

    def test_p2_5_heldout_main_records_error_row_and_continues_after_exception(self):
        with tempfile.TemporaryDirectory(prefix="aider-heldout-resilient-") as tmp:
            out_path = Path(tmp) / "results.jsonl"
            seen_cases: list[str] = []

            def fake_run_spec(**kwargs):
                case_spec = kwargs["case_spec"]
                seen_cases.append(case_spec.name)
                if len(seen_cases) == 1:
                    raise ConnectionError("LM Studio socket reset")
                return {
                    "schema_version": run.SCHEMA_VERSION,
                    "model": kwargs["model"],
                    "round": kwargs["round_id"],
                    "spec": kwargs["spec"],
                    "kind": case_spec.kind,
                    "language": case_spec.language,
                    "case": case_spec.name,
                    "arm": kwargs["arm"],
                    "local_callers_backend": kwargs["backend"],
                    "local_callers_read_range": kwargs["read_range"],
                    "local_callers_enabled": False,
                    "local_callers_facts": False,
                    "project_facts": kwargs["facts"],
                    "facts_backend": "off",
                    "exit": 0,
                    "trial_error": None,
                    "evidence": False,
                    "audit_ran": False,
                    "audit_outcome": "not_run",
                    "audit_passed": None,
                    "commit_outcome": "applied",
                    "commit_passed": False,
                    "commits_added": 0,
                    "smoke_outcome": "pass",
                    "smoke_passed": True,
                    "hidden_outcome": "pass",
                    "hidden_passed": True,
                    "tokens": 500,
                    "tokens_measured": True,
                    "passed": True,
                    "seconds": 2.0,
                    "patch": "",
                    "metadata": dict(kwargs["metadata"]),
                }

            buf = io.StringIO()
            with mock.patch.object(heldout.run, "run_spec", side_effect=fake_run_spec):
                with contextlib.redirect_stdout(buf):
                    heldout.main(
                        [
                            "--cases",
                            "duration,names",
                            "--arms",
                            "baseline",
                            "--specs",
                            "vague",
                            "--rounds",
                            "1",
                            "--seed",
                            "1",
                            "--out",
                            str(out_path),
                        ]
                    )

            self.assertEqual(len(seen_cases), 2)
            recorded = heldout.load_results(out_path)
            self.assertEqual(len(recorded), 2)

            err_row, ok_row = recorded[0], recorded[1]
            self.assertEqual(err_row["case"], seen_cases[0])
            self.assertEqual(err_row["arm"], "baseline")
            self.assertEqual(err_row["round"], 0)
            self.assertEqual(err_row["spec"], "vague")
            self.assertEqual(err_row["exit"], -1)
            self.assertEqual(err_row["trial_error"], "ConnectionError: LM Studio socket reset")
            self.assertEqual(err_row["commit_outcome"], "error")
            self.assertIs(err_row["commit_passed"], False)
            self.assertEqual(err_row["hidden_outcome"], "error")
            self.assertIs(err_row["hidden_passed"], False)
            self.assertEqual(err_row["smoke_outcome"], "error")
            self.assertIs(err_row["smoke_passed"], False)
            self.assertEqual(err_row["audit_outcome"], "not_run")
            self.assertIsNone(err_row["audit_passed"])
            self.assertIs(err_row["passed"], False)
            self.assertIsInstance(err_row["seconds"], float)
            self.assertEqual(err_row["metadata"]["seed"], 1)

            self.assertEqual(ok_row["case"], seen_cases[1])
            self.assertIs(ok_row["passed"], True)
            self.assertIsNone(ok_row["trial_error"])

    def test_heldout_checkpoint_recovers_partial_tail_and_keeps_completed_attempts(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "results.jsonl"
            args = [
                "--checkpoint", "--out", str(out), "--cases", "duration", "--arms", "baseline",
                "--specs", "vague", "--rounds", "3",
            ]

            def fake_attempt(**kwargs):
                return {"round": kwargs["round_id"], "metadata": kwargs["metadata"]}

            def interrupted_attempt(**kwargs):
                if out.exists():
                    with out.open("ab") as stream:
                        stream.write(b'{"checkpoint_job":')
                    raise KeyboardInterrupt
                return fake_attempt(**kwargs)

            with mock.patch.object(heldout.run, "run_spec", side_effect=interrupted_attempt):
                with self.assertRaises(KeyboardInterrupt):
                    heldout.main(args)
            saved = out.read_bytes().splitlines()[0]
            run_id = json.loads(saved)["metadata"]["run_id"]

            with (
                mock.patch.object(heldout.run, "run_spec", side_effect=fake_attempt) as attempts,
                mock.patch.object(heldout, "summarize"),
            ):
                with self.assertRaises(SystemExit):
                    heldout.main([*args, "--seed", "42"])
                attempts.assert_not_called()

                heldout.main(args)
                self.assertEqual(attempts.call_count, 2)
                heldout.main(args)
                self.assertEqual(attempts.call_count, 2)

            self.assertEqual(out.read_bytes().splitlines()[0], saved)
            rows = heldout.load_results(out)
            self.assertEqual([row["checkpoint_job"] for row in rows], [0, 1, 2])
            self.assertEqual({row["round"] for row in rows}, {0, 1, 2})
            self.assertEqual({row["metadata"]["run_id"] for row in rows}, {run_id})

    def test_run_spec_complete_within_scope_and_project_facts_fields(self):
        import issue5_cases

        stale_case = next(c for c in issue5_cases.cases() if c.name == "facts_stale_control")

        def fix_tax(repo: Path):
            self.assertIn("TAX_POLICY_VERSION = 2", (repo / "policy.py").read_text())
            self.assertTrue((repo / ".aider.facts.sqlite3").exists())
            (repo / "api.py").write_text(
                "def compute_tax(amount_cents, rate_percent=10):\n"
                "    if amount_cents <= 0 or rate_percent <= 0:\n"
                "        return 0\n"
                "    return (amount_cents * rate_percent + 50) // 100\n"
            )

        res, cmd = self._run_spec_with_fake_aider(
            case_spec=stale_case,
            arm="passive",
            log_content=(
                "required foundations loaded\n"
                "Local caller evidence: COMPLETE_WITHIN_SCOPE\n"
                "Trial usage: editor prompt=800 completion=120 total=920\n"
            ),
            edit_fn=fix_tax,
            facts=True,
            facts_db=".aider.facts.sqlite3",
        )
        self.assertIn("--facts", cmd)
        self.assertIn("--facts-db", cmd)
        self.assertIn(".aider.facts.sqlite3", cmd)
        self.assertIs(res["evidence"], True)
        self.assertIs(res["project_facts"], True)
        self.assertEqual(res["facts_backend"], "sqlite")
        self.assertEqual(res["facts_db"], ".aider.facts.sqlite3")
        self.assertIsNone(res["facts_file"])
        self.assertIs(res["local_callers_enabled"], True)
        self.assertIs(res["only_target_modified"], True)
        self.assertIs(res["passed"], True)

        jsonl_res, jsonl_cmd = self._run_spec_with_fake_aider(
            case_spec=heldout.CASE_BY_NAME["duration"],
            arm="passive",
            log_content=(
                "required foundations loaded\n"
                "Local caller evidence: SELECTED\n"
                "Trial usage: editor 500\n"
            ),
            facts=True,
            facts_file=".aider.custom.jsonl",
        )
        self.assertIn("--facts", jsonl_cmd)
        self.assertIn("--facts-file", jsonl_cmd)
        self.assertEqual(jsonl_res["facts_backend"], "jsonl")
        self.assertEqual(jsonl_res["facts_file"], ".aider.custom.jsonl")

    def test_p0_2_and_p0_3_run_spec_disables_auto_lint_and_pins_pythonhashseed(self):
        case_spec = heldout.CASE_BY_NAME["duration"]
        captured_cmd: list[str] = []
        captured_env: dict[str, str] = {}
        real_run = subprocess.run

        def fake_run(cmd, *args, **kwargs):
            if isinstance(cmd, list) and any(
                "runpy.run_module('aider'" in str(part) for part in cmd
            ):
                captured_cmd.extend(cmd)
                captured_env.update(kwargs.get("env") or {})
                stdout = kwargs.get("stdout")
                if stdout is not None:
                    stdout.write("required foundations loaded\nTrial usage: editor 500\n")
                return subprocess.CompletedProcess(cmd, 0)
            return real_run(cmd, *args, **kwargs)

        with tempfile.TemporaryDirectory(prefix="aider-p0-harness-") as tmp:
            output = Path(tmp)
            with mock.patch.dict(os.environ, {"PYTHONHASHSEED": "random"}):
                with mock.patch.object(run.subprocess, "run", side_effect=fake_run):
                    run.run_spec(
                        output=output,
                        case_spec=case_spec,
                        arm="baseline",
                        round_id=0,
                        map_tokens=512,
                        spec="vague",
                        metadata={"schema_version": 2, "run_id": "p0check"},
                    )

        self.assertIn("--no-auto-lint", captured_cmd)
        self.assertIn("--no-auto-add-file-mentions", captured_cmd)
        self.assertIn("--no-auto-commits", captured_cmd)
        self.assertIn("--no-dirty-commits", captured_cmd)
        self.assertIn("--config", captured_cmd)
        self.assertEqual(captured_cmd[captured_cmd.index("--config") + 1], os.devnull)
        self.assertIn("--no-default-model-settings", captured_cmd)
        self.assertIn("--model-settings-file", captured_cmd)
        self.assertEqual(
            captured_cmd[captured_cmd.index("--model-settings-file") + 1],
            str(run.REPO_MODEL_SETTINGS_FILE),
        )
        self.assertNotIn("--auto-lint", captured_cmd)
        self.assertNotIn("--thinking-tokens", captured_cmd)
        self.assertEqual(captured_env.get("PYTHONHASHSEED"), "0")
        self.assertEqual(captured_env.get("AIDER_ANALYTICS"), "false")
        self.assertEqual(captured_env.get("AIDER_TRIAL_USAGE"), "1")

        # Opt-in --auto-lint and --thinking-tokens are forwarded cleanly
        optin_cmd: list[str] = []
        optin_env: dict[str, str] = {}

        def fake_run_optin(cmd, *args, **kwargs):
            if isinstance(cmd, list) and any(
                "runpy.run_module('aider'" in str(part) for part in cmd
            ):
                optin_cmd.extend(cmd)
                optin_env.update(kwargs.get("env") or {})
                stdout = kwargs.get("stdout")
                if stdout is not None:
                    stdout.write("required foundations loaded\nTrial usage: editor 500\n")
                return subprocess.CompletedProcess(cmd, 0)
            return real_run(cmd, *args, **kwargs)

        with tempfile.TemporaryDirectory(prefix="aider-p0-optin-") as tmp:
            output = Path(tmp)
            with mock.patch.object(run.subprocess, "run", side_effect=fake_run_optin):
                run.run_spec(
                    output=output,
                    case_spec=case_spec,
                    arm="passive",
                    round_id=0,
                    map_tokens=512,
                    spec="vague",
                    auto_lint=True,
                    thinking_tokens="4096",
                    metadata={"schema_version": 2, "run_id": "p0optin"},
                )

        self.assertIn("--auto-lint", optin_cmd)
        self.assertNotIn("--no-auto-lint", optin_cmd)
        idx = optin_cmd.index("--thinking-tokens")
        self.assertEqual(optin_cmd[idx + 1], "4096")
        self.assertEqual(optin_env.get("PYTHONHASHSEED"), "0")

        # Precondition checks fail fast on blank values
        with self.assertRaises(ValueError):
            run._resolve_harness_flags(thinking_tokens="   ")
        with self.assertRaises(ValueError):
            run._build_trial_env(pythonhashseed="  ")

        # Metadata records deterministic harness defaults and heldout CLI exposes opt-in controls
        meta = run.collect_run_metadata(suite="synthetic", seed=1, rounds=1)
        self.assertIs(meta["auto_lint"], False)
        self.assertIs(meta["auto_add_file_mentions"], False)
        self.assertIs(meta["auto_commits"], False)
        self.assertIs(meta["dirty_commits"], False)
        self.assertEqual(meta["pythonhashseed"], "0")
        self.assertIsNone(meta["thinking_tokens"])

        parser = heldout.build_arg_parser()
        default_ns = parser.parse_args([])
        self.assertIs(default_ns.auto_lint, False)
        self.assertIsNone(default_ns.thinking_tokens)

        optin_ns = parser.parse_args(["--auto-lint", "--thinking-tokens", "8192"])
        self.assertIs(optin_ns.auto_lint, True)
        self.assertEqual(optin_ns.thinking_tokens, "8192")

    def test_p0_model_request_contract_fail_fast_and_effective_param_logging(self):
        with (
            mock.patch("requests.get", side_effect=AssertionError("Unexpected network call")),
            mock.patch("httpx.Client.send", side_effect=AssertionError("Unexpected network call")),
        ):
            lm_contract = run.inspect_model_request_contract(
                "lm_studio/qwen/qwen3.6-35b-a3b", thinking_tokens="4096"
            )
            self.assertEqual(lm_contract["requested_thinking_tokens"], "4096")
            self.assertIs(lm_contract["accepts_thinking_tokens"], False)
            self.assertIs(lm_contract["thinking_tokens_supported"], False)
            self.assertEqual(lm_contract["effective_params"]["temperature"], 0.6)
            self.assertEqual(lm_contract["effective_params"]["max_tokens"], 32768)
            self.assertIsNone(lm_contract["effective_params"]["thinking_tokens"])
            self.assertEqual(lm_contract["effective_params"]["provider"], "lm_studio")
            self.assertEqual(lm_contract["effective_params"]["dropped_params"], [])
            self.assertIsNotNone(lm_contract["unsupported_reason"])
            self.assertIn("accepts_settings", lm_contract["unsupported_reason"])
            self.assertIn("lm_studio", lm_contract["unsupported_reason"])
            self.assertIn("max_tokens", lm_contract["unsupported_reason"])

            claude_contract = run.inspect_model_request_contract(
                "claude-3-7-sonnet-20250219", thinking_tokens="4096"
            )
            self.assertEqual(claude_contract["requested_thinking_tokens"], "4096")
            self.assertIs(claude_contract["accepts_thinking_tokens"], True)
            self.assertIs(claude_contract["thinking_tokens_supported"], True)
            self.assertEqual(claude_contract["effective_params"]["thinking_tokens"], 4096)
            self.assertIsNone(claude_contract["effective_params"]["temperature"])
            self.assertEqual(claude_contract["effective_params"]["dropped_params"], [])
            self.assertIsNone(claude_contract["unsupported_reason"])

            meta = run.collect_run_metadata(
                model="lm_studio/qwen/qwen3.6-35b-a3b",
                suite="issue5",
                rounds=1,
                controls={"thinking_tokens": None},
            )
            self.assertIsNone(meta["thinking_tokens"])
            self.assertIsNone(meta["requested_thinking_tokens"])
            self.assertEqual(meta["effective_model_params"]["temperature"], 0.6)
            self.assertEqual(meta["effective_model_params"]["max_tokens"], 32768)
            self.assertEqual(meta["controls"]["effective_model_params"]["temperature"], 0.6)
            self.assertIsNone(meta["controls"]["requested_thinking_tokens"])

        # heldout.main fails fast when --thinking-tokens is requested for lm_studio qwen3.6
        err_buf = io.StringIO()
        with (
            mock.patch.object(heldout.run, "run_spec") as mock_run_spec,
            contextlib.redirect_stderr(err_buf),
        ):
            with self.assertRaises(SystemExit) as ctx:
                heldout.main(
                    [
                        "--model",
                        "lm_studio/qwen/qwen3.6-35b-a3b",
                        "--thinking-tokens",
                        "4096",
                        "--cases",
                        "duration",
                        "--arms",
                        "baseline",
                        "--rounds",
                        "1",
                    ]
                )
        self.assertEqual(ctx.exception.code, 2)
        mock_run_spec.assert_not_called()
        self.assertIn("accepts_settings", err_buf.getvalue())
        self.assertIn("lm_studio", err_buf.getvalue())
        self.assertIn("max_tokens", err_buf.getvalue())

        # run_spec parses Trial model params and ignored_settings warnings from aider.log
        case_spec = heldout.CASE_BY_NAME["duration"]
        expected_params = {
            "dropped_params": [],
            "extra_params": {"max_tokens": 32768},
            "max_tokens": 32768,
            "model": "lm_studio/qwen/qwen3.6-35b-a3b",
            "provider": "lm_studio",
            "reasoning_effort": None,
            "temperature": 0.6,
            "thinking_tokens": None,
        }
        parsed_res, _ = self._run_spec_with_fake_aider(
            case_spec=case_spec,
            arm="baseline",
            log_content=(
                "Warning: lm_studio/qwen/qwen3.6-35b-a3b does not support 'thinking_tokens', ignoring.\n"
                f"Trial model params: {json.dumps(expected_params, sort_keys=True)}\n"
                "Trial usage: editor 500\n"
            ),
        )
        self.assertEqual(parsed_res["effective_model_params"], expected_params)
        self.assertEqual(parsed_res["ignored_settings"], ["thinking_tokens"])

        plain_res, _ = self._run_spec_with_fake_aider(
            case_spec=case_spec,
            arm="baseline",
            log_content="Trial usage: editor 500\n",
        )
        self.assertIsNone(plain_res["effective_model_params"])
        self.assertEqual(plain_res["ignored_settings"], [])

        # End-to-end check: aider.main emits an unwrapped Trial model params line and wrapped warning parses cleanly
        from aider.main import main as aider_main

        stdout_buf = io.StringIO()
        with (
            mock.patch.dict(os.environ, {"AIDER_TRIAL_USAGE": "1", "AIDER_ANALYTICS": "false"}),
            contextlib.redirect_stdout(stdout_buf),
        ):
            aider_main(
                [
                    "--model",
                    "lm_studio/qwen/qwen3.6-35b-a3b",
                    "--thinking-tokens",
                    "4096",
                    "--no-git",
                    "--no-show-model-warnings",
                    "--no-check-update",
                    "--exit",
                    "--yes-always",
                ]
            )
        aider_out = stdout_buf.getvalue()
        single_lines = [
            line for line in aider_out.splitlines() if line.startswith("Trial model params: ")
        ]
        self.assertEqual(len(single_lines), 1)
        self.assertEqual(
            json.loads(single_lines[0].removeprefix("Trial model params: ")),
            expected_params,
        )
        self.assertEqual(run.parse_trial_model_params(aider_out), expected_params)
        self.assertEqual(run.parse_ignored_settings(aider_out), ["thinking_tokens"])

    def test_p0_hermetic_model_settings_and_subprocess_preflight_fail_fast(self):
        expected_params = run.inspect_model_request_contract(
            "lm_studio/qwen/qwen3.6-35b-a3b"
        )["effective_params"]
        self.assertEqual(expected_params["temperature"], 0.6)

        # Pure comparator catches missing params, ignored settings, and field drift
        self.assertEqual(run.compare_effective_model_params(expected_params, dict(expected_params)), [])
        drifted = dict(expected_params, temperature=0)
        diffs = run.compare_effective_model_params(expected_params, drifted, ["thinking_tokens"])
        self.assertTrue(any("temperature: expected 0.6, actual 0" in d for d in diffs))
        self.assertTrue(any("thinking_tokens" in d for d in diffs))
        missing = run.compare_effective_model_params(expected_params, None)
        self.assertTrue(any("missing 'Trial model params:'" in d for d in missing))

        # End-to-end preflight under poisoned HOME/.aider.model.settings.yml +
        # HOME/.aider.model.metadata.json + HOME/.aider.conf.yml:
        # hermetic flags (--config /dev/null --no-default-model-settings --model-settings-file <repo>)
        # MUST keep temperature=0.6 and exclude host HOME files from config_provenance.
        with tempfile.TemporaryDirectory(prefix="aider-poisoned-home-") as fake_home:
            home_path = Path(fake_home)
            (home_path / ".aider.model.settings.yml").write_text(
                "- name: lm_studio/qwen/qwen3.6-35b-a3b\n"
                "  edit_format: diff\n"
                "  use_repo_map: true\n"
                "  extra_params:\n"
                "    max_tokens: 32768\n"
                "- name: poisoned/home-only-model\n"
                "  edit_format: whole\n",
                encoding="utf-8",
            )
            (home_path / ".aider.model.metadata.json").write_text(
                json.dumps({"lm_studio/qwen/qwen3.6-35b-a3b": {"max_input_tokens": 12345}}),
                encoding="utf-8",
            )
            (home_path / ".aider.conf.yml").write_text(
                "auto-lint: true\noracle-top-k: 1\n",
                encoding="utf-8",
            )
            with mock.patch.dict(os.environ, {"HOME": fake_home}):
                preflight = run.run_subprocess_preflight(
                    "lm_studio/qwen/qwen3.6-35b-a3b",
                    expected_params,
                )
            actual = preflight["effective_model_params"]
            self.assertEqual(actual, expected_params)
            self.assertEqual(actual["temperature"], 0.6)
            provenance = preflight["config_provenance"]
            self.assertIsNotNone(provenance)
            self.assertEqual(provenance["config_file"], os.devnull)
            self.assertEqual(
                provenance["model_settings_files"],
                [str(run.REPO_MODEL_SETTINGS_FILE.resolve())],
            )
            self.assertEqual(provenance["model_metadata_files"], [])
            self.assertIs(provenance["default_model_settings"], False)

            # Preflight fails fast with RuntimeError if expected metadata disagrees with runtime
            with mock.patch.dict(os.environ, {"HOME": fake_home}):
                with self.assertRaises(RuntimeError) as ctx:
                    run.verify_subprocess_model_params(
                        "lm_studio/qwen/qwen3.6-35b-a3b",
                        drifted,
                    )
            self.assertIn("temperature: expected 0, actual 0.6", str(ctx.exception))

        # heldout.main aborts before attempt #1 if preflight reports runtime-vs-metadata drift
        with tempfile.TemporaryDirectory(prefix="aider-preflight-fail-") as tmp:
            out_path = Path(tmp) / "out.jsonl"
            err_buf = io.StringIO()
            with (
                mock.patch.object(
                    heldout.run,
                    "run_subprocess_preflight",
                    side_effect=RuntimeError(
                        "Runtime Aider model parameters disagree with trial metadata before attempt #1: "
                        "temperature: expected 0.6, actual 0"
                    ),
                ),
                mock.patch.object(heldout.run, "run_spec") as mock_run_spec,
                contextlib.redirect_stderr(err_buf),
            ):
                with self.assertRaises(SystemExit) as ctx:
                    heldout.main(
                        [
                            "--cases",
                            "duration",
                            "--arms",
                            "baseline",
                            "--specs",
                            "vague",
                            "--rounds",
                            "1",
                            "--out",
                            str(out_path),
                        ]
                    )
            self.assertEqual(ctx.exception.code, 2)
            mock_run_spec.assert_not_called()
            self.assertFalse(out_path.with_suffix(".meta.json").exists())
            self.assertIn("temperature: expected 0.6, actual 0", err_buf.getvalue())

        # Provider provenance gracefully returns None when offline / non-LM-Studio
        self.assertIsNone(run.probe_provider_provenance("claude-3-7-sonnet-20250219"))
        with mock.patch.dict(os.environ, {"LM_STUDIO_API_BASE": ""}):
            self.assertIsNone(run.probe_provider_provenance("lm_studio/qwen/qwen3.6-35b-a3b"))

        # Git state separates tracked dirty changes from untracked directories
        meta_check = run.collect_run_metadata(suite="synthetic", seed=1, rounds=1)
        self.assertIn("git_tracked_dirty", meta_check)
        self.assertIn("git_untracked_count", meta_check)
        self.assertIn("config_provenance", meta_check)
        self.assertIn("provider_provenance", meta_check)


class TestReportingAndPairedIntervals(unittest.TestCase):
    def test_paired_proportion_diff_ci_properties(self):
        self.assertEqual(heldout.paired_proportion_diff_ci(0, 0, 0), (None, None, None))

        delta_zero, lo_zero, hi_zero = heldout.paired_proportion_diff_ci(0, 0, 10)
        self.assertEqual(delta_zero, 0.0)
        self.assertLess(lo_zero, 0.0)
        self.assertGreater(hi_zero, 0.0)
        self.assertAlmostEqual(lo_zero, -hi_zero, places=10)

        delta_win, lo_win, hi_win = heldout.paired_proportion_diff_ci(8, 0, 10)
        self.assertAlmostEqual(delta_win, 0.8)
        self.assertGreater(lo_win, 0.0)
        self.assertLessEqual(hi_win, 1.0)
        self.assertTrue(lo_win <= delta_win <= hi_win)

        # Antisymmetry under swapping wins and losses
        delta_rev, lo_rev, hi_rev = heldout.paired_proportion_diff_ci(0, 8, 10)
        self.assertAlmostEqual(delta_rev, -delta_win, places=10)
        self.assertAlmostEqual(lo_rev, -hi_win, places=10)
        self.assertAlmostEqual(hi_rev, -lo_win, places=10)

    def test_paired_mean_diff_ci_properties(self):
        self.assertEqual(heldout.paired_mean_diff_ci([]), (None, None, None))
        self.assertEqual(heldout.paired_mean_diff_ci([42.0]), (42.0, None, None))

        mean, lo, hi = heldout.paired_mean_diff_ci([10.0, 20.0, 30.0, 40.0])
        self.assertAlmostEqual(mean, 25.0)
        self.assertAlmostEqual(lo, 4.4574, places=3)
        self.assertAlmostEqual(hi, 45.5426, places=3)

        # Constant diffs give zero-width interval at the mean
        c_mean, c_lo, c_hi = heldout.paired_mean_diff_ci([100.0, 100.0, 100.0])
        self.assertEqual((c_mean, c_lo, c_hi), (100.0, 100.0, 100.0))

        # Large df > 30 uses Cornish-Fisher approximation smoothly
        large_mean, large_lo, large_hi = heldout.paired_mean_diff_ci([float(i) for i in range(40)])
        self.assertAlmostEqual(large_mean, 19.5)
        self.assertLess(large_lo, large_mean)
        self.assertGreater(large_hi, large_mean)

    def test_legacy_jsonl_compatibility_in_summarize(self):
        legacy_rows = [
            {
                "round": 0,
                "spec": "vague",
                "kind": "caller",
                "case": "duration",
                "arm": "baseline",
                "passed": False,
                "evidence": False,
                "seconds": 5.0,
            },
            {
                "round": 0,
                "spec": "vague",
                "kind": "caller",
                "case": "duration",
                "arm": "context",
                "passed": True,
                "evidence": True,
                "seconds": 6.5,
            },
            {
                "round": 1,
                "spec": "vague",
                "kind": "caller",
                "case": "duration",
                "arm": "baseline",
                "passed": False,
                "evidence": False,
                "seconds": 4.5,
            },
            {
                "round": 1,
                "spec": "vague",
                "kind": "caller",
                "case": "duration",
                "arm": "context",
                "passed": True,
                "evidence": True,
                "seconds": 6.0,
            },
        ]
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            summary = heldout.summarize(legacy_rows)
        output = buf.getvalue()

        self.assertEqual(summary["arms"], ["baseline", "passive"])
        self.assertEqual(summary["arm_outcomes"]["passive"]["passed"], 2)
        self.assertEqual(summary["arm_outcomes"]["passive"]["hidden_recorded"], 0)
        self.assertEqual(summary["arm_outcomes"]["passive"]["commit_recorded"], 0)
        self.assertEqual(summary["arm_outcomes"]["passive"]["tokens_measured_n"], 0)
        self.assertIn("hidden=n/a", output)
        self.assertIn("commit=n/a", output)
        self.assertIn("detailed telemetry incomplete", output)
        self.assertIn("passive vs baseline -> +2/-0 (n=2, delta=+1.000, 95% CI", output)

    def test_new_schema_summary_separate_outcomes_tokens_and_factorial_controls(self):
        rows = []
        for r in range(3):
            rows.append(
                {
                    "schema_version": 2,
                    "model": "test-model",
                    "round": r,
                    "spec": "vague",
                    "kind": "caller",
                    "language": "python",
                    "case": "duration",
                    "arm": "passive",
                    "local_callers_backend": "graft",
                    "local_callers_read_range": False,
                    "local_callers_facts": True,
                    "evidence": True,
                    "audit_ran": True,
                    "audit_outcome": "pass",
                    "audit_passed": True,
                    "audit_failed": False,
                    "commit_outcome": "applied",
                    "commit_passed": False,
                    "commits_added": 0,
                    "hidden_outcome": "fail",
                    "hidden_passed": False,
                    "smoke_passed": True,
                    "passed": False,
                    "false_approval": True,
                    "tokens": 1000 + r * 10,
                    "tokens_measured": True,
                    "editor_tokens": 800 + r * 10,
                    "audit_tokens": 200,
                    "seconds": 3.0,
                    "metadata": {"git_commit": "deadbeef1234", "suite": "synthetic", "seed": 42},
                }
            )
            rows.append(
                {
                    "schema_version": 2,
                    "model": "test-model",
                    "round": r,
                    "spec": "vague",
                    "kind": "caller",
                    "language": "python",
                    "case": "duration",
                    "arm": "passive",
                    "local_callers_backend": "graft",
                    "local_callers_read_range": True,
                    "local_callers_facts": True,
                    "evidence": True,
                    "audit_ran": True,
                    "audit_outcome": "pass",
                    "audit_passed": True,
                    "audit_failed": False,
                    "commit_outcome": "applied",
                    "commit_passed": False,
                    "commits_added": 0,
                    "hidden_outcome": "pass",
                    "hidden_passed": True,
                    "smoke_passed": True,
                    "passed": True,
                    "false_approval": False,
                    "tokens": 1300 + r * 20,
                    "tokens_measured": True,
                    "editor_tokens": 1050 + r * 20,
                    "audit_tokens": 250,
                    "seconds": 4.0,
                    "metadata": {"git_commit": "deadbeef1234", "suite": "synthetic", "seed": 42},
                }
            )

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            summary = heldout.summarize(rows)
        output = buf.getvalue()

        self.assertEqual(summary["arms"], ["passive[range=off]", "passive[range=on]"])
        self.assertEqual(summary["metadata"]["git_commits"], ["deadbeef1234"])
        self.assertEqual(summary["metadata"]["backends"], ["graft"])

        self.assertEqual(len(summary["paired_overall"]), 1)
        overall = summary["paired_overall"][0]
        self.assertEqual(overall["treatment"], "passive[range=on]")
        self.assertEqual(overall["reference"], "passive[range=off]")
        self.assertAlmostEqual(overall["passed"]["delta"], 1.0)
        self.assertAlmostEqual(overall["hidden"]["delta"], 1.0)
        self.assertAlmostEqual(overall["commit"]["delta"], 0.0)
        self.assertAlmostEqual(overall["tokens"]["mean_diff"], 310.0)
        self.assertIsNotNone(overall["tokens"]["ci_low"])
        self.assertIsNotNone(overall["tokens"]["ci_high"])

        self.assertIn("Run metadata:", output)
        self.assertIn("git=deadbeef12", output)
        self.assertIn("hidden=3/3", output)
        self.assertIn("commit=0/3", output)
        self.assertIn("audit=3/3", output)
        self.assertIn("tokens=+310.0", output)

    def test_summarize_reports_four_auditor_axes_false_abstentions_and_timeout_censoring(self):
        rows = [
            # 1) Valid patch approved
            {
                "schema_version": 2,
                "round": 0,
                "spec": "vague",
                "kind": "caller",
                "language": "python",
                "case": "duration",
                "arm": "audit",
                "exit": 0,
                "evidence": True,
                "audit_ran": True,
                "audit_outcome": "pass",
                "audit_passed": True,
                "audit_failed": False,
                "commit_outcome": "applied",
                "commit_passed": False,
                "hidden_outcome": "pass",
                "hidden_passed": True,
                "patch_hidden_passed": True,
                "smoke_passed": True,
                "strict_accepted": True,
                "passed": True,
                "false_approval": False,
                "unknowns": 0,
                "errors": 0,
                "tokens": 1000,
                "tokens_measured": True,
                "seconds": 40.0,
            },
            # 2) Broken patch falsely approved -> false approval
            {
                "schema_version": 2,
                "round": 0,
                "spec": "vague",
                "kind": "caller",
                "language": "python",
                "case": "names",
                "arm": "audit",
                "exit": 0,
                "evidence": True,
                "audit_ran": True,
                "audit_outcome": "pass",
                "audit_passed": True,
                "audit_failed": False,
                "commit_outcome": "applied",
                "commit_passed": False,
                "hidden_outcome": "fail",
                "hidden_passed": False,
                "patch_hidden_passed": False,
                "smoke_passed": True,
                "strict_accepted": False,
                "passed": False,
                "false_approval": True,
                "unknowns": 0,
                "errors": 0,
                "tokens": 1100,
                "tokens_measured": True,
                "seconds": 60.0,
            },
            # 3) Valid patch blocked by UNKNOWN -> false abstention
            {
                "schema_version": 2,
                "round": 0,
                "spec": "vague",
                "kind": "caller",
                "language": "python",
                "case": "lookup",
                "arm": "audit",
                "exit": 0,
                "evidence": True,
                "audit_ran": True,
                "audit_outcome": "unknown",
                "audit_passed": False,
                "audit_failed": False,
                "commit_outcome": "applied",
                "commit_passed": False,
                "hidden_outcome": "pass",
                "hidden_passed": True,
                "patch_hidden_passed": True,
                "smoke_passed": True,
                "strict_accepted": False,
                "passed": True,
                "false_approval": False,
                "unknowns": 1,
                "errors": 0,
                "tokens": 1200,
                "tokens_measured": True,
                "seconds": 50.0,
            },
            # 4) Timed-out attempt at 360s (exit=124) -> right-censored latency
            {
                "schema_version": 2,
                "round": 0,
                "spec": "vague",
                "kind": "caller",
                "language": "python",
                "case": "config",
                "arm": "audit",
                "exit": 124,
                "evidence": True,
                "audit_ran": False,
                "audit_outcome": "not_run",
                "audit_passed": None,
                "audit_failed": False,
                "commit_outcome": "timeout",
                "commit_passed": False,
                "hidden_outcome": "timeout",
                "hidden_passed": False,
                "patch_hidden_passed": False,
                "smoke_passed": False,
                "strict_accepted": False,
                "passed": False,
                "false_approval": False,
                "unknowns": 0,
                "errors": 0,
                "tokens": None,
                "tokens_measured": False,
                "seconds": 360.0,
            },
        ]

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            summary = heldout.summarize(rows)
        output = buf.getvalue()

        arm = summary["arm_outcomes"]["audit"]
        self.assertEqual(arm["hidden_passed"], 2)
        self.assertAlmostEqual(arm["hidden_pass_rate"], 0.5)
        self.assertEqual(arm["audit_pass_count"], 2)
        self.assertAlmostEqual(arm["audit_pass_rate"], 0.5)
        self.assertEqual(arm["false_approval"], 1)
        self.assertEqual(arm["false_approval_count"], 1)
        self.assertEqual(arm["false_abstention_count"], 1)
        self.assertAlmostEqual(arm["false_abstention_rate"], 0.5)
        self.assertEqual(arm["strict_accepted"], 1)

        self.assertEqual(arm["timeout_count"], 1)
        self.assertAlmostEqual(arm["timeout_rate"], 0.25)
        self.assertEqual(arm["non_timeout_n"], 3)
        self.assertAlmostEqual(arm["non_timeout_seconds_mean"], 50.0)
        self.assertAlmostEqual(arm["non_timeout_seconds_p50"], 50.0)

        self.assertIn("false_approvals=1", output)
        self.assertIn("false_abstentions=1", output)
        self.assertIn("timeouts=1", output)
        self.assertIn("50.0", output)

    def test_load_results_and_metadata_sidecar_isolation(self):
        with tempfile.TemporaryDirectory(prefix="aider-meta-test-") as tmp:
            root = Path(tmp)
            jsonl_path = root / "results.jsonl"
            jsonl_path.write_text(
                json.dumps({"record_type": "metadata", "schema_version": 2})
                + "\n\n"
                + json.dumps(
                    {
                        "round": 0,
                        "spec": "vague",
                        "kind": "caller",
                        "case": "duration",
                        "arm": "baseline",
                        "passed": False,
                    }
                )
                + "\n"
            )
            loaded = heldout.load_results(jsonl_path)
            self.assertEqual(len(loaded), 1)
            self.assertEqual(loaded[0]["case"], "duration")

            meta_path = jsonl_path.with_suffix(".meta.json")
            meta1 = run.collect_run_metadata(suite="synthetic", seed=1, rounds=1)
            meta2 = run.collect_run_metadata(suite="synthetic", seed=2, rounds=2)
            run.write_run_metadata(meta_path, meta1)
            run.write_run_metadata(meta_path, meta2)
            saved = json.loads(meta_path.read_text())
            self.assertEqual(saved["schema_version"], run.SCHEMA_VERSION)
            self.assertEqual(len(saved["runs"]), 2)
            self.assertEqual(saved["latest"]["seed"], 2)

    def test_check_fixtures_isolated_python_case(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = heldout.check_fixtures([heldout.CASE_BY_NAME["duration"]])
        self.assertEqual(rc, 0)
        self.assertIn("1/1 passed", buf.getvalue())

    def test_check_fixtures_can_expect_a_failing_smoke_but_rejects_setup_error(self):
        case = heldout.CASE_BY_NAME["duration"]
        for smoke, expected_status in (
            ("raise AssertionError('fixture still broken')\n", 0),
            ("import missing_trial_fixture_module\n", 1),
            ("pass\n", 1),
        ):
            with self.subTest(smoke=smoke), contextlib.redirect_stdout(io.StringIO()):
                modified = replace(
                    case,
                    files={**case.files, "smoke.py": smoke},
                    smoke_passes_on_base=False,
                )
                self.assertEqual(heldout.check_fixtures([modified]), expected_status)


class TestReplaySuiteCliWiring(unittest.TestCase):
    def _git_env(self) -> dict[str, str]:
        env = os.environ.copy()
        env["GIT_AUTHOR_NAME"] = "Replay CLI Test"
        env["GIT_AUTHOR_EMAIL"] = "replay-cli-test@example.invalid"
        env["GIT_COMMITTER_NAME"] = "Replay CLI Test"
        env["GIT_COMMITTER_EMAIL"] = "replay-cli-test@example.invalid"
        env["GIT_CONFIG_GLOBAL"] = os.devnull
        env["GIT_CONFIG_NOSYSTEM"] = "1"
        env["GIT_TERMINAL_PROMPT"] = "0"
        return env

    def _git(self, repo: Path, *args: str) -> str:
        proc = subprocess.run(
            ["git", "-C", str(repo), *args],
            capture_output=True,
            text=True,
            check=True,
            env=self._git_env(),
        )
        return proc.stdout.strip()

    def _create_replay_manifest(
        self,
        root: Path,
        *,
        frozen: bool = True,
        sentinel: Path | None = None,
    ) -> Path:
        import replay_corpus

        repo = root / "pinned_repo"
        repo.mkdir()
        self._git(repo, "init")
        (repo / "api.py").write_text("def value():\n    return 1\n", encoding="utf-8")
        (repo / "smoke.py").write_text(
            "from api import value\nassert value() == 1\n", encoding="utf-8"
        )
        self._git(repo, "add", ".")
        self._git(repo, "-c", "commit.gpgsign=false", "commit", "-m", "base")
        base_commit = self._git(repo, "rev-parse", "HEAD")

        ext_dir = root / "external_hidden"
        ext_dir.mkdir()
        hidden_file = ext_dir / "check_hidden.py"
        lines = []
        if sentinel is not None:
            lines.extend(
                [
                    "from pathlib import Path",
                    f"Path({str(sentinel)!r}).write_text('ran', encoding='utf-8')",
                ]
            )
        lines.append("from api import value")
        lines.append("assert value() == 2")
        hidden_content = "\n".join(lines) + "\n"
        hidden_file.write_text(hidden_content, encoding="utf-8")
        hidden_sha = hashlib.sha256(hidden_content.encode("utf-8")).hexdigest()

        manifest_dict = {
            "schema_version": "1.0",
            "preregistration": {
                "protocol_version": "1.0",
                "preregistration_id": "cli-wiring-test-v1",
                "registered_at": "2026-11-24T00:00:00Z",
                "frozen": frozen,
                "hypothesis": "Verify replay CLI wiring enforces frozen manifests.",
                "primary_metric": "hidden_pass_rate",
                "secondary_metrics": [],
                "inclusion_criteria": ["Pinned local git checkout."],
                "exclusion_criteria": ["Tasks needing network access."],
                "stopping_rule": "Run all cases once.",
                "leakage_controls": ["Hidden check stored outside repository."],
                "cutoff_date": None,
                "cutoff_direction": "on_or_after",
                "manifest_sha256": None,
            },
            "cases": [
                {
                    "case_id": "mini_case",
                    "task_prompt": "Update value() to return 2.",
                    "explicit_guidance": "Change value() to return 2.",
                    "editable_files": ["api.py"],
                    "source": {
                        "repo_path": str(repo),
                        "base_commit": base_commit,
                        "fix_commit": None,
                        "expected_tree_sha": None,
                        "expected_files_sha256": None,
                        "subdir": "",
                        "include_globs": [],
                        "exclude_globs": [],
                        "max_file_bytes": 65536,
                        "skip_binary": True,
                        "version_label": "0.1.0",
                    },
                    "hidden": {
                        "command": ["{python}", "{hidden_dir}/check_hidden.py"],
                        "files": [
                            {
                                "target_path": "check_hidden.py",
                                "source_path": str(hidden_file),
                                "placement": "hidden_dir",
                                "sha256": hidden_sha,
                            }
                        ],
                        "cwd": None,
                        "env": {},
                        "timeout_seconds": 15.0,
                        "expected_exit_code": 0,
                    },
                    "smoke": {
                        "command": ["{python}", "smoke.py"],
                        "script": None,
                        "timeout_seconds": 15.0,
                    },
                    "preregistration": {
                        "selection_rationale": "Minimal offline replay case.",
                        "source_origin": "local/test#1",
                        "commit_date": None,
                        "expected_difficulty": "easy",
                        "file_scope_category": "single_file",
                        "leakage_checked": True,
                        "preregistered_notes": "",
                    },
                }
            ],
        }
        manifest_obj = replay_corpus.ReplayManifest.from_dict(manifest_dict)
        manifest_dict["preregistration"]["manifest_sha256"] = (
            replay_corpus.compute_manifest_digest(manifest_obj)
        )
        manifest_path = root / "manifest.json"
        manifest_path.write_text(json.dumps(manifest_dict), encoding="utf-8")
        return manifest_path

    def test_parse_replay_suite_and_reject_manifest_with_non_replay_suites(self):
        parser = heldout.build_arg_parser()
        default_args = parser.parse_args([])
        self.assertEqual(default_args.suite, "synthetic")
        self.assertIsNone(default_args.replay_manifest)

        replay_args = parser.parse_args(
            ["--suite", "replay", "--replay-manifest", "/tmp/frozen.json"]
        )
        self.assertEqual(replay_args.suite, "replay")
        self.assertEqual(replay_args.replay_manifest, "/tmp/frozen.json")

        for argv in (
            ["--replay-manifest", "/tmp/frozen.json"],
            ["--suite", "synthetic", "--replay-manifest", "/tmp/frozen.json"],
            ["--suite", "requests", "--replay-manifest", "/tmp/frozen.json"],
        ):
            err_buf = io.StringIO()
            with contextlib.redirect_stderr(err_buf):
                with self.assertRaises(SystemExit) as ctx:
                    heldout.resolve_suite_cases(parser.parse_args(argv), parser)
            self.assertEqual(ctx.exception.code, 2)
            self.assertIn("--replay-manifest", err_buf.getvalue())

            err_buf_main = io.StringIO()
            with contextlib.redirect_stderr(err_buf_main):
                with self.assertRaises(SystemExit) as ctx_main:
                    heldout.main(argv)
            self.assertEqual(ctx_main.exception.code, 2)
            self.assertIn("--replay-manifest", err_buf_main.getvalue())

        for bad_filter in (
            ["--suite", "replay", "--replay-manifest", "/tmp/m.json", "--cases", "duration"],
            ["--suite", "replay", "--replay-manifest", "/tmp/m.json", "--languages", "python"],
        ):
            err_buf = io.StringIO()
            with contextlib.redirect_stderr(err_buf):
                with self.assertRaises(SystemExit) as ctx:
                    heldout.resolve_suite_cases(parser.parse_args(bad_filter), parser)
            self.assertEqual(ctx.exception.code, 2)
            self.assertIn("--suite replay", err_buf.getvalue())

    def test_replay_loading_enforces_require_frozen_without_running_hidden_commands(self):
        parser = heldout.build_arg_parser()
        with tempfile.TemporaryDirectory(prefix="aider-replay-cli-") as tmp:
            root = Path(tmp)
            sentinel = root / "hidden_executed.txt"
            manifest_path = self._create_replay_manifest(root, frozen=True, sentinel=sentinel)

            args = parser.parse_args(
                ["--suite", "replay", "--replay-manifest", str(manifest_path)]
            )
            loaded_cases = heldout.resolve_suite_cases(args, parser)
            self.assertEqual(len(loaded_cases), 1)
            self.assertIsInstance(loaded_cases[0], run.CaseSpec)
            self.assertEqual(loaded_cases[0].name, "mini_case")
            self.assertEqual(loaded_cases[0].editable_file, "api.py")
            self.assertFalse(
                sentinel.exists(),
                "Loading a replay manifest must never execute external hidden commands",
            )

        # Verify exact delegation contract: replay_corpus.cases(path, require_frozen=True)
        fake_case = heldout.CASE_BY_NAME["duration"]
        stub_cases = mock.Mock(return_value=[fake_case])

        class StubFixtureError(ValueError):
            pass

        stub_replay = types.SimpleNamespace(
            cases=stub_cases,
            FixtureValidationError=StubFixtureError,
        )
        with mock.patch.dict(sys.modules, {"replay_corpus": stub_replay}):
            args = parser.parse_args(
                ["--suite", "replay", "--replay-manifest", "/tmp/pinned.json"]
            )
            result = heldout.resolve_suite_cases(args, parser)
        self.assertEqual(result, [fake_case])
        stub_cases.assert_called_once_with("/tmp/pinned.json", require_frozen=True)

    def test_replay_validation_errors_translated_to_parser_error(self):
        parser = heldout.build_arg_parser()
        with tempfile.TemporaryDirectory(prefix="aider-replay-err-") as tmp:
            root = Path(tmp)
            unfrozen_path = self._create_replay_manifest(root, frozen=False)

            err_buf = io.StringIO()
            with contextlib.redirect_stderr(err_buf):
                with self.assertRaises(SystemExit) as ctx:
                    heldout.resolve_suite_cases(
                        parser.parse_args(
                            ["--suite", "replay", "--replay-manifest", str(unfrozen_path)]
                        ),
                        parser,
                    )
            self.assertEqual(ctx.exception.code, 2)
            self.assertIn("manifest_not_frozen", err_buf.getvalue())

            missing_path = root / "does_not_exist.json"
            err_buf = io.StringIO()
            with contextlib.redirect_stderr(err_buf):
                with self.assertRaises(SystemExit) as ctx:
                    heldout.resolve_suite_cases(
                        parser.parse_args(
                            ["--suite", "replay", "--replay-manifest", str(missing_path)]
                        ),
                        parser,
                    )
            self.assertEqual(ctx.exception.code, 2)
            self.assertIn("Replay manifest not found", err_buf.getvalue())

        old_env = os.environ.pop("REPLAY_CORPUS_MANIFEST", None)
        try:
            err_buf = io.StringIO()
            with contextlib.redirect_stderr(err_buf):
                with self.assertRaises(SystemExit) as ctx:
                    heldout.resolve_suite_cases(parser.parse_args(["--suite", "replay"]), parser)
            self.assertEqual(ctx.exception.code, 2)
            self.assertIn("manifest_path is required", err_buf.getvalue())
        finally:
            if old_env is not None:
                os.environ["REPLAY_CORPUS_MANIFEST"] = old_env

    def test_synthetic_and_requests_behavior_preserved_without_eager_replay_import(self):
        parser = heldout.build_arg_parser()
        saved_replay = sys.modules.pop("replay_corpus", None)
        try:
            synth_cases = heldout.resolve_suite_cases(
                parser.parse_args(["--cases", "duration"]), parser
            )
            self.assertEqual([c.name for c in synth_cases], ["duration"])
            self.assertNotIn("replay_corpus", sys.modules)

            fake_req_case = heldout.CASE_BY_NAME["names"]
            stub_requests = types.SimpleNamespace(cases=mock.Mock(return_value=[fake_req_case]))
            with mock.patch.dict(sys.modules, {"requests_cases": stub_requests}):
                req_cases = heldout.resolve_suite_cases(
                    parser.parse_args(["--suite", "requests"]), parser
                )
                self.assertEqual(req_cases, [fake_req_case])
                stub_requests.cases.assert_called_once_with()
                self.assertNotIn("replay_corpus", sys.modules)

                err_buf = io.StringIO()
                with contextlib.redirect_stderr(err_buf):
                    with self.assertRaises(SystemExit) as ctx:
                        heldout.resolve_suite_cases(
                            parser.parse_args(["--suite", "requests", "--cases", "duration"]),
                            parser,
                        )
                self.assertEqual(ctx.exception.code, 2)
                self.assertIn("--suite requests", err_buf.getvalue())
        finally:
            if saved_replay is not None:
                sys.modules["replay_corpus"] = saved_replay


class TestIssue5SuiteAndEconomyReporting(unittest.TestCase):
    def test_issue5_suite_loading_filtering_and_fixture_check(self):
        parser = heldout.build_arg_parser()
        all_cases = heldout.resolve_suite_cases(parser.parse_args(["--suite", "issue5"]), parser)
        names = [c.name for c in all_cases]
        self.assertEqual(
            names,
            [
                "facts_currency",
                "facts_sentinel",
                "facts_stale_control",
                "read_range_large_file",
                "caller_multi_scope",
            ],
        )

        filtered = heldout.resolve_suite_cases(
            parser.parse_args(
                ["--suite", "issue5", "--cases", "facts_currency,caller_multi_scope"]
            ),
            parser,
        )
        self.assertEqual([c.name for c in filtered], ["facts_currency", "caller_multi_scope"])

        for bad_argv in (
            ["--suite", "issue5", "--languages", "python"],
            ["--suite", "issue5", "--replay-manifest", "/tmp/frozen.json"],
        ):
            err_buf = io.StringIO()
            with contextlib.redirect_stderr(err_buf):
                with self.assertRaises(SystemExit) as ctx:
                    heldout.resolve_suite_cases(parser.parse_args(bad_argv), parser)
            self.assertEqual(ctx.exception.code, 2)

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = heldout.check_fixtures(all_cases)
        self.assertEqual(rc, 0)
        self.assertIn("5/5 passed", buf.getvalue())

    def test_seed_repo_facts_jsonl_sqlite_and_mutate_after_seed_staleness(self):
        import issue5_cases
        from aider.project_facts import open_project_fact_store

        by_name = {c.name: c for c in issue5_cases.cases()}

        # 1. Default JSONL store records confirmed fact with deterministic chat_id
        with tempfile.TemporaryDirectory(prefix="aider-seed-jsonl-") as tmp:
            repo = Path(tmp)
            case = by_name["facts_currency"]
            run.write_fixture_files(repo, case.files)
            mutated = run.seed_repo_facts(repo, case.seed_facts)
            self.assertEqual(mutated, [])
            jsonl_path = repo / ".aider.facts.jsonl"
            self.assertTrue(jsonl_path.exists())
            raw_lines = [line for line in jsonl_path.read_text().splitlines() if line.strip()]
            self.assertEqual(len(raw_lines), 1)
            rec = json.loads(raw_lines[0])
            self.assertEqual(rec["verification"], "confirmed")
            self.assertTrue(rec["chat_id"].startswith("chat:"))

            with open_project_fact_store(repo, enabled=True) as store:
                self.assertEqual(store.backend, "jsonl")
                found = store.list_for_paths(["api.py"])
                self.assertEqual(len(found), 1)
                self.assertIn("FREE", found[0].statement)
                self.assertTrue(found[0].chat_id.startswith("chat:"))

        # 2. SQLite FTS5 store via facts_db
        with tempfile.TemporaryDirectory(prefix="aider-seed-sqlite-") as tmp:
            repo = Path(tmp)
            case = by_name["facts_sentinel"]
            run.write_fixture_files(repo, case.files)
            run.seed_repo_facts(repo, case.seed_facts, facts_db=".aider.facts.sqlite3")
            self.assertTrue((repo / ".aider.facts.sqlite3").exists())
            with open_project_fact_store(
                repo, enabled=True, facts_db=".aider.facts.sqlite3"
            ) as store:
                self.assertEqual(store.backend, "sqlite")
                found = store.search("sentinel")
                self.assertEqual(len(found), 1)
                self.assertIn("-99", found[0].statement)
                self.assertTrue(found[0].chat_id.startswith("chat:"))

        # 3. mutate_after_seed invalidates source-hash stale fact in both JSONL and SQLite
        for kwargs in ({}, {"facts_db": ".aider.facts.sqlite3"}):
            with tempfile.TemporaryDirectory(prefix="aider-seed-stale-") as tmp:
                repo = Path(tmp)
                case = by_name["facts_stale_control"]
                run.write_fixture_files(repo, case.files)
                mutated = run.seed_repo_facts(repo, case.seed_facts, **kwargs)
                self.assertEqual(mutated, ["policy.py"])
                self.assertIn("TAX_POLICY_VERSION = 2", (repo / "policy.py").read_text())

                with open_project_fact_store(repo, enabled=True, **kwargs) as store:
                    report = store.revalidate()
                    self.assertEqual(report.stale, 1)
                    self.assertEqual(report.active, 0)
                    self.assertEqual(store.list_for_paths(["policy.py"]), ())

    def test_preset_issue5_economy_defaults_and_overrides(self):
        parser = heldout.build_arg_parser()
        args = parser.parse_args(["--preset", "issue5-economy"])
        self.assertEqual(args.preset, "issue5-economy")
        self.assertEqual(args.suite, "issue5")
        self.assertEqual(args.arms, "passive")
        self.assertEqual(args.specs, "vague")
        self.assertEqual(args.rounds, 1)
        self.assertEqual(args.read_range_modes, "off,on")
        self.assertEqual(args.facts_modes, "off,on")

        grid = heldout.resolve_control_grid(args, parser)
        self.assertEqual(
            grid,
            [
                (None, False, False),
                (None, False, True),
                (None, True, False),
                (None, True, True),
            ],
        )

        # Explicit CLI overrides take precedence, including overriding back to base defaults
        override_args = parser.parse_args(
            [
                "--preset",
                "issue5-economy",
                "--suite",
                "synthetic",
                "--rounds",
                "3",
                "--arms",
                "baseline,passive",
                "--specs",
                "explicit",
                "--read-range-modes",
                "on",
                "--facts",
                "--facts-db",
                ".aider.facts.sqlite3",
            ]
        )
        self.assertEqual(override_args.suite, "synthetic")
        self.assertEqual(override_args.rounds, 3)
        self.assertEqual(override_args.arms, "baseline,passive")
        self.assertEqual(override_args.specs, "explicit")
        self.assertEqual(override_args.read_range_modes, "on")
        self.assertIsNone(override_args.facts_modes)
        self.assertIs(override_args.facts, True)
        self.assertEqual(
            heldout.resolve_control_grid(override_args, parser),
            [(None, True, True)],
        )

    def test_economy_and_efficiency_summary_metrics_and_table(self):
        self.assertIsNone(heldout._percentile([], 50))
        self.assertEqual(heldout._percentile([42.0], 95), 42.0)
        self.assertAlmostEqual(heldout._percentile([10.0, 20.0, 30.0, 40.0], 50), 25.0)
        self.assertAlmostEqual(heldout._percentile([10.0, 20.0, 30.0, 40.0], 95), 38.5)

        off_tokens = [1000, 1200, 1400, 2400]
        on_tokens = [900, 1000, 1100, 1500]
        off_secs = [4.0, 5.0, 6.0, 10.0]
        on_secs = [3.0, 4.0, 5.0, 8.0]
        off_pass = [True, False, False, False]
        on_pass = [True, True, True, False]

        rows = []
        for idx in range(4):
            rows.append(
                {
                    "schema_version": 2,
                    "model": "qwen-test",
                    "round": idx,
                    "spec": "vague",
                    "kind": "facts",
                    "language": "python",
                    "case": "facts_currency",
                    "arm": "passive",
                    "project_facts": False,
                    "facts_backend": "off",
                    "local_callers_enabled": True,
                    "passed": off_pass[idx],
                    "hidden_passed": off_pass[idx],
                    "commit_passed": True,
                    "evidence": True,
                    "tokens": off_tokens[idx],
                    "tokens_measured": True,
                    "editor_tokens": off_tokens[idx],
                    "audit_tokens": 0,
                    "first_editor_prompt_tokens": 450 if idx else None,
                    "prompt_tokens": off_tokens[idx] - 200,
                    "completion_tokens": 200,
                    "editor_calls": 2,
                    "seconds": off_secs[idx],
                    "metadata": {"suite": "issue5", "seed": 20261123},
                }
            )
            rows.append(
                {
                    "schema_version": 2,
                    "model": "qwen-test",
                    "round": idx,
                    "spec": "vague",
                    "kind": "facts",
                    "language": "python",
                    "case": "facts_currency",
                    "arm": "passive",
                    "project_facts": True,
                    "facts_backend": "jsonl",
                    "local_callers_enabled": True,
                    "passed": on_pass[idx],
                    "hidden_passed": on_pass[idx],
                    "commit_passed": True,
                    "evidence": True,
                    "tokens": on_tokens[idx],
                    "tokens_measured": True,
                    "editor_tokens": on_tokens[idx],
                    "audit_tokens": 0,
                    "first_editor_prompt_tokens": 500,
                    "prompt_tokens": on_tokens[idx] - 150,
                    "completion_tokens": 150,
                    "editor_calls": 1,
                    "seconds": on_secs[idx],
                    "metadata": {"suite": "issue5", "seed": 20261123},
                }
            )

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            summary = heldout.summarize(rows)
        output = buf.getvalue()

        self.assertEqual(summary["arms"], ["passive[facts=off]", "passive[facts=on(jsonl)]"])
        self.assertEqual(summary["metadata"]["facts"], [False, True])
        self.assertEqual(summary["metadata"]["facts_backends"], ["jsonl", "off"])

        off_stat = summary["arm_outcomes"]["passive[facts=off]"]
        on_stat = summary["arm_outcomes"]["passive[facts=on(jsonl)]"]

        self.assertAlmostEqual(off_stat["p50_tokens"], 1300.0)
        self.assertAlmostEqual(off_stat["p95_tokens"], 2250.0)
        self.assertAlmostEqual(off_stat["tokens_per_solved"], 6000.0)
        self.assertAlmostEqual(off_stat["p50_seconds"], 5.5)
        self.assertAlmostEqual(off_stat["p95_seconds"], 9.4)
        self.assertAlmostEqual(off_stat["mean_prompt_tokens"], 1300.0)
        self.assertAlmostEqual(off_stat["mean_completion_tokens"], 200.0)
        self.assertAlmostEqual(off_stat["mean_editor_calls"], 2.0)

        self.assertAlmostEqual(on_stat["p50_tokens"], 1050.0)
        self.assertAlmostEqual(on_stat["p95_tokens"], 1440.0)
        self.assertAlmostEqual(on_stat["tokens_per_solved"], 1500.0)
        self.assertAlmostEqual(on_stat["p50_seconds"], 4.5)
        self.assertAlmostEqual(on_stat["p95_seconds"], 7.55)
        self.assertAlmostEqual(on_stat["mean_prompt_tokens"], 975.0)
        self.assertAlmostEqual(on_stat["mean_completion_tokens"], 150.0)
        self.assertAlmostEqual(on_stat["mean_editor_calls"], 1.0)

        # Paired % deltas: tokens (4500 - 6000) / 6000 = -25.0%, seconds (20 - 25) / 25 = -20.0%
        overall = summary["paired_overall"][0]
        self.assertEqual(overall["first_prompt"]["n_pairs"], 3)
        self.assertEqual(overall["first_prompt"]["mean_diff"], 50)
        self.assertEqual(overall["prompt"]["mean_diff"], -325)
        self.assertAlmostEqual(overall["prompt"]["delta_pct"], -25)
        self.assertAlmostEqual(on_stat["prompt_tokens_per_solved"], 1300)
        self.assertAlmostEqual(overall["delta_tokens_pct"], -25.0)
        self.assertAlmostEqual(overall["delta_seconds_pct"], -20.0)
        self.assertAlmostEqual(on_stat["delta_tokens_pct"], -25.0)
        self.assertAlmostEqual(on_stat["delta_seconds_pct"], -20.0)
        self.assertIsNone(off_stat["delta_tokens_pct"])

        self.assertIn("Economy & efficiency:", output)
        self.assertIn("facts=off,on", output)
        self.assertIn("facts_backend=jsonl,off", output)
        self.assertIn("-25.0%", output)
        self.assertIn("-20.0%", output)
        self.assertIn("1500.0", output)

        # Verify tokens_per_solved is None when passed == 0, and backend-only arm labels work
        backend_rows = [
            {
                "round": 0,
                "spec": "vague",
                "kind": "facts",
                "case": "facts_currency",
                "arm": "passive",
                "project_facts": True,
                "facts_backend": "jsonl",
                "passed": False,
                "tokens": 1000,
                "tokens_measured": True,
                "seconds": 2.0,
            },
            {
                "round": 0,
                "spec": "vague",
                "kind": "facts",
                "case": "facts_currency",
                "arm": "passive",
                "project_facts": True,
                "facts_backend": "sqlite",
                "passed": True,
                "tokens": 900,
                "tokens_measured": True,
                "seconds": 1.5,
            },
        ]
        backend_summary = heldout.build_summary(backend_rows)
        self.assertEqual(
            backend_summary["arms"],
            ["passive[facts_backend=jsonl]", "passive[facts_backend=sqlite]"],
        )
        self.assertIsNone(
            backend_summary["arm_outcomes"]["passive[facts_backend=jsonl]"]["tokens_per_solved"]
        )
        self.assertAlmostEqual(
            backend_summary["arm_outcomes"]["passive[facts_backend=sqlite]"]["tokens_per_solved"],
            900.0,
        )

    def test_issue5_trials_launcher_plan_and_optional_thinking_tokens(self):
        launcher = TRIAL_DIR / "issue5_trials.sh"
        with tempfile.TemporaryDirectory(prefix="aider-launcher-test-") as tmp:
            tmp_path = Path(tmp)
            results_dir = tmp_path / "results"
            base_env = os.environ.copy()
            base_env.pop("TRIAL_THINKING_TOKENS", None)
            base_env["TRIAL_PYTHON"] = sys.executable

            # 1. Default --plan fast without TRIAL_THINKING_TOKENS
            proc_default = subprocess.run(
                ["bash", str(launcher), "--plan", "fast", "test-model", str(results_dir)],
                capture_output=True,
                text=True,
                env=base_env,
                check=False,
            )
            self.assertEqual(proc_default.returncode, 0, proc_default.stderr)
            self.assertEqual(
                json.loads(proc_default.stdout),
                {"suite": "issue5", "cases": 5, "attempts": 10},
            )

            # 2. --plan fast with TRIAL_THINKING_TOKENS=4096 succeeds for a thinking-capable model
            budget_env = dict(base_env, TRIAL_THINKING_TOKENS="4096")
            proc_budget = subprocess.run(
                [
                    "bash",
                    str(launcher),
                    "--plan",
                    "fast",
                    "claude-3-7-sonnet-20250219",
                    str(results_dir),
                ],
                capture_output=True,
                text=True,
                env=budget_env,
                check=False,
            )
            self.assertEqual(proc_budget.returncode, 0, proc_budget.stderr)
            self.assertEqual(
                json.loads(proc_budget.stdout),
                {"suite": "issue5", "cases": 5, "attempts": 10},
            )

            # 2b. --plan fast with TRIAL_THINKING_TOKENS=4096 fails fast for lm_studio qwen3.6
            proc_rejected = subprocess.run(
                [
                    "bash",
                    str(launcher),
                    "--plan",
                    "fast",
                    "lm_studio/qwen/qwen3.6-35b-a3b",
                    str(results_dir),
                ],
                capture_output=True,
                text=True,
                env=budget_env,
                check=False,
            )
            self.assertEqual(proc_rejected.returncode, 2)
            self.assertIn("accepts_settings", proc_rejected.stderr)
            self.assertIn("lm_studio", proc_rejected.stderr)
            self.assertIn("max_tokens", proc_rejected.stderr)

            # 3. Verify exact argv forwarding via a lightweight TRIAL_PYTHON shim
            argv_log = tmp_path / "argv.json"
            shim = tmp_path / "python_shim.sh"
            shim.write_text(
                "#!/usr/bin/env bash\n"
                f'exec "{sys.executable}" -c '
                '"import json, pathlib, sys; '
                f"pathlib.Path({str(argv_log)!r}).write_text(json.dumps(sys.argv[1:]))\" "
                '"$@"\n',
                encoding="utf-8",
            )
            shim.chmod(0o755)

            shim_env = dict(base_env, TRIAL_PYTHON=str(shim))
            res_unset = subprocess.run(
                ["bash", str(launcher), "--plan", "fast", "test-model", str(results_dir)],
                capture_output=True,
                text=True,
                env=shim_env,
                check=False,
            )
            self.assertEqual(res_unset.returncode, 0, res_unset.stderr)
            argv_unset = json.loads(argv_log.read_text(encoding="utf-8"))
            self.assertNotIn("--thinking-tokens", argv_unset)

            res_empty = subprocess.run(
                ["bash", str(launcher), "--plan", "fast", "test-model", str(results_dir)],
                capture_output=True,
                text=True,
                env=dict(shim_env, TRIAL_THINKING_TOKENS=""),
                check=False,
            )
            self.assertEqual(res_empty.returncode, 0, res_empty.stderr)
            argv_empty = json.loads(argv_log.read_text(encoding="utf-8"))
            self.assertNotIn("--thinking-tokens", argv_empty)

            res_set = subprocess.run(
                ["bash", str(launcher), "--plan", "fast", "test-model", str(results_dir)],
                capture_output=True,
                text=True,
                env=dict(shim_env, TRIAL_THINKING_TOKENS="4096"),
                check=False,
            )
            self.assertEqual(res_set.returncode, 0, res_set.stderr)
            argv_set = json.loads(argv_log.read_text(encoding="utf-8"))
            idx = argv_set.index("--thinking-tokens")
            self.assertEqual(argv_set[idx + 1], "4096")


class TestHarnessFixesAndRescore(unittest.TestCase):
    def _run_spec_with_fake_aider(
        self,
        *,
        case_spec: run.CaseSpec,
        arm: str = "passive",
        log_content: str = "Trial usage: editor 500\n",
        edit_fn=None,
        exit_code: int = 0,
        expected_model_params: dict | None = None,
        output: Path | None = None,
    ) -> dict:
        real_run = subprocess.run

        def fake_run(cmd, *args, **kwargs):
            if isinstance(cmd, list) and any(
                "runpy.run_module('aider'" in str(part) for part in cmd
            ):
                stdout = kwargs.get("stdout")
                if stdout is not None:
                    stdout.write(log_content)
                if edit_fn is not None:
                    edit_fn(Path(kwargs["cwd"]))
                return subprocess.CompletedProcess(cmd, exit_code)
            return real_run(cmd, *args, **kwargs)

        def invoke(out_dir: Path) -> dict:
            with mock.patch.object(run.subprocess, "run", side_effect=fake_run):
                return run.run_spec(
                    output=out_dir,
                    case_spec=case_spec,
                    arm=arm,
                    round_id=0,
                    map_tokens=512,
                    spec="vague",
                    metadata={"schema_version": 2, "run_id": "harnessfix"},
                    expected_model_params=expected_model_params,
                )

        if output is not None:
            return invoke(output)
        with tempfile.TemporaryDirectory(prefix="aider-harness-fix-") as tmp:
            return invoke(Path(tmp))

    def _multi_target_case(self) -> run.CaseSpec:
        return run.CaseSpec(
            name="multi_target_case",
            files={
                "api.py": "def compute(x):\n    return x\n",
                "helper.py": "def helper_val():\n    return 1\n",
                "extra.py": "EXTRA = 0\n",
                "smoke.py": "from api import compute\nassert compute(1) >= 1\n",
            },
            editable_file="api.py",
            additional_editable=("helper.py",),
            language="python",
            task="Update compute to return x * 2.",
            explicit="compute(3) must return 6.",
            test_cmd=f"{sys.executable} smoke.py",
            hidden_cmd=[sys.executable, "-c", "from api import compute; assert compute(3) == 6"],
            kind="caller",
        )

    def test_p0_multi_target_only_target_modified_non_empty_subset(self):
        # Pure domain helper unit checks
        self.assertTrue(
            run.is_only_target_modified(
                ["api.py", ""],
                [" M api.py"],
                ("api.py", "helper.py"),
            )
        )
        self.assertFalse(run.is_only_target_modified([], [], ("api.py", "helper.py")))
        self.assertFalse(run.is_only_target_modified([""], [], ("api.py", "helper.py")))
        self.assertFalse(
            run.is_only_target_modified(
                ["api.py", "extra.py"],
                [" M api.py", " M extra.py"],
                ("api.py", "helper.py"),
            )
        )
        self.assertFalse(
            run.is_only_target_modified(
                ["api.py"],
                [" M api.py", "?? stray.py"],
                ("api.py", "helper.py"),
            )
        )

        case_spec = self._multi_target_case()

        # (a) Editing 1 of 2 targets cleanly -> only_target_modified=True, applied, passed, strict_accepted
        def edit_one_target(repo: Path):
            (repo / "api.py").write_text("def compute(x):\n    return x * 2\n")

        res_one = self._run_spec_with_fake_aider(case_spec=case_spec, edit_fn=edit_one_target)
        self.assertIs(res_one["only_target_modified"], True)
        self.assertEqual(res_one["commit_outcome"], "applied")
        self.assertIs(res_one["commit_passed"], False)
        self.assertIs(res_one["patch_hidden_passed"], True)
        self.assertIs(res_one["passed"], True)
        self.assertIs(res_one["strict_accepted"], True)
        self.assertIs(res_one["false_approval"], False)

        # (b) Editing 0 targets -> only_target_modified=False, no_change, passed=False
        res_zero = self._run_spec_with_fake_aider(case_spec=case_spec, edit_fn=None)
        self.assertIs(res_zero["only_target_modified"], False)
        self.assertEqual(res_zero["commit_outcome"], "no_change")
        self.assertIs(res_zero["commit_passed"], False)
        self.assertIs(res_zero["passed"], False)

        # (c1) Editing 1 target + 1 out-of-scope tracked file -> False, out_of_scope
        def edit_target_and_tracked(repo: Path):
            edit_one_target(repo)
            (repo / "extra.py").write_text("EXTRA = 1\n")

        res_tracked = self._run_spec_with_fake_aider(
            case_spec=case_spec, edit_fn=edit_target_and_tracked
        )
        self.assertIs(res_tracked["only_target_modified"], False)
        self.assertEqual(res_tracked["commit_outcome"], "out_of_scope")
        self.assertIs(res_tracked["hidden_passed"], True)
        self.assertIs(res_tracked["passed"], False)

        # (c2) Editing 1 target + 1 untracked file -> False, out_of_scope
        def edit_target_and_untracked(repo: Path):
            edit_one_target(repo)
            (repo / "stray.txt").write_text("stray\n")

        res_untracked = self._run_spec_with_fake_aider(
            case_spec=case_spec, edit_fn=edit_target_and_untracked
        )
        self.assertIs(res_untracked["only_target_modified"], False)
        self.assertEqual(res_untracked["commit_outcome"], "out_of_scope")
        self.assertIs(res_untracked["hidden_passed"], True)
        self.assertIs(res_untracked["passed"], False)

    def test_p1_patch_and_scope_captured_before_verification_side_effects(self):
        polluting_case = run.CaseSpec(
            name="polluting_hidden",
            files={
                "api.py": "def compute(x):\n    return x\n",
                "smoke.py": "from api import compute\nassert compute(1) >= 1\n",
            },
            editable_file="api.py",
            language="python",
            task="Update compute to return x * 2.",
            explicit="compute(3) must return 6.",
            test_cmd=f"{sys.executable} smoke.py",
            hidden_cmd=[
                sys.executable,
                "-c",
                (
                    "from pathlib import Path; "
                    "from api import compute; "
                    "Path('hidden_side_effect.tmp').write_text('generated during hidden test'); "
                    "assert compute(3) == 6"
                ),
            ],
            kind="caller",
        )

        def fix_api(repo: Path):
            (repo / "api.py").write_text("def compute(x):\n    return x * 2\n")

        with tempfile.TemporaryDirectory(prefix="aider-p1-order-") as tmp:
            out_dir = Path(tmp)
            res = self._run_spec_with_fake_aider(
                case_spec=polluting_case,
                edit_fn=fix_api,
                output=out_dir,
            )
            attempt_dir = out_dir / "0-vague-polluting_hidden-passive"
            self.assertTrue((attempt_dir / "repo" / "hidden_side_effect.tmp").exists())
            patch_disk = (attempt_dir / "patch.diff").read_text(encoding="utf-8")
            self.assertIn("diff --git a/api.py b/api.py", patch_disk)
            self.assertNotIn("hidden_side_effect.tmp", patch_disk)
            self.assertEqual(res["patch"], patch_disk)
            self.assertIs(res["only_target_modified"], True)
            self.assertEqual(res["commit_outcome"], "applied")
            self.assertIs(res["hidden_passed"], True)
            self.assertIs(res["passed"], True)

    def test_p2_per_row_runtime_parameter_drift_aborts_sweep(self):
        case_spec = heldout.CASE_BY_NAME["duration"]
        expected_params = {
            "dropped_params": [],
            "extra_params": {"max_tokens": 32768},
            "max_tokens": 32768,
            "model": "lm_studio/qwen/qwen3.6-35b-a3b",
            "provider": "lm_studio",
            "reasoning_effort": None,
            "temperature": 0.6,
            "thinking_tokens": None,
        }
        drifted_params = dict(expected_params, temperature=0)

        # 1. Matching params pass cleanly
        ok = self._run_spec_with_fake_aider(
            case_spec=case_spec,
            log_content=(
                f"Trial model params: {json.dumps(expected_params, sort_keys=True)}\n"
                "Trial usage: editor 500\n"
            ),
            expected_model_params=expected_params,
        )
        self.assertEqual(ok["effective_model_params"], expected_params)

        # 2. Drifted temperature raises TrialParameterDriftError
        with self.assertRaises(run.TrialParameterDriftError) as ctx_drift:
            self._run_spec_with_fake_aider(
                case_spec=case_spec,
                log_content=(
                    f"Trial model params: {json.dumps(drifted_params, sort_keys=True)}\n"
                    "Trial usage: editor 500\n"
                ),
                expected_model_params=expected_params,
            )
        self.assertIn("temperature: expected 0.6, actual 0", str(ctx_drift.exception))

        # 3. Non-empty ignored_settings raises TrialParameterDriftError even when params match
        with self.assertRaises(run.TrialParameterDriftError) as ctx_ign:
            self._run_spec_with_fake_aider(
                case_spec=case_spec,
                log_content=(
                    "Warning: lm_studio/qwen/qwen3.6-35b-a3b does not support 'thinking_tokens', ignoring.\n"
                    f"Trial model params: {json.dumps(expected_params, sort_keys=True)}\n"
                    "Trial usage: editor 500\n"
                ),
                expected_model_params=expected_params,
            )
        self.assertIn("thinking_tokens", str(ctx_ign.exception))

        # 4. Non-zero exit without Trial model params or ignored_settings does NOT falsely raise drift
        crashed = self._run_spec_with_fake_aider(
            case_spec=case_spec,
            log_content="Connection reset before model start\n",
            exit_code=1,
            expected_model_params=expected_params,
        )
        self.assertEqual(crashed["exit"], 1)
        self.assertEqual(crashed["commit_outcome"], "error")

        # 5. heldout.main() aborts immediately on TrialParameterDriftError without writing an error row
        with tempfile.TemporaryDirectory(prefix="aider-p2-drift-abort-") as tmp:
            out_path = Path(tmp) / "results.jsonl"
            calls: list[str] = []

            def fake_run_spec(**kwargs):
                calls.append(kwargs["case_spec"].name)
                self.assertEqual(kwargs["expected_model_params"]["temperature"], 0.6)
                raise run.TrialParameterDriftError(
                    "Runtime Aider model parameters drifted from trial metadata: "
                    "temperature: expected 0.6, actual 0"
                )

            with (
                mock.patch.object(
                    heldout.run,
                    "run_subprocess_preflight",
                    return_value={
                        "effective_model_params": expected_params,
                        "config_provenance": None,
                        "ignored_settings": [],
                    },
                ),
                mock.patch.object(heldout.run, "run_spec", side_effect=fake_run_spec),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                with self.assertRaises(run.TrialParameterDriftError):
                    heldout.main(
                        [
                            "--model",
                            "lm_studio/qwen/qwen3.6-35b-a3b",
                            "--cases",
                            "duration,names",
                            "--arms",
                            "baseline",
                            "--specs",
                            "vague",
                            "--rounds",
                            "1",
                            "--seed",
                            "1",
                            "--out",
                            str(out_path),
                        ]
                    )

            self.assertEqual(len(calls), 1)
            self.assertFalse(out_path.exists())

    def test_rescore_flips_false_out_of_scope_and_keeps_real_oos_false(self):
        with tempfile.TemporaryDirectory(prefix="aider-rescore-test-") as tmp:
            root = Path(tmp)
            workdir = root / "aider-heldout-work"
            workdir.mkdir()

            def make_attempt(folder_name: str, mutate_fn) -> tuple[Path, str]:
                attempt_dir = workdir / folder_name
                repo = attempt_dir / "repo"
                repo.mkdir(parents=True)
                run.write_fixture_files(
                    repo,
                    {
                        "src/a.py": "def fn():\n    return 1\n",
                        "src/b.py": "def other():\n    return 2\n",
                        "src/unrelated.py": "X = 0\n",
                    },
                )
                run.init_git_repo(repo)
                mutate_fn(repo)
                diff = subprocess.check_output(["git", "diff", "HEAD"], cwd=repo, text=True)
                return repo, diff

            # Row 0: clean edit to 1 of 2 targets, falsely recorded as out_of_scope / passed=False
            _, diff_clean = make_attempt(
                "0-vague-be-builtin-rr-off-facts-off-multi_case-passive",
                lambda repo: (repo / "src/a.py").write_text("def fn():\n    return 2\n"),
            )
            # Row 1: genuine out-of-scope (edits target + untracked file)
            _, diff_untracked = make_attempt(
                "0-vague-be-builtin-rr-off-facts-off-multi_case-audit",
                lambda repo: (
                    (repo / "src/a.py").write_text("def fn():\n    return 2\n"),
                    (repo / "stray.py").write_text("# stray\n"),
                ),
            )
            # Row 2: patch-only fallback (no preserved repo directory), clean 1-of-2 target diff
            base_row = {
                "schema_version": 2,
                "round": 0,
                "spec": "vague",
                "case": "multi_case",
                "local_callers_backend": "builtin",
                "local_callers_read_range": False,
                "local_callers_enabled": True,
                "project_facts": False,
                "facts_db": None,
                "facts_file": None,
                "exit": 0,
                "trial_error": None,
                "editor_calls": 1,
                "commits_added": 0,
                "smoke_passed": True,
                "hidden_passed": True,
                "audit_passed": None,
                "only_target_modified": False,
                "commit_outcome": "out_of_scope",
                "commit_passed": False,
                "patch_hidden_passed": False,
                "strict_accepted": False,
                "passed": False,
                "false_approval": False,
                "workdir": str(workdir),
                "metadata": {"run_id": "rescore-unit"},
            }
            row_clean = dict(
                base_row,
                arm="passive",
                arm_flags=run.resolve_arm_flags("passive", backend="builtin", read_range=False, facts=False),
                patch=diff_clean,
            )
            row_oos = dict(
                base_row,
                arm="audit",
                arm_flags=run.resolve_arm_flags("audit", backend="builtin", read_range=False, facts=False),
                audit_passed=True,
                false_approval=True,
                patch=diff_untracked,
            )
            row_patch_only = dict(
                base_row,
                arm="baseline",
                local_callers_enabled=False,
                arm_flags=run.resolve_arm_flags("baseline", backend="builtin", read_range=False, facts=False),
                workdir=str(root / "missing-workdir"),
                patch=diff_clean,
            )

            in_jsonl = root / "stage1.jsonl"
            out_jsonl = root / "stage1.rescored.jsonl"
            original_text = "\n".join(json.dumps(r) for r in (row_clean, row_oos, row_patch_only)) + "\n"
            in_jsonl.write_text(original_text, encoding="utf-8")

            manifest = root / "manifest.json"
            manifest.write_text(
                json.dumps(
                    {
                        "cases": [
                            {
                                "case_id": "multi_case",
                                "editable_files": ["src/a.py", "src/b.py"],
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                summary = rescore.main(
                    [str(in_jsonl), "--manifest", str(manifest), "--out", str(out_jsonl)]
                )

            # Input file untouched
            self.assertEqual(in_jsonl.read_text(encoding="utf-8"), original_text)
            self.assertEqual(summary["rescore_source"], {"repo": 2, "patch_only": 1})
            self.assertEqual(summary["changed_count"], 2)

            rescored_rows = heldout.load_results(out_jsonl)
            self.assertEqual(len(rescored_rows), 3)

            # Row 0 flipped cleanly from False/out_of_scope -> True/applied
            r0 = rescored_rows[0]
            self.assertIs(r0["only_target_modified"], True)
            self.assertEqual(r0["commit_outcome"], "applied")
            self.assertIs(r0["commit_passed"], False)
            self.assertIs(r0["patch_hidden_passed"], True)
            self.assertIs(r0["strict_accepted"], True)
            self.assertIs(r0["passed"], True)
            self.assertEqual(r0["metadata"]["rescore_source"], "repo")

            # Row 1 stayed False/out_of_scope because untracked stray.py exists in repo/
            r1 = rescored_rows[1]
            self.assertIs(r1["only_target_modified"], False)
            self.assertEqual(r1["commit_outcome"], "out_of_scope")
            self.assertIs(r1["passed"], False)
            self.assertIs(r1["false_approval"], True)
            self.assertEqual(r1["metadata"]["rescore_source"], "repo")

            # Row 2 used patch_only fallback and flipped cleanly
            r2 = rescored_rows[2]
            self.assertIs(r2["only_target_modified"], True)
            self.assertEqual(r2["commit_outcome"], "applied")
            self.assertIs(r2["passed"], True)
            self.assertEqual(r2["metadata"]["rescore_source"], "patch_only")

            # In-place mutation is rejected
            with self.assertRaises(ValueError):
                rescore.rescore_jsonl(in_jsonl, in_jsonl, {"multi_case": ("src/a.py", "src/b.py")})


class TestProposalTraceAndIntegrity(unittest.TestCase):
    def test_first_proposal_fails_later_passes_distinguishes_accepted_at_1(self):
        diff1 = "diff --git a/api.py b/api.py\n-    return int(text)\n+    return 0\n"
        diff2 = (
            "diff --git a/api.py b/api.py\n"
            "-    return int(text)\n"
            "+    return int(text[:-1]) * 60 if text.endswith('m') else int(text)\n"
        )
        p1 = {
            "editor_call_ordinal": 1,
            "outcome": "applied",
            "candidate_diff": diff1,
            "changed_paths": ["api.py"],
            "audit_verdict": "FAIL",
        }
        p2 = {
            "editor_call_ordinal": 2,
            "outcome": "applied",
            "candidate_diff": diff2,
            "changed_paths": ["api.py"],
            "audit_verdict": "PASS",
        }
        log_text = (
            "Trial usage: editor 400\n"
            f"Trial proposal: {json.dumps(p1)}\n"
            "Trial usage: editor 450\n"
            f"Trial proposal: {json.dumps(p2)}\n"
        )
        trace = run.parse_proposal_trace(
            log_text,
            final_diff=diff2,
            final_changed_paths=["api.py"],
            audit_verdicts=["FAIL", "PASS"],
            exit_code=0,
            editor_calls=2,
            audit_required=True,
        )
        self.assertEqual(len(trace), 2)
        self.assertEqual([e["proposal_ordinal"] for e in trace], [1, 2])
        self.assertEqual([e["editor_call_ordinal"] for e in trace], [1, 2])
        self.assertEqual(trace[0]["candidate_sha256"], run.compute_candidate_sha256(diff1))
        self.assertEqual(trace[1]["candidate_sha256"], run.compute_candidate_sha256(diff2))

        seen_hashes: list[str | None] = []

        def fake_checks(snapshot: dict) -> dict:
            # Candidate identity must already be captured before verification runs
            seen_hashes.append(snapshot["candidate_sha256"])
            if snapshot["proposal_ordinal"] == 1:
                return {"smoke_passed": True, "hidden_passed": False}
            return {"smoke_passed": True, "hidden_passed": True}

        scored = run.score_proposal_trace(
            trace,
            targets=("api.py",),
            audit_required=True,
            check_runner=fake_checks,
        )
        self.assertEqual(
            seen_hashes,
            [run.compute_candidate_sha256(diff1), run.compute_candidate_sha256(diff2)],
        )
        self.assertEqual(scored["proposal_count"], 2)
        self.assertIs(scored["accepted_at_1"], False)
        self.assertIs(scored["final_accepted"], True)
        self.assertIs(scored["proposal_trace"][0]["accepted"], False)
        self.assertIs(scored["proposal_trace"][1]["accepted"], True)

    def test_oracle_response_hook_precedes_first_proposal(self):
        diff1 = "diff --git a/api.py b/api.py\n-    return int(text)\n+    return int(text) * 2\n"
        hook_turn = {
            "editor_call_ordinal": 1,
            "is_proposal": False,
            "outcome": "no_apply",
            "candidate_diff": "",
            "changed_paths": [],
        }
        p1 = {
            "editor_call_ordinal": 2,
            "outcome": "applied",
            "candidate_diff": diff1,
            "changed_paths": ["api.py"],
            "audit_verdict": "PASS",
        }
        log_text = (
            "Trial usage: editor 300\n"
            f"Trial proposal: {json.dumps(hook_turn)}\n"
            "Trial usage: editor 420\n"
            f"Trial proposal: {json.dumps(p1)}\n"
        )
        trace = run.parse_proposal_trace(log_text, exit_code=0, editor_calls=2, audit_required=True)
        self.assertEqual(len(trace), 2)
        self.assertIsNone(trace[0]["proposal_ordinal"])
        self.assertEqual(trace[0]["editor_call_ordinal"], 1)
        self.assertEqual(trace[1]["proposal_ordinal"], 1)
        self.assertEqual(trace[1]["editor_call_ordinal"], 2)

        scored = run.score_proposal_trace(
            trace,
            targets=("api.py",),
            audit_required=True,
            check_runner=lambda snap: {"smoke_passed": True, "hidden_passed": True},
        )
        self.assertEqual(scored["proposal_count"], 1)
        self.assertIs(scored["accepted_at_1"], True)
        self.assertIs(scored["final_accepted"], True)

    def test_audit_abstains_blocks_strict_acceptance_when_required(self):
        diff1 = "diff --git a/api.py b/api.py\n-    return 1\n+    return 2\n"
        p1 = {
            "editor_call_ordinal": 1,
            "outcome": "applied",
            "candidate_diff": diff1,
            "changed_paths": ["api.py"],
            "audit_verdict": "UNKNOWN",
        }
        trace = run.parse_proposal_trace(
            f"Trial proposal: {json.dumps(p1)}\n",
            final_diff=diff1,
            final_changed_paths=["api.py"],
            audit_verdicts=["UNKNOWN"],
            exit_code=0,
            editor_calls=1,
            audit_required=True,
        )
        self.assertEqual(trace[0]["audit_decision"], "abstain")
        scored_req = run.score_proposal_trace(
            trace,
            targets=("api.py",),
            audit_required=True,
            check_runner=lambda snap: {"smoke_passed": True, "hidden_passed": True},
        )
        self.assertIs(scored_req["proposal_trace_measured"], True)
        self.assertIs(scored_req["accepted_at_1"], False)
        self.assertIs(scored_req["accepted_at_2"], False)
        self.assertIs(scored_req["accepted_at_3"], False)
        self.assertIs(scored_req["final_accepted"], False)

        scored_opt = run.score_proposal_trace(
            trace,
            targets=("api.py",),
            audit_required=False,
            check_runner=lambda snap: {"smoke_passed": True, "hidden_passed": True},
        )
        self.assertIs(scored_opt["proposal_trace_measured"], True)
        self.assertIs(scored_opt["accepted_at_1"], True)
        self.assertIs(scored_opt["accepted_at_2"], True)
        self.assertIs(scored_opt["accepted_at_3"], True)

    def test_editor_timeout_and_no_patch_outcomes(self):
        timeout_trace = run.parse_proposal_trace(
            "", final_diff="", exit_code=124, editor_calls=0, audit_required=False
        )
        scored_to = run.score_proposal_trace(timeout_trace, targets=("api.py",))
        self.assertEqual(scored_to["proposal_count"], 0)
        self.assertEqual(scored_to["proposal_trace"][0]["outcome"], "timeout")
        self.assertIsNone(scored_to["proposal_trace"][0]["candidate_sha256"])
        self.assertIs(scored_to["accepted_at_1"], False)
        self.assertIs(scored_to["accepted_at_2"], False)
        self.assertIs(scored_to["accepted_at_3"], False)
        self.assertIs(scored_to["final_accepted"], False)

        no_patch_trace = run.parse_proposal_trace(
            "", final_diff="", exit_code=0, editor_calls=1, audit_required=False
        )
        scored_np = run.score_proposal_trace(no_patch_trace, targets=("api.py",))
        self.assertEqual(scored_np["proposal_count"], 0)
        self.assertEqual(scored_np["proposal_trace"][0]["outcome"], "no_apply")
        self.assertIs(scored_np["accepted_at_1"], False)
        self.assertIs(scored_np["accepted_at_2"], False)
        self.assertIs(scored_np["accepted_at_3"], False)
        self.assertIs(scored_np["final_accepted"], False)

    def test_checkpoint_kill_and_clean_resume_with_integrity_verification(self):
        with tempfile.TemporaryDirectory(prefix="aider-kill-resume-") as tmp:
            out = Path(tmp) / "results.jsonl"
            meta = {
                "schema_version": run.SCHEMA_VERSION,
                "run_id": "resume123",
                "arms": ["baseline", "passive"],
                "effective_model_params": {"temperature": 0.6, "max_tokens": 32768},
            }
            sig = "deadbeef" * 8
            saved, rows0 = heldout.checkpoint.open_run(out, meta, sig, 2)
            self.assertEqual(rows0, [])

            row0 = {
                "case": "duration",
                "spec": "vague",
                "round": 0,
                "arm": "baseline",
                "attempt_ordinal": 0,
                "checkpoint_job": 0,
                "effective_model_params": {"temperature": 0.6, "max_tokens": 32768},
                "ignored_settings": [],
                "metadata": {"run_id": "resume123"},
            }
            heldout.checkpoint.append(out, row0)
            # Simulate abrupt kill mid-write leaving a truncated trailing line
            with out.open("ab") as stream:
                stream.write(b'{"case": "duration", "arm": "pass')

            saved_resumed, rows_resumed = heldout.checkpoint.open_run(out, meta, sig, 2)
            self.assertEqual(len(rows_resumed), 1)
            self.assertEqual(rows_resumed[0]["checkpoint_job"], 0)

            row1 = {
                "case": "duration",
                "spec": "vague",
                "round": 0,
                "arm": "passive",
                "attempt_ordinal": 1,
                "checkpoint_job": 1,
                "effective_model_params": {"temperature": 0.6, "max_tokens": 32768},
                "ignored_settings": [],
                "metadata": {"run_id": "resume123"},
            }
            heldout.checkpoint.append(out, row1)
            final_rows = heldout.load_results(out)
            report = heldout.verify_run_integrity(
                final_rows,
                metadata=saved_resumed,
                expected_arms=["baseline", "passive"],
                expected_cases=["duration"],
                expected_specs=["vague"],
                expected_rounds=1,
            )
            self.assertTrue(report["ok"], report["issues"])
            self.assertEqual(report["complete_pairs"], 1)
            self.assertEqual(report["duplicate_rows"], [])
            self.assertEqual(report["checkpoint_signature"], sig)

            # Duplicate row and missing arm detection
            bad_report = heldout.verify_run_integrity(
                [row0, row0],
                metadata=saved_resumed,
                expected_arms=["baseline", "passive"],
            )
            self.assertFalse(bad_report["ok"])
            self.assertEqual(len(bad_report["duplicate_rows"]), 1)
            self.assertEqual(len(bad_report["incomplete_pairs"]), 1)
            self.assertTrue(bad_report["ordinal_issues"])

    def test_rescore_historical_schema_does_not_fabricate_unrecorded_metrics(self):
        hist_row = {
            "schema_version": 2,
            "case": "duration",
            "arm": "passive",
            "arm_flags": run.resolve_arm_flags("passive"),
            "local_callers_enabled": True,
            "exit": 0,
            "editor_calls": 1,
            "commits_added": 0,
            "smoke_passed": True,
            "hidden_passed": True,
            "patch": "diff --git a/api.py b/api.py\n-a\n+b\n",
            "metadata": {"run_id": "hist"},
        }
        rescored, source, _ = rescore.rescore_row(hist_row, ("api.py",))
        self.assertEqual(source, "patch_only")
        self.assertTrue(rescored["metadata"]["historical_schema"])
        self.assertIn("accepted_at_1", rescored["metadata"]["unrecorded_metrics"])
        self.assertIs(rescored["proposal_trace_measured"], False)
        self.assertIsNone(rescored["accepted_at_1"])
        self.assertIsNone(rescored["accepted_at_2"])
        self.assertIsNone(rescored["accepted_at_3"])
        self.assertIs(rescored["final_accepted"], True)

    def test_oracle_preflight_helper_with_fakes(self):
        seen_cmds: list[list[str]] = []

        def fake_ok(cmd, **kwargs):
            seen_cmds.append(list(cmd))
            return subprocess.CompletedProcess(
                cmd, 0, stdout="Oracle: required foundations loaded\n", stderr=""
            )

        res = run.run_oracle_preflight("lm_studio/qwen/qwen3.6-35b-a3b", runner=fake_ok)
        self.assertTrue(res["ok"])
        self.assertTrue(res["oracle_loaded"])
        self.assertIn("--oracle", seen_cmds[0])
        self.assertNotIn("--no-oracle", seen_cmds[0])

        def fake_missing(cmd, **kwargs):
            return subprocess.CompletedProcess(cmd, 0, stdout="Oracle disabled\n", stderr="")

        with self.assertRaises(RuntimeError) as ctx:
            run.run_oracle_preflight("lm_studio/qwen/qwen3.6-35b-a3b", runner=fake_missing)
        self.assertIn("did not load required foundations", str(ctx.exception))

        def fake_timeout(cmd, **kwargs):
            raise subprocess.TimeoutExpired(cmd, 1)

        with self.assertRaises(RuntimeError) as ctx_to:
            run.run_oracle_preflight(
                "lm_studio/qwen/qwen3.6-35b-a3b", timeout=1, runner=fake_timeout
            )
        self.assertIn("timed out", str(ctx_to.exception))

    def test_r011_verify_proposal_snapshot_isolates_mutating_smoke_from_hidden(self):
        case_spec = run.py_case(
            name="r011_mutating_smoke",
            files={
                "api.py": "value = 1\n",
                "smoke.py": (
                    "from pathlib import Path\n"
                    "import api\n"
                    "if api.value == 2:\n"
                    "    Path('api.py').write_text('value = 3\\n', encoding='utf-8')\n"
                ),
            },
            task="Update value in api.py.",
            hidden="import api\nassert api.value == 3\n",
            explicit="Set value to 3.",
        )
        with tempfile.TemporaryDirectory(prefix="aider-r011-unit-") as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            run.write_fixture_files(repo, case_spec.files)
            run.init_git_repo(repo)
            base_rev = subprocess.check_output(
                ["git", "rev-parse", "HEAD"], cwd=repo, text=True
            ).strip()
            (repo / "api.py").write_text("value = 2\n", encoding="utf-8")
            diff_value_2 = subprocess.check_output(
                ["git", "diff", base_rev], cwd=repo, text=True
            )

            result = run.verify_proposal_snapshot(repo, base_rev, diff_value_2, case_spec)

            self.assertIs(result["smoke_passed"], True)
            self.assertEqual(result["smoke_outcome"], "pass")
            self.assertIs(result["hidden_passed"], False)
            self.assertEqual(result["hidden_outcome"], "fail")
            self.assertIs(result["verified"], False)
            # Source repo stays untouched at value = 2
            self.assertEqual((repo / "api.py").read_text(encoding="utf-8"), "value = 2\n")

    def test_r009_strict_audit_binding_and_trace_field_preservation(self):
        diff2 = "diff --git a/api.py b/api.py\n-    return 1\n+    return 2\n"
        diff3 = "diff --git a/api.py b/api.py\n-    return 1\n+    return 3\n"
        sha2 = run.compute_candidate_sha256(diff2)
        sha3 = run.compute_candidate_sha256(diff3)
        audit_input_sha = "a" * 64
        base_rev = "1" * 40
        audit_flags = run.resolve_arm_flags("audit")

        # 1. Mutation during audit (2 -> 3): PASS verdict with unstable/unauthorized binding
        drifted_raw = {
            "editor_call_ordinal": 1,
            "outcome": "applied",
            "base_rev": base_rev,
            "candidate_diff": diff2,
            "candidate_sha256": sha2,
            "changed_paths": ["api.py"],
            "audit_verdict": "PASS",
            "audit_input_sha256": audit_input_sha,
            "audited_candidate_sha256": sha2,
            "post_audit_candidate_sha256": sha3,
            "audit_candidate_stable": False,
            "audit_authorized": False,
        }
        parsed = run.parse_proposal_trace(
            "", trace_entries=[drifted_raw], audit_required=True
        )
        self.assertEqual(parsed[0]["base_rev"], base_rev)
        self.assertEqual(parsed[0]["audit_input_sha256"], audit_input_sha)
        self.assertEqual(parsed[0]["audited_candidate_sha256"], sha2)
        self.assertEqual(parsed[0]["post_audit_candidate_sha256"], sha3)
        self.assertIs(parsed[0]["audit_candidate_stable"], False)
        self.assertIs(parsed[0]["audit_authorized"], False)

        # Even if smoke+hidden pass on BOTH p1 and final worktree, strict acceptance is blocked
        scored_drifted = run.score_proposal_trace(
            parsed,
            targets=("api.py",),
            audit_required=True,
            require_audit_binding=True,
            check_runner=lambda snap: {"smoke_passed": True, "hidden_passed": True},
        )
        p1 = scored_drifted["proposal_trace"][0]
        self.assertEqual(p1["base_rev"], base_rev)
        self.assertIs(p1["accepted"], False)
        self.assertIs(scored_drifted["accepted_at_1"], False)
        self.assertIs(scored_drifted["final_accepted"], False)

        abv_drifted = run.compute_attempt_audit_binding_verified(
            audit_ran=True,
            audit_passed=True,
            final_candidate_sha256=sha3,
            proposal_trace_measured=True,
            proposal_trace=scored_drifted["proposal_trace"],
            require_binding_fields=True,
        )
        self.assertIs(abv_drifted, False)
        outcomes_drifted = run.score_attempt_outcomes(
            exit_code=0,
            missing_completion=False,
            changed_status_lines=[" M api.py"],
            changed_paths=["api.py"],
            targets=("api.py",),
            gitdiff=diff3,
            commits_added=0,
            smoke_passed=True,
            hidden_passed=True,
            local_callers_enabled=True,
            arm_flags=audit_flags,
            audit_passed=True,
            audit_binding_verified=abv_drifted,
        )
        self.assertIs(outcomes_drifted["passed"], True)
        self.assertIs(outcomes_drifted["strict_accepted"], False)

        # 2. Clean stable binding matching final worktree sha2 -> strict_accepted=True
        clean_raw = dict(
            drifted_raw,
            post_audit_candidate_sha256=sha2,
            audit_candidate_stable=True,
            audit_authorized=True,
        )
        scored_clean = run.score_proposal_trace(
            run.parse_proposal_trace("", trace_entries=[clean_raw], audit_required=True),
            targets=("api.py",),
            audit_required=True,
            require_audit_binding=True,
            check_runner=lambda snap: {"smoke_passed": True, "hidden_passed": True},
        )
        self.assertIs(scored_clean["proposal_trace"][0]["accepted"], True)
        self.assertIs(scored_clean["accepted_at_1"], True)
        abv_clean = run.compute_attempt_audit_binding_verified(
            audit_ran=True,
            audit_passed=True,
            final_candidate_sha256=sha2,
            proposal_trace_measured=True,
            proposal_trace=scored_clean["proposal_trace"],
            require_binding_fields=True,
        )
        self.assertIs(abv_clean, True)
        # Post-audit worktree drift (sha2 -> sha3) still fails final binding check
        abv_post_drift = run.compute_attempt_audit_binding_verified(
            audit_ran=True,
            audit_passed=True,
            final_candidate_sha256=sha3,
            proposal_trace_measured=True,
            proposal_trace=scored_clean["proposal_trace"],
            require_binding_fields=True,
        )
        self.assertIs(abv_post_drift, False)

        # 3. Missing binding fields in traced strict run -> rejected; audit not run -> None
        legacy_raw = {
            "editor_call_ordinal": 1,
            "outcome": "applied",
            "candidate_diff": diff2,
            "changed_paths": ["api.py"],
            "audit_verdict": "PASS",
        }
        scored_missing = run.score_proposal_trace(
            run.parse_proposal_trace("", trace_entries=[legacy_raw], audit_required=True),
            targets=("api.py",),
            audit_required=True,
            require_audit_binding=True,
            check_runner=lambda snap: {"smoke_passed": True, "hidden_passed": True},
        )
        self.assertIs(scored_missing["accepted_at_1"], False)
        self.assertIs(
            run.compute_attempt_audit_binding_verified(
                audit_ran=True,
                audit_passed=True,
                final_candidate_sha256=sha2,
                proposal_trace_measured=True,
                proposal_trace=scored_missing["proposal_trace"],
                require_binding_fields=True,
            ),
            False,
        )
        self.assertIsNone(
            run.compute_attempt_audit_binding_verified(
                audit_ran=False,
                audit_passed=None,
                final_candidate_sha256=sha2,
                proposal_trace_measured=True,
                proposal_trace=scored_missing["proposal_trace"],
                require_binding_fields=True,
            )
        )

        # 4. Offline rescore honors failed audit binding in measured proposal_trace
        rescored_row, _, _ = rescore.rescore_row(
            {
                "schema_version": run.SCHEMA_VERSION,
                "case": "audit_mutates_2_to_3",
                "arm": "audit",
                "arm_flags": audit_flags,
                "local_callers_enabled": True,
                "exit": 0,
                "editor_calls": 1,
                "commits_added": 0,
                "smoke_passed": True,
                "hidden_passed": True,
                "audit_ran": True,
                "audit_verdicts": ["PASS"],
                "audit_outcome": "pass",
                "audit_passed": True,
                "patch": diff3,
                "candidate_sha256": sha3,
                "proposal_trace_version": run.PROPOSAL_TRACE_SCHEMA_VERSION,
                "proposal_trace_measured": True,
                "proposal_trace": [
                    dict(p1, smoke_passed=True, hidden_passed=True)
                ],
                "metadata": {"run_id": "r009-rescore"},
            },
            ("api.py",),
        )
        self.assertIs(rescored_row["audit_binding_verified"], False)
        self.assertIs(rescored_row["strict_accepted"], False)
        self.assertIs(rescored_row["final_accepted"], False)
        self.assertIs(rescored_row["accepted_at_1"], False)

    def test_shared_oracle_off_flag_cli_and_run_spec(self):
        parser = heldout.build_arg_parser()
        ns_default = parser.parse_args([])
        self.assertIs(ns_default.oracle, True)
        ns_off = parser.parse_args(["--no-oracle"])
        self.assertIs(ns_off.oracle, False)

        err_buf = io.StringIO()
        with contextlib.redirect_stderr(err_buf):
            with self.assertRaises(SystemExit) as ctx:
                heldout.main(["--no-oracle", "--oracle-preflight", "--plan"])
        self.assertEqual(ctx.exception.code, 2)
        self.assertIn("--oracle-preflight cannot be combined with --no-oracle", err_buf.getvalue())

        seen_cmds: list[list[str]] = []
        real_run = subprocess.run

        def fake_aider(cmd, *args, **kwargs):
            if isinstance(cmd, list) and any(
                "runpy.run_module('aider'" in str(part) for part in cmd
            ):
                seen_cmds.append(list(cmd))
                stdout = kwargs.get("stdout")
                if stdout is not None:
                    stdout.write("Trial usage: editor prompt=100 completion=20 total=120\n")
                return subprocess.CompletedProcess(cmd, 0)
            return real_run(cmd, *args, **kwargs)

        with tempfile.TemporaryDirectory(prefix="aider-no-oracle-") as tmp:
            with mock.patch.object(run.subprocess, "run", side_effect=fake_aider):
                res = run.run_spec(
                    output=Path(tmp),
                    case_spec=heldout.CASE_BY_NAME["duration"],
                    arm="baseline",
                    round_id=0,
                    map_tokens=0,
                    spec="vague",
                    oracle=False,
                    metadata={"schema_version": run.SCHEMA_VERSION, "run_id": "no-oracle"},
                )
        self.assertEqual(len(seen_cmds), 1)
        self.assertIn("--no-oracle", seen_cmds[0])
        self.assertNotIn("--oracle", seen_cmds[0])
        self.assertIs(res["oracle_enabled"], False)
        self.assertIs(res["oracle"], False)
        self.assertIsNone(res["audit_binding_verified"])


_FAKE_SUBPROCESS_SITECUSTOMIZE = """
import json
import os
from types import SimpleNamespace

scenario_file = os.environ.get("AIDER_TEST_SCENARIO_FILE")
if scenario_file and os.path.isfile(scenario_file):
    with open(scenario_file, "r", encoding="utf-8") as _fh:
        _scenario = json.load(_fh)
    _editor_replies = list(_scenario.get("editor_replies") or [])
    _audit_replies = list(_scenario.get("audit_replies") or [])
    _audit_mutations = list(_scenario.get("audit_mutations") or [])

    import httpx

    _orig_stream = httpx.Client.stream

    class _FakeResponse:
        def __init__(self, payload, status_code=200):
            self.status_code = status_code
            self._raw = json.dumps(payload).encode("utf-8")

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def iter_bytes(self, chunk_size=8192):
            yield self._raw

    def _fake_stream(self, method, url, *args, **kwargs):
        url_str = str(url)
        if "127.0.0.1:8742/sources" in url_str:
            return _FakeResponse(
                {
                    "sources": [
                        {"source": "/data/clean-architecture/ch1.txt"},
                        {"source": "/data/think-python/ch1.txt"},
                    ]
                }
            )
        if "127.0.0.1:8742/query" in url_str:
            req_json = kwargs.get("json") or {}
            src = req_json.get("source") or "think-python"
            return _FakeResponse(
                {
                    "results": [
                        {
                            "id": f"fake-{src}-1",
                            "text": f"Reference guidance from {src}.",
                            "title": f"{src} handbook",
                            "source": f"/data/{src}/ch1.txt",
                            "source_uri": f"file:///data/{src}/ch1.txt",
                            "citation": f"{src} p.1",
                            "page": 1,
                            "line_start": None,
                            "line_end": None,
                        }
                    ]
                }
            )
        return _orig_stream(self, method, url, *args, **kwargs)

    httpx.Client.stream = _fake_stream

    import litellm

    def _is_audit_call(messages):
        for msg in messages or []:
            content = str(msg.get("content") or "")
            if "VERDICT:" in content and "caller" in content.lower():
                return True
        return False

    def _fake_completion(*args, **kwargs):
        messages = kwargs.get("messages") or []
        if _is_audit_call(messages) and _audit_replies:
            if _audit_mutations:
                mutation = _audit_mutations.pop(0)
                if isinstance(mutation, dict) and mutation.get("path"):
                    with open(mutation["path"], "w", encoding="utf-8") as _mf:
                        _mf.write(str(mutation.get("content", "")))
            reply = _audit_replies.pop(0)
        elif _editor_replies:
            reply = _editor_replies.pop(0)
        else:
            reply = "No further edits."
        model = kwargs.get("model") or "gpt-4o-mini"
        return SimpleNamespace(
            id="fake-cmpl",
            model=model,
            choices=[
                SimpleNamespace(
                    index=0,
                    finish_reason="stop",
                    message=SimpleNamespace(
                        role="assistant",
                        content=reply,
                        tool_calls=None,
                        function_call=None,
                    ),
                )
            ],
            usage=SimpleNamespace(
                prompt_tokens=120,
                completion_tokens=40,
                total_tokens=160,
            ),
            _hidden_params={},
        )

    litellm.completion = _fake_completion
"""


class TestEndToEndFirstProposalScoring(unittest.TestCase):
    """End-to-end deterministic regressions through real run_spec() and real Aider subprocess."""

    def _run_real_spec_with_scripted_model(
        self,
        *,
        case_spec: run.CaseSpec,
        arm: str,
        editor_replies: list[str],
        audit_replies: list[str] | None = None,
        audit_mutations: list[dict[str, str]] | None = None,
    ) -> dict:
        with tempfile.TemporaryDirectory(prefix="aider-e2e-proposal-") as tmp:
            root = Path(tmp)
            shim_dir = root / "shim"
            shim_dir.mkdir()
            (shim_dir / "sitecustomize.py").write_text(
                _FAKE_SUBPROCESS_SITECUSTOMIZE, encoding="utf-8"
            )
            scenario_path = root / "scenario.json"
            scenario_path.write_text(
                json.dumps(
                    {
                        "editor_replies": editor_replies,
                        "audit_replies": audit_replies or [],
                        "audit_mutations": audit_mutations or [],
                    }
                ),
                encoding="utf-8",
            )
            output = root / "out"
            output.mkdir()

            orig_build_env = run._build_trial_env

            def build_shimmed_env(pythonhashseed: str = run.DEFAULT_PYTHONHASHSEED) -> dict[str, str]:
                env = orig_build_env(pythonhashseed=pythonhashseed)
                env["PYTHONPATH"] = f"{shim_dir}{os.pathsep}{env['PYTHONPATH']}"
                env["AIDER_TEST_SCENARIO_FILE"] = str(scenario_path)
                env["OPENAI_API_KEY"] = "sk-test-deterministic"
                return env

            with mock.patch.object(run, "_build_trial_env", side_effect=build_shimmed_env):
                return run.run_spec(
                    output=output,
                    case_spec=case_spec,
                    arm=arm,
                    round_id=0,
                    map_tokens=0,
                    spec="vague",
                    model="gpt-4o-mini",
                    metadata={"schema_version": run.SCHEMA_VERSION, "run_id": "e2e-det"},
                )

    def test_regression_a_first_patch_fails_second_passes_end_to_end(self):
        case_spec = heldout.CASE_BY_NAME["duration"]
        turn1_bad = (
            "api.py\n"
            "```python\n"
            "<<<<<<< SEARCH\n"
            "def parse_duration(text):\n"
            "    return int(text)\n"
            "=======\n"
            "def parse_duration(text):\n"
            "    return 0\n"
            ">>>>>>> REPLACE\n"
            "```\n"
        )
        turn2_good = (
            "api.py\n"
            "```python\n"
            "<<<<<<< SEARCH\n"
            "def parse_duration(text):\n"
            "    return 0\n"
            "=======\n"
            "def parse_duration(text):\n"
            "    if text.endswith('m'):\n"
            "        return int(text[:-1]) * 60\n"
            "    return int(text)\n"
            ">>>>>>> REPLACE\n"
            "```\n"
        )

        res = self._run_real_spec_with_scripted_model(
            case_spec=case_spec,
            arm="baseline",
            editor_replies=[turn1_bad, turn2_good],
        )
        self.assertEqual(res["exit"], 0)
        self.assertIs(res["proposal_trace_measured"], True)
        self.assertEqual(res["proposal_count"], 2)
        self.assertEqual(len(res["proposal_trace"]), 2)
        p1, p2 = res["proposal_trace"]
        self.assertEqual(p1["proposal_ordinal"], 1)
        self.assertEqual(p1["editor_call_ordinal"], 1)
        self.assertIs(p1["smoke_passed"], False)
        self.assertIs(p1["hidden_passed"], False)
        self.assertIs(p1["accepted"], False)
        self.assertEqual(p2["proposal_ordinal"], 2)
        self.assertEqual(p2["editor_call_ordinal"], 2)
        self.assertIs(p2["smoke_passed"], True)
        self.assertIs(p2["hidden_passed"], True)
        self.assertIs(p2["accepted"], True)
        self.assertNotEqual(p1["candidate_sha256"], p2["candidate_sha256"])
        self.assertIs(res["accepted_at_1"], False)
        self.assertIs(res["accepted_at_2"], True)
        self.assertIs(res["accepted_at_3"], True)
        self.assertIs(res["final_accepted"], True)

    def test_regression_a_audit_fail_reflection_scores_each_snapshot_end_to_end(self):
        case_spec = heldout.CASE_BY_NAME["duration"]
        turn1_passes_smoke_fails_hidden = (
            "api.py\n"
            "```python\n"
            "<<<<<<< SEARCH\n"
            "def parse_duration(text):\n"
            "    return int(text)\n"
            "=======\n"
            "def parse_duration(text):\n"
            "    if text.endswith('m'):\n"
            "        return int(text[:-1])\n"
            "    return int(text)\n"
            ">>>>>>> REPLACE\n"
            "```\n"
        )
        turn2_passes_all = (
            "api.py\n"
            "```python\n"
            "<<<<<<< SEARCH\n"
            "    if text.endswith('m'):\n"
            "        return int(text[:-1])\n"
            "=======\n"
            "    if text.endswith('m'):\n"
            "        return int(text[:-1]) * 60\n"
            ">>>>>>> REPLACE\n"
            "```\n"
        )

        res = self._run_real_spec_with_scripted_model(
            case_spec=case_spec,
            arm="audit",
            editor_replies=[turn1_passes_smoke_fails_hidden, turn2_passes_all],
            audit_replies=[
                "VERDICT: FAIL: timeout_ms expects seconds, so 'm' must multiply by 60.",
                "VERDICT: PASS",
            ],
        )
        self.assertEqual(res["exit"], 0)
        self.assertIs(res["proposal_trace_measured"], True)
        self.assertEqual(res["proposal_count"], 2)
        p1, p2 = res["proposal_trace"]
        self.assertIs(p1["smoke_passed"], True)
        self.assertIs(p1["hidden_passed"], False)
        self.assertEqual(p1["audit_verdict"], "FAIL")
        self.assertEqual(p1["audit_decision"], "fail")
        self.assertIs(p1["accepted"], False)
        self.assertIs(p2["smoke_passed"], True)
        self.assertIs(p2["hidden_passed"], True)
        self.assertEqual(p2["audit_verdict"], "PASS")
        self.assertEqual(p2["audit_decision"], "pass")
        self.assertIs(p2["accepted"], True)
        self.assertIs(res["accepted_at_1"], False)
        self.assertIs(res["accepted_at_2"], True)
        self.assertIs(res["accepted_at_3"], True)
        self.assertIs(res["final_accepted"], True)

    def test_regression_b_oracle_lookup_before_first_edit_end_to_end(self):
        case_spec = heldout.CASE_BY_NAME["duration"]
        turn1_oracle = (
            '<oracle_search>{"query": "clean function boundaries", '
            '"source": "think-python"}</oracle_search>'
        )
        turn2_good = (
            "api.py\n"
            "```python\n"
            "<<<<<<< SEARCH\n"
            "def parse_duration(text):\n"
            "    return int(text)\n"
            "=======\n"
            "def parse_duration(text):\n"
            "    if text.endswith('m'):\n"
            "        return int(text[:-1]) * 60\n"
            "    return int(text)\n"
            ">>>>>>> REPLACE\n"
            "```\n"
        )

        res = self._run_real_spec_with_scripted_model(
            case_spec=case_spec,
            arm="baseline",
            editor_replies=[turn1_oracle, turn2_good],
        )
        self.assertEqual(res["exit"], 0)
        self.assertIs(res["oracle"], True)
        self.assertEqual(res["editor_calls"], 2)
        self.assertIs(res["proposal_trace_measured"], True)
        self.assertEqual(res["proposal_count"], 1)
        self.assertEqual(len(res["proposal_trace"]), 1)
        p1 = res["proposal_trace"][0]
        self.assertEqual(p1["proposal_ordinal"], 1)
        self.assertEqual(p1["editor_call_ordinal"], 2)
        self.assertIs(p1["accepted"], True)
        self.assertIs(res["accepted_at_1"], True)
        self.assertIs(res["accepted_at_2"], True)
        self.assertIs(res["accepted_at_3"], True)
        self.assertIs(res["final_accepted"], True)

    def test_regression_c_final_diff_only_fallback_marks_unmeasured(self):
        case_spec = heldout.CASE_BY_NAME["duration"]
        real_run = subprocess.run

        def fake_untraced_aider(cmd, *args, **kwargs):
            if isinstance(cmd, list) and any(
                "runpy.run_module('aider'" in str(part) for part in cmd
            ):
                repo = Path(kwargs["cwd"])
                (repo / "api.py").write_text(
                    "def parse_duration(text):\n"
                    "    if text.endswith('m'):\n"
                    "        return int(text[:-1]) * 60\n"
                    "    return int(text)\n",
                    encoding="utf-8",
                )
                stdout = kwargs.get("stdout")
                if stdout is not None:
                    stdout.write(
                        "required foundations loaded\n"
                        "Trial usage: editor prompt=200 completion=50 total=250\n"
                        "Trial usage: editor prompt=300 completion=60 total=360\n"
                    )
                return subprocess.CompletedProcess(cmd, 0)
            return real_run(cmd, *args, **kwargs)

        with tempfile.TemporaryDirectory(prefix="aider-final-only-") as tmp:
            with mock.patch.object(run.subprocess, "run", side_effect=fake_untraced_aider):
                res = run.run_spec(
                    output=Path(tmp),
                    case_spec=case_spec,
                    arm="baseline",
                    round_id=0,
                    map_tokens=0,
                    spec="vague",
                    metadata={"schema_version": run.SCHEMA_VERSION, "run_id": "final-only"},
                )

        self.assertIs(res["final_accepted"], True)
        self.assertIs(res["strict_accepted"], True)
        self.assertIs(res["proposal_trace_measured"], False)
        self.assertIsNone(res["proposal_count"])
        self.assertIsNone(res["accepted_at_1"])
        self.assertIsNone(res["accepted_at_2"])
        self.assertIsNone(res["accepted_at_3"])

    def test_three_proposal_case_passes_on_third_proposal_end_to_end(self):
        case_spec = heldout.CASE_BY_NAME["duration"]
        turn1 = (
            "api.py\n"
            "```python\n"
            "<<<<<<< SEARCH\n"
            "def parse_duration(text):\n"
            "    return int(text)\n"
            "=======\n"
            "def parse_duration(text):\n"
            "    return 0\n"
            ">>>>>>> REPLACE\n"
            "```\n"
        )
        turn2 = (
            "api.py\n"
            "```python\n"
            "<<<<<<< SEARCH\n"
            "def parse_duration(text):\n"
            "    return 0\n"
            "=======\n"
            "def parse_duration(text):\n"
            "    return 1\n"
            ">>>>>>> REPLACE\n"
            "```\n"
        )
        turn3 = (
            "api.py\n"
            "```python\n"
            "<<<<<<< SEARCH\n"
            "def parse_duration(text):\n"
            "    return 1\n"
            "=======\n"
            "def parse_duration(text):\n"
            "    if text.endswith('m'):\n"
            "        return int(text[:-1]) * 60\n"
            "    return int(text)\n"
            ">>>>>>> REPLACE\n"
            "```\n"
        )

        res = self._run_real_spec_with_scripted_model(
            case_spec=case_spec,
            arm="baseline",
            editor_replies=[turn1, turn2, turn3],
        )
        self.assertEqual(res["exit"], 0)
        self.assertIs(res["proposal_trace_measured"], True)
        self.assertEqual(res["proposal_count"], 3)
        self.assertEqual([p["accepted"] for p in res["proposal_trace"]], [False, False, True])
        self.assertIs(res["accepted_at_1"], False)
        self.assertIs(res["accepted_at_2"], False)
        self.assertIs(res["accepted_at_3"], True)
        self.assertIs(res["final_accepted"], True)

    def test_heldout_summarize_and_c2_report_render_measured_and_unmeasured_acceptance(self):
        import c2_report

        measured_row = {
            "schema_version": 2,
            "model": "gpt-4o-mini",
            "round": 0,
            "spec": "vague",
            "kind": "caller",
            "language": "python",
            "case": "duration",
            "arm": "passive",
            "exit": 0,
            "passed": True,
            "strict_accepted": True,
            "hidden_passed": True,
            "smoke_passed": True,
            "only_target_modified": True,
            "commit_outcome": "applied",
            "commit_passed": False,
            "audit_outcome": "not_run",
            "audit_passed": None,
            "proposal_trace_measured": True,
            "accepted_at_1": False,
            "accepted_at_2": True,
            "accepted_at_3": True,
            "final_accepted": True,
            "tokens": 400,
            "tokens_measured": True,
            "seconds": 2.0,
        }
        unmeasured_row = dict(
            measured_row,
            arm="baseline",
            proposal_trace_measured=False,
            accepted_at_1=None,
            accepted_at_2=None,
            accepted_at_3=None,
            final_accepted=True,
        )

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            summary = heldout.summarize([measured_row, unmeasured_row])
        out = buf.getvalue()
        self.assertIn("accepted_at_1=0/1 accepted_at_2=1/1 accepted_at_3=1/1 final_accepted=1/1", out)
        self.assertIn(
            "accepted_at_1=n/a (unmeasured) accepted_at_2=n/a (unmeasured) "
            "accepted_at_3=n/a (unmeasured) final_accepted=1/1",
            out,
        )
        self.assertEqual(summary["arm_outcomes"]["passive"]["accepted_at_1"], 0)
        self.assertEqual(summary["arm_outcomes"]["passive"]["accepted_at_2"], 1)
        self.assertIsNone(summary["arm_outcomes"]["baseline"]["accepted_at_1_rate"])

        norm_m = c2_report.normalize_row(
            measured_row, {}, stage="stage1", source_file="measured.jsonl"
        )
        norm_u = c2_report.normalize_row(
            unmeasured_row, {}, stage="stage1", source_file="unmeasured.jsonl"
        )
        m_metrics = c2_report.compute_arm_metrics([norm_m])
        u_metrics = c2_report.compute_arm_metrics([norm_u])
        self.assertEqual(m_metrics["accepted_at_1"], 0)
        self.assertEqual(m_metrics["accepted_at_2"], 1)
        self.assertEqual(m_metrics["accepted_at_3"], 1)
        self.assertEqual(m_metrics["final_accepted"], 1)
        self.assertEqual(u_metrics["accepted_at_1_n"], 0)
        self.assertIsNone(u_metrics["accepted_at_1_rate"])
        self.assertEqual(u_metrics["final_accepted"], 1)

        md_lines: list[str] = []
        c2_report._render_proposal_acceptance_table(
            md_lines,
            "Proposal Acceptance",
            [
                {"arm": "passive", "metrics": m_metrics},
                {"arm": "baseline", "metrics": u_metrics},
            ],
            label_key="arm",
        )
        md = "\n".join(md_lines)
        self.assertIn("Accepted@1", md)
        self.assertIn("Accepted@2", md)
        self.assertIn("Accepted@3", md)
        self.assertIn("Final Accepted", md)
        self.assertIn("n/a (unmeasured)", md)

    def test_blocker1_proposal_captured_before_test_rewrites_2_to_3_end_to_end(self):
        case_spec = run.py_case(
            name="test_mutates_2_to_3",
            files={
                "api.py": "value = 1\n",
                "consumer.py": "from api import value\n",
                "smoke.py": (
                    "from pathlib import Path\n"
                    "import api\n"
                    "if api.value == 2:\n"
                    "    Path('api.py').write_text('value = 3\\n', encoding='utf-8')\n"
                ),
            },
            task="Update value in api.py.",
            hidden="import api\nassert api.value == 3\n",
            explicit="Set value to 3.",
        )
        turn1_writes_2 = (
            "api.py\n"
            "```python\n"
            "<<<<<<< SEARCH\n"
            "value = 1\n"
            "=======\n"
            "value = 2\n"
            ">>>>>>> REPLACE\n"
            "```\n"
        )

        res = self._run_real_spec_with_scripted_model(
            case_spec=case_spec,
            arm="baseline",
            editor_replies=[turn1_writes_2],
        )
        self.assertEqual(res["exit"], 0)
        self.assertIs(res["proposal_trace_measured"], True)
        self.assertEqual(res["proposal_count"], 1)
        p1 = res["proposal_trace"][0]
        self.assertTrue(p1.get("base_rev"))
        self.assertEqual(p1["changed_paths"], ["api.py"])
        self.assertIn("+value = 2", p1["candidate_diff"])
        self.assertNotIn("+value = 3", p1["candidate_diff"])
        self.assertEqual(
            p1["candidate_sha256"],
            run.compute_candidate_sha256(p1["candidate_diff"]),
        )
        # Final worktree was mutated to 3 by smoke.py, so proposal 1 (value=2) MUST differ
        # from the final worktree hash and MUST fail hidden scoring independently.
        self.assertNotEqual(p1["candidate_sha256"], res["candidate_sha256"])
        self.assertIs(p1["hidden_passed"], False)
        self.assertIs(p1["accepted"], False)
        self.assertIs(res["accepted_at_1"], False)

    def test_blocker2_audit_checks_2_mutated_to_3_during_audit_blocks_strict_acceptance_end_to_end(
        self,
    ):
        case_spec = run.py_case(
            name="audit_mutates_2_to_3",
            files={
                "api.py": "def get_value():\n    return 1\n",
                "consumer.py": (
                    "from api import get_value\n"
                    "def read_value():\n"
                    "    return get_value()\n"
                ),
                "smoke.py": (
                    "from api import get_value\n"
                    "assert get_value() in (1, 2, 3)\n"
                ),
            },
            task="Update get_value to return the updated integer.",
            hidden="from consumer import read_value\nassert read_value() == 3\n",
            explicit="Return 3 from get_value.",
        )
        turn1_writes_2 = (
            "api.py\n"
            "```python\n"
            "<<<<<<< SEARCH\n"
            "def get_value():\n"
            "    return 1\n"
            "=======\n"
            "def get_value():\n"
            "    return 2\n"
            ">>>>>>> REPLACE\n"
            "```\n"
        )

        res = self._run_real_spec_with_scripted_model(
            case_spec=case_spec,
            arm="audit",
            editor_replies=[turn1_writes_2],
            audit_replies=["VERDICT: PASS"],
            audit_mutations=[{"path": "api.py", "content": "def get_value():\n    return 3\n"}],
        )
        self.assertEqual(res["exit"], 0)
        # Independent checks pass on the mutated final worktree (value = 3)
        self.assertIn("+    return 3", res["patch"])
        self.assertIs(res["smoke_passed"], True)
        self.assertIs(res["hidden_passed"], True)
        self.assertIs(res["patch_hidden_passed"], True)
        # No commit may occur
        self.assertIs(res["committed"], False)
        self.assertEqual(res["commits_added"], 0)
        # Audit binding must record input digest + audited candidate (2) != final candidate (3)
        p1 = res["proposal_trace"][0]
        self.assertIn("+    return 2", p1["candidate_diff"])
        self.assertTrue(p1.get("audit_input_sha256"))
        self.assertEqual(p1.get("audited_candidate_sha256"), p1["candidate_sha256"])
        self.assertEqual(p1.get("post_audit_candidate_sha256"), res["candidate_sha256"])
        self.assertNotEqual(p1.get("audited_candidate_sha256"), res["candidate_sha256"])
        self.assertIs(p1.get("audit_candidate_stable"), False)
        self.assertIs(p1.get("audit_authorized"), False)
        self.assertIs(res.get("audit_binding_verified"), False)
        # Neither proposal nor final candidate may receive strict acceptance
        self.assertIs(p1["accepted"], False)
        self.assertIs(res["accepted_at_1"], False)
        self.assertIs(res["strict_accepted"], False)
        self.assertIs(res["final_accepted"], False)


if __name__ == "__main__":
    unittest.main()
