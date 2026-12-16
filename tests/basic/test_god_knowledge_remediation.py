"""Regression tests for GOD Knowledge Integration Remediation (WP1–WP4).

Covers:
- WP1 (Oracle): RC-01 (adaptive vs require_search vs always mode telemetry),
  RC-02 (nonempty != relevant, insufficient_evidence vs empty vs error),
  catalog truncation not blocking valid indexed sources, and budget shedding receipts.
- WP2 (GRACE): RC-04 (Step A grounded proposal extraction for applies_when episodes
  via transport.get + --claims-json, paired controls, legacy trigger_not_confirmed
  never auto-confirmed, explicit confirm_triggers forwarded).
- WP3 (Events): RC-05 (verified runtime symbols & changed_paths forwarded from
  on_test_failure / on_edit_proposal, unmapped observation fields tracked,
  deduplication & fail-closed safety invariants preserved).
- WP4 (Delivery): Receipt integrity across budget shedding for both Oracle and GRACE.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import git
import httpx
import pytest

from aider.coders import Coder
from aider.grace import (
    GraceActivationAdapter,
    GraceConfig,
    GraceQueryRequest,
    GraceSession,
)
from aider.hooks import EditProposal, TestRunObservation
from aider.io import InputOutput
from aider.models import Model
from aider.oracle import (
    OracleConfig,
    OracleContextProvider,
    OracleDeliveryReceipt,
    OracleError,
    OracleSession,
    create_oracle_provider,
)
from tests.basic.test_grace import FakeGraceTransport, make_episode, make_fact, make_payload


def _passage(pid: str, title: str, source: str, text: str) -> dict[str, Any]:
    return {
        "id": pid,
        "text": text,
        "title": title,
        "source": source,
        "source_uri": f"file://{source}",
        "citation": f"{title}, line 1-5",
        "page": None,
        "line_start": 1,
        "line_end": 5,
    }


def _make_model(monkeypatch, max_input_tokens: int = 100000) -> Model:
    monkeypatch.setattr(
        Model,
        "get_model_info",
        lambda *a: {
            "max_input_tokens": max_input_tokens,
            "max_output_tokens": 8192,
        },
    )
    monkeypatch.setattr(Model, "validate_environment", lambda *a: {})
    m = Model("gpt-4", weak_model=False, editor_model=False)
    monkeypatch.setattr(m, "token_count", lambda obj: len(str(obj)))
    m.weak_model = m
    m.weak_model_name = m.name
    return m


# ---------------------------------------------------------------------------
# WP1: Oracle orchestration, relevance distinction, truncation, receipts
# ---------------------------------------------------------------------------


def test_wp1_adaptive_nonempty_focused_search_marks_unverified_not_relevant() -> None:
    """RC-02: Nonempty focused retrieval must be recorded as returned_unverified, never semantic_relevance_verified."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/sources":
            return httpx.Response(
                200,
                json={
                    "sources": [
                        {"source": "/data/clean-architecture/clean.html"},
                        {"source": "/data/think-python/think.pdf"},
                        {"source": "/data/network-protocol-rfcs/rfc1034.txt"},
                    ]
                },
            )
        body = json.loads(request.content)
        src = body.get("source")
        if src == "clean-architecture":
            return httpx.Response(
                200,
                json={"results": [_passage("a" * 24, "Clean Arch", "/data/clean-architecture/clean.html", "DIP")]},
            )
        if src == "think-python":
            return httpx.Response(
                200,
                json={"results": [_passage("b" * 24, "Think Python", "/data/think-python/think.pdf", "Factorial")]},
            )
        # Negative control: irrelevant DNS passage returned for Python factorial query
        return httpx.Response(
            200,
            json={
                "results": [
                    _passage(
                        "c" * 24,
                        "rfc1034-dns-concepts",
                        "/data/network-protocol-rfcs/rfc1034.txt",
                        "DNS recursion available bit",
                    )
                ]
            },
        )

    cfg = OracleConfig(enabled=True, mode="adaptive", require_search=True, max_context_tokens=20000)
    session = create_oracle_provider(cfg, transport=httpx.MockTransport(handler))
    assert isinstance(session, OracleSession)

    session.retrieve("Write a Python factorial function", len)
    before = session.turn_receipt()
    assert isinstance(before, OracleDeliveryReceipt)
    assert before.foundation_passage_ids == ("a" * 24, "b" * 24)
    assert before.focused_passage_ids == ()
    assert before.focused_outcome == "not_requested"
    assert before.semantic_relevance_verified is False

    search_msg = '<oracle_search>{"query":"Python factorial recursive function","source":"network-protocol-rfcs"}</oracle_search>'
    reply = session.respond(search_msg, len)
    assert reply is not None
    assert "unverified" in reply.lower()

    after = session.turn_receipt()
    assert after.focused_searches_requested == 1
    assert after.focused_searches_executed == 1
    assert after.focused_passage_ids == ("c" * 24,)
    assert after.focused_outcome == "returned_unverified"
    assert after.semantic_relevance_verified is False
    assert after.searches[0].status == "returned_unverified"


def test_wp1_distinguishes_insufficient_evidence_from_empty_and_error() -> None:
    """RC-02 / WP1.5: Oracle insufficiency abstention, empty result, and HTTP error are classified separately."""

    mode = {"case": "insufficient"}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/sources":
            return httpx.Response(
                200,
                json={
                    "sources": [
                        {"source": "/data/clean-architecture/clean.html"},
                        {"source": "/data/think-python/think.pdf"},
                        {"source": "/data/network-protocol-rfcs/rfc9110.txt"},
                    ]
                },
            )
        body = json.loads(request.content)
        src = body.get("source")
        if src == "clean-architecture":
            return httpx.Response(
                200,
                json={"results": [_passage("1" * 24, "Clean Arch", "/data/clean-architecture/clean.html", "DIP")]},
            )
        if src == "think-python":
            return httpx.Response(
                200,
                json={"results": [_passage("2" * 24, "Think Python", "/data/think-python/think.pdf", "Debug")]},
            )
        if mode["case"] == "insufficient":
            return httpx.Response(
                200,
                json={
                    "results": [],
                    "message": "No passages meet the evidence sufficiency threshold.",
                },
            )
        if mode["case"] == "empty":
            return httpx.Response(200, json={"results": []})
        return httpx.Response(503, json={"detail": "index unavailable"})

    cfg = OracleConfig(enabled=True, mode="adaptive", require_search=True, max_searches=3, max_context_tokens=20000)
    session = create_oracle_provider(cfg, transport=httpx.MockTransport(handler))
    session.retrieve("Fix redirect auth header", len)

    q = '<oracle_search>{"query":"RFC 9110 redirect auth","source":"network-protocol-rfcs"}</oracle_search>'
    resp1 = session.respond(q, len)
    assert resp1 is not None
    assert session.turn_receipt().focused_outcome == "insufficient_evidence"
    assert session.turn_receipt().focused_passage_ids == ()

    mode["case"] = "empty"
    resp2 = session.respond(q, len)
    assert resp2 is not None
    assert session.turn_receipt().focused_outcome == "empty"

    mode["case"] = "error"
    with pytest.raises(OracleError):
        session.respond(q, len)
    receipt = session.turn_receipt()
    assert receipt.focused_outcome == "error"
    assert receipt.searches[-1].status == "error"
    assert receipt.searches[-1].error_type == "OracleUnavailableError"


def test_wp1_catalog_truncation_allows_valid_indexed_source_and_reports_truncation() -> None:
    """WP1.3: Arbitrary catalog truncation must not reject a valid indexed source."""

    extra_sources = [{"source": f"/data/aaa-filler-{i:03d}/doc.txt"} for i in range(40)]
    all_sources = (
        [
            {"source": "/data/clean-architecture/clean.html"},
            {"source": "/data/think-python/think.pdf"},
        ]
        + extra_sources
        + [{"source": "/data/zzz-target-rfc/rfc9110.txt"}]
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/sources":
            return httpx.Response(200, json={"sources": all_sources})
        body = json.loads(request.content)
        src = body.get("source")
        return httpx.Response(
            200,
            json={"results": [_passage("9" * 24, f"Doc {src}", f"/data/{src}/doc.txt", "Short text")]},
        )

    # Tight budget so foundations + first several catalog entries fit, truncating before zzz-target-rfc
    cfg = OracleConfig(enabled=True, mode="adaptive", max_context_tokens=4500)
    session = create_oracle_provider(cfg, transport=httpx.MockTransport(handler))
    session.retrieve("Check RFC 9110", len)

    assert session.catalog_truncated is True
    assert "zzz-target-rfc" not in session.catalog_filters
    assert "zzz-target-rfc" in session.all_catalog_filters

    # Valid indexed source must succeed even though catalog display was truncated
    reply = session.respond(
        '<oracle_search>{"query":"RFC 9110 redirect","source":"zzz-target-rfc"}</oracle_search>',
        len,
    )
    assert reply is not None
    receipt = session.turn_receipt()
    assert receipt.catalog_truncated is True
    assert receipt.catalog_total_sources == len(all_sources)
    assert receipt.focused_passage_ids == ("9" * 24,)

    # Invented source must still be rejected
    with pytest.raises(OracleError):
        session.respond(
            '<oracle_search>{"query":"RFC 9110 redirect","source":"invented-source"}</oracle_search>',
            len,
        )


def test_wp4_oracle_receipt_reflects_combined_budget_shedding(tmp_path: Path, monkeypatch) -> None:
    """WP4: When combined budget enforcement sheds oracle_context, OracleDeliveryReceipt reflects shed_by_budget."""
    repo = git.Repo.init(tmp_path)
    with repo.config_writer() as cfg:
        cfg.set_value("user", "name", "Test")
        cfg.set_value("user", "email", "test@example.invalid")
    f = tmp_path / "app.py"
    f.write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "memory").mkdir()
    (tmp_path / "memory" / "facts.jsonl").write_text("", encoding="utf-8")
    (tmp_path / "memory" / "episodes.jsonl").write_text("", encoding="utf-8")
    (tmp_path / "memory" / "store.jsonl").write_text("", encoding="utf-8")
    repo.index.add(["app.py", "memory/facts.jsonl", "memory/episodes.jsonl"])
    repo.index.commit("init")
    monkeypatch.chdir(tmp_path)

    def oracle_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/sources":
            return httpx.Response(
                200,
                json={
                    "sources": [
                        {"source": "/data/clean-architecture/clean.html"},
                        {"source": "/data/think-python/think.pdf"},
                    ]
                },
            )
        src = json.loads(request.content).get("source")
        return httpx.Response(
            200,
            json={"results": [_passage("d" * 24, src, f"/data/{src}/doc.txt", "A" * 200)]},
        )

    oracle_cfg = OracleConfig(enabled=True, mode="adaptive", fail_open=True, max_context_tokens=20000)
    oracle_session = create_oracle_provider(oracle_cfg, transport=httpx.MockTransport(oracle_handler))
    grace_transport = FakeGraceTransport(responses=[make_payload(selected=[make_fact("F-1")])])
    grace_session = GraceSession(
        GraceConfig(enabled=True, mode="early", store_path=str(tmp_path / "memory" / "store.jsonl")),
        transport=grace_transport,
    )

    model = _make_model(monkeypatch, max_input_tokens=1500)
    coder = Coder.create(
        main_model=model,
        edit_format="whole",
        fnames=[str(f)],
        io=InputOutput(yes=True, pretty=False, fancy_input=False),
        oracle_provider=oracle_session,
        grace_provider=grace_session,
        auto_commits=False,
        auto_lint=False,
        auto_test=False,
        stream=False,
        map_tokens=0,
        detect_urls=False,
    )
    coder.get_oracle_message("Update app.py")
    coder.format_messages()

    assert "oracle_context" in coder.last_context_budget_ledger.shed_blocks
    receipt = oracle_session.turn_receipt()
    assert receipt.shed_by_budget is True
    assert receipt.delivered_passage_ids == ()
    assert grace_session.last_receipt.budget_shed_ids == ("F-1",)


# ---------------------------------------------------------------------------
# WP2: GRACE confirmation integration (Step A grounded claims + paired controls)
# ---------------------------------------------------------------------------


def test_wp2_automatic_nl_claim_construction_disabled_preserves_previews_and_explicit_claims(
    tmp_path: Path,
) -> None:
    """Pass 04: DAEDAL disables automatic NL Step A claim synthesis (0 false confirmations,
    0 extra get/query calls), preserves candidate_previews, and forwards explicit caller-supplied
    claims_json and confirm_triggers verbatim to GRACE."""
    (tmp_path / "memory").mkdir()
    store = tmp_path / "memory" / "store.jsonl"
    store.write_text("", encoding="utf-8")

    get_calls: list[tuple[str, ...]] = []

    def responder(req: GraceQueryRequest) -> dict[str, Any]:
        if req.claims_json is None and not req.confirm_triggers:
            return make_payload(
                withheld=[
                    {"record_id": "R-RULE-1", "reason": "no_witness"},
                    {"record_id": "R-LEGACY-1", "reason": "trigger_not_confirmed"},
                ],
                candidate_previews=[
                    {
                        "record_id": "R-RULE-1",
                        "kind": "unverified_candidate",
                        "reason": "no_witness",
                        "scope": "scoring.py",
                        "trigger": "Change proposal scoring",
                        "next_step": "inspect_rule",
                    },
                    {
                        "record_id": "R-LEGACY-1",
                        "kind": "unverified_candidate",
                        "reason": "trigger_not_confirmed",
                        "scope": "scoring.py",
                        "trigger": "Change proposal scoring",
                        "next_step": "inspect_trigger",
                    },
                ],
            )
        if req.claims_json is not None:
            parsed = json.loads(req.claims_json)
            assert "R-RULE-1" in parsed
            assert "R-LEGACY-1" not in parsed
            assert req.confirm_triggers == ()
            return make_payload(
                applicable_advice=[
                    make_episode("R-RULE-1", confirmation_basis="deterministic_witness")
                ],
                withheld=[{"record_id": "R-LEGACY-1", "reason": "trigger_not_confirmed"}],
            )
        assert req.confirm_triggers == ("R-LEGACY-1",)
        return make_payload(
            applicable_advice=[
                make_episode("R-LEGACY-1", confirmation_basis="explicit_confirm_trigger")
            ],
        )

    transport = FakeGraceTransport(responder=responder)
    transport.get = lambda store_path, ids, source_root=None: (
        get_calls.append(tuple(ids)) or {"status": "ok", "record": {}}
    )

    session = GraceSession(
        GraceConfig(enabled=True, mode="early", store_path=str(store), fail_open=False),
        transport=transport,
    )

    # 1. Without explicit caller-supplied claims_json: abstains fail-closed, 1 query, 0 get calls
    auto_receipt = session.prepare_turn(
        "Update proposal scoring miscalculates.", repo_root=str(tmp_path)
    )
    assert len(transport.query_requests) == 1
    assert get_calls == []
    assert auto_receipt.delivered is False
    assert auto_receipt.episode_ids == ()
    assert auto_receipt.claims_proposed_ids == ()
    assert auto_receipt.candidate_preview_ids == ("R-RULE-1", "R-LEGACY-1")

    # 2. With explicit caller-supplied claims_json: forwarded verbatim to GRACE
    explicit_claims = json.dumps(
        {
            "R-RULE-1": [
                {
                    "action": "modify",
                    "target": "proposal_scoring",
                    "polarity": "affirmed",
                    "intent": "change_request",
                    "temporal_scope": "current_task",
                    "witness": {"text": "Change proposal scoring", "start": 0, "end": 23},
                }
            ]
        }
    )
    explicit_receipt = session.prepare_turn(
        "Change proposal scoring",
        repo_root=str(tmp_path),
        claims_json=explicit_claims,
    )
    assert len(transport.query_requests) == 2
    assert get_calls == []
    assert explicit_receipt.delivered is True
    assert explicit_receipt.episode_ids == ("R-RULE-1",)
    assert explicit_receipt.claims_proposed_ids == ("R-RULE-1",)
    assert ("R-LEGACY-1", "trigger_not_confirmed") in explicit_receipt.withheld_reasons

    # 3. With explicit caller-supplied confirm_triggers: forwarded verbatim to GRACE
    legacy_receipt = session.prepare_turn(
        "Change proposal scoring",
        repo_root=str(tmp_path),
        confirm_triggers=("R-LEGACY-1",),
    )
    assert legacy_receipt.delivered is True
    assert legacy_receipt.episode_ids == ("R-LEGACY-1",)


# ---------------------------------------------------------------------------
# WP3: Event-driven applicability evidence preservation
# ---------------------------------------------------------------------------


def test_wp3_test_failure_forwards_observed_symbols_and_dirty_paths_and_tracks_unmapped(
    tmp_path: Path,
) -> None:
    """RC-05: on_test_failure forwards observed symbols and dirty paths without mutating task or auto-confirming."""
    repo = git.Repo.init(tmp_path)
    with repo.config_writer() as cfg:
        cfg.set_value("user", "name", "Test")
        cfg.set_value("user", "email", "test@example.invalid")
    src = tmp_path / "src" / "auth.py"
    src.parent.mkdir()
    src.write_text("def strip_auth():\n    return True\n", encoding="utf-8")
    (tmp_path / "memory").mkdir()
    store = tmp_path / "memory" / "store.jsonl"
    store.write_text("", encoding="utf-8")
    repo.index.add(["src/auth.py"])
    repo.index.commit("init")
    # Modify tracked file so it is dirty in worktree
    src.write_text("def strip_auth():\n    return False\n", encoding="utf-8")

    transport = FakeGraceTransport(responses=[make_payload()])
    session = GraceSession(
        GraceConfig(enabled=True, mode="event", store_path=str(store)),
        transport=transport,
    )
    adapter = GraceActivationAdapter(session)

    obs = TestRunObservation.create(
        command="pytest tests/test_auth.py",
        cwd=str(tmp_path),
        exit_status=1,
        output=(
            "FAILED tests/test_auth.py::TestRedirect::test_strip_auth_header - "
            "AssertionError: Authorization header leaked\n"
            "src/auth.py:2: AssertionError\n"
        ),
    )
    adapter.on_test_failure(obs, task="Fix redirect auth handling", repo_root=str(tmp_path))

    assert len(transport.query_requests) == 1
    req = transport.query_requests[0]
    # Unmodified user task preserved!
    assert req.task == "Fix redirect auth handling"
    assert req.confirm_triggers == ()
    assert "tests/test_auth.py" in req.paths
    assert "src/auth.py" in req.paths
    assert "src/auth.py" in req.changed_paths
    assert "test_strip_auth_header" in req.symbols
    assert "AssertionError" in req.symbols

    ev = adapter.events[-1]
    assert "test_strip_auth_header" in ev.observed_symbols
    assert "src/auth.py" in ev.observed_changed_paths
    assert "test_command" in ev.unmapped_observation_fields
    assert "test_exit_status" in ev.unmapped_observation_fields


def test_wp3_edit_proposal_tracks_unmapped_shell_commands(tmp_path: Path) -> None:
    """RC-05: on_edit_proposal records unmapped shell_commands explicitly without weakening governance."""
    (tmp_path / "memory").mkdir()
    store = tmp_path / "memory" / "store.jsonl"
    store.write_text("", encoding="utf-8")

    transport = FakeGraceTransport(responses=[make_payload()])
    session = GraceSession(
        GraceConfig(enabled=True, mode="event", store_path=str(store)),
        transport=transport,
    )
    adapter = GraceActivationAdapter(session)
    proposal = EditProposal(paths=("src/auth.py",), shell_commands=("pytest -q",))

    adapter.on_edit_proposal(proposal, task="Fix redirect auth", repo_root=str(tmp_path))
    ev = adapter.events[-1]
    assert ev.observed_paths == ("src/auth.py",)
    assert "shell_commands" in ev.unmapped_observation_fields


def test_wp3_repeated_identical_test_failure_deduplicated_and_late_decision_flagged(
    tmp_path: Path,
) -> None:
    """WP3: Identical observations deduplicate cleanly; late observation is never retroactively attributed."""
    (tmp_path / "memory").mkdir()
    store = tmp_path / "memory" / "store.jsonl"
    store.write_text("", encoding="utf-8")

    transport = FakeGraceTransport(responses=[make_payload(selected=[make_fact("F-AUTH-1")])])
    session = GraceSession(
        GraceConfig(enabled=True, mode="event", store_path=str(store)),
        transport=transport,
    )
    adapter = GraceActivationAdapter(session)

    obs = TestRunObservation.create(
        command="pytest tests/test_auth.py",
        cwd=str(tmp_path),
        exit_status=1,
        output="FAILED tests/test_auth.py::test_strip_auth - AssertionError\n",
    )
    res1 = adapter.on_test_failure(obs, task="Fix auth", repo_root=str(tmp_path))
    res2 = adapter.on_test_failure(obs, task="Fix auth", repo_root=str(tmp_path))

    assert res1 is not None
    assert res2 is None
    assert len(transport.query_requests) == 1
    assert adapter.events[0].decision_preceded_delivery is True
    assert adapter.events[1].deduplicated is True


def test_wp1_mode_comparison_adaptive_vs_strict_vs_always() -> None:
    """WP1.1: Measure task-specific retrieval, model turns, and foundation overhead across modes."""
    calls: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/sources":
            return httpx.Response(
                200,
                json={
                    "sources": [
                        {"source": "/data/clean-architecture/clean.html"},
                        {"source": "/data/think-python/think.pdf"},
                        {"source": "/data/network-protocol-rfcs/rfc9110.txt"},
                    ]
                },
            )
        body = json.loads(request.content)
        calls.append(body)
        src = body.get("source") or "network-protocol-rfcs"
        return httpx.Response(
            200,
            json={
                "results": [
                    _passage(
                        f"{len(calls):024d}",
                        f"Title {src}",
                        f"/data/{src}/doc.txt",
                        f"Normative passage for {src}",
                    )
                ]
            },
        )

    # 1. adaptive (default require_search=False): 0 task-specific searches if model doesn't ask
    calls.clear()
    s_adapt = create_oracle_provider(
        OracleConfig(enabled=True, mode="adaptive", require_search=False, max_context_tokens=20000),
        transport=httpx.MockTransport(handler),
    )
    s_adapt.retrieve("Strip Authorization on cross-origin redirect", len)
    assert s_adapt.respond("Here is my direct patch without searching.", len) is None
    r_adapt = s_adapt.turn_receipt()
    assert len(r_adapt.foundation_passage_ids) == 2
    assert r_adapt.focused_passage_ids == ()
    assert r_adapt.focused_outcome == "not_requested"

    # 2. adaptive + require_search=True: rejects skip, requires focused search
    calls.clear()
    s_strict = create_oracle_provider(
        OracleConfig(enabled=True, mode="adaptive", require_search=True, max_context_tokens=20000),
        transport=httpx.MockTransport(handler),
    )
    s_strict.retrieve("Strip Authorization on cross-origin redirect", len)
    reminder = s_strict.respond("Here is my direct patch without searching.", len)
    assert reminder is not None and "rejected" in reminder.lower()
    reply = s_strict.respond(
        '<oracle_search>{"query":"RFC 9110 redirect Authorization","source":"network-protocol-rfcs"}</oracle_search>',
        len,
    )
    assert reply is not None
    r_strict = s_strict.turn_receipt()
    assert len(r_strict.focused_passage_ids) == 1
    assert r_strict.focused_outcome == "returned_unverified"
    assert r_strict.semantic_relevance_verified is False

    # 3. always: proactive single retrieval before first model call, 0 generic foundations
    calls.clear()
    p_always = create_oracle_provider(
        OracleConfig(enabled=True, mode="always", source_ids=("network-protocol-rfcs",), max_context_tokens=20000),
        transport=httpx.MockTransport(handler),
    )
    assert isinstance(p_always, OracleContextProvider)
    ctx = p_always.retrieve("Strip Authorization on cross-origin redirect", len)
    assert "<oracle_evidence>" in ctx
    assert len(calls) == 1
    assert p_always.last_search_record is not None
    assert p_always.last_search_record.status == "returned_unverified"
    r_always = p_always.turn_receipt()
    assert r_always.mode == "always"
    assert r_always.focused_passage_ids == (f"{len(calls):024d}",)
    assert r_always.delivered_passage_ids == (f"{len(calls):024d}",)


def test_a4_a5_dispatch_lifecycle_normal_abort_retry_and_focused_retention(
    tmp_path: Path, monkeypatch
) -> None:
    """A4 & A5: Verify rendered vs outbound vs dispatch_attempted vs response_received,
    retry without duplicate receipts, and foundation shedding preserving focused passages."""
    repo = git.Repo.init(tmp_path)
    with repo.config_writer() as cfg:
        cfg.set_value("user", "name", "Test")
        cfg.set_value("user", "email", "test@example.invalid")
    f = tmp_path / "app.py"
    f.write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "memory").mkdir()
    (tmp_path / "memory" / "facts.jsonl").write_text("", encoding="utf-8")
    (tmp_path / "memory" / "episodes.jsonl").write_text("", encoding="utf-8")
    (tmp_path / "memory" / "store.jsonl").write_text("", encoding="utf-8")
    repo.index.add(["app.py", "memory/facts.jsonl", "memory/episodes.jsonl"])
    repo.index.commit("init")
    monkeypatch.chdir(tmp_path)

    def oracle_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/sources":
            return httpx.Response(
                200,
                json={
                    "sources": [
                        {"source": "/data/clean-architecture/clean.html"},
                        {"source": "/data/think-python/think.pdf"},
                        {"source": "/data/network-protocol-rfcs/rfc9110.txt"},
                    ]
                },
            )
        src = json.loads(request.content).get("source")
        pid = {"clean-architecture": "a" * 24, "think-python": "b" * 24}.get(src, "f" * 24)
        return httpx.Response(
            200,
            json={"results": [_passage(pid, src, f"/data/{src}/doc.txt", "Short body")]},
        )

    oracle_session = create_oracle_provider(
        OracleConfig(enabled=True, mode="adaptive", fail_open=True, max_context_tokens=20000),
        transport=httpx.MockTransport(oracle_handler),
    )
    grace_transport = FakeGraceTransport(responses=[make_payload(selected=[make_fact("F-DISP-1")])])
    grace_session = GraceSession(
        GraceConfig(enabled=True, mode="early", store_path=str(tmp_path / "memory" / "store.jsonl")),
        transport=grace_transport,
    )

    model = _make_model(monkeypatch, max_input_tokens=100000)
    coder = Coder.create(
        main_model=model,
        edit_format="whole",
        fnames=[str(f)],
        io=InputOutput(yes=True, pretty=False, fancy_input=False),
        oracle_provider=oracle_session,
        grace_provider=grace_session,
        auto_commits=False,
        auto_lint=False,
        auto_test=False,
        stream=False,
        map_tokens=0,
        detect_urls=False,
    )
    msg = coder.get_oracle_message("Update app.py")

    # Rendered before dispatch: dispatch_attempted must be False
    assert grace_session.last_receipt.rendered is True
    assert grace_session.last_receipt.included_in_outbound is False
    assert grace_session.last_receipt.dispatch_attempted is False
    assert grace_session.last_receipt.response_received is False

    # Case 1: Abort before dispatch (check_tokens returns False)
    coder.init_before_message()
    monkeypatch.setattr(coder, "check_tokens", lambda msgs: False)
    list(coder.send_message(msg))
    assert grace_session.last_receipt.included_in_outbound is True
    assert grace_session.last_receipt.dispatch_attempted is False
    assert grace_session.last_receipt.response_received is False
    assert oracle_session.turn_receipt().dispatch_attempted is False

    # Case 2: Dispatch failure (send raises generic Exception)
    coder.init_before_message()
    monkeypatch.setattr(coder, "check_tokens", lambda msgs: True)
    def fail_send(messages, functions=None):
        raise RuntimeError("transport down")
        yield  # pragma: no cover
    monkeypatch.setattr(coder, "send", fail_send)
    list(coder.send_message("retry turn"))
    assert grace_session.last_receipt.dispatch_attempted is True
    assert grace_session.last_receipt.dispatch_attempts == 1
    assert grace_session.last_receipt.response_received is False

    # Case 3: Successful dispatch -> response_received True, no duplicate receipt
    coder.init_before_message()
    receipt_count_before = len(grace_session.receipts)
    def ok_send(messages, functions=None):
        coder.partial_response_content = "ok"
        coder.partial_response_function_call = None
        return iter(())
    monkeypatch.setattr(coder, "send", ok_send)
    list(coder.send_message("success turn"))
    assert grace_session.last_receipt.dispatch_attempted is True
    assert grace_session.last_receipt.dispatch_attempts == 2
    assert grace_session.last_receipt.response_received is True
    assert len(grace_session.receipts) == receipt_count_before

    # Case 4 (A5): Focused search followed by foundation budget shedding retains focused passage ID
    reply = oracle_session.respond(
        '<oracle_search>{"query":"RFC 9110","source":"network-protocol-rfcs"}</oracle_search>',
        len,
    )
    assert reply is not None
    oracle_session.apply_budget_shedding()
    r = oracle_session.turn_receipt()
    assert r.foundations_shed_by_budget is True
    assert "a" * 24 not in r.delivered_passage_ids
    assert "b" * 24 not in r.delivered_passage_ids
    assert "f" * 24 in r.delivered_passage_ids
    # Verify actual outbound message scan matches retained focused passage
    oracle_session.record_outbound_messages([{"role": "user", "content": reply}])
    assert oracle_session.turn_receipt().included_passage_ids == ("f" * 24,)


