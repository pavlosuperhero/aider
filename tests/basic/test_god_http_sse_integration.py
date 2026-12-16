"""PR #39 Corrective Pass 03 contract tests: WP1–WP6.

Covers:
- WP1 (A1-R / A2-R): Whitelist-based imperative trailing grammar rejecting unseen
  observed-behavior verbs ('miscalculates', 'corrupts', 'ignores', 'exceeds')
  without relying on a verb blacklist.
- WP2 (A4-R): GRACE turn & invocation identity — clear_turn_context() detaches
  active turn receipt so finalized prior receipts are never mutated; historical
  <grace_memory> presence is distinguished from new admission.
- WP3 (IV-01): Exact rendered <passage> payload verification across all 7
  Workbench controls + modified body / truncated metadata / missing body /
  both OracleSession and OracleContextProvider.
- WP4 / WP5 / WP6 (IV-02 & IV-03): Real localhost HTTP/SSE provider through
  LocalHttpCaptureProxy verifying streaming/non-streaming stop, FinishReasonLength,
  HTTP 503 -> 200 retry preservation, assistant-prefill continuation exposure refresh,
  and zero reflected_message AttributeError.
"""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import threading
from typing import Any

import httpx
import pytest

from aider.coders import Coder
from aider.grace import (
    GraceConfig,
    GraceSession,
    build_grounded_applies_when_claims,
)
from aider.io import InputOutput
from aider.models import Model
from aider.oracle import (
    OracleConfig,
    OracleContextProvider,
    OracleSession,
    create_oracle_provider,
)
from scripts.god_trials.http_capture import LocalHttpCaptureProxy
from tests.basic.test_grace import FakeGraceTransport, make_fact, make_payload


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


# ---------------------------------------------------------------------------
# WP1: A1-R / A2-R Conservative Imperative Grammar
# ---------------------------------------------------------------------------


def test_wp1_rejects_unseen_observed_behavior_verbs_without_blacklist() -> None:
    """A1-R: Unseen 3rd-person singular observed-behavior predicates must fail closed."""
    record = {
        "id": "R-ADV-1",
        "applies_when": {
            "schema_version": 1,
            "lexicon": {
                "actions": {"modify": {"en": ["change", "modify", "update"]}},
                "targets": {"proposal_scoring": {"en": ["proposal scoring"]}},
            },
            "any": [{"action": "modify", "target": "proposal_scoring"}],
        },
    }

    # Previously missed unseen verbs — none are in any verb blacklist
    for observed_task in (
        "Update proposal scoring miscalculates totals.",
        "Update proposal scoring corrupts cached weights.",
        "Update proposal scoring exceeds memory budget.",
        "Modify proposal scoring silently drops rows.",
        "Change proposal scoring diverged after rebase.",
    ):
        assert build_grounded_applies_when_claims(observed_task, {"R-ADV-1": record}) == {}

    # Valid imperative forms remain accepted
    for valid_task in (
        "Update proposal scoring.",
        "Update proposal scoring for empty lists.",
        "Update the proposal scoring weights.",
        "Update the proposal scoring weights in src/scoring.py.",
        "Please modify proposal scoring to clamp negatives.",
    ):
        claims = build_grounded_applies_when_claims(valid_task, {"R-ADV-1": record})
        assert "R-ADV-1" in claims and len(claims["R-ADV-1"]) == 1

    # Under GRACE v0.2.0 §2.3.3, 'without' is a clause-wide negation form rejected by Step B;
    # Step A abstains cleanly without wasting a CLI round-trip.
    assert (
        build_grounded_applies_when_claims(
            "Update proposal scoring for empty lists without changing the public API.",
            {"R-ADV-1": record},
        )
        == {}
    )


# ---------------------------------------------------------------------------
# WP2: A4-R Turn Isolation & Historical Context Exposure
# ---------------------------------------------------------------------------


def test_wp2_clear_turn_context_preserves_prior_receipt_and_tracks_historical_exposure(
    tmp_path: Path,
) -> None:
    """A4-R: A second EVENT turn without a new packet must never mutate Turn 1's finalized receipt."""
    (tmp_path / "memory").mkdir()
    store = tmp_path / "memory" / "store.jsonl"
    store.write_text("", encoding="utf-8")

    transport = FakeGraceTransport(responses=[make_payload(selected=[make_fact("F-TURN1")])])
    session = GraceSession(
        GraceConfig(enabled=True, mode="event", store_path=str(store)),
        transport=transport,
    )

    # Turn 1: admits F-TURN1 and completes dispatch
    r1 = session.prepare_turn("Fix scoring", repo_root=str(tmp_path))
    msgs_t1 = [{"role": "user", "content": session.active_context}]
    session.record_invocation_attempt(msgs_t1, invocation_id=1, attempt_index=1)
    session.record_invocation_outcome(
        response_observed=True, response_complete=True, finish_reason="stop"
    )
    finalized_t1 = session.receipts[0]
    assert finalized_t1.admitted_ids == ("F-TURN1",)
    assert finalized_t1.dispatch_attempts == 1
    assert finalized_t1.response_received is True
    assert finalized_t1.response_complete is True

    # Turn 2: clear_turn_context() detaches active turn receipt; no new memory admitted
    session.clear_turn_context()
    assert session.active_turn_receipt is None

    # Turn 2 dispatches with NO active packet (and then with historical packet in history)
    session.record_invocation_attempt(
        [{"role": "user", "content": "Unrelated follow-up"}], invocation_id=2, attempt_index=1
    )
    session.record_invocation_outcome(
        response_observed=True, response_complete=True, finish_reason="stop"
    )
    session.record_invocation_attempt(
        [{"role": "user", "content": "<grace_memory>old historical block</grace_memory>"}],
        invocation_id=3,
        attempt_index=1,
    )
    session.record_invocation_outcome(
        response_observed=True, response_complete=True, finish_reason="stop"
    )

    # Turn 1 finalized receipt MUST be completely untouched!
    assert session.receipts[0] == finalized_t1
    assert session.receipts[0].dispatch_attempts == 1
    assert len(session.receipts) == 1

    # Per-invocation history accurately distinguishes Turn 1, Turn 2 clean, and Turn 2 historical
    assert len(session.invocation_history) == 3
    inv1, inv2, inv3 = session.invocation_history
    assert inv1.turn_id == 0 and inv1.admitted_ids == ("F-TURN1",) and inv1.included_in_outbound is True
    assert inv2.turn_id == 1 and inv2.admitted_ids == () and inv2.included_in_outbound is False and inv2.historical_context_present is False
    assert inv3.turn_id == 1 and inv3.admitted_ids == () and inv3.included_in_outbound is False and inv3.historical_context_present is True


# ---------------------------------------------------------------------------
# WP3: IV-01 Actual Complete Oracle Passage Exposure
# ---------------------------------------------------------------------------


def test_wp3_iv01_complete_passage_exposure_controls_for_provider_and_session() -> None:
    """IV-01: Zero false-positive exposure on bare IDs, assistant prose, truncated/modified bodies."""
    fnd_id = "a" * 24
    foc_id = "b" * 24
    body_text = "RFC 9110 section 15.4 strip Authorization on cross-origin redirect."

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/sources":
            return httpx.Response(
                200,
                json={
                    "sources": [
                        {"source": "/data/clean-architecture/clean.html"},
                        {"source": "/data/network-protocol-rfcs/rfc9110.txt"},
                    ]
                },
            )
        src = json.loads(request.content).get("source")
        if src == "clean-architecture":
            return httpx.Response(
                200,
                json={"results": [_passage(fnd_id, "Clean Arch", "/data/clean-architecture/clean.html", "DIP")]},
            )
        return httpx.Response(
            200,
            json={"results": [_passage(foc_id, "RFC 9110", "/data/network-protocol-rfcs/rfc9110.txt", body_text)]},
        )

    # Always mode (OracleContextProvider)
    prov = create_oracle_provider(
        OracleConfig(enabled=True, mode="always", source_ids=("network-protocol-rfcs",), max_context_tokens=20000),
        transport=httpx.MockTransport(handler),
    )
    assert isinstance(prov, OracleContextProvider)
    full_xml = prov.retrieve("Redirect auth", len)
    assert foc_id in full_xml

    # Adaptive mode (OracleSession)
    sess = create_oracle_provider(
        OracleConfig(
            enabled=True,
            mode="adaptive",
            foundation_sources=("clean-architecture",),
            max_context_tokens=20000,
        ),
        transport=httpx.MockTransport(handler),
    )
    assert isinstance(sess, OracleSession)
    sess.retrieve("Redirect auth", len)
    focused_reply = sess.respond(
        '<oracle_search>{"query":"RFC 9110 redirect","source":"network-protocol-rfcs"}</oracle_search>',
        len,
    )
    assert focused_reply is not None

    for target, xml_payload in ((prov, full_xml), (sess, focused_reply)):
        # 1. Complete rendered passage in user message -> complete exposure
        r = target.record_outbound_messages([{"role": "user", "content": xml_payload}])
        assert r.included_passage_ids == (foc_id,)
        assert r.partial_or_id_only_ids == ()
        assert r.assistant_citation_ids == ()

        # 2. Bare ID without passage body -> NOT complete
        r = target.record_outbound_messages([{"role": "user", "content": f"Check passage {foc_id}"}])
        assert r.included_passage_ids == ()
        assert r.partial_or_id_only_ids == (foc_id,)

        # 3. ID only in historical assistant prose (even full XML in assistant role!) -> NOT complete
        r = target.record_outbound_messages([{"role": "assistant", "content": f"Cited {foc_id}"}])
        assert r.included_passage_ids == ()
        assert r.assistant_citation_ids == (foc_id,)

        # 4. Truncated passage body -> NOT complete
        truncated_body = xml_payload.replace(body_text, body_text[:20])
        r = target.record_outbound_messages([{"role": "user", "content": truncated_body}])
        assert r.included_passage_ids == ()
        assert r.partial_or_id_only_ids == (foc_id,)

        # 4b. Truncated before closing </text></passage> -> NOT complete
        truncated_xml = xml_payload.split("</text>", 1)[0]
        r = target.record_outbound_messages([{"role": "user", "content": truncated_xml}])
        assert r.included_passage_ids == ()
        assert r.partial_or_id_only_ids == (foc_id,)

        # 5. Valid ID with modified body -> NOT complete
        r = target.record_outbound_messages(
            [{"role": "user", "content": xml_payload.replace("cross-origin", "same-origin")}]
        )
        assert r.included_passage_ids == ()
        assert r.partial_or_id_only_ids == (foc_id,)

        # 6. Complete metadata with missing body -> NOT complete
        meta_only = xml_payload.split("<text>", 1)[0]
        r = target.record_outbound_messages([{"role": "user", "content": meta_only}])
        assert r.included_passage_ids == ()
        assert r.partial_or_id_only_ids == (foc_id,)


# ---------------------------------------------------------------------------
# WP4, WP5, WP6: Real Localhost HTTP/SSE + Workbench LocalHttpCaptureProxy
# ---------------------------------------------------------------------------


class _ScriptedOpenAIServer:
    """Deterministic localhost OpenAI-compatible HTTP/SSE server (zero live LLM calls)."""

    def __init__(self, script: list[dict[str, Any]]) -> None:
        self.script = list(script)
        self.received: list[dict[str, Any]] = []
        parent = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                req = json.loads(self.rfile.read(length).decode("utf-8"))
                parent.received.append(req)
                idx = min(len(parent.received) - 1, len(parent.script) - 1)
                step = parent.script[idx]
                status = step.get("status", 200)
                if status != 200:
                    body = json.dumps(
                        {"error": {"message": f"scripted {status}", "type": "server_error"}}
                    ).encode("utf-8")
                    self.send_response(status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return

                finish = step.get("finish_reason", "stop")
                content = step.get("content", "scripted ok")
                if req.get("stream"):
                    chunks = [
                        {
                            "id": f"chatcmpl-{idx}",
                            "object": "chat.completion.chunk",
                            "created": 1,
                            "model": req.get("model", "fake"),
                            "choices": [
                                {"index": 0, "delta": {"role": "assistant", "content": content}, "finish_reason": None}
                            ],
                        },
                        {
                            "id": f"chatcmpl-{idx}",
                            "object": "chat.completion.chunk",
                            "created": 1,
                            "model": req.get("model", "fake"),
                            "choices": [{"index": 0, "delta": {}, "finish_reason": finish}],
                            "usage": {"prompt_tokens": 10, "completion_tokens": 3, "total_tokens": 13},
                        },
                    ]
                    payload = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
                    raw = payload.encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
                else:
                    body = json.dumps(
                        {
                            "id": f"chatcmpl-{idx}",
                            "object": "chat.completion",
                            "created": 1,
                            "model": req.get("model", "fake"),
                            "choices": [
                                {
                                    "index": 0,
                                    "message": {"role": "assistant", "content": content},
                                    "finish_reason": finish,
                                }
                            ],
                            "usage": {"prompt_tokens": 10, "completion_tokens": 3, "total_tokens": 13},
                        }
                    ).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self._server.server_port}/v1"

    def __enter__(self) -> "_ScriptedOpenAIServer":
        self._thread.start()
        return self

    def __exit__(self, *args) -> None:
        self._server.shutdown()
        self._server.server_close()


def _make_local_coder(
    tmp_path: Path,
    base_url: str,
    *,
    stream: bool,
    supports_prefill: bool = False,
    oracle_provider=None,
    grace_provider=None,
) -> Coder:
    m = Model("openai/fake-local-model", weak_model=False, editor_model=False)
    m.info = {
        "max_input_tokens": 32768,
        "max_output_tokens": 4096,
        "supports_assistant_prefill": supports_prefill,
    }
    m.extra_params = {
        "api_base": base_url,
        "api_key": "test-local-key",
        "num_retries": 0,
    }
    m.weak_model = m
    m.weak_model_name = m.name
    return Coder.create(
        main_model=m,
        edit_format="whole",
        io=InputOutput(yes=True, pretty=False, fancy_input=False),
        oracle_provider=oracle_provider,
        grace_provider=grace_provider,
        use_git=False,
        map_tokens=0,
        stream=stream,
        auto_commits=False,
        auto_lint=False,
        auto_test=False,
        detect_urls=False,
    )


@pytest.mark.parametrize("stream", [True, False])
def test_wp6_real_http_sse_length_termination_records_response_observed_not_complete(
    tmp_path: Path, monkeypatch, stream: bool
) -> None:
    """IV-02: Real HTTP 200 finish_reason='length' (stream & non-stream) sets response_observed=True,
    response_received=True, response_complete=False, finish_reason='length'."""
    monkeypatch.setenv("OPENAI_API_KEY", "test-local-key")
    (tmp_path / "memory").mkdir(exist_ok=True)
    store = tmp_path / "memory" / "store.jsonl"
    store.write_text("", encoding="utf-8")

    grace_session = GraceSession(
        GraceConfig(enabled=True, mode="early", store_path=str(store)),
        transport=FakeGraceTransport(responses=[make_payload(selected=[make_fact("F-LEN-1")])]),
    )

    with _ScriptedOpenAIServer([{"status": 200, "finish_reason": "length", "content": "partial"}]) as srv:
        with LocalHttpCaptureProxy(srv.base_url, max_generation_calls=4) as proxy:
            coder = _make_local_coder(tmp_path, proxy.base_url, stream=stream, grace_provider=grace_session)
            grace_session.prepare_turn("Fix length handling", repo_root=str(tmp_path))
            # Direct send_message without init_before_message must NOT raise AttributeError
            list(coder.send_message("Fix length handling"))

            assert len(proxy.captured_requests) == 1
            assert proxy.captured_requests[0]["status_code"] == 200
            inv = grace_session.invocation_history[-1]
            assert inv.response_observed is True
            assert inv.response_complete is False
            assert inv.finish_reason == "length"
            assert inv.included_in_outbound is True
            assert grace_session.last_receipt.response_received is True
            assert grace_session.last_receipt.response_complete is False
            assert grace_session.last_receipt.last_finish_reason == "length"


def test_wp6_real_http_503_then_200_and_prefill_continuation_preserve_per_attempt_records(
    tmp_path: Path, monkeypatch
) -> None:
    """IV-03: Real HTTP 503 -> 200 retry and length -> assistant-prefill continuation preserve
    every attempt independently and recompute messages_sha256 when messages change."""
    monkeypatch.setenv("OPENAI_API_KEY", "test-local-key")
    monkeypatch.setattr("aider.coders.base_coder.time.sleep", lambda *_: None)

    pid = "e" * 24

    def oracle_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"results": [_passage(pid, "RFC 9110", "/data/network-protocol-rfcs/rfc9110.txt", "Strip auth")]},
        )

    oracle_prov = create_oracle_provider(
        OracleConfig(enabled=True, mode="always", source_ids=("network-protocol-rfcs",), max_context_tokens=20000),
        transport=httpx.MockTransport(oracle_handler),
    )

    # Script: Attempt 1 -> 503, Attempt 2 -> 200 length (triggers prefill continuation), Attempt 3 -> 200 stop
    script = [
        {"status": 503},
        {"status": 200, "finish_reason": "length", "content": "part 1 "},
        {"status": 200, "finish_reason": "stop", "content": "part 2"},
    ]
    with _ScriptedOpenAIServer(script) as srv:
        with LocalHttpCaptureProxy(srv.base_url, max_generation_calls=4) as proxy:
            coder = _make_local_coder(
                tmp_path,
                proxy.base_url,
                stream=False,
                supports_prefill=True,
                oracle_provider=oracle_prov,
            )
            msg = coder.get_oracle_message("Strip Authorization on redirect")
            list(coder.send_message(msg))

            assert len(proxy.captured_requests) == 3
            assert [r["status_code"] for r in proxy.captured_requests] == [503, 200, 200]

            invs = oracle_prov.invocation_history
            assert len(invs) == 3
            # Attempt 1: HTTP 503
            assert invs[0].attempt_index == 1 and invs[0].is_retry is False
            assert invs[0].finish_reason == "error" and invs[0].http_status == 503
            assert invs[0].response_complete is False
            assert invs[0].complete_passage_ids == (pid,)
            # Attempt 2: Retry -> HTTP 200 length
            assert invs[1].attempt_index == 2 and invs[1].is_retry is True and invs[1].is_continuation is False
            assert invs[1].messages_sha256 == invs[0].messages_sha256
            assert invs[1].response_observed is True and invs[1].response_complete is False
            assert invs[1].finish_reason == "length"
            # Attempt 3: Assistant-prefill continuation -> messages changed & exposure recomputed -> HTTP 200 stop
            assert invs[2].attempt_index == 3 and invs[2].is_continuation is True
            assert invs[2].message_count == invs[1].message_count + 1
            assert invs[2].messages_sha256 != invs[1].messages_sha256
            assert invs[2].response_observed is True and invs[2].response_complete is True
            assert invs[2].finish_reason == "stop"
            assert invs[2].complete_passage_ids == (pid,)
