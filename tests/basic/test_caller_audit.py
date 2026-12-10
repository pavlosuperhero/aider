"""Unit and integration tests for aider.caller_audit and Coder wiring."""

from dataclasses import dataclass
from types import SimpleNamespace
from unittest.mock import Mock

import git
import pytest

from aider.args import get_parser
from aider.caller_audit import (
    AuditVerdict,
    CallerContractHook,
    IsolatedCallerAuditor,
    format_audit_response_tail,
    parse_audit_verdict,
)
from aider.coders import Coder
from aider.hooks import ResponseHookResult
from aider.io import InputOutput
from aider.models import Model


@dataclass(frozen=True)
class FakeExcerpt:
    path: str
    start_line: int
    symbol: str
    code: str
    incomplete: bool = False

    def format(self) -> str:
        return f"{self.path}:{self.start_line}\n{self.code}"


SAMPLE_EXCERPT = FakeExcerpt(
    path="pkg/consumer.py",
    start_line=12,
    symbol="format_price",
    code="raw = format_price(1050)\nassert raw == '10.50'\n",
)

EDIT_BLOCK = (
    "pricing.py\n"
    "```python\n"
    "<<<<<<< SEARCH\n"
    "def format_price(cents):\n"
    "    return f'{cents / 100:.2f}'\n"
    "=======\n"
    "def format_price(cents):\n"
    "    return f'${cents / 100:.2f}'\n"
    ">>>>>>> REPLACE\n"
    "```\n"
)

FIX_EDIT_BLOCK = (
    "pricing.py\n"
    "```python\n"
    "<<<<<<< SEARCH\n"
    "def format_price(cents):\n"
    "    return f'${cents / 100:.2f}'\n"
    "=======\n"
    "def format_price(cents):\n"
    "    return f'{cents / 100:.2f}'\n"
    ">>>>>>> REPLACE\n"
    "```\n"
)


# --- parse_audit_verdict ---


def test_parse_audit_verdict_pass():
    verdict = parse_audit_verdict("Traced 2 inputs + edge case.\nVERDICT: PASS")
    assert verdict.passed is True
    assert verdict.reason == "PASS"
    assert "VERDICT: PASS" in verdict.raw_response


def test_parse_audit_verdict_fail_same_line():
    raw = "Analysis...\nVERDICT: FAIL: format_price returns '$10.50' but consumer expects '10.50'"
    verdict = parse_audit_verdict(raw)
    assert verdict.passed is False
    assert "format_price returns '$10.50'" in verdict.reason
    assert verdict.raw_response == raw


def test_parse_audit_verdict_fail_multiline_and_case_insensitive():
    raw = "verdict: fail\nCounterexample: format_price(0) returns '$0.00', breaking float()."
    verdict = parse_audit_verdict(raw)
    assert verdict.passed is False
    assert verdict.status == "UNKNOWN"


def test_parse_audit_verdict_fail_fallback_when_nothing_follows():
    raw = "The caller unpacks (a, b) but the diff returns (b, a).\nVERDICT: FAIL"
    verdict = parse_audit_verdict(raw)
    assert verdict.passed is False
    assert verdict.status == "FAIL"


def test_parse_audit_verdict_uses_last_occurrence():
    raw = "Initially looked like VERDICT: PASS.\nWait, edge case fails.\nVERDICT: FAIL: fails on 0"
    verdict = parse_audit_verdict(raw)
    assert verdict.passed is False
    assert verdict.reason == "fails on 0"

    raw2 = "Draft VERDICT: FAIL: false alarm.\nActually fine.\nVERDICT: PASS"
    verdict2 = parse_audit_verdict(raw2)
    assert verdict2.passed is True


@pytest.mark.parametrize("raw", [None, "", "   \n\t  "])
def test_parse_audit_verdict_empty_is_unknown(raw):
    verdict = parse_audit_verdict(raw)
    assert verdict.status == "UNKNOWN"
    assert verdict.raw_response == (raw or "")


def test_parse_audit_verdict_no_token_is_unknown():
    verdict = parse_audit_verdict("Everything looks consistent across callers.")
    assert verdict.status == "UNKNOWN"
    assert verdict.raw_response == "Everything looks consistent across callers."


# --- CallerContractHook ---


def test_contract_hook_rejects_missing_contract_or_trace():
    io = Mock()
    hook = CallerContractHook(enabled=True, max_rejections=2)
    hook.begin_turn([SAMPLE_EXCERPT])

    res = hook(EDIT_BLOCK, io=io)
    assert isinstance(res, ResponseHookResult)
    assert "CALLER_CONTRACT:" in res.continuation
    assert "TRACE:" in res.continuation
    assert hook.rejections == 1
    io.tool_output.assert_called_once_with(
        "Local caller contract check: BLOCKED (missing contract/trace)"
    )


def test_contract_hook_rejects_missing_caller_reference_before_search():
    hook = CallerContractHook(enabled=True, max_rejections=2)
    hook.begin_turn([SAMPLE_EXCERPT])

    # Has CALLER_CONTRACT and TRACE, but never mentions pkg/consumer.py, consumer.py,
    # or format_price before <<<<<<< SEARCH.
    reply = (
        "CALLER_CONTRACT: returns a string\n"
        "TRACE: 100 -> '1.00'\n"
        + EDIT_BLOCK
    )
    res = hook(reply)
    assert isinstance(res, ResponseHookResult)
    assert hook.rejections == 1


def test_contract_hook_accepts_valid_contract_trace_and_caller_ref():
    hook = CallerContractHook(enabled=True, max_rejections=2)
    hook.begin_turn([SAMPLE_EXCERPT])

    for ref in ("pkg/consumer.py", "consumer.py", "format_price"):
        reply = (
            f"CALLER_CONTRACT: {ref} expects a plain decimal string without currency prefix.\n"
            "TRACE: input 1050 -> '10.50'; input 0 -> '0.00'.\n"
            + EDIT_BLOCK
        )
        assert hook(reply) is None
    assert hook.rejections == 0


def test_contract_hook_ignores_non_edit_replies():
    hook = CallerContractHook(enabled=True, max_rejections=2)
    hook.begin_turn([SAMPLE_EXCERPT])
    assert hook("I can explain how pricing works without making edits.") is None
    assert hook.rejections == 0


def test_contract_hook_ignores_fenced_explanation_in_diff_mode():
    hook = CallerContractHook(enabled=True)
    hook.begin_turn([SAMPLE_EXCERPT])

    assert hook("Example:\n```python\nformat_price(1050)\n```\n") is None
    assert hook.rejections == 0


@pytest.mark.parametrize(
    "edit_format, edit",
    [
        ("whole", "pricing.py\n```python\nreturn '10.50'\n```\n"),
        ("patch", "*** Begin Patch\n*** Update File: pricing.py\n*** End Patch\n"),
        ("udiff", "```diff\n--- a/pricing.py\n+++ b/pricing.py\n@@\n-old\n+new\n```\n"),
    ],
)
def test_contract_hook_still_gates_other_patch_formats(edit_format, edit):
    hook = CallerContractHook(enabled=True, edit_format=edit_format)
    hook.begin_turn([SAMPLE_EXCERPT])

    assert hook(edit).continuation
    assert hook.blocked is True


def test_contract_hook_respects_max_rejections_and_resets_on_begin_turn():
    hook = CallerContractHook(enabled=True, max_rejections=2)
    hook.begin_turn([SAMPLE_EXCERPT])

    assert isinstance(hook(EDIT_BLOCK), ResponseHookResult)
    assert isinstance(hook(EDIT_BLOCK), ResponseHookResult)
    assert hook.rejections == 2
    assert hook(EDIT_BLOCK) == ResponseHookResult()

    hook.begin_turn([SAMPLE_EXCERPT])
    assert hook.rejections == 0
    assert isinstance(hook(EDIT_BLOCK), ResponseHookResult)

    # Without caller excerpts (NO_EVIDENCE), pass through so valid edits are not discarded.
    io = Mock()
    hook.begin_turn(())
    assert hook(EDIT_BLOCK, io=io) is None
    assert hook.blocked is False
    io.tool_output.assert_called_once_with(
        "Local caller contract check: NO_EVIDENCE (pass-through)"
    )


def test_contract_hook_disabled_always_passes_through():
    hook = CallerContractHook(enabled=False)
    hook.begin_turn([SAMPLE_EXCERPT])
    assert hook(EDIT_BLOCK) is None


# --- IsolatedCallerAuditor ---


def test_auditor_builds_clean_two_message_prompt():
    auditor = IsolatedCallerAuditor(lambda msgs: "VERDICT: PASS")
    excerpt = SimpleNamespace(
        path="pkg/consumer.py",
        start_line=12,
        symbol="format_price",
        code="raw = format_price(1050)",
    )
    auditor.begin_turn([excerpt])

    msgs = auditor.build_messages("--- a/pricing.py\n+++ b/pricing.py\n+return '$10.50'")
    assert len(msgs) == 2
    assert msgs[0]["role"] == "system"
    assert msgs[1]["role"] == "user"
    assert "## Caller snippets" in msgs[1]["content"]
    assert "pkg/consumer.py:12" in msgs[1]["content"]
    assert "raw = format_price(1050)" in msgs[1]["content"]
    assert "## Proposed diff" in msgs[1]["content"]
    assert "+return '$10.50'" in msgs[1]["content"]


def test_auditor_returns_fail_verdict_and_continuation():
    captured = []

    def fake_complete(messages):
        captured.append(messages)
        return "Trace: 1050 -> '$10.50'\nVERDICT: FAIL: leading '$' breaks assert raw == '10.50'"

    io = Mock()
    auditor = IsolatedCallerAuditor(fake_complete, max_audits=1)
    auditor.begin_turn([SAMPLE_EXCERPT])

    verdict = auditor.audit("+    return f'${cents / 100:.2f}'", io=io)
    assert isinstance(verdict, AuditVerdict)
    assert verdict.passed is False
    assert "leading '$'" in verdict.reason
    assert len(captured) == 1
    assert len(captured[0]) == 2
    io.tool_output.assert_called_once()
    assert "Local caller audit: FAIL" in io.tool_output.call_args.args[0]

    cont = auditor.build_continuation(verdict)
    assert "leading '$'" in cont

    # Respects max_audits budget within the same turn
    assert auditor.audit("+    return 'x'", io=io).status == "UNKNOWN"
    assert len(captured) == 1


def test_auditor_returns_pass_verdict():
    io = Mock()
    auditor = IsolatedCallerAuditor(lambda msgs: "All cases match.\nVERDICT: PASS")
    auditor.begin_turn([SAMPLE_EXCERPT])

    verdict = auditor.audit("+    return f'{cents / 100:.2f}'", io=io)
    assert verdict is not None
    assert verdict.passed is True
    io.tool_output.assert_called_once_with("Local caller audit: PASS")


def test_auditor_reports_backend_failure_and_empty_response():
    io = Mock()
    auditor_err = IsolatedCallerAuditor(Mock(side_effect=RuntimeError("network down")))
    auditor_err.begin_turn([SAMPLE_EXCERPT])
    verdict_err = auditor_err.audit("+x = 1", io=io)
    assert verdict_err is not None
    assert verdict_err.status == "ERROR"
    io.tool_output.assert_called_once()

    auditor_none = IsolatedCallerAuditor(lambda msgs: None)
    auditor_none.begin_turn([SAMPLE_EXCERPT])
    verdict_none = auditor_none.audit("+x = 1")
    assert verdict_none is not None
    assert verdict_none.status == "UNKNOWN"


def test_auditor_skips_when_empty_excerpts_or_diff():
    called = Mock(return_value="VERDICT: FAIL: should not run")
    auditor = IsolatedCallerAuditor(called)
    assert auditor.audit("+x = 1").status == "UNKNOWN"
    auditor.begin_turn([SAMPLE_EXCERPT])
    assert auditor.audit("   \n").status == "UNKNOWN"
    called.assert_not_called()


# --- CLI args parsing ---


def test_cli_args_local_callers_defaults_and_flags():
    parser = get_parser([], None)

    default_args = parser.parse_args([])
    assert default_args.local_callers is False
    assert default_args.local_callers_mode == "passive"
    assert default_args.local_callers_audit is False

    enabled_args = parser.parse_args(
        ["--local-callers", "--local-callers-mode", "contract", "--local-callers-audit"]
    )
    assert enabled_args.local_callers is True
    assert enabled_args.local_callers_mode == "contract"
    assert enabled_args.local_callers_audit is True


# --- Coder integration ---


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("webbrowser.open", Mock())
    monkeypatch.setattr("aider.repo.GitRepo.get_commit_message", lambda *a, **kw: "test commit")
    repo = git.Repo.init(tmp_path)
    with repo.config_writer() as config:
        config.set_value("user", "name", "Audit test")
        config.set_value("user", "email", "audit-test@example.invalid")
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pricing.py").write_text(
        "def format_price(cents):\n    return f'{cents / 100:.2f}'\n"
    )
    (tmp_path / "pkg" / "consumer.py").write_text(
        "from pricing import format_price\nraw = format_price(1050)\nassert raw == '10.50'\n"
    )
    repo.index.add(["pricing.py", "pkg/consumer.py"])
    repo.index.commit("Initial commit")
    return tmp_path


def make_coder(**kwargs):
    kwargs.setdefault("auto_commits", True)
    return Coder.create(
        main_model=Model("gpt-3.5-turbo"),
        edit_format="diff",
        fnames=["pricing.py"],
        io=InputOutput(yes=True, pretty=False, fancy_input=False),
        auto_lint=False,
        stream=False,
        map_tokens=0,
        detect_urls=False,
        **kwargs,
    )


def fake_send(coder, replies):
    sends = []

    def send(messages, functions=None):
        sends.append(
            "\n".join(
                m["content"]
                for m in messages
                if m["role"] == "user" and isinstance(m["content"], str)
            )
        )
        coder.partial_response_content = replies[min(len(sends), len(replies)) - 1]
        coder.partial_response_function_call = None
        return iter(())

    coder.send = send
    return sends


def _patch_local_callers(monkeypatch, excerpts=(SAMPLE_EXCERPT,)):
    import aider.local_callers as lc

    monkeypatch.setattr(lc, "find_related_callers", lambda *a, **kw: tuple(excerpts), raising=False)
    monkeypatch.setattr(
        lc,
        "format_caller_context",
        lambda ex, *, hint=None, mode="passive": "\n".join(e.format() for e in ex),
        raising=False,
    )


def test_coder_rejects_invalid_local_callers_mode(project):
    with pytest.raises(ValueError, match="local_callers_mode"):
        make_coder(local_callers=True, local_callers_mode="invalid")


def test_coder_does_not_mutate_caller_response_hooks_list_and_raises_max_reflections(project):
    user_hooks = [Mock(return_value=None)]
    coder = make_coder(
        local_callers=True,
        local_callers_mode="contract",
        local_callers_audit=True,
        response_hooks=user_hooks,
    )
    assert len(user_hooks) == 1
    assert coder.local_caller_contract_hook in coder.response_hooks
    assert coder.local_caller_auditor is not None
    assert coder.max_reflections >= 4


def test_coder_audit_fail_sets_reflected_message_with_counterexample(project, monkeypatch):
    _patch_local_callers(monkeypatch)
    coder = make_coder(local_callers=True, local_callers_audit=True)
    audit_calls = []

    def fake_audit(messages):
        audit_calls.append(messages)
        return (
            "VERDICT: FAIL: format_price(1050) returns '$10.50' "
            "but pkg/consumer.py expects '10.50'"
        )

    monkeypatch.setattr(coder.local_caller_auditor, "_complete_fn", fake_audit)
    sends = fake_send(coder, [EDIT_BLOCK, FIX_EDIT_BLOCK])

    head = git.Repo(project).head.commit
    coder.run("update format_price")

    assert git.Repo(project).head.commit == head
    assert len(audit_calls) == 1
    assert len(audit_calls[0]) == 2
    assert "pkg/consumer.py:12" in audit_calls[0][1]["content"]
    assert "format_price" in audit_calls[0][1]["content"]
    assert len(sends) == 2
    assert "format_price(1050) returns '$10.50'" in sends[1]
    assert (project / "pricing.py").read_text() == (
        "def format_price(cents):\n    return f'{cents / 100:.2f}'\n"
    )


def test_coder_audit_pass_does_not_reflect(project, monkeypatch):
    _patch_local_callers(monkeypatch)
    coder = make_coder(local_callers=True, local_callers_audit=True)
    audit_calls = []

    def fake_audit(messages):
        audit_calls.append(messages)
        return "VERDICT: PASS"

    monkeypatch.setattr(coder.local_caller_auditor, "_complete_fn", fake_audit)
    sends = fake_send(coder, [EDIT_BLOCK])

    coder.run("update format_price")

    assert len(audit_calls) == 1
    assert len(sends) == 1
    assert coder.reflected_message is None


def test_coder_contract_mode_gates_before_applying_edits(project, monkeypatch):
    _patch_local_callers(monkeypatch)
    coder = make_coder(local_callers=True, local_callers_mode="contract")
    valid_reply = (
        "CALLER_CONTRACT: pkg/consumer.py calls format_price(1050) expecting '10.50'.\n"
        "TRACE: format_price(1050) -> '$10.50'; format_price(0) -> '$0.00'.\n"
        + EDIT_BLOCK
    )
    sends = fake_send(coder, [EDIT_BLOCK, valid_reply])

    coder.run("update format_price")

    assert len(sends) == 2
    assert "CALLER_CONTRACT:" in sends[1]
    assert "TRACE:" in sends[1]
    assert coder.local_caller_contract_hook.rejections == 1
    assert coder.get_inchat_relative_files() == ["pricing.py"]


def test_contract_hook_requires_sections_on_followup_edit():
    hook = CallerContractHook(enabled=True, max_rejections=2)
    hook.begin_turn([SAMPLE_EXCERPT])
    valid = (
        "CALLER_CONTRACT: pkg/consumer.py expects string without $.\n"
        "TRACE: format_price(1050) -> '10.50'.\n"
        + EDIT_BLOCK
    )
    assert hook(valid) is None
    # Each changed proposal needs its own contract and trace.
    assert hook(FIX_EDIT_BLOCK) is not None
    # New turn resets satisfaction.
    hook.begin_turn([SAMPLE_EXCERPT])
    assert hook(FIX_EDIT_BLOCK) is not None


def test_auditor_keeps_patch_when_updated_file_is_long():
    captured = []

    def complete(messages):
        captured.append(messages)
        return "VERDICT: PASS"

    auditor = IsolatedCallerAuditor(complete)
    auditor.begin_turn([SAMPLE_EXCERPT])
    verdict = auditor.audit(
        "- old_bug()\n+ new_fix()",
        task="Update format_price to return dollars.",
        updated_files={"pricing.py": "def format_price(cents):\n    return f'{cents/100:.2f}'\n"},
    )
    assert verdict is not None and verdict.passed
    user_msg = captured[0][1]["content"]
    assert "## Task" in user_msg
    assert "Update format_price to return dollars." in user_msg
    assert "## Proposed diff" in user_msg
    assert "+ new_fix()" in user_msg


@pytest.mark.parametrize("auto_commit", [True, False])
@pytest.mark.parametrize("stream", [False, True])
def test_audit_uses_late_hunk_and_only_commits_after_acceptance(
    project, monkeypatch, auto_commit, stream
):
    repo = git.Repo(project)
    path = project / "pricing.py"
    path.write_text("# padding\n" * 700 + path.read_text())
    repo.index.add(["pricing.py"])
    head = repo.index.commit("long file")
    coder = make_coder(local_callers=True, local_callers_audit=True, auto_commits=auto_commit)
    fake_send(coder, [EDIT_BLOCK, FIX_EDIT_BLOCK.replace("return f'{cents", "return  f'{cents")])
    prompts = []

    def audit(messages):
        assert repo.head.commit == head
        prompts.append(messages[1]["content"])
        return "VERDICT: FAIL: currency prefix" if len(prompts) == 1 else "VERDICT: PASS"

    monkeypatch.setattr(coder.local_caller_auditor, "_complete_fn", audit)
    if stream:
        list(coder.run_stream("update format_price"))
    else:
        coder.run("update format_price")
    assert len(prompts) == 2
    assert "@@ -69" in prompts[0]
    assert "+    return f'$" in prompts[0]
    assert (repo.head.commit != head) == auto_commit
    assert repo.is_dirty() != auto_commit


@pytest.mark.parametrize("stage", ["lint", "test"])
def test_failed_checks_leave_edit_uncommitted(project, monkeypatch, stage):
    coder = make_coder(local_callers=True, local_callers_audit=True)
    repo = git.Repo(project)
    head = repo.head.commit
    fake_send(coder, [EDIT_BLOCK])
    coder.auto_lint = stage == "lint"
    coder.auto_test = stage == "test"
    monkeypatch.setattr(coder, "lint_edited", lambda paths: "lint failure")
    monkeypatch.setattr(coder.commands, "cmd_test", lambda cmd, **kw: "test failure")
    monkeypatch.setattr(coder.io, "confirm_ask", lambda *a, **kw: False)
    coder.run("update format_price")
    assert repo.head.commit == head
    assert repo.is_dirty()
    assert coder.local_caller_auditor.audits_run == 0


def test_contradictory_trace_only_claims_format_compliance():
    hook = CallerContractHook(enabled=True)
    hook.begin_turn([SAMPLE_EXCERPT])
    io = Mock()
    assert (
        hook(
            "CALLER_CONTRACT: consumer.py expects '10.50'.\nTRACE: got '$10.50'.\n" + EDIT_BLOCK,
            io=io,
        )
        is None
    )
    io.tool_output.assert_called_once_with(
        "Local caller contract format present; semantics unverified"
    )


@pytest.mark.parametrize("policy,committed", [("strict", False), ("advisory", True)])
def test_unavailable_verification_requires_explicit_advisory(
    project, monkeypatch, policy, committed
):
    coder = make_coder(local_callers=True, local_callers_audit=True, local_callers_policy=policy)
    repo = git.Repo(project)
    head = repo.head.commit
    fake_send(coder, [EDIT_BLOCK])
    monkeypatch.setattr(
        coder.main_model, "send_completion", Mock(side_effect=RuntimeError("offline"))
    )
    coder.run("update format_price")
    assert (repo.head.commit != head) == committed
    assert repo.is_dirty() != committed
    if not committed:
        fake_send(coder, [FIX_EDIT_BLOCK])
        coder.run("update format_price again")
        assert repo.head.commit == head
        assert "return f'$" in (project / "pricing.py").read_text()


def test_incomplete_evidence_never_calls_backend():
    auditor = IsolatedCallerAuditor(Mock())
    from aider.local_callers import CallerExcerpt

    auditor.begin_turn([CallerExcerpt("consumer.py", 1, "fn", "fn()", ("excerpt truncated",))])
    assert auditor.audit("+change").status == "UNKNOWN"
    auditor.begin_turn([SAMPLE_EXCERPT])
    patch = "+changed\n" * 3000
    assert "[remaining patch omitted]" in auditor.build_messages(patch)[1]["content"]
    assert auditor.audit(patch).status == "UNKNOWN"
    auditor._complete_fn.assert_not_called()


def test_malformed_qualified_or_conflicting_pass_is_unknown():
    for reply in (
        "VERDICT: PASS (maybe)",
        "VERDICT: PASS: missing evidence",
        "VERDICT: FAIL: incorrect\nVERDICT: PASS",
        "VERDICT: PASS\nmore text",
    ):
        assert parse_audit_verdict(reply).status == "UNKNOWN"


def test_advisory_exhaustion_is_visible():
    hook = CallerContractHook(enabled=True, max_rejections=0, advisory=True)
    hook.begin_turn([SAMPLE_EXCERPT])
    io = Mock()
    assert hook(EDIT_BLOCK, io=io) is None
    io.tool_output.assert_called_once_with("Local caller contract check: ENFORCEMENT_EXHAUSTED")


def test_concurrent_change_during_audit_stays_in_working_tree(project, monkeypatch):
    coder = make_coder(local_callers=True, local_callers_audit=True)
    repo = git.Repo(project)
    head = repo.head.commit
    fake_send(coder, [EDIT_BLOCK])
    path = project / "pricing.py"

    def concurrent_change(messages):
        path.write_text(path.read_text() + "# user change\n")
        return "VERDICT: PASS"

    monkeypatch.setattr(coder.local_caller_auditor, "_complete_fn", concurrent_change)
    coder.run("update format_price")
    assert repo.head.commit == head
    assert path.read_text().endswith("# user change\n")


def test_declined_patch_does_not_run_suggested_commands(project, monkeypatch):
    coder = make_coder(local_callers=True, local_callers_audit=True)
    fake_send(coder, [EDIT_BLOCK])
    shell = Mock()
    monkeypatch.setattr(coder, "run_shell_commands", shell)
    monkeypatch.setattr(coder.local_caller_auditor, "_complete_fn", lambda messages: None)
    coder.run("update format_price")
    shell.assert_not_called()


def test_contract_markers_inside_patch_cannot_satisfy_pre_edit_gate():
    hook = CallerContractHook(enabled=True)
    hook.begin_turn([SAMPLE_EXCERPT])
    maliciously_formatted = EDIT_BLOCK.replace(
        "def format_price", "# CALLER_CONTRACT: consumer.py\n# TRACE:\ndef format_price"
    )
    assert hook(maliciously_formatted).continuation


def test_strict_contract_exhaustion_stops_before_writing(project, monkeypatch):
    coder = make_coder(local_callers=True, local_callers_mode="contract")
    repo = git.Repo(project)
    head = repo.head.commit
    sends = fake_send(coder, [EDIT_BLOCK])
    coder.run("update format_price")
    assert len(sends) == 3
    assert repo.head.commit == head
    assert not repo.is_dirty()


def test_auditor_propagates_missing_model_choices_as_unknown(project, monkeypatch):
    coder = make_coder(local_callers=True, local_callers_audit=True)
    repo = git.Repo(project)
    head = repo.head.commit
    fake_send(coder, [EDIT_BLOCK])
    monkeypatch.setattr(coder.main_model, "send_completion", lambda **kwargs: ("hash", None))
    coder.run("update format_price")
    assert repo.head.commit == head
    assert repo.is_dirty()


def test_reflection_rechecks_all_pending_files_in_one_commit(project, monkeypatch):
    repo = git.Repo(project)
    note = project / "notes.py"
    note.write_text("value = 1\n")
    repo.index.add(["notes.py"])
    head = repo.index.commit("add second editable file")
    coder = make_coder(local_callers=True, local_callers_audit=True)
    coder.add_rel_fname("notes.py")
    second = (
        "notes.py\n```python\n<<<<<<< SEARCH\nvalue = 1\n=======\n"
        "value = 2\n>>>>>>> REPLACE\n```\n"
    )
    fix = FIX_EDIT_BLOCK.replace("return f'{cents", "return  f'{cents")
    fake_send(coder, [EDIT_BLOCK + second, fix])
    prompts = []

    def verify(messages):
        assert repo.head.commit == head
        prompts.append(messages[1]["content"])
        return "VERDICT: FAIL: unexpected currency prefix" if len(prompts) == 1 else "VERDICT: PASS"

    monkeypatch.setattr(coder.local_caller_auditor, "_complete_fn", verify)
    coder.run("update format_price")
    assert len(prompts) == 2
    assert all("+++ b/notes.py" in prompt and "+++ b/pricing.py" in prompt for prompt in prompts)
    assert repo.head.commit.parents == (head,)
    assert not repo.is_dirty()


@pytest.mark.parametrize("line,status", [
    ("4. VERDICT: PASS", "PASS"),
    ("4) VERDICT: PASS", "PASS"),
    ("**VERDICT: PASS**", "PASS"),
    ("4. VERDICT: FAIL: wrong unit", "FAIL"),
    ("4. VERDICT: UNKNOWN: incomplete snippet", "UNKNOWN"),
    ("4. VERDICT: PASS, probably", "UNKNOWN"),
    ("**VERDICT: PASS", "UNKNOWN"),
    ("4. VERDICT: FAIL: wrong unit\nVERDICT: PASS", "UNKNOWN"),
    ("VERDICT: FAIL: wrong unit\n4. VERDICT: PASS", "UNKNOWN"),
])
def test_numbered_final_step_uses_the_same_verdict_grammar(line, status):
    assert parse_audit_verdict(line).status == status


def test_long_fail_reason_truncates_instead_of_becoming_unknown():
    long_reason = "x" * 750
    verdict = parse_audit_verdict(f"Analysis.\nVERDICT: FAIL: {long_reason}")
    assert verdict.status == "FAIL"
    assert len(verdict.reason) == 600
    assert verdict.reason == "x" * 600


def test_contract_hook_allows_quoted_fenced_code_before_trace():
    hook = CallerContractHook(enabled=True)
    hook.begin_turn([SAMPLE_EXCERPT])
    reply = (
        "CALLER_CONTRACT: `pkg/consumer.py` expects:\n"
        "```python\n"
        "raw = format_price(1050)\n"
        "```\n"
        "TRACE: format_price(1050) -> '10.50'.\n"
        + EDIT_BLOCK
    )
    assert hook(reply) is None
    assert hook.format_present is True


def test_complete_caller_audit_retries_transient_litellm_errors(project, monkeypatch):
    from aider.llm import litellm

    coder = make_coder(local_callers=True, local_callers_audit=True)
    calls = []
    ok_resp = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content="VERDICT: PASS"))]
    )

    def flaky_send(**kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            raise litellm.RateLimitError(
                "rate limit",
                llm_provider="openai",
                model="gpt-4",
                response=SimpleNamespace(status_code=429),
            )
        return ("hash", ok_resp)

    monkeypatch.setattr(coder.main_model, "send_completion", flaky_send)
    monkeypatch.setattr("aider.coders.base_coder.time.sleep", lambda s: None)
    assert coder._complete_caller_audit([{"role": "user", "content": "check"}]) == "VERDICT: PASS"
    assert len(calls) == 2


def test_max_reflections_unchanged_when_local_callers_disabled(project):
    baseline = make_coder(local_callers=False, local_callers_audit=False)
    disabled = make_coder(local_callers=False, local_callers_audit=True)
    assert disabled.max_reflections == baseline.max_reflections


def test_read_range_does_not_raise_max_reflections(project):
    baseline = make_coder(local_callers=False, local_callers_audit=False)
    read_range_passive = make_coder(
        local_callers=True,
        local_callers_mode="passive",
        local_callers_audit=False,
        local_callers_read_range=True,
    )
    assert baseline.max_reflections == 3
    assert read_range_passive.max_reflections == 3


def test_strict_contract_mode_passes_through_on_no_evidence_and_enforces_with_evidence(
    project, monkeypatch
):
    repo = git.Repo(project)
    head = repo.head.commit

    # 1. With excerpts=() (NO_EVIDENCE), strict contract mode passes valid edits through.
    _patch_local_callers(monkeypatch, excerpts=())
    no_ev_coder = make_coder(
        local_callers=True,
        local_callers_mode="contract",
        local_callers_policy="strict",
    )
    outputs = []
    no_ev_coder.io.tool_output = lambda *a, **kw: outputs.append(" ".join(str(x) for x in a))
    no_ev_sends = fake_send(no_ev_coder, [EDIT_BLOCK])
    no_ev_coder.run("update format_price")

    assert len(no_ev_sends) == 1
    assert no_ev_coder.local_caller_contract_hook.blocked is False
    assert any("NO_EVIDENCE (pass-through)" in line for line in outputs)
    assert "${cents / 100:.2f}" in (project / "pricing.py").read_text(encoding="utf-8")
    assert repo.head.commit != head
    assert not repo.is_dirty()

    # 2. With non-empty excerpts, strict contract mode still enforces CALLER_CONTRACT + TRACE.
    _patch_local_callers(monkeypatch, excerpts=(SAMPLE_EXCERPT,))
    ev_coder = make_coder(
        local_callers=True,
        local_callers_mode="contract",
        local_callers_policy="strict",
    )
    valid_reply = (
        "CALLER_CONTRACT: pkg/consumer.py calls format_price(1050) expecting '10.50'.\n"
        "TRACE: format_price(1050) -> '10.50'; format_price(0) -> '0.00'.\n"
        + FIX_EDIT_BLOCK
    )
    ev_sends = fake_send(ev_coder, [FIX_EDIT_BLOCK, valid_reply])
    ev_coder.run("restore format_price")

    assert len(ev_sends) == 2
    assert ev_coder.local_caller_contract_hook.rejections == 1
    assert ev_coder.local_caller_contract_hook.blocked is False
    assert "{cents / 100:.2f}" in (project / "pricing.py").read_text(encoding="utf-8")
    assert "${" not in (project / "pricing.py").read_text(encoding="utf-8")


def test_auditor_system_prompt_requires_unknown_on_uninformative_snippets():
    from aider.caller_audit import _AUDITOR_SYSTEM_PROMPT

    prompt_lower = _AUDITOR_SYSTEM_PROMPT.lower()
    assert "verdict: unknown" in prompt_lower
    assert "required" in prompt_lower
    assert "return value" in prompt_lower
    assert "error condition" in prompt_lower
    assert "relevant arguments" in prompt_lower
    assert "bare call" in prompt_lower
    assert "header declaration" in prompt_lower
    assert "guessing" in prompt_lower

    auditor = IsolatedCallerAuditor(lambda msgs: "VERDICT: UNKNOWN: uninformative")
    auditor.begin_turn([SAMPLE_EXCERPT])
    msgs = auditor.build_messages("+return '10.50'")
    assert msgs[0]["content"] == _AUDITOR_SYSTEM_PROMPT


def test_auditor_system_prompt_calibrates_unspecified_conventions_and_smoke_tests():
    from aider.caller_audit import _AUDITOR_SYSTEM_PROMPT

    for heading in (
        "CALLER_EXPECTS",
        "TRACE_REALISTIC",
        "MISMATCH_CHECK",
        "VERDICT: PASS",
        "VERDICT: UNKNOWN: <reason>",
        "VERDICT: FAIL:",
    ):
        assert heading in _AUDITOR_SYSTEM_PROMPT

    prompt_lower = _AUDITOR_SYSTEM_PROMPT.lower()
    assert "sentinel value" in prompt_lower
    assert "formatting rule" in prompt_lower
    assert "repository convention" in prompt_lower
    assert "unspecified" in prompt_lower
    assert "explicitly check, unpack, or branch" in prompt_lower
    assert "minimal smoke tests" in prompt_lower
    assert "changed edge case" in prompt_lower
    assert "arbitrary default" in prompt_lower


def test_caller_audit_module_remains_pure_policy_without_forbidden_imports():
    import ast
    from pathlib import Path

    source = Path(__file__).resolve().parents[2] / "aider" / "caller_audit.py"
    tree = ast.parse(source.read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)

    forbidden_prefixes = ("aider.coders", "aider.local_callers", "litellm", "tree_sitter", "git")
    for mod in imported:
        assert not any(
            mod == prefix or mod.startswith(f"{prefix}.") for prefix in forbidden_prefixes
        ), f"Pure policy module must not import {mod}"
        if mod.startswith("aider.") or mod == "aider":
            assert mod == "aider.hooks", f"Unexpected internal import: {mod}"


def test_reflection_without_new_edits_runs_audit_once_without_double_auditing(project, monkeypatch):
    _patch_local_callers(monkeypatch)
    repo = git.Repo(project)
    head = repo.head.commit

    # 1. Lint reflection followed by a no-edit reply must still run the pending audit and commit.
    coder = make_coder(local_callers=True, local_callers_audit=True)
    coder.auto_lint = True
    lint_calls = []

    def fake_lint(paths):
        lint_calls.append(paths)
        return "false positive lint warning"

    audit_calls = []

    def pass_audit(messages):
        audit_calls.append(messages)
        return "VERDICT: PASS"

    monkeypatch.setattr(coder, "lint_edited", fake_lint)
    monkeypatch.setattr(coder.io, "confirm_ask", lambda *a, **kw: True)
    monkeypatch.setattr(coder.local_caller_auditor, "_complete_fn", pass_audit)
    sends = fake_send(coder, [EDIT_BLOCK, "Already applied, no further changes required."])

    coder.run("update format_price")

    assert len(sends) == 2
    assert len(lint_calls) == 1
    assert len(audit_calls) == 1
    assert "+    return f'${cents / 100:.2f}'" in audit_calls[0][1]["content"]
    assert repo.head.commit != head
    assert not repo.is_dirty()

    # 2. Audit FAIL followed by a no-edit reply must NOT double-audit the unchanged diff.
    fail_head = repo.head.commit
    fail_coder = make_coder(local_callers=True, local_callers_audit=True)
    fail_audit_calls = []

    def fail_audit(messages):
        fail_audit_calls.append(messages)
        return "VERDICT: FAIL: format mismatch"

    monkeypatch.setattr(fail_coder.local_caller_auditor, "_complete_fn", fail_audit)
    fail_sends = fake_send(
        fail_coder,
        [FIX_EDIT_BLOCK, "Cannot satisfy without changing the caller."],
    )

    fail_coder.run("restore format_price")

    assert len(fail_sends) == 2
    assert len(fail_audit_calls) == 1
    assert repo.head.commit == fail_head
    assert repo.is_dirty()


def test_empty_excerpt_incomplete_reported_as_incomplete_not_no_evidence(project):
    # 1. Direct unit checks for CallerContractHook and IsolatedCallerAuditor.
    io = Mock()
    hook = CallerContractHook(enabled=True, max_rejections=2)
    hook.begin_turn((), caller_evidence_status="INCOMPLETE")
    assert hook(EDIT_BLOCK, io=io) is None
    assert hook.blocked is False
    io.tool_output.assert_called_once_with(
        "Local caller contract check: INCOMPLETE (no excerpts; pass-through)"
    )

    audit_io = Mock()
    complete_fn = Mock(return_value="VERDICT: PASS")
    auditor = IsolatedCallerAuditor(complete_fn)
    auditor.begin_turn((), caller_evidence_status="INCOMPLETE")
    verdict = auditor.audit("+    return '10.50'", io=audit_io)
    assert verdict == AuditVerdict(
        "UNKNOWN", "INCOMPLETE: caller evidence incomplete (no excerpts)"
    )
    complete_fn.assert_not_called()
    audit_io.tool_output.assert_called_once_with(
        "Local caller audit: UNKNOWN - INCOMPLETE: caller evidence incomplete (no excerpts)"
    )

    # 2. End-to-end Coder turn with an oversized candidate file (empty excerpts + INCOMPLETE):
    # contract hook and auditor must report INCOMPLETE, never NO_EVIDENCE.
    repo = git.Repo(project)
    padding = "\n".join(f"# pad {i:04d} " + ("x" * 64) for i in range(2200))
    (project / "pkg" / "consumer.py").write_text(
        f"from pricing import format_price\n{padding}\nraw = format_price(1050)\n",
        encoding="utf-8",
    )
    repo.index.add(["pkg/consumer.py"])
    repo.index.commit("make consumer oversized")

    coder = make_coder(
        local_callers=True,
        local_callers_mode="contract",
        local_callers_audit=True,
    )
    outputs = []
    coder.io.tool_output = lambda *a, **kw: outputs.append(" ".join(str(x) for x in a))
    audit_complete = Mock(return_value="VERDICT: PASS")
    coder.local_caller_auditor._complete_fn = audit_complete
    fake_send(coder, [EDIT_BLOCK])

    coder.run("update format_price")

    assert coder._last_caller_result is not None
    assert coder._last_caller_result.status == "INCOMPLETE"
    assert coder._last_caller_result.excerpts == ()
    assert any(
        "Local caller contract check: INCOMPLETE (no excerpts; pass-through)" in line
        for line in outputs
    )
    assert not any("Local caller contract check: NO_EVIDENCE" in line for line in outputs)
    assert any(
        "Local caller audit: UNKNOWN - INCOMPLETE: caller evidence incomplete (no excerpts)"
        in line
        for line in outputs
    )
    assert not any("Local caller audit: UNKNOWN - NO_EVIDENCE" in line for line in outputs)
    audit_complete.assert_not_called()


def test_auditor_system_prompt_has_mixed_class_few_shot_calibration_examples():
    import re
    from aider.caller_audit import _AUDITOR_SYSTEM_PROMPT

    marker = "Calibration examples"
    assert marker in _AUDITOR_SYSTEM_PROMPT
    examples_block = _AUDITOR_SYSTEM_PROMPT.split(marker, 1)[1]

    # Every example follows the 4-part structured format.
    assert examples_block.count("CALLER_EXPECTS:") == 5
    assert examples_block.count("TRACE_REALISTIC:") == 5
    assert examples_block.count("MISMATCH_CHECK:") == 5

    verdict_classes = re.findall(r"^VERDICT:\s*(PASS|FAIL|UNKNOWN)\b", examples_block, re.M)
    assert verdict_classes == ["UNKNOWN", "PASS", "UNKNOWN", "FAIL", "UNKNOWN"]
    # Classes are interleaved rather than grouped consecutively.
    assert all(a != b for a, b in zip(verdict_classes, verdict_classes[1:]))

    lower = examples_block.lower()
    # Covers opaque consumer, coarse errno == 0 check, homonymous symbol collision,
    # concrete FAIL, and verified PASS.
    assert "opaque" in lower and "hash" in lower and "===" in examples_block
    assert "errno == 0" in lower and "einval" in lower and "erange" in lower
    assert "version::fmt" in lower and "error::fmt" in lower
    assert "homonymous" in lower
    assert "format_price(1050)" in examples_block
    assert "deadline_ms" in examples_block
    # Prompt overhead stays modest.
    assert len(_AUDITOR_SYSTEM_PROMPT) < 8000


def test_format_audit_response_tail_handles_whitespace_bounds_and_empty_inputs():
    assert format_audit_response_tail(None) == ""
    assert format_audit_response_tail("") == ""
    assert format_audit_response_tail("   \n\t  ") == ""
    assert format_audit_response_tail("VERDICT: PASS", max_chars=0) == ""
    assert format_audit_response_tail("VERDICT: PASS", max_chars=-10) == ""

    multiline = (
        "CALLER_EXPECTS: exact decimal\n\n"
        "  TRACE_REALISTIC: 1050 -> '10.50'\n"
        "VERDICT: PASS\n"
    )
    formatted = format_audit_response_tail(multiline)
    assert "\n" not in formatted
    assert formatted == (
        "CALLER_EXPECTS: exact decimal TRACE_REALISTIC: 1050 -> '10.50' VERDICT: PASS"
    )

    long_text = "A" * 200 + " MISMATCH_CHECK: ok VERDICT: PASS"
    clipped = format_audit_response_tail(long_text, max_chars=40)
    assert len(clipped) == 40
    assert clipped.startswith("...")
    assert clipped.endswith("MISMATCH_CHECK: ok VERDICT: PASS")

    assert format_audit_response_tail("abcdef", max_chars=6) == "abcdef"
    assert format_audit_response_tail("abcdef", max_chars=3) == "def"


def test_auditor_last_response_tail_tracks_only_llm_responses_and_resets():
    responses = iter(
        [
            "CALLER_EXPECTS: plain string\nMISMATCH_CHECK: ok\nVERDICT: PASS",
            "CALLER_EXPECTS: no prefix\nMISMATCH_CHECK: '$' added\nVERDICT: FAIL: currency prefix",
            "CALLER_EXPECTS: opaque hash\nMISMATCH_CHECK: unspecified\nVERDICT: UNKNOWN: opaque",
        ]
    )
    auditor = IsolatedCallerAuditor(lambda msgs: next(responses), max_audits=3)
    assert auditor.last_response_tail == ""

    # Pre-call deterministic NO_EVIDENCE gate leaves tail empty.
    auditor.begin_turn(())
    assert auditor.audit("+x = 1").status == "UNKNOWN"
    assert auditor.last_response_tail == ""

    # Pre-call deterministic INCOMPLETE gate leaves tail empty.
    auditor.begin_turn((), caller_evidence_status="INCOMPLETE")
    assert auditor.audit("+x = 1").status == "UNKNOWN"
    assert auditor.last_response_tail == ""

    # LLM PASS, FAIL, and UNKNOWN each populate last_response_tail.
    auditor.begin_turn([SAMPLE_EXCERPT])
    assert auditor.audit("+a = 1").status == "PASS"
    assert "CALLER_EXPECTS: plain string" in auditor.last_response_tail
    assert "VERDICT: PASS" in auditor.last_response_tail

    assert auditor.audit("+a = 2").status == "FAIL"
    assert "MISMATCH_CHECK: '$' added" in auditor.last_response_tail
    assert "VERDICT: FAIL: currency prefix" in auditor.last_response_tail

    assert auditor.audit("+a = 3").status == "UNKNOWN"
    assert "VERDICT: UNKNOWN: opaque" in auditor.last_response_tail

    # Budget-exhausted deterministic gate clears prior tail.
    assert auditor.audit("+a = 4").status == "UNKNOWN"
    assert auditor.last_response_tail == ""

    # Incomplete excerpt flag clears tail and does not call LLM.
    incomplete_excerpt = FakeExcerpt(
        path="pkg/consumer.py",
        start_line=12,
        symbol="format_price",
        code="raw = format_price(1050)\n",
        incomplete=True,
    )
    auditor.begin_turn([incomplete_excerpt])
    assert auditor.audit("+a = 5").status == "UNKNOWN"
    assert auditor.last_response_tail == ""

    # begin_turn resets last_response_tail after an LLM response.
    auditor_reset = IsolatedCallerAuditor(lambda msgs: "MISMATCH_CHECK: ok\nVERDICT: PASS")
    auditor_reset.begin_turn([SAMPLE_EXCERPT])
    assert auditor_reset.audit("+a = 1").status == "PASS"
    assert auditor_reset.last_response_tail != ""
    auditor_reset.begin_turn([SAMPLE_EXCERPT])
    assert auditor_reset.last_response_tail == ""


@pytest.mark.parametrize(
    "reply, expected_status_line, expected_tail_snippet",
    [
        (
            "CALLER_EXPECTS: exact decimal\nMISMATCH_CHECK: matches\nVERDICT: PASS",
            "Local caller audit: PASS",
            "MISMATCH_CHECK: matches VERDICT: PASS",
        ),
        (
            "CALLER_EXPECTS: no '$'\nMISMATCH_CHECK: prefix breaks assert\nVERDICT: FAIL: bad '$'",
            "Local caller audit: FAIL - bad '$'",
            "MISMATCH_CHECK: prefix breaks assert VERDICT: FAIL: bad '$'",
        ),
        (
            "CALLER_EXPECTS: opaque consumer\nMISMATCH_CHECK: unspecified\nVERDICT: UNKNOWN: opaque",
            "Local caller audit: UNKNOWN - opaque",
            "MISMATCH_CHECK: unspecified VERDICT: UNKNOWN: opaque",
        ),
    ],
)
def test_coder_finish_audit_logs_response_tail_for_all_llm_verdicts_under_trial_usage(
    project, monkeypatch, reply, expected_status_line, expected_tail_snippet
):
    monkeypatch.setenv("AIDER_TRIAL_USAGE", "1")
    _patch_local_callers(monkeypatch)
    coder = make_coder(local_callers=True, local_callers_audit=True)
    outputs = []
    coder.io.tool_output = lambda *a, **kw: outputs.append(" ".join(str(x) for x in a))
    monkeypatch.setattr(coder.local_caller_auditor, "_complete_fn", lambda msgs: reply)
    fake_send(coder, [EDIT_BLOCK, "No further edits."])

    coder.run("update format_price")

    assert expected_status_line in outputs
    tail_lines = [line for line in outputs if line.startswith("Audit response tail: ")]
    assert len(tail_lines) == 1
    assert expected_tail_snippet in tail_lines[0]
    assert "\n" not in tail_lines[0]


def test_coder_finish_audit_tail_omitted_on_no_evidence_and_when_quiet(project, monkeypatch):
    # 1. Deterministic NO_EVIDENCE UNKNOWN must NOT emit Audit response tail even with AIDER_TRIAL_USAGE=1.
    monkeypatch.setenv("AIDER_TRIAL_USAGE", "1")
    _patch_local_callers(monkeypatch, excerpts=())
    coder_no_ev = make_coder(local_callers=True, local_callers_audit=True)
    no_ev_outputs = []
    coder_no_ev.io.tool_output = lambda *a, **kw: no_ev_outputs.append(
        " ".join(str(x) for x in a)
    )
    audit_fn = Mock(return_value="VERDICT: PASS")
    monkeypatch.setattr(coder_no_ev.local_caller_auditor, "_complete_fn", audit_fn)
    fake_send(coder_no_ev, [EDIT_BLOCK])

    coder_no_ev.run("update format_price")

    assert "Local caller audit: UNKNOWN - NO_EVIDENCE" in no_ev_outputs
    assert not any(line.startswith("Audit response tail:") for line in no_ev_outputs)
    audit_fn.assert_not_called()

    # 2. Quiet mode (verbose=False and AIDER_TRIAL_USAGE unset) omits Audit response tail,
    # while verbose=True emits it on PASS.
    monkeypatch.delenv("AIDER_TRIAL_USAGE", raising=False)
    _patch_local_callers(monkeypatch, excerpts=(SAMPLE_EXCERPT,))

    quiet_coder = make_coder(local_callers=True, local_callers_audit=True, verbose=False)
    quiet_outputs = []
    quiet_coder.io.tool_output = lambda *a, **kw: quiet_outputs.append(
        " ".join(str(x) for x in a)
    )
    monkeypatch.setattr(
        quiet_coder.local_caller_auditor,
        "_complete_fn",
        lambda msgs: "MISMATCH_CHECK: ok\nVERDICT: PASS",
    )
    fake_send(quiet_coder, [FIX_EDIT_BLOCK])
    quiet_coder.run("restore format_price")

    assert "Local caller audit: PASS" in quiet_outputs
    assert not any(line.startswith("Audit response tail:") for line in quiet_outputs)

    verbose_coder = make_coder(local_callers=True, local_callers_audit=True, verbose=True)
    verbose_outputs = []
    verbose_coder.io.tool_output = lambda *a, **kw: verbose_outputs.append(
        " ".join(str(x) for x in a)
    )
    monkeypatch.setattr(
        verbose_coder.local_caller_auditor,
        "_complete_fn",
        lambda msgs: "MISMATCH_CHECK: ok\nVERDICT: PASS",
    )
    fake_send(verbose_coder, [EDIT_BLOCK])
    verbose_coder.run("update format_price")

    assert "Local caller audit: PASS" in verbose_outputs
    assert any(
        line.startswith("Audit response tail: ") and "MISMATCH_CHECK: ok VERDICT: PASS" in line
        for line in verbose_outputs
    )


def test_auditor_coarse_status_out_param_regression_and_prompt_contract():
    from aider.caller_audit import _AUDITOR_SYSTEM_PROMPT

    prompt_lower = _AUDITOR_SYSTEM_PROMPT.lower()
    assert "rc != 0" in prompt_lower
    assert "< 0" in prompt_lower
    assert "errno == 0" in prompt_lower
    assert "out-parameter" in prompt_lower
    assert "specific error code" in prompt_lower
    assert "never sufficient for pass" in prompt_lower
    # Keep held-out calibration symbols out of the system prompt.
    for held_out in ("cfg_load_port", "out_port", "listen_port", "net_boot"):
        assert held_out not in _AUDITOR_SYSTEM_PROMPT

    coarse_excerpt = FakeExcerpt(
        path="src/net_boot.c",
        start_line=41,
        symbol="cfg_load_port",
        code=(
            "int rc = cfg_load_port(env_port, &listen_port);\n"
            "if (rc != 0) {\n"
            "    log_boot_failure(env_port);\n"
            "    return 1;\n"
            "}\n"
            "bind_listener(listen_port);\n"
        ),
    )
    diff_text = (
        "--- a/src/cfg_port.c\n"
        "+++ b/src/cfg_port.c\n"
        "@@ -4,4 +4,11 @@ int cfg_load_port(const char *raw, int *out_port) {\n"
        "+    for (const char *p = raw; *p; ++p) {\n"
        "+        if (*p < '0' || *p > '9') {\n"
        "+            *out_port = -1;\n"
        "+            return -22;\n"
        "+        }\n"
        "+    }\n"
    )
    captured = []

    def fake_complete(messages):
        captured.append(messages)
        return (
            "1. CALLER_EXPECTS: Caller only checks `rc != 0` and never inspects "
            "`-22` or `*out_port = -1`.\n"
            '2. TRACE_REALISTIC: `cfg_load_port("8080", &listen_port)` -> 0; '
            '`"80x"` -> -22, `*out_port = -1`.\n'
            "3. MISMATCH_CHECK: Coarse `rc != 0` check does not verify `-22` or "
            "`*out_port = -1`.\n"
            "VERDICT: UNKNOWN: coarse `rc != 0` check does not verify `-22` "
            "or `*out_port = -1`"
        )

    auditor = IsolatedCallerAuditor(fake_complete)
    auditor.begin_turn([coarse_excerpt])
    verdict = auditor.audit(
        diff_text,
        task="Update cfg_load_port to reject non-numeric port strings with an error code.",
    )
    assert verdict.status == "UNKNOWN"
    assert "rc != 0" in verdict.reason
    assert len(captured) == 1
    assert "*out_port = -1;" in captured[0][1]["content"]
    assert "if (rc != 0)" in captured[0][1]["content"]

    # Concrete contradictions remain eligible for FAIL and fully checked behavior for PASS.
    strict_excerpt = FakeExcerpt(
        path="src/net_boot.c",
        start_line=41,
        symbol="cfg_load_port",
        code=(
            "int rc = cfg_load_port(env_port, &listen_port);\n"
            "if (rc == -22 && listen_port == -1) return 1;\n"
            "bind_listener(listen_port);\n"
        ),
    )
    pass_auditor = IsolatedCallerAuditor(
        lambda msgs: (
            "1. CALLER_EXPECTS: Caller explicitly checks `rc == -22` and `listen_port == -1`.\n"
            "2. TRACE_REALISTIC: `\"80x\"` -> rc=-22, *out_port=-1.\n"
            "3. MISMATCH_CHECK: Exact code and sentinel match caller checks.\n"
            "VERDICT: PASS"
        )
    )
    pass_auditor.begin_turn([strict_excerpt])
    assert pass_auditor.audit(diff_text, task="Reject non-numeric port strings.").status == "PASS"

    fail_auditor = IsolatedCallerAuditor(
        lambda msgs: (
            "1. CALLER_EXPECTS: Caller checks `rc == -22`.\n"
            "2. TRACE_REALISTIC: `\"80x\"` -> returns -1 instead of -22.\n"
            "3. MISMATCH_CHECK: Return code mismatch breaks caller branch.\n"
            "VERDICT: FAIL: \"80x\" -> returns -1 -> skips rc == -22 check -> return -22"
        )
    )
    fail_auditor.begin_turn([strict_excerpt])
    fail_verdict = fail_auditor.audit(
        diff_text.replace("return -22;", "return -1;"),
        task="Reject non-numeric port strings.",
    )
    assert fail_verdict.status == "FAIL"
    assert "-22" in fail_verdict.reason


def test_auditor_deterministic_gates_independent_and_zero_calls_even_with_supplementary():
    complete_fn = Mock(return_value="VERDICT: PASS")
    auditor = IsolatedCallerAuditor(complete_fn, max_audits=6)
    sup_facts = [{"kind": "project-fact", "source": "fact_1", "content": "Port must be numeric."}]
    sup_ranges = [
        {
            "kind": "read-range",
            "source": "src/cfg_port.c:1-10",
            "content": "int cfg_load_port();",
        }
    ]

    # 1. NO_EVIDENCE: 0 model calls even when supplementary facts/read-ranges are attached.
    auditor.begin_turn((), facts=sup_facts, read_ranges=sup_ranges)
    v_no_ev = auditor.audit("+int x = 1;")
    assert v_no_ev == AuditVerdict("UNKNOWN", "NO_EVIDENCE")

    # 2. INCOMPLETE (empty excerpts): 0 model calls.
    auditor.begin_turn(
        (), facts=sup_facts, read_ranges=sup_ranges, caller_evidence_status="INCOMPLETE"
    )
    v_inc_empty = auditor.audit("+int x = 1;")
    assert v_inc_empty == AuditVerdict(
        "UNKNOWN", "INCOMPLETE: caller evidence incomplete (no excerpts)"
    )

    # 3. INCOMPLETE (flagged excerpt): 0 model calls.
    inc_excerpt = FakeExcerpt(
        "pkg/consumer.py", 12, "format_price", "raw = format_price(1050)", incomplete=True
    )
    auditor.begin_turn([inc_excerpt], facts=sup_facts, read_ranges=sup_ranges)
    v_inc_flag = auditor.audit("+int x = 1;")
    assert v_inc_flag == AuditVerdict("UNKNOWN", "INCOMPLETE: caller evidence")

    # 4. INCOMPLETE (report-level status with clean excerpt): 0 model calls.
    auditor.begin_turn(
        [SAMPLE_EXCERPT],
        facts=sup_facts,
        read_ranges=sup_ranges,
        caller_evidence_status="INCOMPLETE",
    )
    v_inc_status = auditor.audit("+int x = 1;")
    assert v_inc_status == AuditVerdict("UNKNOWN", "INCOMPLETE: caller evidence")

    # 5. SEARCH_ERROR: ERROR status and 0 model calls.
    auditor.begin_turn([SAMPLE_EXCERPT], facts=sup_facts, read_ranges=sup_ranges, search_error=True)
    v_err = auditor.audit("+int x = 1;")
    assert v_err == AuditVerdict("ERROR", "SEARCH_ERROR")

    complete_fn.assert_not_called()
    assert auditor.audits_run == 0

    # CallerContractHook format gate remains distinct from semantic authorization on exhaustion.
    strict_hook = CallerContractHook(enabled=True, max_rejections=0, advisory=False)
    strict_hook.begin_turn([SAMPLE_EXCERPT], facts=sup_facts, read_ranges=sup_ranges)
    strict_io = Mock()
    assert strict_hook(EDIT_BLOCK, io=strict_io) == ResponseHookResult()
    assert strict_hook.blocked is True
    assert strict_hook.format_present is False
    strict_io.tool_output.assert_called_once_with(
        "Local caller contract check: BLOCKED (enforcement exhausted)"
    )

    advisory_hook = CallerContractHook(enabled=True, max_rejections=0, advisory=True)
    advisory_hook.begin_turn([SAMPLE_EXCERPT], facts=sup_facts, read_ranges=sup_ranges)
    advisory_io = Mock()
    assert advisory_hook(EDIT_BLOCK, io=advisory_io) is None
    assert advisory_hook.blocked is False
    assert advisory_hook.format_present is False
    advisory_io.tool_output.assert_called_once_with(
        "Local caller contract check: ENFORCEMENT_EXHAUSTED"
    )
