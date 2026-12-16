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
    GraceActivationAdapter,
    GraceConfig,
    GraceSession,
)
from aider.hooks import EditProposal, TestRunObservation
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


def test_wp1_automatic_nl_claim_construction_disabled_on_counterexamples(tmp_path: Path) -> None:
    """Pass 04: Automatic NL Step A claim synthesis is disabled; Pass 04 counterexamples
    ('miscalculates', 'miscalculates for empty lists', 'overflows') produce 0 claims and 0 extra
    get/query calls while preserving candidate_previews."""
    (tmp_path / "memory").mkdir()
    store = tmp_path / "memory" / "store.jsonl"
    store.write_text("", encoding="utf-8")

    preview_payload = make_payload(
        withheld=[{"record_id": "R-ADV-1", "reason": "no_witness"}],
        candidate_previews=[
            {
                "record_id": "R-ADV-1",
                "kind": "unverified_candidate",
                "reason": "no_witness",
                "scope": "scoring.py",
                "trigger": "Update proposal scoring",
                "next_step": "inspect_rule",
            }
        ],
    )
    get_calls: list[tuple[str, ...]] = []
    transport = FakeGraceTransport(responder=lambda _req: preview_payload)
    transport.get = lambda store_path, ids, source_root=None: (
        get_calls.append(tuple(ids)) or {"status": "ok", "record": {}}
    )
    session = GraceSession(
        GraceConfig(enabled=True, mode="early", store_path=str(store)),
        transport=transport,
    )

    for task in (
        "Update proposal scoring miscalculates.",
        "Update proposal scoring miscalculates for empty lists.",
        "Update proposal scoring overflows.",
        "Update proposal scoring for empty lists without changing the public API.",
        "Update proposal scoring.",
    ):
        receipt = session.prepare_turn(task, repo_root=str(tmp_path))
        assert receipt.episode_ids == ()
        assert receipt.claims_proposed_ids == ()
        assert receipt.candidate_preview_ids == ("R-ADV-1",)
    assert get_calls == []
    assert len(transport.query_requests) == 5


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

    # Turn 1: begin_turn() starts Turn 1, admits F-TURN1, and completes dispatch
    assert session.begin_turn() == 1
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

    # Turn 2: begin_turn() advances turn_id and detaches active turn receipt; no new memory admitted
    assert session.begin_turn() == 2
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
    assert inv1.turn_id == 1 and inv1.admitted_ids == ("F-TURN1",) and inv1.included_in_outbound is True
    assert inv2.turn_id == 2 and inv2.admitted_ids == () and inv2.included_in_outbound is False and inv2.historical_context_present is False
    assert inv3.turn_id == 2 and inv3.admitted_ids == () and inv3.included_in_outbound is False and inv3.historical_context_present is True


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
                empty_choices = bool(step.get("empty_choices", False))
                incomplete_sse = bool(step.get("incomplete_sse", False))
                if req.get("stream"):
                    if empty_choices:
                        chunks = [
                            {
                                "id": f"chatcmpl-{idx}",
                                "object": "chat.completion.chunk",
                                "created": 1,
                                "model": req.get("model", "fake"),
                                "choices": [],
                            }
                        ]
                        payload = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
                    elif incomplete_sse:
                        chunks = [
                            {
                                "id": f"chatcmpl-{idx}",
                                "object": "chat.completion.chunk",
                                "created": 1,
                                "model": req.get("model", "fake"),
                                "choices": [
                                    {"index": 0, "delta": {"role": "assistant", "content": content}, "finish_reason": None}
                                ],
                            }
                        ]
                        # Deliberately omit final finish_reason chunk and [DONE]
                        payload = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks)
                    else:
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
                    if empty_choices:
                        choices = []
                    else:
                        msg_obj: dict[str, Any] = {"role": "assistant", "content": content}
                        if "tool_calls" in step:
                            msg_obj["tool_calls"] = step["tool_calls"]
                        choices = [
                            {
                                "index": 0,
                                "message": msg_obj,
                                "finish_reason": finish,
                            }
                        ]
                    body = json.dumps(
                        {
                            "id": f"chatcmpl-{idx}",
                            "object": "chat.completion",
                            "created": 1,
                            "model": req.get("model", "fake"),
                            "choices": choices,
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


# ---------------------------------------------------------------------------
# Pass 04 Controls: Split-message IV-01, Turn Identity, Single-Owner Receipt,
# and Actual Provider Response Outcomes
# ---------------------------------------------------------------------------


def test_pass04_oracle_iv01_split_across_messages_and_multi_passage_controls() -> None:
    """Pass 04 IV-01: Complete passage verification checks individual non-assistant messages.
    A passage split across 2 or 3 messages must NEVER count as complete; multiple complete
    passages in one message and complete historical passages in context must be recognized
    in both OracleSession (adaptive) and OracleContextProvider (always)."""
    pid1 = "1" * 24
    pid2 = "2" * 24

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/sources":
            return httpx.Response(
                200,
                json={"sources": [{"source": "/data/network-protocol-rfcs/rfc9110.txt"}]},
            )
        top_k = json.loads(request.content).get("top_k", 3)
        results = [
            _passage(pid1, "RFC 9110", "/data/network-protocol-rfcs/rfc9110.txt", "Strip Authorization on cross-origin redirect."),
            _passage(pid2, "RFC 9110", "/data/network-protocol-rfcs/rfc9110.txt", "Origin includes scheme, host, and port."),
        ]
        return httpx.Response(200, json={"results": results[:top_k]})

    for mode in ("adaptive", "always"):
        prov = create_oracle_provider(
            OracleConfig(
                enabled=True,
                mode=mode,
                source_ids=("network-protocol-rfcs",),
                max_context_tokens=20000,
                foundation_sources=("network-protocol-rfcs",),
            ),
            transport=httpx.MockTransport(handler),
        )
        if mode == "adaptive":
            assert isinstance(prov, OracleSession)
            prov.retrieve("redirect auth", len)
            rendered = prov.respond(
                '<oracle_search>{"query":"RFC 9110 redirect","source":"network-protocol-rfcs"}</oracle_search>',
                len,
            )
            assert rendered is not None
        else:
            assert isinstance(prov, OracleContextProvider)
            rendered = prov.retrieve("RFC 9110 redirect", len)

        blocks = prov._rendered_passages
        assert pid1 in blocks and pid2 in blocks
        b1 = blocks[pid1]
        lines = b1.splitlines()
        assert len(lines) >= 3

        # 1. Split across 2 messages -> partial, NOT complete!
        split2_a = "\n".join(lines[: len(lines) // 2])
        split2_b = "\n".join(lines[len(lines) // 2 :])
        inv_s2 = prov.record_invocation_attempt(
            [{"role": "user", "content": split2_a}, {"role": "user", "content": split2_b}],
            invocation_id=1,
            attempt_index=1,
        )
        assert inv_s2.complete_passage_ids == ()
        assert pid1 in inv_s2.partial_or_id_only_ids

        # 2. Split across 3 messages -> partial, NOT complete!
        inv_s3 = prov.record_invocation_attempt(
            [
                {"role": "user", "content": lines[0]},
                {"role": "user", "content": "\n".join(lines[1:-1])},
                {"role": "user", "content": lines[-1]},
            ],
            invocation_id=2,
            attempt_index=1,
        )
        assert inv_s3.complete_passage_ids == ()
        assert pid1 in inv_s3.partial_or_id_only_ids

        # 3. Multiple complete passages in one message -> both complete!
        inv_multi = prov.record_invocation_attempt(
            [{"role": "user", "content": rendered}],
            invocation_id=3,
            attempt_index=1,
        )
        assert set(inv_multi.complete_passage_ids) == {pid1, pid2}
        assert inv_multi.partial_or_id_only_ids == ()

        # 4. Complete historical evidence legitimately present in an earlier user message
        inv_hist = prov.record_invocation_attempt(
            [
                {"role": "user", "content": f"Earlier turn context:\n{b1}"},
                {"role": "assistant", "content": f"Noted {pid1}"},
                {"role": "user", "content": "Continue implementing."},
            ],
            invocation_id=4,
            attempt_index=1,
        )
        assert inv_hist.complete_passage_ids == (pid1,)
        assert inv_hist.assistant_citation_ids == ()


def test_pass04_grace_turn_identity_early_event_invalidation_and_revalidation(
    tmp_path: Path,
) -> None:
    """Pass 04: EARLY and EVENT use identical begin_turn() turn identity semantics.
    invalidate(), clear_turn_context(), and revalidate_before_delivery() within one turn
    do NOT increment turn_id, and finalized historical receipts remain unchanged."""
    (tmp_path / "memory").mkdir()
    store = tmp_path / "memory" / "store.jsonl"
    store.write_text("", encoding="utf-8")

    for mode in ("early", "event"):
        transport = FakeGraceTransport(
            responses=[
                make_payload(selected=[make_fact("F-T1")]),
                make_payload(selected=[make_fact("F-T2")]),
            ]
        )
        session = GraceSession(
            GraceConfig(enabled=True, mode=mode, store_path=str(store)),
            transport=transport,
        )
        assert session.turn_id == 0

        # Logical Turn 1
        assert session.begin_turn() == 1
        r1 = session.prepare_turn("Turn 1 task", repo_root=str(tmp_path))
        assert r1.turn_id == 1

        # Invalidate and clear_turn_context within Turn 1 MUST NOT increment turn_id
        session.invalidate()
        assert session.turn_id == 1
        session.clear_turn_context()
        assert session.turn_id == 1

        # Revalidation within Turn 1 MUST NOT increment turn_id
        session.prepare_turn("Turn 1 task", repo_root=str(tmp_path))
        session.revalidate_before_delivery()
        assert session.turn_id == 1

        # Logical Turn 2
        assert session.begin_turn() == 2
        assert session.active_turn_receipt is None
        r2 = session.prepare_turn("Turn 2 task", repo_root=str(tmp_path))
        assert r2.turn_id == 2
        assert session.receipts[0].turn_id == 1
        assert session.receipts[0].admitted_ids == ("F-T1",)


def test_pass04_grace_single_owner_receipt_state_survives_dispatch_and_shedding(
    tmp_path: Path,
) -> None:
    """Pass 04: GraceActivationAdapter updates receipt state exclusively via
    GraceSession.annotate_active_receipt(). Annotations (decision_preceded_delivery,
    continuation_turns_added) survive subsequent dispatch, retries, budget shedding,
    and response processing, and never mutate finalized prior receipts."""
    (tmp_path / "memory").mkdir()
    store = tmp_path / "memory" / "store.jsonl"
    store.write_text("", encoding="utf-8")

    transport = FakeGraceTransport(
        responses=[
            make_payload(selected=[make_fact("F-T1")]),
            make_payload(selected=[make_fact("F-T2-A"), make_fact("F-T2-B")]),
        ]
    )
    session = GraceSession(
        GraceConfig(enabled=True, mode="event", store_path=str(store)),
        transport=transport,
    )
    adapter = GraceActivationAdapter(session)

    # Turn 1: admit and finalize
    session.begin_turn()
    session.prepare_turn("Turn 1", repo_root=str(tmp_path))
    session.record_invocation_attempt(
        [{"role": "user", "content": session.active_context}], invocation_id=1, attempt_index=1
    )
    session.record_invocation_outcome(
        response_observed=True, response_complete=True, finish_reason="stop"
    )
    finalized_t1 = session.receipts[0]

    # Turn 2: test_failure event activation sets decision_preceded_delivery=True & continuation_turns_added=1
    session.begin_turn()
    adapter.reset_turn()
    obs = TestRunObservation.create(
        command="pytest tests/test_app.py",
        cwd=str(tmp_path),
        exit_status=1,
        output="FAILED tests/test_app.py::test_score - AssertionError\n",
    )
    res = adapter.on_test_failure(obs, task="Turn 2", repo_root=str(tmp_path))
    assert res is not None and res.continuation
    assert session.active_turn_receipt is not None
    assert session.active_turn_receipt.decision_preceded_delivery is True
    assert session.active_turn_receipt.continuation_turns_added == 1

    # Subsequent dispatch attempt, retry, budget shedding, and response outcome MUST preserve annotations!
    session.record_invocation_attempt(
        [{"role": "user", "content": session.active_context}], invocation_id=2, attempt_index=1
    )
    session.record_invocation_outcome(
        response_observed=False, response_complete=False, finish_reason="error", http_status=503
    )
    # Budget shed F-T2-B, keeping F-T2-A
    session.apply_budget_shedding((session.active_records[0],))
    session.record_invocation_attempt(
        [{"role": "user", "content": session.active_context}],
        invocation_id=2,
        attempt_index=2,
        is_retry=True,
    )
    session.record_invocation_outcome(
        response_observed=True, response_complete=True, finish_reason="stop"
    )

    t2 = session.last_receipt
    assert t2 is not None
    assert t2.turn_id == 2
    assert t2.decision_preceded_delivery is True
    assert t2.continuation_turns_added == 1
    assert t2.budget_shed_ids == ("F-T2-B",)
    assert t2.dispatch_attempts == 2
    assert t2.response_received is True
    assert t2.response_complete is True
    # Turn 1 finalized receipt completely untouched!
    assert session.receipts[0] == finalized_t1


@pytest.mark.parametrize(
    "case_name,stream,step,exp_observed,exp_complete,exp_finish",
    [
        ("non_stream_tool_calls", False, {"status": 200, "finish_reason": "tool_calls", "content": ""}, True, True, "tool_calls"),
        ("non_stream_content_filter", False, {"status": 200, "finish_reason": "content_filter", "content": "filtered"}, True, False, "content_filter"),
        ("non_stream_empty_choices", False, {"status": 200, "empty_choices": True}, False, False, None),
        ("stream_content_filter", True, {"status": 200, "finish_reason": "content_filter", "content": "filtered"}, True, False, "content_filter"),
        ("stream_incomplete_sse", True, {"status": 200, "incomplete_sse": True, "content": "partial"}, True, False, "error"),
        ("http_500_error", False, {"status": 500}, True, False, "error"),
    ],
)
def test_pass04_real_http_sse_actual_response_outcomes(
    tmp_path: Path,
    monkeypatch,
    case_name: str,
    stream: bool,
    step: dict[str, Any],
    exp_observed: bool,
    exp_complete: bool,
    exp_finish: str | None,
) -> None:
    """Pass 04 IV-02: Real localhost HTTP/SSE outcomes record actual provider finish_reason
    and observed/complete state without assuming normal return means 'stop'."""
    monkeypatch.setenv("OPENAI_API_KEY", "test-local-key")
    monkeypatch.setattr("aider.coders.base_coder.time.sleep", lambda *_: None)

    pid = "f" * 24

    def oracle_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"results": [_passage(pid, "RFC 9110", "/data/network-protocol-rfcs/rfc9110.txt", "Strip auth")]},
        )

    oracle_prov = create_oracle_provider(
        OracleConfig(enabled=True, mode="always", source_ids=("network-protocol-rfcs",), max_context_tokens=20000),
        transport=httpx.MockTransport(oracle_handler),
    )

    with _ScriptedOpenAIServer([step]) as srv:
        with LocalHttpCaptureProxy(srv.base_url, max_generation_calls=1) as proxy:
            coder = _make_local_coder(
                tmp_path,
                proxy.base_url,
                stream=stream,
                oracle_provider=oracle_prov,
            )
            msg = coder.get_oracle_message(f"Check outcome {case_name}")
            try:
                list(coder.send_message(msg))
            except Exception:
                pass

            invs = oracle_prov.invocation_history
            assert len(invs) >= 1, case_name
            inv = invs[0]
            assert inv.response_observed is exp_observed, case_name
            assert inv.response_complete is exp_complete, case_name
            assert inv.finish_reason == exp_finish, case_name


def test_pass04_local_response_processing_exception_records_error_not_complete(
    tmp_path: Path, monkeypatch
) -> None:
    """Pass 04 IV-02: Exception during local response processing records error and never
    claims response_complete=True."""
    monkeypatch.setenv("OPENAI_API_KEY", "test-local-key")
    pid = "9" * 24

    def oracle_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"results": [_passage(pid, "RFC 9110", "/data/network-protocol-rfcs/rfc9110.txt", "Strip auth")]},
        )

    oracle_prov = create_oracle_provider(
        OracleConfig(enabled=True, mode="always", source_ids=("network-protocol-rfcs",), max_context_tokens=20000),
        transport=httpx.MockTransport(oracle_handler),
    )
    coder = _make_local_coder(
        tmp_path,
        "http://127.0.0.1:1/v1",
        stream=False,
        oracle_provider=oracle_prov,
    )

    def broken_send(*args, **kwargs):
        raise RuntimeError("local_parser_crash")
        yield  # pragma: no cover

    monkeypatch.setattr(coder, "send", broken_send)
    msg = coder.get_oracle_message("Trigger local exception")
    list(coder.send_message(msg))

    invs = oracle_prov.invocation_history
    assert len(invs) == 1
    assert invs[0].response_observed is False
    assert invs[0].response_complete is False
    assert invs[0].finish_reason == "local_error"
    assert invs[0].error_type == "RuntimeError"


def test_pass04_missing_finish_reason_at_coder_boundary_records_unknown_not_stop(
    tmp_path: Path, monkeypatch
) -> None:
    """Pass 04 IV-02: When provider returns content without a finish_reason (bypassing
    LiteLLM's non-streaming default), base_coder records response_observed=True,
    response_complete=False, finish_reason='unknown' — never assuming 'stop'."""
    monkeypatch.setenv("OPENAI_API_KEY", "test-local-key")
    pid = "8" * 24

    def oracle_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"results": [_passage(pid, "RFC 9110", "/data/network-protocol-rfcs/rfc9110.txt", "Strip auth")]},
        )

    oracle_prov = create_oracle_provider(
        OracleConfig(enabled=True, mode="always", source_ids=("network-protocol-rfcs",), max_context_tokens=20000),
        transport=httpx.MockTransport(oracle_handler),
    )
    coder = _make_local_coder(
        tmp_path,
        "http://127.0.0.1:1/v1",
        stream=False,
        oracle_provider=oracle_prov,
    )

    def send_without_finish_reason(*args, **kwargs):
        coder._last_send_response_observed = True
        coder._last_send_finish_reason = None
        coder.partial_response_content = "partial text without finish reason"
        yield "partial text without finish reason"

    monkeypatch.setattr(coder, "send", send_without_finish_reason)
    msg = coder.get_oracle_message("Check missing finish_reason")
    list(coder.send_message(msg))

    invs = oracle_prov.invocation_history
    assert len(invs) == 1
    assert invs[0].response_observed is True
    assert invs[0].response_complete is False
    assert invs[0].finish_reason == "unknown"


# ---------------------------------------------------------------------------
# Pass 04 Final Two-Defect Corrections:
# 1. GRACE cache vs turn-specific budget isolation + EVENT revalidation
# 2. Response observation preservation on tool_calls / local_error / interrupt
# ---------------------------------------------------------------------------


def test_pass04_final_grace_cache_and_budget_isolation_across_early_turns(
    tmp_path: Path,
) -> None:
    """Pass 04 Final #1: Cached governed selection is immutable and isolated from
    turn-specific budget shedding. Consecutive EARLY turns with larger, smaller, and
    unchanged budgets each restore A+B before applying their own budget, while
    preserving finalized receipts, turn identity, and freshness checks on shed files."""
    (tmp_path / "memory").mkdir()
    store = tmp_path / "memory" / "store.jsonl"
    store.write_text("", encoding="utf-8")
    src_b = tmp_path / "src" / "b.py"
    src_b.parent.mkdir()
    src_b.write_text("x = 1\n", encoding="utf-8")

    fact_a = make_fact("F-A")
    fact_b = make_fact("F-B")
    fact_b["sources"] = [{"path": "src/b.py", "line": 1}]

    transport = FakeGraceTransport(
        responses=[
            make_payload(selected=[fact_a, fact_b]),
            make_payload(selected=[fact_a]),
        ]
    )
    session = GraceSession(
        GraceConfig(enabled=True, mode="early", store_path=str(store)),
        transport=transport,
    )

    # Turn 1: retrieves A+B, budget shedding removes B
    assert session.begin_turn() == 1
    r1_init = session.prepare_turn("Same task", repo_root=str(tmp_path))
    assert r1_init.admitted_ids == ("F-A", "F-B")
    r1_shed = session.apply_budget_shedding((session.active_records[0],))
    assert r1_shed is not None
    assert r1_shed.admitted_ids == ("F-A",)
    assert r1_shed.budget_shed_ids == ("F-B",)
    finalized_t1_shed = session.last_receipt

    # Turn 2 (larger budget — no shedding): cache hit restores complete A+B!
    assert session.begin_turn() == 2
    r2 = session.prepare_turn("Same task", repo_root=str(tmp_path))
    assert r2.turn_id == 2
    assert r2.admitted_ids == ("F-A", "F-B")
    assert r2.budget_shed_ids == ()
    assert tuple(r.id for r in session.active_records) == ("F-A", "F-B")
    assert len(transport.query_requests) == 1  # cache hit, no redundant query!

    # Turn 3 (smaller budget — sheds both A and B): cache hit restores A+B, then sheds both
    assert session.begin_turn() == 3
    r3 = session.prepare_turn("Same task", repo_root=str(tmp_path))
    assert r3.turn_id == 3
    assert r3.admitted_ids == ("F-A", "F-B")
    r3_shed = session.apply_budget_shedding(())
    assert r3_shed is not None
    assert r3_shed.admitted_ids == ()
    assert r3_shed.budget_shed_ids == ("F-A", "F-B")
    assert len(transport.query_requests) == 1

    # Turn 4 (unchanged budget — sheds B again): cache hit restores A+B, then sheds B
    assert session.begin_turn() == 4
    r4 = session.prepare_turn("Same task", repo_root=str(tmp_path))
    assert r4.turn_id == 4
    assert r4.admitted_ids == ("F-A", "F-B")
    r4_shed = session.apply_budget_shedding((session.active_records[0],))
    assert r4_shed is not None
    assert r4_shed.admitted_ids == ("F-A",)
    assert r4_shed.budget_shed_ids == ("F-B",)
    assert len(transport.query_requests) == 1

    # Turn 1 finalized receipt remained completely untouched!
    assert finalized_t1_shed in session.receipts
    assert finalized_t1_shed.turn_id == 1
    assert finalized_t1_shed.admitted_ids == ("F-A",)
    assert finalized_t1_shed.budget_shed_ids == ("F-B",)

    # Turn 5: mutating src/b.py (cited by shed F-B!) MUST invalidate cache and re-query GRACE
    src_b.write_text("x = 2\n", encoding="utf-8")
    assert session.begin_turn() == 5
    r5 = session.prepare_turn("Same task", repo_root=str(tmp_path))
    assert r5.turn_id == 5
    assert len(transport.query_requests) == 2
    assert r5.admitted_ids == ("F-A",)


def test_pass04_final_event_annotations_preserved_across_freshness_revalidation(
    tmp_path: Path,
) -> None:
    """Pass 04 Final: EVENT annotations (decision_preceded_delivery, continuation_turns_added)
    survive mid-turn freshness revalidation without incrementing turn_id."""
    (tmp_path / "memory").mkdir()
    store = tmp_path / "memory" / "store.jsonl"
    store.write_text("", encoding="utf-8")
    src = tmp_path / "src" / "app.py"
    src.parent.mkdir()
    src.write_text("def score(): return 1\n", encoding="utf-8")

    fact = make_fact("F-EV")
    fact["sources"] = [{"path": "src/app.py", "line": 1}]
    transport = FakeGraceTransport(
        responses=[
            make_payload(selected=[fact]),
            make_payload(selected=[fact]),
        ]
    )
    session = GraceSession(
        GraceConfig(enabled=True, mode="event", store_path=str(store)),
        transport=transport,
    )
    adapter = GraceActivationAdapter(session)

    assert session.begin_turn() == 1
    obs = TestRunObservation.create(
        command="pytest tests/test_app.py",
        cwd=str(tmp_path),
        exit_status=1,
        output="FAILED tests/test_app.py::test_score - AssertionError\n",
    )
    res = adapter.on_test_failure(obs, task="Fix scoring", repo_root=str(tmp_path))
    assert res is not None and res.continuation
    assert session.active_turn_receipt is not None
    assert session.active_turn_receipt.decision_preceded_delivery is True
    assert session.active_turn_receipt.continuation_turns_added == 1

    # Mutate cited source file before outbound delivery -> triggers freshness revalidation
    src.write_text("def score(): return 2\n", encoding="utf-8")
    refreshed = session.revalidate_before_delivery()
    assert refreshed is not None
    assert session.turn_id == 1
    assert refreshed.turn_id == 1
    assert refreshed.decision_preceded_delivery is True
    assert refreshed.continuation_turns_added == 1
    assert len(transport.query_requests) == 2


def test_pass04_final_response_observation_preserved_on_tool_calls_local_error_and_interrupt(
    tmp_path: Path, monkeypatch
) -> None:
    """Pass 04 Final #2: Real localhost HTTP controls for tool_calls without textual content:
    (a) normal completion -> response_observed=True, finish_reason='tool_calls', local_outcome='ok', complete=True;
    (b) local exception after observation -> response_observed=True, finish_reason='tool_calls', local_outcome='local_error', complete=False;
    (c) KeyboardInterrupt without textual content -> response_observed=True, finish_reason='tool_calls', local_outcome='interrupted', complete=False."""
    monkeypatch.setenv("OPENAI_API_KEY", "test-local-key")
    pid = "c" * 24

    def oracle_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"results": [_passage(pid, "RFC 9110", "/data/network-protocol-rfcs/rfc9110.txt", "Strip auth")]},
        )

    tool_call_step = {
        "status": 200,
        "finish_reason": "tool_calls",
        "content": None,
        "tool_calls": [
            {
                "id": "call_1",
                "type": "function",
                "function": {"name": "noop_tool", "arguments": "{}"},
            }
        ],
    }

    with _ScriptedOpenAIServer([tool_call_step, tool_call_step, tool_call_step]) as srv:
        with LocalHttpCaptureProxy(srv.base_url, max_generation_calls=3) as proxy:
            oracle_prov = create_oracle_provider(
                OracleConfig(enabled=True, mode="always", source_ids=("network-protocol-rfcs",), max_context_tokens=20000),
                transport=httpx.MockTransport(oracle_handler),
            )
            coder = _make_local_coder(
                tmp_path,
                proxy.base_url,
                stream=False,
                oracle_provider=oracle_prov,
            )
            msg = coder.get_oracle_message("Call tool without text")

            # (a) Normal completion with tool_calls and content=None
            list(coder.send_message(msg))
            inv_ok = oracle_prov.invocation_history[-1]
            assert inv_ok.response_observed is True
            assert inv_ok.finish_reason == "tool_calls"
            assert inv_ok.local_outcome == "ok"
            assert inv_ok.response_complete is True
            assert inv_ok.error_type is None

            # (b) Local exception raised AFTER provider response observed (with empty text)
            orig_assistant_output = coder.io.assistant_output
            def boom_output(*args, **kwargs):
                raise RuntimeError("post_response_render_crash")
            monkeypatch.setattr(coder.io, "assistant_output", boom_output)
            list(coder.send_message(msg))
            inv_err = oracle_prov.invocation_history[-1]
            assert inv_err.response_observed is True
            assert inv_err.finish_reason == "tool_calls"
            assert inv_err.local_outcome == "local_error"
            assert inv_err.response_complete is False
            assert inv_err.error_type == "RuntimeError"

            # (c) KeyboardInterrupt raised AFTER provider response observed (with empty text)
            def interrupt_output(*args, **kwargs):
                raise KeyboardInterrupt()
            monkeypatch.setattr(coder.io, "assistant_output", interrupt_output)
            list(coder.send_message(msg))
            monkeypatch.setattr(coder.io, "assistant_output", orig_assistant_output)
            inv_int = oracle_prov.invocation_history[-1]
            assert inv_int.response_observed is True
            assert inv_int.finish_reason == "tool_calls"
            assert inv_int.local_outcome == "interrupted"
            assert inv_int.response_complete is False
            assert inv_int.error_type == "KeyboardInterrupt"
