"""Deterministic regressions for Issue #10: duplicate/unbounded test output in context."""

from types import SimpleNamespace
from unittest import mock

import pytest

from aider.commands import MAX_COMMAND_OUTPUT_CHARS, Commands, bound_command_output
from aider.io import InputOutput

BIG = "HEAD-MARK\n" + ("x" * 200_000) + "\nTAIL-MARK"


@pytest.fixture
def setup(tmp_path):
    io = InputOutput(pretty=False, fancy_input=False, yes=True)
    hooks = []
    coder = SimpleNamespace(
        root=str(tmp_path),
        cur_messages=[],
        test_cmd=None,
        test_result_hooks=[object()],
        main_model=SimpleNamespace(token_count=lambda text: len(text) // 4),
        handle_test_result_hooks=hooks.append,
    )
    return Commands(io, coder), coder, hooks


def _run(output, status):
    return mock.patch("aider.commands.run_cmd", return_value=(status, output))


def test_repeated_auto_failures_do_not_grow_chat_history(setup):
    commands, coder, _ = setup
    with _run("boom FAILED", 1):
        results = [commands.cmd_test("pytest", inject=False) for _ in range(3)]
    assert coder.cur_messages == []
    for msg in results:
        assert msg.count("boom FAILED") == 1


def test_auto_failure_message_is_returned_once_and_bounded(setup):
    commands, coder, _ = setup
    with _run(BIG, 1):
        msg = commands.cmd_test("pytest", inject=False)
    assert msg and "HEAD-MARK" in msg and "TAIL-MARK" in msg
    assert "characters omitted" in msg
    assert len(msg) < MAX_COMMAND_OUTPUT_CHARS + 1000
    assert coder.cur_messages == []


def test_hooks_still_observe_exit_status_and_output(setup):
    commands, _, hooks = setup
    with _run("boom FAILED", 3):
        commands.cmd_test("pytest", inject=False)
    assert len(hooks) == 1
    assert hooks[0].exit_status == 3
    assert "boom FAILED" in hooks[0].output


def test_success_returns_none_and_adds_nothing(setup):
    commands, coder, hooks = setup
    with _run("all good", 0):
        assert commands.cmd_test("pytest", inject=False) is None
        assert commands.cmd_test("pytest") is None
    assert coder.cur_messages == []
    assert len(hooks) == 2 and all(h.exit_status == 0 for h in hooks)


def test_manual_test_command_injects_exactly_once_bounded(setup):
    commands, coder, _ = setup
    with _run(BIG, 1):
        msg = commands.cmd_test("pytest")
    assert msg
    assert [m["role"] for m in coder.cur_messages] == ["user", "assistant"]
    content = coder.cur_messages[0]["content"]
    assert content.count("TAIL-MARK") == 1
    assert len(content) < MAX_COMMAND_OUTPUT_CHARS + 1000


def test_manual_run_keeps_confirm_flow_and_full_output_for_small_commands(setup):
    commands, coder, _ = setup
    with _run("small output", 0):
        commands.cmd_run("echo hi", add_on_nonzero_exit=False)
    assert "small output" in coder.cur_messages[0]["content"]
    assert "omitted" not in coder.cur_messages[0]["content"]


def test_bound_command_output_boundaries():
    exact = "a" * MAX_COMMAND_OUTPUT_CHARS
    assert bound_command_output(exact) == exact
    assert bound_command_output(None) is None
    over = bound_command_output(exact + "b")
    assert over.endswith("b") and "omitted" in over
