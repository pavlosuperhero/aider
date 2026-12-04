import json
from pathlib import Path
from unittest.mock import Mock

import git
import pytest

from aider.caller_audit import AuditVerdict
from aider.coders import Coder
from aider.hooks import ResponseHookResult
from aider.io import InputOutput
from aider.local_callers import CallerExcerpt
from aider.models import Model

BEFORE = "value = 1\n"
AFTER = 'value = "payload.py"\n'
EDIT = (
    "a.py\n"
    "```python\n"
    "<<<<<<< SEARCH\n"
    f"{BEFORE}"
    "=======\n"
    f"{AFTER}"
    ">>>>>>> REPLACE\n"
    "```\n"
)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    repo = git.Repo.init(tmp_path)
    with repo.config_writer() as config:
        config.set_value("user", "name", "Verification test")
        config.set_value("user", "email", "verification-test@example.invalid")
    (tmp_path / "a.py").write_text(BEFORE, encoding="utf-8")
    (tmp_path / "b.py").write_text("CONTEXT = 2\n", encoding="utf-8")
    (tmp_path / "consumer.py").write_text("from a import value\n", encoding="utf-8")
    repo.index.add(["a.py", "b.py", "consumer.py"])
    repo.index.commit("Initial commit")
    return repo


def make_coder(replies, *, edit_format="diff", test_cmd=None, auto_commits=True, **kwargs):
    auto_test = kwargs.pop("auto_test", bool(test_cmd))
    auto_lint = kwargs.pop("auto_lint", False)
    coder = Coder.create(
        main_model=Model("gpt-3.5-turbo"),
        edit_format=edit_format,
        fnames=["a.py"],
        io=InputOutput(yes=True, pretty=False, fancy_input=False),
        auto_commits=auto_commits,
        auto_lint=auto_lint,
        auto_test=auto_test,
        test_cmd=test_cmd,
        stream=False,
        map_tokens=0,
        detect_urls=False,
        **kwargs,
    )
    if coder.repo is not None:
        coder.repo.get_commit_message = Mock(return_value="Update value")
    coder.io.confirm_ask = Mock(return_value=True)
    responses = iter(replies)

    def send(messages, functions=None):
        coder.partial_response_content = next(responses, "No further edits.")
        coder.partial_response_function_call = None
        return iter(())

    coder.send = Mock(side_effect=send)
    return coder


def test_audit_deduplication_skips_identical_recheck(repo):
    coder = make_coder(
        [EDIT, "Still no changes."],
        local_callers=True,
        local_callers_audit=True,
    )
    verdict = AuditVerdict(status="FAIL", reason="Check caller")
    coder.local_caller_auditor.audit = Mock(return_value=verdict)

    coder.run_one("Update the value.", preproc=False)

    assert Path("a.py").read_text(encoding="utf-8") == AFTER
    assert repo.is_dirty()
    assert len(list(repo.iter_commits())) == 1
    assert coder.num_reflections == 1
    coder.local_caller_auditor.audit.assert_called_once()


def test_audit_reaudits_when_supplementary_evidence_changes(repo):
    coder = make_coder(
        [EDIT, "Added evidence."],
        local_callers=True,
        local_callers_audit=True,
    )
    fail_verdict = AuditVerdict(status="FAIL", reason="Need consumer context")
    pass_verdict = AuditVerdict(status="PASS", reason="")
    coder.local_caller_auditor.audit = Mock(side_effect=[fail_verdict, pass_verdict])

    original_send = coder.send.side_effect

    def send_with_evidence(messages, functions=None):
        if coder.send.call_count == 2:
            coder.add_read_only_range(coder.read_file_range("consumer.py", 1, 1))
        return original_send(messages, functions=functions)

    coder.send.side_effect = send_with_evidence
    coder.run_one("Update the value.", preproc=False)

    assert Path("a.py").read_text(encoding="utf-8") == AFTER
    assert not repo.is_dirty()
    assert len(list(repo.iter_commits())) == 2
    assert coder.num_reflections == 1
    assert coder.local_caller_auditor.audit.call_count == 2


@pytest.mark.parametrize("change_kind", ["task", "head"])
def test_audit_reaudits_when_task_or_head_changes(repo, change_kind):
    coder = make_coder(
        [EDIT, "Re-check now."],
        local_callers=True,
        local_callers_audit=True,
    )
    fail_verdict = AuditVerdict(status="FAIL", reason="Needs re-check")
    pass_verdict = AuditVerdict(status="PASS", reason="")
    coder.local_caller_auditor.audit = Mock(side_effect=[fail_verdict, pass_verdict])

    original_send = coder.send.side_effect

    def send_with_change(messages, functions=None):
        if coder.send.call_count == 2:
            if change_kind == "task":
                coder._local_caller_task = "Updated task"
            else:
                Path("b.py").write_text("CONTEXT = 3\n", encoding="utf-8")
                repo.index.add(["b.py"])
                repo.index.commit("External commit")
        return original_send(messages, functions=functions)

    coder.send.side_effect = send_with_change
    coder.run_one("Update the value.", preproc=False)

    assert coder.local_caller_auditor.audit.call_count == 2
    assert not repo.is_dirty()
    assert len(list(repo.iter_commits())) == (3 if change_kind == "head" else 2)


def test_audit_blocks_commit_when_head_changes_during_audit(repo):
    coder = make_coder(
        [EDIT],
        local_callers=True,
        local_callers_audit=True,
    )
    initial_head = repo.head.commit.hexsha

    def audit_mutating_head(patch, task="", io=None):
        Path("b.py").write_text("CONTEXT = 99\n", encoding="utf-8")
        repo.index.add(["b.py"])
        repo.index.commit("External commit during audit")
        return AuditVerdict(status="PASS", reason="")

    coder.local_caller_auditor.audit = Mock(side_effect=audit_mutating_head)
    coder.run_one("Update the value.", preproc=False)

    assert repo.head.commit.hexsha != initial_head
    assert Path("a.py").read_text(encoding="utf-8") == AFTER
    assert repo.is_dirty()
    assert len(list(repo.iter_commits())) == 2


def test_advisory_audit_commits_despite_fail_verdict(repo):
    coder = make_coder(
        [EDIT],
        local_callers=True,
        local_callers_audit=True,
        local_callers_policy="advisory",
    )
    coder.local_caller_auditor.audit = Mock(
        return_value=AuditVerdict(status="FAIL", reason="Advisory warning")
    )

    coder.run_one("Update the value.", preproc=False)

    assert Path("a.py").read_text(encoding="utf-8") == AFTER
    assert not repo.is_dirty()
    assert len(list(repo.iter_commits())) == 2
    assert coder.num_reflections == 0


@pytest.mark.parametrize("mutation", ["file", "head"])
def test_ordinary_test_mutation_or_head_change_blocks_commit(repo, mutation):
    coder = make_coder([EDIT], test_cmd="test command")
    initial_head = repo.head.commit.hexsha

    def mutating_test(command, **kwargs):
        if mutation == "file":
            Path("a.py").write_text("value = 999\n", encoding="utf-8")
        else:
            Path("b.py").write_text("CONTEXT = 999\n", encoding="utf-8")
            repo.index.add(["b.py"])
            repo.index.commit("Commit during test")
        return None

    coder.commands.cmd_test = Mock(side_effect=mutating_test)
    coder.run_one("Update the value.", preproc=False)

    assert repo.is_dirty()
    if mutation == "file":
        assert repo.head.commit.hexsha == initial_head
        assert Path("a.py").read_text(encoding="utf-8") == "value = 999\n"
    else:
        assert len(list(repo.iter_commits())) == 2
        assert Path("a.py").read_text(encoding="utf-8") == AFTER


def test_ordinary_test_hook_head_change_between_check_and_commit_blocks_commit(repo):
    coder = make_coder([EDIT, "Looks good."], test_cmd="test command")

    def run_test(command, **kwargs):
        coder.test_hook_continuation = "Review the passing patch."

    original_send = coder.send.side_effect

    def review_with_head_change(messages, functions=None):
        if coder.send.call_count == 2:
            Path("b.py").write_text("CONTEXT = 42\n", encoding="utf-8")
            repo.index.add(["b.py"])
            repo.index.commit("External commit before deferred commit")
        return original_send(messages, functions=functions)

    coder.commands.cmd_test = Mock(side_effect=run_test)
    coder.send.side_effect = review_with_head_change
    coder.run_one("Update the value.", preproc=False)

    assert repo.is_dirty()
    assert len(list(repo.iter_commits())) == 2
    assert Path("a.py").read_text(encoding="utf-8") == AFTER


def test_absent_tests_commits_immediately(repo):
    coder = make_coder([EDIT], test_cmd=None)
    coder.commands.cmd_test = Mock()

    coder.run_one("Update the value.", preproc=False)

    assert Path("a.py").read_text(encoding="utf-8") == AFTER
    assert not repo.is_dirty()
    assert len(list(repo.iter_commits())) == 2
    assert coder.num_reflections == 0
    coder.commands.cmd_test.assert_not_called()


@pytest.mark.parametrize("accept_mention", [True, False])
def test_prose_fence_without_edit_block_handles_mentions_without_editing(repo, accept_mention):
    prose = "Check b.py:\n```python\nvalue = 42\n```\n"
    coder = make_coder([prose, "Done."])
    coder.io.confirm_ask.return_value = accept_mention
    coder.run_shell_commands = Mock()

    coder.run_one("Inspect b.py.", preproc=False)

    assert Path("a.py").read_text(encoding="utf-8") == BEFORE
    assert not repo.is_dirty()
    assert len(list(repo.iter_commits())) == 1
    assert coder.aider_edited_files == set()
    if accept_mention:
        assert coder.get_inchat_relative_files() == ["a.py", "b.py"]
        assert coder.num_reflections == 1
    else:
        assert coder.get_inchat_relative_files() == ["a.py"]
        assert coder.num_reflections == 0


def test_response_hook_continuation_reflects_without_applying_edits_or_shell(repo):
    calls = []

    def hook(content, *, token_count, io):
        calls.append(content)
        if len(calls) == 1:
            return ResponseHookResult(continuation="Please revise without shell.")
        return None

    first_reply = EDIT + "\n```sh\necho should-not-run\n```\n"
    coder = make_coder([first_reply, "Revised answer."], response_hooks=(hook,))
    coder.handle_shell_commands = Mock(return_value=None)

    coder.run_one("Update carefully.", preproc=False)

    assert Path("a.py").read_text(encoding="utf-8") == BEFORE
    assert not repo.is_dirty()
    assert len(list(repo.iter_commits())) == 1
    assert coder.num_reflections == 1
    assert len(calls) == 2
    coder.handle_shell_commands.assert_not_called()


@pytest.mark.parametrize("edit_format", ["ask", "architect"])
def test_non_editing_coders_do_not_apply_edits_and_reflect_on_mentions(repo, edit_format):
    coder = make_coder(
        [EDIT + "Please inspect b.py.", "Reviewed b.py."],
        edit_format=edit_format,
    )
    coder.run_one("Explain a.py.", preproc=False)

    assert Path("a.py").read_text(encoding="utf-8") == BEFORE
    assert not repo.is_dirty()
    assert len(list(repo.iter_commits())) == 1
    assert coder.aider_edited_files == set()
    assert coder.get_inchat_relative_files() == ["a.py", "b.py"]
    assert coder.num_reflections == 1


def _make_edit(before, after, filename="a.py"):
    return (
        f"{filename}\n"
        "```python\n"
        "<<<<<<< SEARCH\n"
        f"{before}"
        "=======\n"
        f"{after}"
        ">>>>>>> REPLACE\n"
        "```\n"
    )


def test_trial_proposal_trace_records_auto_test_reflection_snapshots(repo, tmp_path, monkeypatch):
    trace_path = tmp_path / "proposal_trace.jsonl"
    base_rev = repo.head.commit.hexsha
    monkeypatch.setenv("AIDER_TRIAL_PROPOSAL_TRACE", str(trace_path))
    monkeypatch.setenv("AIDER_TRIAL_BASE_REV", base_rev)
    monkeypatch.setenv("AIDER_TRIAL_USAGE", "1")

    edit1 = _make_edit(BEFORE, "value = 2\n")
    edit2 = _make_edit("value = 2\n", "value = 3\n")
    coder = make_coder([edit1, edit2], auto_commits=False, test_cmd="pytest")
    coder.commands.cmd_test = Mock(side_effect=["test failed on value=2", None])
    tool_outputs = []
    orig_tool_output = coder.io.tool_output
    coder.io.tool_output = lambda *a, **kw: (
        tool_outputs.append(" ".join(str(x) for x in a)),
        orig_tool_output(*a, **kw),
    )

    coder.run_one("Update value to 3.", preproc=False)

    records = [json.loads(line) for line in trace_path.read_text(encoding="utf-8").splitlines()]
    assert len(records) == 2
    assert [r["proposal_ordinal"] for r in records] == [1, 2]
    assert [r["editor_call_ordinal"] for r in records] == [1, 2]
    assert [r["outcome"] for r in records] == ["applied", "applied"]
    assert all(r["schema_version"] == 1 and r["is_proposal"] is True for r in records)
    assert "+value = 2" in records[0]["candidate_diff"]
    assert "+value = 3" in records[1]["candidate_diff"]
    assert records[0]["candidate_sha256"] != records[1]["candidate_sha256"]
    assert records[0]["changed_paths"] == ["a.py"]
    assert records[1]["changed_paths"] == ["a.py"]
    assert any("a.py" in line for line in records[0]["changed_status_lines"])
    assert records[0]["audit_verdict"] is None
    assert records[0]["audit_decision"] == "not_run"
    compact_lines = [line for line in tool_outputs if line.startswith("Trial proposal: ")]
    assert len(compact_lines) == 2


def test_trial_proposal_trace_records_audit_fail_then_pass(repo, tmp_path, monkeypatch):
    trace_path = tmp_path / "proposal_trace.jsonl"
    base_rev = repo.head.commit.hexsha
    monkeypatch.setenv("AIDER_TRIAL_PROPOSAL_TRACE", str(trace_path))
    monkeypatch.setenv("AIDER_TRIAL_BASE_REV", base_rev)

    edit1 = _make_edit(BEFORE, "value = 2\n")
    edit2 = _make_edit("value = 2\n", "value = 3\n")
    coder = make_coder(
        [edit1, edit2],
        auto_commits=False,
        local_callers=True,
        local_callers_audit=True,
    )
    coder.local_caller_auditor.audit = Mock(
        side_effect=[
            AuditVerdict(status="FAIL", reason="wrong value"),
            AuditVerdict(status="PASS", reason="ok"),
        ]
    )

    coder.run_one("Update value.", preproc=False)

    records = [json.loads(line) for line in trace_path.read_text(encoding="utf-8").splitlines()]
    assert len(records) == 2
    assert [r["proposal_ordinal"] for r in records] == [1, 2]
    assert [r["editor_call_ordinal"] for r in records] == [1, 2]
    assert [r["audit_verdict"] for r in records] == ["FAIL", "PASS"]
    assert [r["audit_decision"] for r in records] == ["fail", "pass"]
    assert "+value = 2" in records[0]["candidate_diff"]
    assert "+value = 3" in records[1]["candidate_diff"]


def test_trial_proposal_trace_response_hook_does_not_consume_proposal_ordinal(
    repo, tmp_path, monkeypatch
):
    trace_path = tmp_path / "proposal_trace.jsonl"
    base_rev = repo.head.commit.hexsha
    monkeypatch.setenv("AIDER_TRIAL_PROPOSAL_TRACE", str(trace_path))
    monkeypatch.setenv("AIDER_TRIAL_BASE_REV", base_rev)

    calls = []

    def oracle_like_hook(content, *, token_count, io):
        calls.append(content)
        if len(calls) == 1:
            return ResponseHookResult(continuation="Oracle returned evidence. Now edit.")
        return None

    coder = make_coder(
        ["<oracle_search>lookup</oracle_search>", EDIT],
        auto_commits=False,
        response_hooks=(oracle_like_hook,),
    )
    coder.run_one("Update value.", preproc=False)

    records = [json.loads(line) for line in trace_path.read_text(encoding="utf-8").splitlines()]
    assert len(records) == 1
    assert records[0]["proposal_ordinal"] == 1
    assert records[0]["editor_call_ordinal"] == 2
    assert records[0]["outcome"] == "applied"
    assert coder._trial_editor_call_ordinal == 2
    assert coder._trial_proposal_ordinal == 1


def test_trial_proposal_trace_records_contract_blocked_proposal(repo, tmp_path, monkeypatch):
    trace_path = tmp_path / "proposal_trace.jsonl"
    base_rev = repo.head.commit.hexsha
    monkeypatch.setenv("AIDER_TRIAL_PROPOSAL_TRACE", str(trace_path))
    monkeypatch.setenv("AIDER_TRIAL_BASE_REV", base_rev)

    coder = make_coder(
        [
            EDIT,
            "CALLER_CONTRACT:\nconsumer.py imports value from a.py.\n"
            "TRACE:\n1. normal -> payload.py\n2. edge -> payload.py\n\n" + EDIT,
        ],
        auto_commits=False,
        local_callers=True,
        local_callers_mode="contract",
    )
    excerpt = CallerExcerpt(
        path="consumer.py",
        symbol="value",
        start_line=1,
        code="from a import value",
    )
    coder._reset_local_caller_state((excerpt,), task="Update value.")
    coder._preserve_local_caller_state = True

    coder.run_one("Update value.", preproc=False)

    records = [json.loads(line) for line in trace_path.read_text(encoding="utf-8").splitlines()]
    assert len(records) == 2
    assert records[0]["outcome"] == "blocked"
    assert records[0]["proposal_ordinal"] == 1
    assert records[0]["editor_call_ordinal"] == 1
    assert records[0]["base_rev"] == base_rev
    assert records[0]["candidate_diff"] == ""
    assert records[0]["candidate_sha256"] is None
    assert records[0]["audit_verdict"] is None
    assert records[0]["audit_decision"] == "not_run"
    assert records[0]["audit_input_sha256"] is None
    assert records[0]["audited_candidate_sha256"] is None
    assert records[0]["post_audit_candidate_sha256"] is None
    assert records[0]["audit_candidate_stable"] is None
    assert records[0]["audit_authorized"] is False
    assert records[1]["outcome"] == "applied"
    assert records[1]["proposal_ordinal"] == 2
    assert records[1]["editor_call_ordinal"] == 2
    assert records[1]["base_rev"] == base_rev
    assert records[1]["candidate_sha256"] is not None


def test_proposal_snapshot_captured_before_test_rewrites_2_to_3(repo, tmp_path, monkeypatch):
    import hashlib
    import subprocess

    trace_path = tmp_path / "proposal_trace.jsonl"
    base_rev = repo.head.commit.hexsha
    monkeypatch.setenv("AIDER_TRIAL_PROPOSAL_TRACE", str(trace_path))
    monkeypatch.setenv("AIDER_TRIAL_BASE_REV", base_rev)

    edit_to_2 = _make_edit(BEFORE, "value = 2\n")
    expected_diff_2 = None

    def mutating_test(_cmd, **kwargs):
        nonlocal expected_diff_2
        # Verify the file on disk is value = 2 before test runs and capture its canonical git diff
        assert (Path(repo.working_dir) / "a.py").read_text(encoding="utf-8") == "value = 2\n"
        expected_diff_2 = subprocess.check_output(
            ["git", "diff", base_rev], cwd=repo.working_dir, text=True
        )
        # Test side-effect mutates the edited file from 2 -> 3
        (Path(repo.working_dir) / "a.py").write_text("value = 3\n", encoding="utf-8")
        return None

    coder = make_coder(
        [edit_to_2],
        auto_commits=False,
        auto_test=True,
        test_cmd="pytest",
    )
    coder.commands.cmd_test = Mock(side_effect=mutating_test)

    coder.run_one("Set value to 2.", preproc=False)

    assert (Path(repo.working_dir) / "a.py").read_text(encoding="utf-8") == "value = 3\n"
    assert expected_diff_2 is not None
    expected_sha_2 = hashlib.sha256(expected_diff_2.encode("utf-8")).hexdigest()

    records = [json.loads(line) for line in trace_path.read_text(encoding="utf-8").splitlines()]
    assert len(records) == 1
    rec = records[0]
    assert rec["base_rev"] == base_rev
    assert rec["changed_paths"] == ["a.py"]
    assert "+value = 2" in rec["candidate_diff"]
    assert "+value = 3" not in rec["candidate_diff"]
    assert rec["candidate_sha256"] == expected_sha_2


def test_audit_mutation_from_2_to_3_during_audit_blocks_commit_and_invalidates_binding(
    repo, tmp_path, monkeypatch
):
    import hashlib
    import subprocess

    trace_path = tmp_path / "proposal_trace.jsonl"
    base_rev = repo.head.commit.hexsha
    monkeypatch.setenv("AIDER_TRIAL_PROPOSAL_TRACE", str(trace_path))
    monkeypatch.setenv("AIDER_TRIAL_BASE_REV", base_rev)

    edit_to_2 = _make_edit(BEFORE, "value = 2\n")
    audited_input_patch = None
    expected_diff_2 = None
    expected_diff_3 = None

    def mutating_audit(patch, *, task="", io=None):
        nonlocal audited_input_patch, expected_diff_2, expected_diff_3
        audited_input_patch = patch
        assert "+value = 2" in patch
        expected_diff_2 = subprocess.check_output(
            ["git", "diff", base_rev], cwd=repo.working_dir, text=True
        )
        # Mutate the candidate file from 2 -> 3 while the auditor is running
        (Path(repo.working_dir) / "a.py").write_text("value = 3\n", encoding="utf-8")
        expected_diff_3 = subprocess.check_output(
            ["git", "diff", base_rev], cwd=repo.working_dir, text=True
        )
        return AuditVerdict(status="PASS", reason="value = 2 matches caller")

    coder = make_coder(
        [edit_to_2],
        auto_commits=True,
        local_callers=True,
        local_callers_audit=True,
    )
    coder.local_caller_auditor.audit = Mock(side_effect=mutating_audit)

    coder.run_one("Set value to 2.", preproc=False)

    # Commit must be blocked when file mutated during audit
    assert repo.head.commit.hexsha == base_rev
    assert (Path(repo.working_dir) / "a.py").read_text(encoding="utf-8") == "value = 3\n"
    assert audited_input_patch is not None
    assert expected_diff_2 is not None
    assert expected_diff_3 is not None

    sha_input = hashlib.sha256(audited_input_patch.encode("utf-8")).hexdigest()
    sha_2 = hashlib.sha256(expected_diff_2.encode("utf-8")).hexdigest()
    sha_3 = hashlib.sha256(expected_diff_3.encode("utf-8")).hexdigest()
    assert sha_2 != sha_3

    records = [json.loads(line) for line in trace_path.read_text(encoding="utf-8").splitlines()]
    assert len(records) == 1
    rec = records[0]
    assert rec["candidate_sha256"] == sha_2
    assert rec["audit_verdict"] == "PASS"
    assert rec["audit_input_sha256"] == sha_input
    assert rec["audited_candidate_sha256"] == sha_2
    assert rec["post_audit_candidate_sha256"] == sha_3
    assert rec["audit_candidate_stable"] is False
    assert rec["audit_authorized"] is False


def test_trial_proposal_trace_clean_audit_pass_error_and_not_run_defaults(
    repo, tmp_path, monkeypatch
):
    import hashlib
    import subprocess

    trace_path = tmp_path / "proposal_trace.jsonl"
    base_rev = repo.head.commit.hexsha
    monkeypatch.setenv("AIDER_TRIAL_PROPOSAL_TRACE", str(trace_path))
    monkeypatch.setenv("AIDER_TRIAL_BASE_REV", base_rev)

    # 1) Clean strict audit PASS binds input digest and stable candidate digest
    edit_to_2 = _make_edit(BEFORE, "value = 2\n")
    audited_input_patch = None
    expected_diff_2 = None

    def clean_audit(patch, *, task="", io=None):
        nonlocal audited_input_patch, expected_diff_2
        audited_input_patch = patch
        expected_diff_2 = subprocess.check_output(
            ["git", "diff", base_rev], cwd=repo.working_dir, text=True
        )
        return AuditVerdict(status="PASS", reason="clean")

    coder_pass = make_coder(
        [edit_to_2],
        auto_commits=True,
        local_callers=True,
        local_callers_audit=True,
    )
    coder_pass.local_caller_auditor.audit = Mock(side_effect=clean_audit)
    coder_pass.run_one("Set value to 2.", preproc=False)

    assert not repo.is_dirty()
    assert len(list(repo.iter_commits())) == 2
    sha_input = hashlib.sha256(audited_input_patch.encode("utf-8")).hexdigest()
    sha_2 = hashlib.sha256(expected_diff_2.encode("utf-8")).hexdigest()

    # 2) Audit raising OSError records ERROR + unstable/unauthorized defaults and leaves uncommitted
    edit_to_3 = _make_edit("value = 2\n", "value = 3\n")
    coder_err = make_coder(
        [edit_to_3],
        auto_commits=True,
        local_callers=True,
        local_callers_audit=True,
    )
    coder_err.local_caller_auditor.audit = Mock(side_effect=OSError("disk error"))
    coder_err.run_one("Set value to 3.", preproc=False)

    assert repo.is_dirty()
    assert len(list(repo.iter_commits())) == 2

    # 3) Ordinary edit without audit records not_run defaults and base_rev
    edit_to_4 = _make_edit("value = 3\n", "value = 4\n")
    coder_plain = make_coder([edit_to_4], auto_commits=False)
    coder_plain.run_one("Set value to 4.", preproc=False)

    records = [json.loads(line) for line in trace_path.read_text(encoding="utf-8").splitlines()]
    assert len(records) == 3

    rec_pass, rec_err, rec_plain = records
    assert rec_pass["base_rev"] == base_rev
    assert rec_pass["candidate_sha256"] == sha_2
    assert rec_pass["audit_verdict"] == "PASS"
    assert rec_pass["audit_decision"] == "pass"
    assert rec_pass["audit_input_sha256"] == sha_input
    assert rec_pass["audited_candidate_sha256"] == sha_2
    assert rec_pass["post_audit_candidate_sha256"] == sha_2
    assert rec_pass["audit_candidate_stable"] is True
    assert rec_pass["audit_authorized"] is True

    assert rec_err["base_rev"] == base_rev
    assert rec_err["audit_verdict"] == "ERROR"
    assert rec_err["audit_decision"] == "error"
    assert rec_err["post_audit_candidate_sha256"] is None
    assert rec_err["audit_candidate_stable"] is False
    assert rec_err["audit_authorized"] is False

    assert rec_plain["base_rev"] == base_rev
    assert rec_plain["audit_verdict"] is None
    assert rec_plain["audit_decision"] == "not_run"
    assert rec_plain["audit_input_sha256"] is None
    assert rec_plain["audited_candidate_sha256"] is None
    assert rec_plain["post_audit_candidate_sha256"] is None
    assert rec_plain["audit_candidate_stable"] is None
    assert rec_plain["audit_authorized"] is False


def test_advisory_audit_blocks_commit_when_file_mutates_during_audit(repo, tmp_path, monkeypatch):
    trace_path = tmp_path / "proposal_trace.jsonl"
    base_rev = repo.head.commit.hexsha
    monkeypatch.setenv("AIDER_TRIAL_PROPOSAL_TRACE", str(trace_path))
    monkeypatch.setenv("AIDER_TRIAL_BASE_REV", base_rev)

    edit_to_2 = _make_edit(BEFORE, "value = 2\n")

    def mutating_advisory_audit(patch, *, task="", io=None):
        (Path(repo.working_dir) / "a.py").write_text("value = 3\n", encoding="utf-8")
        return AuditVerdict(status="FAIL", reason="Advisory warning")

    coder = make_coder(
        [edit_to_2],
        auto_commits=True,
        local_callers=True,
        local_callers_audit=True,
        local_callers_policy="advisory",
    )
    coder.local_caller_auditor.audit = Mock(side_effect=mutating_advisory_audit)
    coder.run_one("Set value to 2.", preproc=False)

    assert repo.head.commit.hexsha == base_rev
    assert repo.is_dirty()
    records = [json.loads(line) for line in trace_path.read_text(encoding="utf-8").splitlines()]
    assert len(records) == 1
    assert records[0]["audit_verdict"] == "FAIL"
    assert records[0]["audit_candidate_stable"] is False
    assert records[0]["audit_authorized"] is False


def test_auditing_test_mutation_blocks_audit_and_commit_while_preserving_pre_check_snapshot(
    repo, tmp_path, monkeypatch
):
    trace_path = tmp_path / "proposal_trace.jsonl"
    base_rev = repo.head.commit.hexsha
    monkeypatch.setenv("AIDER_TRIAL_PROPOSAL_TRACE", str(trace_path))
    monkeypatch.setenv("AIDER_TRIAL_BASE_REV", base_rev)

    edit_to_2 = _make_edit(BEFORE, "value = 2\n")

    def mutating_test(_cmd, **kwargs):
        (Path(repo.working_dir) / "a.py").write_text("value = 3\n", encoding="utf-8")
        return None

    coder = make_coder(
        [edit_to_2],
        auto_commits=True,
        test_cmd="pytest",
        local_callers=True,
        local_callers_audit=True,
    )
    coder.commands.cmd_test = Mock(side_effect=mutating_test)
    coder.local_caller_auditor.audit = Mock(return_value=AuditVerdict(status="PASS", reason="ok"))
    coder.run_one("Set value to 2.", preproc=False)

    assert repo.head.commit.hexsha == base_rev
    assert repo.is_dirty()
    coder.local_caller_auditor.audit.assert_not_called()
    records = [json.loads(line) for line in trace_path.read_text(encoding="utf-8").splitlines()]
    assert len(records) == 1
    assert records[0]["base_rev"] == base_rev
    assert "+value = 2" in records[0]["candidate_diff"]
    assert "+value = 3" not in records[0]["candidate_diff"]
    assert records[0]["audit_verdict"] is None
    assert records[0]["audit_decision"] == "not_run"
    assert records[0]["audit_authorized"] is False


@pytest.mark.parametrize("accept_lint_fix", [True, False])
def test_ordinary_auto_lint_without_tests_commits_before_lint_and_respects_retry_choice(
    repo, accept_lint_fix
):
    coder = make_coder([EDIT, "Fixed lint."], test_cmd=None, auto_lint=True)
    coder.lint_edited = Mock(return_value="Lint warning.")
    coder.io.confirm_ask.return_value = accept_lint_fix

    coder.run_one("Update the value.", preproc=False)

    assert Path("a.py").read_text(encoding="utf-8") == AFTER
    assert not repo.is_dirty()
    assert len(list(repo.iter_commits())) == 2
    coder.lint_edited.assert_called_once()
    coder.io.confirm_ask.assert_called_once_with("Attempt to fix lint errors?")
    assert coder.lint_outcome is False
    assert coder.num_reflections == (1 if accept_lint_fix else 0)
