"""Full DAEDAL Coder + Oracle + GRACE + hooks + #10 composition tests.

Covers WP7 cases: #1, #2, #3, #4, #23, #24, #28, #29, #30, and #31.

All tests use ``FakeGraceTransport`` and ``httpx.MockTransport`` — zero real
subprocesses, zero network calls, and zero LLM calls.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import git
import httpx
import pytest

from aider.args import get_parser
from aider.coders import Coder
from aider.grace import (
    GraceConfig,
    GraceEditHook,
    GraceQueryRequest,
    GraceRecord,
    GraceSession,
    GraceTestHook,
    apply_combined_context_budget,
    create_grace_provider,
)
from aider.hooks import MAX_TEST_OUTPUT_CHARS, EditProposal, ResponseHookResult, TestRunObservation
from aider.io import InputOutput
from aider.caller_audit import CallerContractHook
from aider.models import Model
from aider.oracle import OracleConfig, create_oracle_provider


# ---------------------------------------------------------------------------
# Fixtures & Helpers
# ---------------------------------------------------------------------------


def make_fact(
    record_id: str = "fact-1",
    *,
    claim: str = "Preserve greeting contract.",
    scope: str = "greeting.py",
    must_link: list[str] | None = None,
) -> dict[str, Any]:
    item: dict[str, Any] = {
        "id": record_id,
        "claim": claim,
        "scope": scope,
        "lifecycle_status": "active",
        "eligibility_result": "current",
    }
    if must_link is not None:
        item["must_link"] = list(must_link)
    return item


def make_episode(
    record_id: str = "ep-1",
    *,
    action: str = "Verify greeting tests before editing.",
    scope: str = "greeting.py",
    confirmation_basis: str = "applies_when_verified",
    must_link: list[str] | None = None,
) -> dict[str, Any]:
    item: dict[str, Any] = {
        "id": record_id,
        "trigger": "Editing greeting.py",
        "observation": "Greeting format changed",
        "action": action,
        "verification_and_limits": "Verified in tests",
        "scope": scope,
        "lifecycle_status": "active",
        "eligibility_result": "current",
        "applicability_result": "applicable_advice",
        "confirmation_basis": confirmation_basis,
    }
    if must_link is not None:
        item["must_link"] = list(must_link)
    return item


def make_payload(
    *,
    selected: list[dict[str, Any]] | None = None,
    applicable_advice: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "status": "ok",
        "response_schema_version": 3,
        "selected": list(selected or []),
        "applicable_advice": list(applicable_advice or []),
        "withheld": [],
        "candidate_previews": [],
        "budget": {},
    }


class FakeGraceTransport:
    """In-memory deterministic GraceTransport with call recording."""

    def __init__(self, payload: dict[str, Any] | None = None, *, fail_if_called: bool = False):
        self.payload = payload if payload is not None else make_payload(selected=[make_fact()])
        self.fail_if_called = fail_if_called
        self.query_requests: list[GraceQueryRequest] = []
        self.rebuild_calls: list[str] = []

    def query(self, request: GraceQueryRequest) -> dict[str, Any]:
        if self.fail_if_called:
            raise AssertionError("GRACE transport should not have been called")
        self.query_requests.append(request)
        return self.payload

    def get(self, store_path: str, record_ids: tuple[str, ...], *, source_root: str | None = None):
        if self.fail_if_called:
            raise AssertionError("GRACE transport should not have been called")
        return {"status": "ok", "records": []}

    def verify_cache(self, store_path: str, *, source_root: str | None = None):
        if self.fail_if_called:
            raise AssertionError("GRACE transport should not have been called")
        return {"status": "ok"}

    def rebuild_cache(self, repo_root: str) -> str:
        if self.fail_if_called:
            raise AssertionError("GRACE transport should not have been called")
        self.rebuild_calls.append(repo_root)
        return "rebuilt"


def make_adaptive_oracle(*, require_search: bool = False):
    requests: list[str] = []
    sources = ("clean-architecture", "think-python", "httpx-timeouts")

    def handle(request):
        if request.method == "GET":
            requests.append("catalog")
            return httpx.Response(
                200,
                json={"sources": [{"source": f"/data/{s}/book.txt"} for s in sources]},
            )
        payload = json.loads(request.content)
        requests.append(payload["source"])
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "id": payload["source"] + "-passage",
                        "text": "Keep domain boundaries explicit.",
                        "source": f'/data/{payload["source"]}/book.txt',
                        "source_uri": "https://example.org/reference",
                        "title": "Reference",
                        "citation": "Reference, page 3",
                        "page": 3,
                        "line_start": None,
                        "line_end": None,
                    }
                ]
            },
        )

    provider = create_oracle_provider(
        OracleConfig(enabled=True, max_context_tokens=12000, require_search=require_search),
        transport=httpx.MockTransport(handle),
    )
    return provider, requests


@pytest.fixture
def model(monkeypatch):
    monkeypatch.setattr(
        Model,
        "get_model_info",
        lambda *a: {
            "max_input_tokens": 100000,
            "max_output_tokens": 8192,
        },
    )
    monkeypatch.setattr(Model, "validate_environment", lambda *a: {})
    result = Model("gpt-4", weak_model=False, editor_model=False)
    monkeypatch.setattr(result, "token_count", len)
    result.weak_model = result
    result.weak_model_name = result.name
    return result


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    test_home = tmp_path / "home"
    test_home.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: test_home))
    for name in tuple(os.environ):
        if name.startswith("AIDER_"):
            monkeypatch.delenv(name)
    monkeypatch.setenv("AIDER_ANALYTICS", "false")
    monkeypatch.setattr("webbrowser.open", Mock())

    repo = git.Repo.init(tmp_path)
    with repo.config_writer() as config:
        config.set_value("user", "name", "GRACE Composition Test")
        config.set_value("user", "email", "grace-comp@example.invalid")

    (tmp_path / "greeting.py").write_text('print("before")\n', encoding="utf-8")
    (tmp_path / "other.py").write_text("# readonly reference\n", encoding="utf-8")
    mem_dir = tmp_path / "memory"
    mem_dir.mkdir()
    (mem_dir / "facts.jsonl").write_text('{"id": "fact-1"}\n', encoding="utf-8")
    (mem_dir / "episodes.jsonl").write_text('{"id": "ep-1"}\n', encoding="utf-8")
    (mem_dir / "store.jsonl").write_text('{"derived": true}\n', encoding="utf-8")

    repo.index.add(["greeting.py", "other.py", "memory/facts.jsonl", "memory/episodes.jsonl"])
    repo.index.commit("Initial fixture")
    return tmp_path, repo


def make_coder(
    model,
    *,
    oracle_provider=None,
    grace_provider=None,
    edit_format: str = "whole",
    **kwargs,
):
    return Coder.create(
        main_model=model,
        edit_format=edit_format,
        fnames=["greeting.py"],
        io=InputOutput(yes=True, pretty=False, fancy_input=False),
        oracle_provider=oracle_provider,
        grace_provider=grace_provider,
        auto_commits=False,
        auto_lint=False,
        auto_test=kwargs.pop("auto_test", False),
        stream=False,
        map_tokens=0,
        detect_urls=False,
        **kwargs,
    )


# ---------------------------------------------------------------------------
# WP7 #1: GRACE disabled (--no-grace) message & execution equivalence
# ---------------------------------------------------------------------------


def test_wp7_01_grace_disabled_message_and_execution_equivalence(project, model, monkeypatch):
    """WP7 #1: --no-grace performs 0 subprocesses, 0 GRACE probes, and produces byte-identical messages."""
    parser = get_parser([], None)
    assert parser.parse_args([]).grace is False
    assert parser.parse_args(["--no-grace"]).grace is False

    # Guard against any GRACE subprocess execution.
    real_run = subprocess.run

    def guarded_run(cmd, *args, **kwargs):
        cmd_str = " ".join(str(part) for part in cmd) if isinstance(cmd, (list, tuple)) else str(cmd)
        assert "memory_core" not in cmd_str and "load_store" not in cmd_str
        return real_run(cmd, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", guarded_run)

    baseline_coder = make_coder(model, grace_provider=None)
    disabled_transport = FakeGraceTransport(fail_if_called=True)
    disabled_grace = create_grace_provider(
        GraceConfig(enabled=False), transport=disabled_transport
    )
    disabled_coder = make_coder(model, grace_provider=disabled_grace)

    baseline_msgs = baseline_coder.format_messages().all_messages()
    disabled_msgs = disabled_coder.format_messages().all_messages()
    assert disabled_msgs == baseline_msgs
    assert disabled_transport.query_requests == []
    assert disabled_coder.last_context_budget_ledger is None


# ---------------------------------------------------------------------------
# WP7 #2: Oracle-only (--oracle --no-grace) unchanged
# ---------------------------------------------------------------------------


def test_wp7_02_oracle_only_without_grace_unchanged(project, model, monkeypatch):
    """WP7 #2: Oracle-only (--oracle --no-grace) delivers Oracle evidence with no GRACE side effects."""
    oracle, _ = make_adaptive_oracle()
    coder = make_coder(model, oracle_provider=oracle, grace_provider=None)

    captured_messages = []

    def send(messages, functions=None):
        captured_messages.append(messages)
        coder.partial_response_content = 'greeting.py\n```python\nprint("oracle-only")\n```\n'
        coder.partial_response_function_call = None
        return iter(())

    monkeypatch.setattr(coder, "send", send)
    coder.run("Update greeting")

    combined = "\n".join(m.get("content") or "" for m in captured_messages[0])
    assert "<oracle_evidence>" in combined
    assert "<grace_memory>" not in combined
    assert coder.last_context_budget_ledger is None
    assert (project[0] / "greeting.py").read_text(encoding="utf-8") == 'print("oracle-only")\n'


# ---------------------------------------------------------------------------
# WP7 #3: GRACE-only (--no-oracle --grace) delivers governed memory independently
# ---------------------------------------------------------------------------


def test_wp7_03_grace_only_delivers_governed_memory_independently(project, model, monkeypatch):
    """WP7 #3: GRACE-only (--no-oracle --grace) delivers governed memory without Oracle."""
    transport = FakeGraceTransport(
        payload=make_payload(selected=[make_fact("fact-solo", claim="Solo GRACE invariant")])
    )
    grace = create_grace_provider(GraceConfig(enabled=True, mode="early"), transport=transport)
    coder = make_coder(model, oracle_provider=None, grace_provider=grace)

    captured_messages = []

    def send(messages, functions=None):
        captured_messages.append(messages)
        coder.partial_response_content = 'greeting.py\n```python\nprint("grace-only")\n```\n'
        coder.partial_response_function_call = None
        return iter(())

    monkeypatch.setattr(coder, "send", send)
    coder.run("Update greeting with GRACE")

    combined = "\n".join(m.get("content") or "" for m in captured_messages[0])
    assert "<grace_memory>" in combined
    assert "Solo GRACE invariant" in combined
    assert "<oracle_evidence>" not in combined
    assert len(transport.query_requests) == 1
    assert (project[0] / "greeting.py").read_text(encoding="utf-8") == 'print("grace-only")\n'


# ---------------------------------------------------------------------------
# WP7 #4: Oracle + GRACE composed deterministic ordering & zero cross-contamination
# ---------------------------------------------------------------------------


def test_wp7_04_oracle_and_grace_composed_ordering_and_isolation(project, model, monkeypatch):
    """WP7 #4: Oracle + GRACE compose deterministically as oracle_msgs + grace_msgs + readonly_files."""
    oracle, _ = make_adaptive_oracle()
    transport = FakeGraceTransport(
        payload=make_payload(selected=[make_fact("fact-comp", claim="Composed GRACE fact")])
    )
    grace = create_grace_provider(GraceConfig(enabled=True, mode="early"), transport=transport)
    coder = make_coder(
        model,
        oracle_provider=oracle,
        grace_provider=grace,
        read_only_fnames=["other.py"],
    )

    def send(messages, functions=None):
        coder.partial_response_content = "No edits needed."
        coder.partial_response_function_call = None
        return iter(())

    monkeypatch.setattr(coder, "send", send)
    coder.run("Inspect greeting")

    chunks = coder.format_messages()
    ro_contents = [m.get("content") or "" for m in chunks.readonly_files]

    oracle_idx = next(i for i, c in enumerate(ro_contents) if "<oracle_evidence>" in c)
    grace_idx = next(i for i, c in enumerate(ro_contents) if "<grace_memory>" in c)
    readonly_idx = next(i for i, c in enumerate(ro_contents) if "other.py" in c)

    assert oracle_idx < grace_idx < readonly_idx
    assert "<grace_memory>" not in ro_contents[oracle_idx]
    assert "<oracle_evidence>" not in ro_contents[grace_idx]
    assert "Composed GRACE fact" in ro_contents[grace_idx]


# ---------------------------------------------------------------------------
# WP7 #23: Coder.create(from_coder=...) cloning shares GraceSession without duplicates
# ---------------------------------------------------------------------------


def test_wp7_23_coder_clone_shares_grace_session_without_duplicate_queries_or_hooks(
    project, model
):
    """WP7 #23: Cloning / architect-editor handoff shares GraceSession without duplicate queries or hooks."""
    # Event mode: verify no duplicate GraceEditHook or GraceTestHook on clone.
    event_transport = FakeGraceTransport()
    event_grace = create_grace_provider(
        GraceConfig(enabled=True, mode="event"), transport=event_transport
    )
    coder_event = make_coder(model, grace_provider=event_grace)
    clone_event = Coder.create(from_coder=coder_event, edit_format="whole")

    assert clone_event.grace_provider is coder_event.grace_provider
    assert sum(isinstance(h, GraceEditHook) for h in clone_event.edit_hooks) == 1
    assert sum(isinstance(h, GraceTestHook) for h in clone_event.test_result_hooks) == 1

    # Early mode: verify shared session cache avoids duplicate queries across clone.
    early_transport = FakeGraceTransport(
        payload=make_payload(selected=[make_fact("fact-shared", claim="Shared across clones")])
    )
    early_grace = create_grace_provider(
        GraceConfig(enabled=True, mode="early"), transport=early_transport
    )
    coder_early = make_coder(model, grace_provider=early_grace)
    coder_early.grace_provider.prepare_turn(
        "Same task", repo_root=str(project[0]), paths=("greeting.py",)
    )
    clone_early = coder_early.clone()
    assert clone_early.grace_provider is coder_early.grace_provider
    clone_early.grace_provider.prepare_turn(
        "Same task", repo_root=str(project[0]), paths=("greeting.py",)
    )
    assert len(early_transport.query_requests) == 1


# ---------------------------------------------------------------------------
# WP7 #24: Reflection deduplication
# ---------------------------------------------------------------------------


def test_wp7_24_reflection_deduplication_no_requery_or_duplicate_memory(
    project, model, monkeypatch
):
    """WP7 #24: Reflections do not re-query GRACE or duplicate <grace_memory> messages."""
    transport = FakeGraceTransport(
        payload=make_payload(selected=[make_fact("fact-refl", claim="Reflection invariant")])
    )
    grace = create_grace_provider(GraceConfig(enabled=True, mode="early"), transport=transport)
    coder = make_coder(model, grace_provider=grace)

    sent_payloads: list[str] = []

    def send(messages, functions=None):
        combined = "\n".join(m.get("content") or "" for m in messages)
        sent_payloads.append(combined)
        if len(sent_payloads) == 1:
            coder.partial_response_content = "First attempt"
            coder.reflected_message = "Please fix lint error"
        else:
            coder.partial_response_content = "Fixed attempt"
            coder.reflected_message = None
        coder.partial_response_function_call = None
        return iter(())

    monkeypatch.setattr(coder, "send", send)
    coder.run_one("Fix greeting", preproc=True)

    assert len(transport.query_requests) == 1
    assert len(sent_payloads) == 2
    for payload_text in sent_payloads:
        assert payload_text.count("<grace_memory>") == 1
        assert "Reflection invariant" in payload_text


# ---------------------------------------------------------------------------
# WP7 #28: Combined Oracle+GRACE budget shedding without breaking must_link
# ---------------------------------------------------------------------------


def test_wp7_28_combined_budget_shedding_preserves_must_link_atomically(project, model):
    """WP7 #28: Budget shedding drops must_link groups atomically and populates last_context_budget_ledger."""
    # 1. Direct apply_combined_context_budget verification.
    f1 = GraceRecord("F1", "fact", "active", "current", "s", "First linked", must_link=("F2",))
    f2 = GraceRecord("F2", "fact", "active", "current", "s", "Second linked", must_link=("F1",))
    e1 = GraceRecord("E1", "episode", "active", "current", "s", "Tail episode " + ("z" * 120))
    kept, shed = apply_combined_context_budget(
        {
            "system_prompts": 50,
            "chat_files": 50,
            "oracle_context": 40,
            "grace_facts": 30,
            "grace_episodes": 40,
            "grace_wrapper": 20,
        },
        budget_limit_tokens=195,
        grace_records=(f1, f2, e1),
        oracle_present=True,
    )
    assert tuple(r.id for r in kept) == ("F1", "F2")
    assert any("grace_group:E1" == b for b in shed)

    # 2. End-to-end Coder.format_messages() with tight max_input_tokens drops linked pair atomically.
    transport = FakeGraceTransport(
        payload=make_payload(
            selected=[
                make_fact("L1", claim="Linked one " + ("a" * 80), must_link=["L2"]),
                make_fact("L2", claim="Linked two " + ("b" * 80), must_link=["L1"]),
            ]
        )
    )
    grace = create_grace_provider(GraceConfig(enabled=True, mode="early"), transport=transport)
    oracle, _ = make_adaptive_oracle()
    coder = make_coder(model, oracle_provider=oracle, grace_provider=grace)
    coder.grace_provider.prepare_turn("Tight budget task", repo_root=str(project[0]))

    # Force tight budget so shedding triggers during format_messages().
    model.info["max_input_tokens"] = 10
    chunks = coder.format_messages()

    assert coder.last_context_budget_ledger is not None
    assert coder.last_context_budget_ledger.budget_limit_tokens == 10
    assert len(coder.last_context_budget_ledger.shed_blocks) > 0
    assert any("grace_group:L1,L2" == b for b in coder.last_context_budget_ledger.shed_blocks)

    ro_text = "\n".join(m.get("content") or "" for m in chunks.readonly_files)
    # Linked pair {L1, L2} was shed atomically — neither member leaked into context.
    assert ('id="L1"' in ro_text) == ('id="L2"' in ro_text)
    assert 'id="L1"' not in ro_text


# ---------------------------------------------------------------------------
# WP7 #29: --oracle-require-search + GRACE hook ordering
# ---------------------------------------------------------------------------


def test_wp7_29_oracle_require_search_runs_before_grace_hooks(project, model, monkeypatch):
    """WP7 #29: Oracle response hook runs before GRACE edit hook; GRACE never bypasses required search."""
    oracle, oracle_requests = make_adaptive_oracle(require_search=True)
    transport = FakeGraceTransport(
        payload=make_payload(selected=[make_fact("fact-ord", claim="Order check")])
    )
    grace = create_grace_provider(GraceConfig(enabled=True, mode="event"), transport=transport)
    coder = make_coder(model, oracle_provider=oracle, grace_provider=grace)

    turn = {"n": 0}

    def send(messages, functions=None):
        turn["n"] += 1
        if turn["n"] == 1:
            # Attempt an edit WITHOUT searching Oracle first.
            coder.partial_response_content = 'greeting.py\n```python\nprint("premature")\n```\n'
        elif turn["n"] == 2:
            # After Oracle rejects turn 1, perform the required Oracle search.
            assert len(transport.query_requests) == 0, "GRACE edit hook must not run before Oracle gate"
            coder.partial_response_content = (
                '<oracle_search>{"query":"greeting contract",'
                '"source":"httpx-timeouts"}</oracle_search>'
            )
        else:
            # Now propose the edit; GRACE edit hook may run once, then edit applies.
            coder.partial_response_content = 'greeting.py\n```python\nprint("verified")\n```\n'
        coder.partial_response_function_call = None
        return iter(())

    monkeypatch.setattr(coder, "send", send)
    coder.run("Update greeting safely")

    assert "httpx-timeouts" in oracle_requests
    assert len(transport.query_requests) == 1
    assert (project[0] / "greeting.py").read_text(encoding="utf-8") == 'print("verified")\n'


# ---------------------------------------------------------------------------
# WP7 #30: TDD & strict caller-audit compatibility
# ---------------------------------------------------------------------------


def test_wp7_30_tdd_and_caller_audit_compatibility_with_grace_hooks(project, model):
    """WP7 #30: GRACE hooks coexist cleanly with custom edit/test hooks and CallerContractHook."""
    transport = FakeGraceTransport(
        payload=make_payload(selected=[make_fact("fact-tdd", claim="TDD compatibility")])
    )
    grace = create_grace_provider(GraceConfig(enabled=True, mode="event"), transport=transport)

    custom_calls: list[str] = []

    def tdd_edit_gate(proposal, *, io=None):
        custom_calls.append("tdd_edit_gate")
        return None  # accept and let GraceEditHook run

    def tdd_test_observer(observation, *, io=None):
        custom_calls.append("tdd_test_observer")
        return None  # observe and let GraceTestHook run

    coder = make_coder(
        model,
        grace_provider=grace,
        edit_hooks=(tdd_edit_gate,),
        test_result_hooks=(tdd_test_observer,),
        local_callers=True,
        local_callers_mode="contract",
    )

    assert any(isinstance(h, CallerContractHook) for h in coder.response_hooks)
    assert any(isinstance(h, GraceEditHook) for h in coder.edit_hooks)
    assert any(isinstance(h, GraceTestHook) for h in coder.test_result_hooks)
    assert coder.edit_hooks[0] is tdd_edit_gate
    assert coder.test_result_hooks[0] is tdd_test_observer

    # Dispatch edit hooks and verify both custom TDD hook and GraceEditHook execute cleanly.
    vetoed = coder.handle_edit_hooks([("greeting.py", "new")], [])
    assert vetoed is True
    assert "tdd_edit_gate" in custom_calls
    assert coder.reflected_message is not None and "<grace_memory>" not in coder.reflected_message
    assert "<grace_memory>" in grace.active_context

    # Dispatch test hooks on a failing observation and verify coexistence.
    coder._grace_activation_adapter.reset_turn()
    obs = TestRunObservation.create("pytest", str(project[0]), 1, "FAILED greeting.py::test_hi")
    coder.handle_test_result_hooks(obs)
    assert "tdd_test_observer" in custom_calls
    assert coder.test_hook_continuation is not None and "<grace_memory>" not in coder.test_hook_continuation
    assert "<grace_memory>" in grace.active_context


# ---------------------------------------------------------------------------
# WP7 #31: Bounded/deduplicated test output visibility (#10) with GRACE active
# ---------------------------------------------------------------------------


def test_wp7_31_bounded_deduplicated_test_output_with_grace_active(project, model, monkeypatch):
    """WP7 #31: #10 bounded/deduplicated test output works cleanly alongside active GRACE hooks."""
    transport = FakeGraceTransport(
        payload=make_payload(
            applicable_advice=[
                make_episode("ep-test", action="Check greeting.py fixture on failure")
            ]
        )
    )
    grace = create_grace_provider(GraceConfig(enabled=True, mode="event"), transport=transport)
    coder = make_coder(model, grace_provider=grace, auto_test=True, test_cmd="pytest")
    coder._grace_task = "Fix failing test"

    large_output = ("PASS line\n" * 3000) + "FAILED greeting.py::test_greeting - AssertionError\n"
    assert len(large_output) > MAX_TEST_OUTPUT_CHARS

    monkeypatch.setattr("aider.commands.run_cmd", lambda *a, **kw: (1, large_output))

    cur_len_before = len(coder.cur_messages)
    returned_msg = coder.commands.cmd_test("pytest", inject=False)

    # 1. Output is bounded (omission marker present and shorter than raw output).
    assert returned_msg is not None
    assert "characters omitted" in returned_msg
    assert len(returned_msg) < len(large_output)
    assert "FAILED greeting.py::test_greeting" in returned_msg

    # 2. Deduplicated: inject=False does NOT also append test output to cur_messages.
    assert len(coder.cur_messages) == cur_len_before

    # 3. GRACE test hook observed the bounded failure and produced a single-owner memory continuation.
    assert coder.test_hook_continuation is not None
    assert "<grace_memory>" not in coder.test_hook_continuation
    assert "<grace_memory>" in grace.active_context
    assert any("<grace_memory>" in str(m.get("content", "")) for m in coder.format_messages().all_messages())
    assert "Check greeting.py fixture on failure" in grace.active_context
    assert len(coder._grace_activation_adapter.events) == 1
    assert coder._grace_activation_adapter.events[0].event_type == "test_failure"
    assert coder._grace_activation_adapter.events[0].decision_preceded_delivery is True
