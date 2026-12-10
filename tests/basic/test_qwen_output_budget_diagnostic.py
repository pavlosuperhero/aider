import json
import threading
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest
from scripts.god_trials.http_capture import LocalHttpCaptureProxy


@pytest.mark.parametrize('upstream_status', [200, 500])
def test_budget_capture_one_call_even_with_concurrent_retries(upstream_status):
    seen = []
    response = {
        "choices": [
            {
                "finish_reason": "length",
                "message": {"content": "partial edit", "reasoning_content": "reason"},
            }
        ],
        "usage": {
            "prompt_tokens": 22,
            "completion_tokens": 4,
            "completion_tokens_details": {"reasoning_tokens": 3},
        },
    }

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = self.rfile.read(int(self.headers['Content-Length']))
            seen.append(json.loads(body))
            raw = json.dumps(response).encode()
            self.send_response(upstream_status)
            self.end_headers()
            self.wfile.write(raw)

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    payload = {
        "model": "fake",
        "messages": [{"role": "user", "content": "fixed"}],
        "max_tokens": 4096,
    }
    try:
        with LocalHttpCaptureProxy(
            f"http://127.0.0.1:{server.server_port}/v1", max_generation_calls=1
        ) as proxy:
            def post(_):
                request = Request(
                    proxy.base_url + "/chat/completions",
                    data=json.dumps(payload).encode(),
                    headers={"Content-Type": "application/json"},
                )
                try:
                    with urlopen(request, timeout=5) as r:
                        return r.status
                except HTTPError as e:
                    return e.code
            with ThreadPoolExecutor(max_workers=4) as pool:
                statuses = list(pool.map(post, range(4)))
            assert statuses.count(upstream_status) == 1
            assert statuses.count(429) == 3
            assert seen == [payload]
            assert proxy.generation_calls_started == 1
            assert proxy.generation_calls_blocked == 3
            [record] = proxy.captured_requests
            assert record['raw_request_payload'] == payload
            assert json.loads(record['raw_request_body']) == payload
            assert record['raw_response_payload'] == response
            assert json.loads(record['raw_response_body']) == response
            assert record['finish_reasons'] == ['length']
            assert record['raw_response_usage'] == response['usage']
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
