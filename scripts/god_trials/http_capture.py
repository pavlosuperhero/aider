"""Local HTTP request/response capture proxy and treatment-delivery verifier.

Captures the actual OpenAI-compatible HTTP request payloads sent by DAEDAL to
local Qwen and the corresponding raw HTTP response ``usage`` fields without
modifying production ``aider/`` code.

Enforces mandatory smoke acceptance verification:
  - Pre-registered expected GRACE record IDs and Oracle evidence presence in
    treatment arms (GRACE/GOD and ORACLE/GOD) and absence in control arms.
  - Detection of duplicate GRACE packets and unintended context injection.
  - Preservation of request SHA-256 hashes, message positions, raw server usage,
    and delivery evidence.
  - Strict separation of infrastructure correctness, treatment delivery, and
    patch acceptance (missing expected evidence -> ``NOT_VERIFIED`` even when
    the candidate patch passes).
"""

from __future__ import annotations

import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import threading
from typing import Any, Callable, Mapping, Sequence
from urllib.error import HTTPError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from .metrics import UNKNOWN
from .schema import ArmConfig

DEFAULT_FORBIDDEN_UNINTENDED_MARKERS: tuple[str, ...] = (
    "<project_facts",
    "<local_callers",
    "<caller_contract",
    "<caller_audit",
    "<read_range",
    "<tdd_context",
)

SMOKE_INTERPRETATION_GUARD = (
    "Four-slot smoke verifies infrastructure correctness, treatment delivery, "
    "and patch acceptance separately; do not infer token savings or component "
    "effectiveness from this four-slot smoke."
)

_ALLOWED_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def _sha256_str(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _extract_message_text(msg: Mapping[str, Any]) -> str:
    content = msg.get("content", "")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, Mapping) and "text" in item:
                parts.append(str(item["text"]))
            else:
                parts.append(str(item))
        return "\n".join(parts)
    return str(content)


def build_captured_request_record(
    *,
    request_index: int,
    path: str,
    request_payload: Mapping[str, Any],
    response_status: int,
    response_payload: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Build a canonical captured HTTP request/response record."""
    canonical_req = json.dumps(request_payload, sort_keys=True, separators=(",", ":"))
    request_sha256 = f"sha256:{_sha256_str(canonical_req)}"

    raw_messages = request_payload.get("messages") or []
    messages_summary: list[dict[str, Any]] = []
    for idx, msg in enumerate(raw_messages):
        if not isinstance(msg, Mapping):
            continue
        text = _extract_message_text(msg)
        messages_summary.append(
            {
                "index": idx,
                "role": str(msg.get("role", "")),
                "char_len": len(text),
                "sha256": f"sha256:{_sha256_str(text)}",
                "content": text,
            }
        )

    raw_usage = None
    if isinstance(response_payload, Mapping):
        usage_candidate = response_payload.get("usage")
        if isinstance(usage_candidate, Mapping):
            raw_usage = dict(usage_candidate)

    return {
        "request_index": request_index,
        "path": path,
        "status_code": int(response_status),
        "request_sha256": request_sha256,
        "model": request_payload.get("model"),
        "sampling_params": {
            "temperature": request_payload.get("temperature"),
            "top_p": request_payload.get("top_p"),
            "seed": request_payload.get("seed"),
            "max_tokens": request_payload.get("max_tokens"),
        },
        "message_count": len(messages_summary),
        "messages": messages_summary,
        "raw_response_usage": raw_usage,
        "raw_request_payload": json.loads(canonical_req),
        "raw_response_payload": json.loads(json.dumps(response_payload)),
        "finish_reasons": [
            choice.get("finish_reason")
            for choice in (response_payload or {}).get("choices", [])
            if isinstance(choice, Mapping)
        ],
    }


class LocalHttpCaptureProxy:
    """Thread-safe local-only OpenAI-compatible HTTP capture proxy."""

    def __init__(
        self,
        upstream_base_url: str,
        *,
        timeout_seconds: float = 300.0,
        max_generation_calls: int | None = None,
        request_token_counter: Callable[[Mapping[str, Any]], int] | None = None,
        max_input_tokens: int | None = None,
        reserved_completion_tokens: int | None = None,
    ) -> None:
        parsed = urlparse(upstream_base_url)
        host = (parsed.hostname or "").lower()
        if parsed.scheme not in ("http", "https") or host not in _ALLOWED_LOCAL_HOSTS:
            raise ValueError(
                f"BLOCKED_LOCAL_QWEN: capture proxy upstream must be localhost, got {upstream_base_url!r}"
            )
        self.upstream_base_url = upstream_base_url.rstrip("/")
        self.timeout_seconds = float(timeout_seconds)
        if max_generation_calls is not None and max_generation_calls < 1:
            raise ValueError("max_generation_calls must be positive")
        self.max_generation_calls = max_generation_calls
        self.request_token_counter = request_token_counter
        self.max_input_tokens = max_input_tokens
        self.reserved_completion_tokens = reserved_completion_tokens
        self.context_checks: list[dict[str, Any]] = []
        self.generation_calls_started = 0
        self.generation_calls_blocked = 0
        self._lock = threading.Lock()
        self._captured: list[dict[str, Any]] = []
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def port(self) -> int:
        if self._server is None:
            raise RuntimeError("LocalHttpCaptureProxy has not been started.")
        return int(self._server.server_address[1])

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/v1"

    @property
    def captured_requests(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._captured)

    def _record(self, rec: dict[str, Any]) -> None:
        with self._lock:
            self._captured.append(rec)

    def _next_index(self) -> int:
        with self._lock:
            return len(self._captured)

    def start(self) -> "LocalHttpCaptureProxy":
        proxy = self

        class _Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

            def _forward(self, method: str) -> None:
                upstream_parsed = urlparse(proxy.upstream_base_url)
                upstream_prefix = upstream_parsed.path.rstrip("/")
                req_path = self.path
                if upstream_prefix and req_path.startswith(upstream_prefix):
                    target_url = f"{upstream_parsed.scheme}://{upstream_parsed.netloc}{req_path}"
                else:
                    target_url = f"{proxy.upstream_base_url}{req_path}"

                body_bytes = b""
                content_len = int(self.headers.get("Content-Length", "0") or "0")
                if content_len > 0:
                    body_bytes = self.rfile.read(content_len)

                if method == "POST" and proxy.max_input_tokens is not None:
                    try:
                        if proxy.request_token_counter is None:
                            raise ValueError("TOKENIZER_REQUIRED")
                        payload = json.loads(body_bytes)
                        if payload.get("max_tokens") != proxy.reserved_completion_tokens:
                            raise ValueError("COMPLETION_RESERVATION_MISMATCH")
                        if any(payload.get(k) for k in ("tools", "functions", "tool_choice")):
                            raise ValueError("UNSUPPORTED_TEMPLATE_FIELDS")
                        if any(
                            not isinstance(m.get("content"), str)
                            for m in payload.get("messages", [])
                        ):
                            raise ValueError("UNSUPPORTED_MESSAGE_CONTENT")
                        count = proxy.request_token_counter(payload)
                        if not isinstance(count, int) or count < 0:
                            raise ValueError("INVALID_TOKEN_COUNT")
                        if count > proxy.max_input_tokens:
                            raise ValueError("INPUT_CONTEXT_LIMIT")
                        with proxy._lock:
                            proxy.context_checks.append({"input_tokens": count, "accepted": True})
                    except Exception as exc:
                        with proxy._lock:
                            proxy.context_checks.append({"accepted": False, "error": str(exc)})
                        raw = json.dumps(
                            {
                                "error": {
                                    "message": str(exc),
                                    "type": "invalid_request_error",
                                    "code": "context_length_exceeded",
                                }
                            }
                        ).encode()
                        self.send_response(400)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(raw)))
                        self.end_headers()
                        self.wfile.write(raw)
                        return

                # Reserve BEFORE forwarding, atomically: a timeout/error still consumes
                # the call. A bounded diagnostic never retries an uncertain dispatch.
                if method == "POST" and proxy.max_generation_calls is not None:
                    with proxy._lock:
                        allowed = (
                            req_path == "/v1/chat/completions"
                            and proxy.generation_calls_started < proxy.max_generation_calls
                        )
                        if allowed:
                            proxy.generation_calls_started += 1
                        else:
                            proxy.generation_calls_blocked += 1
                    if not allowed:
                        payload = b'{"error":"GENERATION_CALL_LIMIT"}'
                        self.send_response(429)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(payload)))
                        self.end_headers()
                        self.wfile.write(payload)
                        return

                fwd_headers = {}
                for h_name in ("Content-Type", "Authorization", "Accept"):
                    val = self.headers.get(h_name)
                    if val is not None:
                        fwd_headers[h_name] = val

                req = Request(target_url, data=body_bytes if method == "POST" else None, headers=fwd_headers, method=method)
                try:
                    with urlopen(req, timeout=proxy.timeout_seconds) as resp:
                        resp_status = resp.status
                        resp_bytes = resp.read()
                        resp_ct = resp.headers.get("Content-Type", "application/json")
                except HTTPError as err:
                    resp_status = err.code
                    resp_bytes = err.read() if err.fp else b""
                    resp_ct = err.headers.get("Content-Type", "application/json") if err.headers else "application/json"
                except Exception as exc:
                    resp_status = 502
                    resp_bytes = json.dumps({"error": str(exc)}).encode("utf-8")
                    resp_ct = "application/json"

                if method == "POST" and req_path.rstrip("/").endswith("/chat/completions"):
                    try:
                        req_json = json.loads(body_bytes.decode("utf-8"))
                    except Exception:
                        req_json = {}
                    try:
                        resp_json = json.loads(resp_bytes.decode("utf-8"))
                    except Exception:
                        resp_json = None
                    if isinstance(req_json, Mapping):
                        record = build_captured_request_record(
                            request_index=proxy._next_index(),
                            path=req_path,
                            request_payload=req_json,
                            response_status=resp_status,
                            response_payload=resp_json if isinstance(resp_json, Mapping) else None,
                        )
                        record["raw_request_body"] = body_bytes.decode("utf-8", errors="replace")
                        record["raw_response_body"] = resp_bytes.decode("utf-8", errors="replace")
                        record["response_sha256"] = (
                            f"sha256:{hashlib.sha256(resp_bytes).hexdigest()}"
                        )
                        proxy._record(record)

                self.send_response(resp_status)
                self.send_header("Content-Type", resp_ct)
                self.send_header("Content-Length", str(len(resp_bytes)))
                self.end_headers()
                self.wfile.write(resp_bytes)

            def do_GET(self) -> None:
                self._forward("GET")

            def do_POST(self) -> None:
                self._forward("POST")

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        if self._thread is not None:
            self._thread.join(timeout=5.0)
            self._thread = None

    def __enter__(self) -> "LocalHttpCaptureProxy":
        return self.start()

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.stop()


def aggregate_server_http_usage(
    captured_requests: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Aggregate raw server-reported HTTP ``usage`` fields separately from Aider estimates."""
    if not captured_requests:
        return {
            "server_usage_source": UNKNOWN,
            "input_tokens": UNKNOWN,
            "output_tokens": UNKNOWN,
            "total_tokens": UNKNOWN,
            "cached_prompt_tokens": UNKNOWN,
            "raw_usage_records": [],
        }

    raw_records: list[dict[str, Any] | None] = []
    prompt_sum = 0
    completion_sum = 0
    cached_sum = 0
    saw_numeric = False
    saw_missing = False
    saw_cached = False

    for rec in captured_requests:
        usage = rec.get("raw_response_usage")
        if isinstance(usage, Mapping):
            raw_records.append(dict(usage))
            p = usage.get("prompt_tokens")
            c = usage.get("completion_tokens")
            if isinstance(p, int) and not isinstance(p, bool) and isinstance(c, int) and not isinstance(c, bool):
                prompt_sum += p
                completion_sum += c
                saw_numeric = True
            else:
                saw_missing = True
            # Check OpenAI-style prompt_tokens_details.cached_tokens or Anthropic-style cache_read_input_tokens
            details = usage.get("prompt_tokens_details")
            cached_val = None
            if isinstance(details, Mapping) and isinstance(details.get("cached_tokens"), int):
                cached_val = int(details["cached_tokens"])
            elif isinstance(usage.get("cache_read_input_tokens"), int):
                cached_val = int(usage["cache_read_input_tokens"])
            if cached_val is not None:
                cached_sum += cached_val
                saw_cached = True
        else:
            raw_records.append(None)
            saw_missing = True

    if saw_numeric and not saw_missing:
        return {
            "server_usage_source": "server_http_exact",
            "input_tokens": prompt_sum,
            "output_tokens": completion_sum,
            "total_tokens": prompt_sum + completion_sum,
            "cached_prompt_tokens": cached_sum if saw_cached else UNKNOWN,
            "raw_usage_records": raw_records,
        }
    if saw_numeric and saw_missing:
        return {
            "server_usage_source": "partial_unknown",
            "input_tokens": UNKNOWN,
            "output_tokens": UNKNOWN,
            "total_tokens": UNKNOWN,
            "cached_prompt_tokens": UNKNOWN,
            "raw_usage_records": raw_records,
        }
    return {
        "server_usage_source": UNKNOWN,
        "input_tokens": UNKNOWN,
        "output_tokens": UNKNOWN,
        "total_tokens": UNKNOWN,
        "cached_prompt_tokens": UNKNOWN,
        "raw_usage_records": raw_records,
    }


_GRACE_BLOCK_RE = re.compile(r"<grace_memory\b[^>]*>.*?</grace_memory>", re.DOTALL)
_ORACLE_BLOCK_RE = re.compile(
    r"<oracle_(?:evidence|catalog)\b[^>]*>.*?</oracle_(?:evidence|catalog)>", re.DOTALL
)


def verify_captured_http_requests(
    captured_requests: Sequence[Mapping[str, Any]],
    *,
    arm: ArmConfig,
    expected_evidence: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify actual model-bound HTTP requests against pre-registered treatment expectations.

    Verifies GRACE record IDs and content markers INSIDE ``<grace_memory>...</grace_memory>``
    envelopes, verifies negative-control withheld GRACE IDs remain absent from those envelopes,
    and verifies Oracle source/passage markers INSIDE ``<oracle_evidence>`` or ``<oracle_catalog>``
    envelopes. Returns ``treatment_delivery = "VERIFIED"`` ONLY when at least one HTTP request
    was captured and all presence, absence, non-duplication, and unintended-context checks pass.
    """
    ev = expected_evidence or {}
    grace_envelope = str(ev.get("expected_grace_envelope", "<grace_memory"))
    expected_grace_ids = [str(x) for x in (ev.get("expected_grace_record_ids") or ()) if str(x)]
    expected_grace_content = [
        str(x) for x in (ev.get("expected_grace_content_markers") or ()) if str(x)
    ]
    expected_withheld_grace_ids = [
        str(x) for x in (ev.get("expected_withheld_grace_record_ids") or ()) if str(x)
    ]
    expected_oracle_markers = [str(x) for x in (ev.get("expected_oracle_markers") or ()) if str(x)]
    forbidden_markers = [
        str(x)
        for x in (ev.get("forbidden_unintended_markers") or DEFAULT_FORBIDDEN_UNINTENDED_MARKERS)
        if str(x)
    ]

    violations: list[str] = []
    request_hashes: list[str] = []
    grace_positions: list[dict[str, Any]] = []
    oracle_positions: list[dict[str, Any]] = []
    duplicate_grace_requests: list[int] = []
    unintended_hits: list[dict[str, Any]] = []

    if not captured_requests:
        violations.append("NO_HTTP_REQUESTS_CAPTURED")

    found_grace_envelope = False
    found_grace_ids_in_envelope: set[str] = set()
    found_grace_content_in_envelope: set[str] = set()
    leaked_withheld_grace_ids: set[str] = set()
    found_grace_ids_anywhere: set[str] = set()
    found_oracle_envelope = False
    found_oracle_markers_in_envelope: set[str] = set()
    found_oracle_markers_anywhere: set[str] = set()

    for rec in captured_requests:
        req_idx = int(rec.get("request_index", 0))
        req_hash = str(rec.get("request_sha256", ""))
        request_hashes.append(req_hash)
        messages = rec.get("messages") or []

        req_grace_packet_count = 0
        for msg in messages:
            if not isinstance(msg, Mapping):
                continue
            msg_idx = int(msg.get("index", 0))
            role = str(msg.get("role", ""))
            text = str(msg.get("content", ""))

            # GRACE envelope & in-envelope content verification
            env_count = text.count(grace_envelope)
            if env_count > 0:
                found_grace_envelope = True
                req_grace_packet_count += env_count
                grace_positions.append(
                    {
                        "request_index": req_idx,
                        "message_index": msg_idx,
                        "role": role,
                        "matched": grace_envelope,
                        "count": env_count,
                    }
                )
            grace_blocks = _GRACE_BLOCK_RE.findall(text)
            for block in grace_blocks:
                for gid in expected_grace_ids:
                    if gid in block:
                        found_grace_ids_in_envelope.add(gid)
                        grace_positions.append(
                            {
                                "request_index": req_idx,
                                "message_index": msg_idx,
                                "role": role,
                                "matched": gid,
                                "inside_envelope": True,
                            }
                        )
                for snippet in expected_grace_content:
                    if snippet in block:
                        found_grace_content_in_envelope.add(snippet)
                        grace_positions.append(
                            {
                                "request_index": req_idx,
                                "message_index": msg_idx,
                                "role": role,
                                "matched": snippet,
                                "inside_envelope": True,
                            }
                        )
                for withheld_id in expected_withheld_grace_ids:
                    if withheld_id in block:
                        leaked_withheld_grace_ids.add(withheld_id)

            for gid in expected_grace_ids:
                if gid in text:
                    found_grace_ids_anywhere.add(gid)

            # Oracle envelope & in-envelope source/passage verification
            oracle_blocks = _ORACLE_BLOCK_RE.findall(text)
            if oracle_blocks:
                found_oracle_envelope = True
                for oblock in oracle_blocks:
                    for omarker in expected_oracle_markers:
                        if omarker in oblock:
                            found_oracle_markers_in_envelope.add(omarker)
                            oracle_positions.append(
                                {
                                    "request_index": req_idx,
                                    "message_index": msg_idx,
                                    "role": role,
                                    "matched": omarker,
                                    "inside_envelope": True,
                                }
                            )
            for omarker in expected_oracle_markers:
                if omarker in text:
                    found_oracle_markers_anywhere.add(omarker)

            # Unintended context injection check across all arms
            for fmarker in forbidden_markers:
                if fmarker in text:
                    unintended_hits.append(
                        {
                            "request_index": req_idx,
                            "message_index": msg_idx,
                            "role": role,
                            "marker": fmarker,
                        }
                    )

        if req_grace_packet_count > 1:
            duplicate_grace_requests.append(req_idx)

    # Evaluate treatment vs control invariants
    if duplicate_grace_requests:
        violations.append(f"DUPLICATE_GRACE_PACKET_IN_REQUESTS:{duplicate_grace_requests}")

    if unintended_hits:
        violations.append(
            f"UNINTENDED_CONTEXT_INJECTION:{sorted({h['marker'] for h in unintended_hits})}"
        )

    if arm.grace:
        if not found_grace_envelope:
            violations.append(f"MISSING_EXPECTED_GRACE_ENVELOPE:{grace_envelope}")
        missing_gids = [gid for gid in expected_grace_ids if gid not in found_grace_ids_in_envelope]
        if missing_gids:
            violations.append(f"MISSING_EXPECTED_GRACE_RECORDS_IN_ENVELOPE:{missing_gids}")
        missing_content = [
            s for s in expected_grace_content if s not in found_grace_content_in_envelope
        ]
        if missing_content:
            violations.append(f"MISSING_EXPECTED_GRACE_CONTENT_IN_ENVELOPE:{missing_content}")
        if leaked_withheld_grace_ids:
            violations.append(
                f"WITHHELD_GRACE_RECORD_ADMITTED:{sorted(leaked_withheld_grace_ids)}"
            )
    else:
        if found_grace_envelope or found_grace_ids_anywhere:
            violations.append(f"UNEXPECTED_GRACE_IN_CONTROL_ARM:{arm.arm_id}")

    if arm.oracle:
        if not found_oracle_envelope:
            violations.append("MISSING_EXPECTED_ORACLE_ENVELOPE")
        missing_oracle = [
            m for m in expected_oracle_markers if m not in found_oracle_markers_in_envelope
        ]
        if missing_oracle:
            violations.append(f"MISSING_EXPECTED_ORACLE_EVIDENCE_IN_ENVELOPE:{missing_oracle}")
    else:
        if found_oracle_envelope or found_oracle_markers_anywhere:
            violations.append(f"UNEXPECTED_ORACLE_IN_CONTROL_ARM:{arm.arm_id}")

    server_usage = aggregate_server_http_usage(captured_requests)
    return {
        "arm_id": arm.arm_id,
        "treatment_delivery": "VERIFIED" if not violations else "NOT_VERIFIED",
        "violations": violations,
        "captured_request_count": len(captured_requests),
        "request_hashes": request_hashes,
        "grace_evidence_positions": grace_positions,
        "oracle_evidence_positions": oracle_positions,
        "duplicate_grace_requests": duplicate_grace_requests,
        "unintended_context_hits": unintended_hits,
        "server_http_usage": server_usage,
        "smoke_interpretation_guard": SMOKE_INTERPRETATION_GUARD,
    }


def write_captured_requests_jsonl(
    dest_path: Path, captured_requests: Sequence[Mapping[str, Any]]
) -> None:
    """Persist all captured HTTP requests as deterministic JSONL."""
    lines = [
        json.dumps(dict(rec), sort_keys=True)
        for rec in captured_requests
    ]
    dest_path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
