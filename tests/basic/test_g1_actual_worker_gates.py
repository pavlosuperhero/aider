import json
import os
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from scripts.god_trials.cli import build_planned_slots
from scripts.god_trials.http_capture import LocalHttpCaptureProxy
from scripts.god_trials.isolation import generate_seatbelt_profile
from scripts.god_trials.qwen_worker import (
    LocalQwenWorkerAdapter,
    LocalQwenWorkerConfig,
    count_loaded_qwen_request_tokens,
)
from scripts.god_trials.schema import ExperimentProfile


def test_actual_daedal_send_eight_calls_and_context_under_seatbelt(tmp_path):
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            seen.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            status = 500 if len(seen) == 1 else 200
            body = (
                {"error": {"message": "fixture upstream failure", "type": "server_error"}}
                if status == 500
                else {
                    "id": "fake",
                    "object": "chat.completion",
                    "created": 1,
                    "model": "qwen/qwen3.6-35b-a3b",
                    "choices": [
                        {
                            "index": 0,
                            "finish_reason": "stop",
                            "message": {"role": "assistant", "content": "fixture response"},
                        }
                    ],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12},
                }
            )
            raw = json.dumps(body).encode()
            self.send_response(status)
            self.end_headers()
            self.wfile.write(raw)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    root = Path(__file__).resolve().parents[2]
    try:
        with LocalHttpCaptureProxy(
            f"http://127.0.0.1:{server.server_port}/v1",
            max_generation_calls=8,
            request_token_counter=count_loaded_qwen_request_tokens,
            max_input_tokens=24576,
            reserved_completion_tokens=8192,
        ) as proxy:
            profile = tmp_path / "worker.sb"
            profile.write_text(
                generate_seatbelt_profile(
                    tmp_path, readonly_allowed_paths=[root], allow_localhost_ports=[proxy.port]
                )
            )
            code = """
import sys,json,socket
sys.path.insert(0,ROOT)
from aider.coders import Coder
from aider.models import Model
from aider.io import InputOutput
from aider.llm import litellm
litellm.num_retries=0
m=Model('openai/qwen/qwen3.6-35b-a3b')
m.extra_params={'temperature':0.0,'top_p':1.0,'seed':20260401,'max_tokens':8192,'num_retries':0}
m.use_temperature=0.0
c=Coder.create(m,'diff',io=InputOutput(yes=True,pretty=False,fancy_input=False),use_git=False,map_tokens=0,stream=False,auto_commits=False,auto_lint=False,auto_test=False)
try:
 socket.create_connection(('127.0.0.1',UPSTREAM),timeout=1)
 raise AssertionError('direct upstream accessible')
except PermissionError:pass
# Initial and repair-shaped oversized payloads must both be rejected.
for messages in [[{'role':'user','content':' x'*25000}],[{'role':'user','content':'initial'},{'role':'assistant','content':'bad edit'},{'role':'user','content':' x'*25000}]]:
 try:list(c.send(messages))
 except Exception:pass
# Exercise the real DAEDAL send path, with repair-shaped histories after first call.
for i in range(9):
 messages=[{'role':'user','content':'initial'}]
 if i:messages += [{'role':'assistant','content':'bad edit'},{'role':'user','content':'repair'}]
 try:list(c.send(messages))
 except Exception:pass
""".replace("ROOT", repr(str(root))).replace("UPSTREAM", str(server.server_port))
            env = {
                **os.environ,
                "HOME": str(tmp_path),
                "OPENAI_API_KEY": "fake",
                "OPENAI_API_BASE": proxy.base_url,
                "PYTHONDONTWRITEBYTECODE": "1",
                "LITELLM_LOCAL_MODEL_COST_MAP": "True",
            }
            proc = subprocess.run(
                [
                    "sandbox-exec",
                    "-f",
                    str(profile),
                    "/Users/Pavlo_Fabuliak/Documents/Personal/aider/.venv/bin/python",
                    "-c",
                    code,
                ],
                cwd=tmp_path,
                env=env,
                capture_output=True,
                text=True,
                timeout=180,
            )
            assert proc.returncode == 0, (proc.stdout, proc.stderr)
            assert len(seen) == 8, (len(seen), proc.stdout, proc.stderr, proxy.context_checks)
            assert proxy.generation_calls_started == 8
            assert proxy.generation_calls_blocked >= 1
            assert len([r for r in proxy.context_checks if not r["accepted"]]) == 2
            assert seen[0]["messages"] == [{"role": "user", "content": "initial"}]
            assert all(p["max_tokens"] == 8192 for p in seen)
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


@pytest.mark.parametrize("oversized", ["initial", "repair", "none"])
def test_normal_adapter_actual_cli_context(tmp_path, oversized):
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            seen.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            content = (
                ("api.py\n```python\n<<<<<<< SEARCH\n" + " x" * 25000 + "\n")
                if oversized == "repair"
                else "api.py\n```python\n<<<<<<< SEARCH\nreturn 1\n=======\nreturn 2\n>>>>>>> REPLACE\n```"
            )
            raw = json.dumps(
                {
                    "id": "fake",
                    "object": "chat.completion",
                    "created": 1,
                    "model": "qwen/qwen3.6-35b-a3b",
                    "choices": [
                        {
                            "index": 0,
                            "finish_reason": "stop",
                            "message": {"role": "assistant", "content": content},
                        }
                    ],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12},
                }
            ).encode()
            self.send_response(200)
            self.end_headers()
            self.wfile.write(raw)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    root = Path(__file__).resolve().parents[2]
    source = tmp_path / "source"
    source.mkdir()
    (source / "api.py").write_text("def value():\n    return 1\n")
    for cmd in [
        ["git", "init", "-q"],
        ["git", "add", "."],
        [
            "git",
            "-c",
            "user.name=fixture",
            "-c",
            "user.email=fixture@example.org",
            "commit",
            "-qm",
            "starter",
        ],
    ]:
        subprocess.run(cmd, cwd=source, check=True)
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=source, text=True).strip()
    raw = json.loads((root / "scripts/god_trials/profiles/track_a_smoke.json").read_text())
    raw["arms"] = raw["arms"][:1]
    raw["worker_task_snapshot_rev"] = revision
    raw["sampling"]["max_tokens"] = 8192
    raw["resource_budget"]["max_model_calls_per_slot"] = 8
    raw["task_corpus"]["task_specs"]["track-a-smoke-task-01"] = {
        "prompt": (
            (" x" * 25000) if oversized == "initial" else "Change value in api.py to return 2."
        ),
        "editable_files": ["api.py"],
    }
    profile = ExperimentProfile.from_dict(raw)
    slot = build_planned_slots(profile)[0]
    try:
        adapter = LocalQwenWorkerAdapter(
            LocalQwenWorkerConfig(
                endpoint_base_url=f"http://127.0.0.1:{server.server_port}/v1",
                model_id="qwen/qwen3.6-35b-a3b",
                source_repo_root=str(source),
                runner_repo_root=str(root),
                workspace_base_dir=str(tmp_path / "slots"),
                timeout_seconds=90,
            )
        )
        result = adapter(slot, profile)
        folder = tmp_path / "slots" / slot.slot_id
        limits = json.loads((folder / "proxy_safeguards.json").read_text())
        assert limits["max_generation_calls"] == 8
        assert limits["max_input_tokens"] == 24576
        assert limits["reserved_completion_tokens"] == 8192
        assert "WORKER_TIMEOUT" not in str(result)
        sb = (folder / "isolation.sb").read_text()
        private_source = root / "scripts/god_trials/evaluators_track_a_smoke.py"
        import importlib.util
        private_bytecode = Path(importlib.util.cache_from_source(str(private_source)))
        probe = "from pathlib import Path\n"
        for private in [private_source, private_bytecode, root / "tests/basic/test_g1_actual_worker_gates.py"]:
            probe += f"try:\n Path({str(private)!r}).read_bytes()\n raise AssertionError('private read allowed')\nexcept PermissionError:pass\n"
        common = subprocess.check_output(["git", "rev-parse", "--git-common-dir"], cwd=root, text=True).strip()
        canonical = (root / common).resolve().parent
        for private in [canonical / "scripts/local_context_trial/heldout.py", canonical / "tests/basic/test_local_callers.py"]:
            probe += f"try:\n Path({str(private)!r}).read_bytes()\n raise AssertionError('canonical private read allowed')\nexcept PermissionError:pass\n"
        proof = subprocess.run(["sandbox-exec", "-f", str(folder / "isolation.sb"),
                                "/Users/Pavlo_Fabuliak/Documents/Personal/aider/.venv/bin/python",
                                "-c", probe], capture_output=True, text=True)
        assert proof.returncode == 0, proof.stderr

        assert f'localhost:{server.server_port}"' not in sb
        assert (
            json.loads((folder / "effective_runtime_config.json").read_text())["effective_config"][
                "effective_completion_params"
            ]["max_input_tokens"]
            == 24576
        )
        if oversized == "initial":
            assert not seen and any(
                x.get("error") == "INPUT_CONTEXT_LIMIT" for x in limits["context_checks"]
            )
        elif oversized == "repair":
            assert len(seen) == 1 and any(
                x.get("error") == "INPUT_CONTEXT_LIMIT" for x in limits["context_checks"]
            )
        else:
            assert seen and all(x["accepted"] for x in limits["context_checks"])
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
