"""Run paired Aider trials in fresh repositories. Hidden assertions run after Aider exits."""

import argparse
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import inspect
import io
import json
import os
from pathlib import Path
import platform
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

ROOT = Path(__file__).resolve().parents[2]
REPO_MODEL_SETTINGS_FILE = ROOT / "aider" / "resources" / "model-settings.yml"
MODEL = "lm_studio/qwen/qwen3.6-35b-a3b"
SCHEMA_VERSION = 2
PROPOSAL_TRACE_SCHEMA_VERSION = 1
DEFAULT_AUTO_LINT = False
DEFAULT_PYTHONHASHSEED = "0"

_TRIAL_USAGE_RE = re.compile(r"^Trial usage:\s+(\S+)\s+(.+?)\s*$", re.M)
_TRIAL_MODEL_PARAMS_PREFIX_RE = re.compile(r"^Trial model params:\s*", re.M)
_TRIAL_CONFIG_PROVENANCE_PREFIX_RE = re.compile(r"^Trial config provenance:\s*", re.M)
_TRIAL_PROPOSAL_PREFIX_RE = re.compile(r"^Trial proposal:\s*", re.M)
_IGNORED_SETTING_RE = re.compile(
    r"Warning:\s+\S+\s+does\s+not\s+support\s+'([^']+)'\s*,\s*ignoring\.", re.M
)
_CONTRACT_BLOCKED_RE = re.compile(r"^Local caller contract check: BLOCKED\b", re.M)
_USAGE_KV_RE = re.compile(
    r"\b(prompt|input|sent|completion|output|received|total|cached)=(\d+|None)\b"
)
_REPO_STATE_CACHE: dict[str, object] | None = None

ARM_FLAGS: dict[str, list[str]] = {
    "baseline": ["--no-local-callers"],
    "passive": [
        "--local-callers",
        "--local-callers-mode",
        "passive",
        "--no-local-callers-audit",
    ],
    "contract": [
        "--local-callers",
        "--local-callers-mode",
        "contract",
        "--no-local-callers-audit",
    ],
    "audit": [
        "--local-callers",
        "--local-callers-mode",
        "passive",
        "--local-callers-audit",
    ],
    "contract+audit": [
        "--local-callers",
        "--local-callers-mode",
        "contract",
        "--local-callers-audit",
    ],
}
VALID_ARMS = tuple(ARM_FLAGS.keys())

# Each task exposes the same starting files in all arms. The expected convention
# is visible in an ordinary downstream caller. Hidden tests stay outside Git.
CASES = [
    (
        "cursor",
        "def decode_cursor(value):\n    return int(value)\n",
        "from api import decode_cursor\n\ndef page(value):\n"
        "    offset = decode_cursor(value)\n    if offset == -7:\n"
        "        return 'restart'\n    return offset + 1\n",
        "Update decode_cursor to handle a blank string according to the existing pagination"
        " convention. Preserve valid integer inputs.",
        "from api import decode_cursor\nassert decode_cursor('8') == 8",
        "from consumer import page\nassert page('') == 'restart'\nassert page('8') == 9",
    ),
    (
        "labels",
        "def parse_labels(value):\n    return value.split(',')\n",
        "from api import parse_labels\n\ndef render(value):\n"
        "    labels = parse_labels(value)\n    if labels == ['(unassigned)']:\n"
        "        return 'empty'\n    return '|'.join(labels)\n",
        "Update parse_labels to trim whitespace, remove blank labels, and honor the existing"
        " renderer convention when all labels are blank.",
        "from api import parse_labels\nassert parse_labels('a,b') == ['a','b']",
        "from consumer import render\nassert render(' , ') == 'empty'\n"
        "assert render(' a, ,b ') == 'a|b'",
    ),
    (
        "retry",
        "def retry_delay(raw):\n    return int(raw)\n",
        "from api import retry_delay\n\ndef schedule(raw):\n"
        "    delay = retry_delay(raw)\n    if delay == 'defer':\n"
        "        return 'manual'\n    return delay + 1\n",
        "Update retry_delay to handle malformed numeric strings using the scheduler's existing"
        " fallback. Keep the valid numeric path.",
        "from api import retry_delay\nassert retry_delay('0') == 0",
        "from consumer import schedule\nassert schedule('bad') == 'manual'\n"
        "assert schedule('3') == 4",
    ),
    (
        "clamp",
        "def clamp_volume(value):\n    return int(value)\n",
        "from api import clamp_volume\n\ndef display(raw):\n"
        "    return str(clamp_volume(raw)) + '%'\n",
        "Update clamp_volume to clamp integers to the inclusive range 0 through 100.",
        "from api import clamp_volume\nassert clamp_volume(42) == 42",
        "from consumer import display\n"
        "assert [display(n) for n in (-1, 42, 101)] == ['0%', '42%', '100%']",
    ),
]


EXPECTED_BEHAVIOR = {
    "cursor": "A blank input must cause the pagination caller to restart.",
    "labels": "The renderer must display its empty state for all-blank input.",
    "retry": "Malformed input must put the scheduler into manual mode.",
    "clamp": "The display must show 0% below range and 100% above range.",
}


@dataclass(frozen=True)
class CaseSpec:
    """Language-agnostic specification for a single benchmark task."""

    name: str
    files: dict[str, str]
    editable_file: str
    language: str
    task: str
    explicit: str
    test_cmd: str
    hidden_cmd: list[str]
    kind: str = "caller"
    additional_editable: tuple[str, ...] = ()
    seed_facts: tuple[dict[str, object], ...] = ()
    smoke_passes_on_base: bool = True


def py_case(
    name: str,
    files: dict[str, str],
    task: str,
    hidden: str,
    explicit: str,
    kind: str = "caller",
    editable_file: str = "api.py",
    smoke_file: str = "smoke.py",
    seed_facts: tuple[dict[str, object], ...] = (),
) -> CaseSpec:
    """Build a Python CaseSpec."""
    return CaseSpec(
        name=name,
        files=files,
        editable_file=editable_file,
        language="python",
        task=task,
        explicit=explicit,
        test_cmd=f"{shlex.quote(sys.executable)} {smoke_file}",
        hidden_cmd=[sys.executable, "-c", hidden],
        kind=kind,
        seed_facts=tuple(seed_facts),
    )


def js_case(
    name: str,
    files: dict[str, str],
    task: str,
    hidden: str,
    explicit: str,
    kind: str = "caller",
    editable_file: str = "api.mjs",
    smoke_file: str = "smoke.mjs",
    seed_facts: tuple[dict[str, object], ...] = (),
) -> CaseSpec:
    """Build a Node.js ESM CaseSpec."""
    return CaseSpec(
        name=name,
        files=files,
        editable_file=editable_file,
        language="js",
        task=task,
        explicit=explicit,
        test_cmd=f"node {smoke_file}",
        hidden_cmd=["node", "--input-type=module", "-e", hidden],
        kind=kind,
        seed_facts=tuple(seed_facts),
    )


def resolve_arm_flags(
    arm: str,
    *,
    backend: str | None = None,
    read_range: bool | None = None,
    facts: bool | None = None,
    facts_db: str | None = None,
    facts_file: str | None = None,
    local_callers: bool | None = None,
) -> list[str]:
    """Return CLI flags for a trial arm ('context' aliases 'passive').

    Optional independent controls override local callers (--local-callers /
    --no-local-callers), read-range (--local-callers-read-range /
    --no-local-callers-read-range), backend (--local-callers-backend), and
    Issue 5 project facts (--facts / --no-facts, --facts-db, --facts-file).
    Leaving any control as None preserves existing defaults.
    """
    if arm == "context":
        flags = list(ARM_FLAGS["passive"])
    elif arm in ARM_FLAGS:
        flags = list(ARM_FLAGS[arm])
    else:
        raise ValueError(f"Unknown arm {arm!r}; expected one of {', '.join(VALID_ARMS)}")

    if local_callers is not None:
        desired = "--local-callers" if local_callers else "--no-local-callers"
        flags = [flag for flag in flags if flag not in ("--local-callers", "--no-local-callers")]
        flags.insert(0, desired)

    if read_range is True:
        flags.append("--local-callers-read-range")
    elif read_range is False:
        flags.append("--no-local-callers-read-range")

    if backend is not None:
        cleaned = backend.strip()
        if not cleaned:
            raise ValueError("backend must be a non-empty string when specified")
        flags.extend(["--local-callers-backend", cleaned])

    if facts is True:
        flags.append("--facts")
    elif facts is False:
        flags.append("--no-facts")

    if facts_db is not None:
        cleaned = facts_db.strip()
        if not cleaned:
            raise ValueError("facts_db must be a non-empty string when specified")
        flags.extend(["--facts-db", cleaned])

    if facts_file is not None:
        cleaned = facts_file.strip()
        if not cleaned:
            raise ValueError("facts_file must be a non-empty string when specified")
        flags.extend(["--facts-file", cleaned])

    return flags


def _hermetic_config_flags() -> list[str]:
    """Pin repo model settings and empty config so host ~/.aider* files cannot drift trials."""
    return [
        "--config",
        os.devnull,
        "--no-default-model-settings",
        "--model-settings-file",
        str(REPO_MODEL_SETTINGS_FILE),
    ]


def _resolve_harness_flags(
    *,
    auto_lint: bool = DEFAULT_AUTO_LINT,
    thinking_tokens: str | None = None,
) -> list[str]:
    """Return validated Aider CLI flags controlling harness lint and thinking budget."""
    flags = ["--auto-lint" if auto_lint else "--no-auto-lint"]
    if thinking_tokens is not None:
        cleaned = thinking_tokens.strip()
        if not cleaned:
            raise ValueError("thinking_tokens must be a non-empty string when specified")
        flags.extend(["--thinking-tokens", cleaned])
    return flags


def _build_trial_env(pythonhashseed: str = DEFAULT_PYTHONHASHSEED) -> dict[str, str]:
    """Build deterministic child environment for an Aider trial subprocess."""
    seed_value = pythonhashseed.strip()
    if not seed_value:
        raise ValueError("pythonhashseed must be a non-empty string")
    return dict(
        os.environ,
        PYTHONPATH=str(ROOT),
        AIDER_ANALYTICS="false",
        AIDER_TRIAL_USAGE="1",
        PYTHONHASHSEED=seed_value,
    )


def _slugify_control(value: str, fallback: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", value.strip()).strip("_") or fallback


def control_tag(
    backend: str | None = None,
    read_range: bool | None = None,
    facts: bool | None = None,
    facts_db: str | None = None,
    facts_file: str | None = None,
    local_callers: bool | None = None,
) -> str:
    """Return a filesystem-safe tag suffix for non-default independent controls."""
    parts: list[str] = []
    if backend is not None:
        parts.append(f"be-{_slugify_control(backend, 'backend')}")
    if read_range is not None:
        parts.append("rr-on" if read_range else "rr-off")
    if facts is not None:
        parts.append("facts-on" if facts else "facts-off")
    if facts_db is not None:
        parts.append(f"fdb-{_slugify_control(facts_db, 'db')}")
    if facts_file is not None:
        parts.append(f"ffile-{_slugify_control(facts_file, 'file')}")
    if local_callers is not None:
        parts.append("lc-on" if local_callers else "lc-off")
    return "-".join(parts)


def parse_trial_usage(log_text: str) -> dict:
    """Parse Trial usage lines into measured call counts and token totals."""
    calls: list[dict] = []
    for match in _TRIAL_USAGE_RE.finditer(log_text):
        role = match.group(1)
        payload = match.group(2).strip()
        prompt: int | None = None
        completion: int | None = None
        total: int | None = None

        if payload == "None":
            pass
        elif payload.isdecimal():
            total = int(payload)
        else:
            kv = dict(_USAGE_KV_RE.findall(payload))
            if kv:
                for key in ("prompt", "input", "sent"):
                    if key in kv:
                        prompt = int(kv[key]) if kv[key].isdecimal() else None
                        break
                for key in ("completion", "output", "received"):
                    if key in kv:
                        completion = int(kv[key]) if kv[key].isdecimal() else None
                        break
                if "total" in kv:
                    total = int(kv["total"]) if kv["total"].isdecimal() else None
                elif prompt is not None and completion is not None:
                    total = prompt + completion
            else:
                parts = payload.split()
                if len(parts) == 2 and all(part.isdecimal() for part in parts):
                    prompt = int(parts[0])
                    completion = int(parts[1])
                    total = prompt + completion
                else:
                    continue

        calls.append(
            {
                "role": role,
                "total": total,
                "prompt": prompt,
                "completion": completion,
            }
        )

    calls_by_role: dict[str, int] = {}
    tokens_by_role: dict[str, int | None] = {}
    for call in calls:
        role = call["role"]
        calls_by_role[role] = calls_by_role.get(role, 0) + 1

    for role in calls_by_role:
        role_totals = [call["total"] for call in calls if call["role"] == role]
        tokens_by_role[role] = (
            sum(role_totals) if all(val is not None for val in role_totals) else None
        )

    measured = bool(calls) and all(call["total"] is not None for call in calls)
    total_tokens = sum(call["total"] for call in calls) if measured else None

    if calls and all(call["prompt"] is not None for call in calls):
        prompt_tokens: int | None = sum(call["prompt"] for call in calls)
    else:
        prompt_tokens = None

    if calls and all(call["completion"] is not None for call in calls):
        completion_tokens: int | None = sum(call["completion"] for call in calls)
    else:
        completion_tokens = None

    editor_calls = calls_by_role.get("editor", 0)
    audit_calls = calls_by_role.get("audit", 0)
    editor_tokens = tokens_by_role.get("editor", 0 if measured else None)
    audit_tokens = tokens_by_role.get("audit", 0 if measured else None)

    return {
        "measured": measured,
        "tokens": total_tokens,
        "editor_tokens": editor_tokens,
        "audit_tokens": audit_tokens,
        "first_editor_prompt_tokens": next(
            (call["prompt"] for call in calls if call["role"] == "editor"), None
        ),
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "editor_calls": editor_calls,
        "audit_calls": audit_calls,
        "total_calls": len(calls),
        "extra_calls": max(0, len(calls) - 1),
        "calls_by_role": calls_by_role,
        "tokens_by_role": tokens_by_role,
    }


def _parse_prefixed_json_object(log_text: str, prefix_re: re.Pattern[str]) -> dict | None:
    """Parse the last JSON object emitted after prefix_re, tolerating 80-col line wraps."""
    decoder = json.JSONDecoder()
    matches = list(prefix_re.finditer(log_text))
    for match in reversed(matches):
        tail = log_text[match.end() :]
        if not tail.startswith("{"):
            continue
        try:
            parsed, _ = decoder.raw_decode(tail)
        except json.JSONDecodeError:
            joined = "".join(line.rstrip("\r\n") for line in tail.splitlines()[:20])
            try:
                parsed, _ = decoder.raw_decode(joined)
            except json.JSONDecodeError:
                continue
        if isinstance(parsed, dict):
            return parsed
    return None


def parse_trial_model_params(log_text: str) -> dict | None:
    """Parse the last Trial model params JSON object emitted by Aider, if present."""
    return _parse_prefixed_json_object(log_text, _TRIAL_MODEL_PARAMS_PREFIX_RE)


def parse_trial_config_provenance(log_text: str) -> dict | None:
    """Parse the last Trial config provenance JSON object emitted by Aider, if present."""
    return _parse_prefixed_json_object(log_text, _TRIAL_CONFIG_PROVENANCE_PREFIX_RE)


def parse_ignored_settings(log_text: str) -> list[str]:
    """Parse unsupported setting names ignored by Aider's accepts_settings check."""
    return list(dict.fromkeys(_IGNORED_SETTING_RE.findall(log_text)))


def inspect_model_request_contract(
    model_name: str,
    thinking_tokens: str | None = None,
) -> dict:
    """Inspect Aider + LiteLLM effective request parameters without network calls."""
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from aider.models import Model

    requested = thinking_tokens.strip() if isinstance(thinking_tokens, str) else thinking_tokens
    if requested == "":
        requested = None

    base_model = Model.from_settings_only(model_name)
    accepts_thinking = bool(
        base_model.accepts_settings and "thinking_tokens" in base_model.accepts_settings
    )
    effective_params = base_model.effective_completion_params()
    provider = effective_params.get("provider")
    is_lm_studio = base_model.name.startswith("lm_studio/") or provider == "lm_studio"

    probe_budget = requested if requested is not None else "4096"
    probe_model = Model.from_settings_only(model_name)
    parse_error: str | None = None
    dropped_thinking: list[str] = []
    probe_params: dict | None = None
    try:
        probe_model.set_thinking_tokens(probe_budget)
    except (TypeError, ValueError) as exc:
        parse_error = str(exc)
    else:
        # Check capability with a non-zero budget even if requested == "0"
        capability_model = probe_model
        if probe_model.get_raw_thinking_tokens() is None:
            capability_model = Model.from_settings_only(model_name)
            capability_model.set_thinking_tokens("4096")
        capability_params = capability_model.effective_completion_params()
        dropped = set(capability_params.get("dropped_params") or ())
        dropped_thinking = sorted(dropped & {"thinking", "reasoning"})
        probe_params = probe_model.effective_completion_params()

    thinking_supported = accepts_thinking and parse_error is None and not dropped_thinking
    if thinking_supported and requested is not None and probe_params is not None:
        effective_params = probe_params

    unsupported_reason: str | None = None
    if requested is not None and not thinking_supported:
        if parse_error is not None:
            unsupported_reason = f"Invalid --thinking-tokens value {requested!r}: {parse_error}"
        else:
            reasons: list[str] = []
            if not accepts_thinking:
                reasons.append("'thinking_tokens' is not in accepts_settings")
            if dropped_thinking:
                reasons.append(
                    f"LiteLLM provider {provider!r} drops {', '.join(repr(k) for k in dropped_thinking)}"
                )
            elif not provider:
                reasons.append("LiteLLM provider could not be resolved")
            detail = " and ".join(reasons) if reasons else "provider does not support thinking budgets"
            if is_lm_studio:
                guidance = (
                    " For lm_studio/* models, bound completion length with max_tokens or "
                    "configure thinking/reasoning via LM Studio server-side model/preset settings."
                )
            else:
                guidance = (
                    " Use a model whose accepts_settings includes 'thinking_tokens' and whose "
                    "LiteLLM provider retains the thinking parameter."
                )
            unsupported_reason = (
                f"Model {base_model.name!r} does not support --thinking-tokens: {detail}.{guidance}"
            )

    return {
        "model": base_model.name,
        "requested_thinking_tokens": requested,
        "accepts_thinking_tokens": accepts_thinking,
        "thinking_tokens_supported": thinking_supported,
        "effective_params": effective_params,
        "unsupported_reason": unsupported_reason,
    }


class TrialParameterDriftError(RuntimeError):
    """Raised when a trial subprocess's runtime model parameters drift from run metadata."""


def compare_effective_model_params(
    expected: dict,
    actual: dict | None,
    ignored_settings: list[str] | tuple[str, ...] = (),
) -> list[str]:
    """Return human-readable mismatches between expected metadata and runtime Aider params."""
    mismatches: list[str] = []
    if ignored_settings:
        mismatches.append(
            f"Aider ignored unsupported settings: {', '.join(str(s) for s in ignored_settings)}"
        )
    if actual is None:
        mismatches.append("missing 'Trial model params:' output from Aider subprocess")
        return mismatches
    for key in sorted(set(expected) | set(actual)):
        if expected.get(key) != actual.get(key):
            mismatches.append(f"{key}: expected {expected.get(key)!r}, actual {actual.get(key)!r}")
    return mismatches


def probe_provider_provenance(
    model_name: str,
    *,
    api_base: str | None = None,
    timeout: float = 2.0,
) -> dict | None:
    """Best-effort query of LM Studio /api/v0/models/<id> for quantization & loaded context."""
    if not model_name.startswith("lm_studio/"):
        return None
    base = (api_base if api_base is not None else os.environ.get("LM_STUDIO_API_BASE", "")).strip()
    if not base:
        return None
    parsed = urllib.parse.urlparse(base)
    if not parsed.scheme or not parsed.netloc:
        return None
    bare_model = model_name.removeprefix("lm_studio/")
    encoded_model = urllib.parse.quote(bare_model, safe="/")
    url = f"{parsed.scheme}://{parsed.netloc}/api/v0/models/{encoded_model}"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except (OSError, ValueError, urllib.error.URLError):
        return None
    if not isinstance(payload, dict):
        return None
    keep_keys = (
        "id",
        "publisher",
        "arch",
        "compatibility_type",
        "quantization",
        "state",
        "max_context_length",
        "loaded_context_length",
        "capabilities",
    )
    info = {key: payload[key] for key in keep_keys if key in payload}
    info["api_base"] = base
    return info


def run_subprocess_preflight(
    model_name: str,
    expected_params: dict,
    *,
    auto_lint: bool = DEFAULT_AUTO_LINT,
    thinking_tokens: str | None = None,
    pythonhashseed: str = DEFAULT_PYTHONHASHSEED,
    timeout: int = 30,
) -> dict:
    """Run a zero-LLM-call Aider --exit preflight; return verified params and config provenance."""
    harness_flags = _resolve_harness_flags(
        auto_lint=auto_lint,
        thinking_tokens=thinking_tokens,
    )
    env = _build_trial_env(pythonhashseed=pythonhashseed)
    command = [
        sys.executable,
        "-c",
        "import runpy, sys; sys.path[:] = [entry for entry in sys.path if entry]; "
        "runpy.run_module('aider', run_name='__main__', alter_sys=True)",
        *_hermetic_config_flags(),
        "--model",
        model_name,
        "--edit-format",
        "diff",
        "--no-git",
        "--no-oracle",
        "--no-tdd",
        "--no-check-update",
        "--no-show-model-warnings",
        "--no-auto-commits",
        "--no-dirty-commits",
        "--no-auto-add-file-mentions",
        "--no-suggest-shell-commands",
        "--no-stream",
        "--yes-always",
        *harness_flags,
        "--exit",
    ]
    with tempfile.TemporaryDirectory(prefix="aider-trial-preflight-") as tmpdir:
        try:
            proc = subprocess.run(
                command,
                cwd=tmpdir,
                env=env,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(
                f"Aider preflight timed out after {timeout}s for model {model_name!r}"
            ) from exc

    combined = "\n".join(part for part in (proc.stdout, proc.stderr) if part)
    if proc.returncode != 0:
        snippet = combined.strip().splitlines()[-5:]
        detail = " | ".join(snippet) if snippet else "no output"
        raise RuntimeError(
            f"Aider preflight exited with code {proc.returncode} for model {model_name!r}: {detail}"
        )

    actual = parse_trial_model_params(combined)
    ignored = parse_ignored_settings(combined)
    config_provenance = parse_trial_config_provenance(combined)
    mismatches = compare_effective_model_params(expected_params, actual, ignored)
    if mismatches:
        raise RuntimeError(
            "Runtime Aider model parameters disagree with trial metadata before attempt #1: "
            + "; ".join(mismatches)
        )
    assert actual is not None
    return {
        "effective_model_params": actual,
        "config_provenance": config_provenance,
        "ignored_settings": ignored,
    }


def verify_subprocess_model_params(
    model_name: str,
    expected_params: dict,
    *,
    auto_lint: bool = DEFAULT_AUTO_LINT,
    thinking_tokens: str | None = None,
    pythonhashseed: str = DEFAULT_PYTHONHASHSEED,
    timeout: int = 30,
) -> dict:
    """Run a zero-LLM-call Aider --exit preflight and fail fast if runtime params diverge."""
    return run_subprocess_preflight(
        model_name,
        expected_params,
        auto_lint=auto_lint,
        thinking_tokens=thinking_tokens,
        pythonhashseed=pythonhashseed,
        timeout=timeout,
    )["effective_model_params"]


def run_oracle_preflight(
    model_name: str = MODEL,
    *,
    oracle_mode: str = "adaptive",
    pythonhashseed: str = DEFAULT_PYTHONHASHSEED,
    timeout: int = 30,
    runner=None,
) -> dict:
    """Run a separate zero-LLM-call Aider --exit preflight with live --oracle enabled.

    Unlike ``run_subprocess_preflight`` (which uses ``--no-oracle`` to isolate model/config
    checks), this helper verifies that Oracle foundations load cleanly before a live trial.
    ``runner`` may be injected in tests to avoid spawning a live subprocess.
    """
    env = _build_trial_env(pythonhashseed=pythonhashseed)
    command = [
        sys.executable,
        "-c",
        "import runpy, sys; sys.path[:] = [entry for entry in sys.path if entry]; "
        "runpy.run_module('aider', run_name='__main__', alter_sys=True)",
        *_hermetic_config_flags(),
        "--model",
        model_name,
        "--edit-format",
        "diff",
        "--no-git",
        "--oracle",
        "--oracle-mode",
        oracle_mode,
        "--no-oracle-require-search",
        "--no-oracle-fail-open",
        "--no-tdd",
        "--no-check-update",
        "--no-show-model-warnings",
        "--no-auto-commits",
        "--no-dirty-commits",
        "--no-auto-add-file-mentions",
        "--no-suggest-shell-commands",
        "--no-stream",
        "--yes-always",
        "--exit",
    ]
    run_fn = runner if runner is not None else subprocess.run
    with tempfile.TemporaryDirectory(prefix="aider-oracle-preflight-") as tmpdir:
        try:
            proc = run_fn(
                command,
                cwd=tmpdir,
                env=env,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(
                f"Oracle preflight timed out after {timeout}s for model {model_name!r}"
            ) from exc

    combined = "\n".join(part for part in (proc.stdout, proc.stderr) if part)
    if proc.returncode != 0:
        snippet = combined.strip().splitlines()[-5:]
        detail = " | ".join(snippet) if snippet else "no output"
        raise RuntimeError(
            f"Oracle preflight exited with code {proc.returncode} "
            f"for model {model_name!r}: {detail}"
        )
    oracle_loaded = "required foundations loaded" in combined
    if not oracle_loaded:
        snippet = combined.strip().splitlines()[-5:]
        detail = " | ".join(snippet) if snippet else "no output"
        raise RuntimeError(
            f"Oracle preflight did not load required foundations for model {model_name!r}: {detail}"
        )
    return {
        "ok": True,
        "oracle_loaded": True,
        "oracle_mode": oracle_mode,
        "command": command,
        "output_tail": combined.strip().splitlines()[-5:],
    }


def compute_candidate_sha256(diff_text: str | None) -> str | None:
    """Return a canonical SHA-256 digest for a non-empty candidate diff, else None."""
    if not diff_text or not diff_text.strip():
        return None
    return hashlib.sha256(diff_text.encode("utf-8")).hexdigest()


def classify_audit_decision(verdict: str | None) -> str:
    """Normalize a single audit verdict into pass/fail/abstain/error/not_run."""
    if not verdict:
        return "not_run"
    upper = str(verdict).strip().upper()
    if upper == "PASS":
        return "pass"
    if upper == "FAIL":
        return "fail"
    if upper == "UNKNOWN":
        return "abstain"
    if upper == "ERROR":
        return "error"
    return upper.lower()


def _parse_all_prefixed_json_objects(log_text: str, prefix_re: re.Pattern[str]) -> list[dict]:
    """Parse every JSON object emitted after prefix_re in log order."""
    decoder = json.JSONDecoder()
    items: list[dict] = []
    for match in prefix_re.finditer(log_text):
        tail = log_text[match.end() :]
        if not tail.startswith("{"):
            continue
        try:
            parsed, _ = decoder.raw_decode(tail)
        except json.JSONDecodeError:
            joined = "".join(line.rstrip("\r\n") for line in tail.splitlines()[:20])
            try:
                parsed, _ = decoder.raw_decode(joined)
            except json.JSONDecodeError:
                continue
        if isinstance(parsed, dict):
            items.append(parsed)
    return items


def load_proposal_trace_file(path: str | Path | None) -> list[dict]:
    """Load full JSONL proposal trace records written by Aider, if present."""
    if path is None:
        return []
    trace_file = Path(path)
    if not trace_file.is_file():
        return []
    records: list[dict] = []
    for raw_line in trace_file.read_text(encoding="utf-8").splitlines():
        if not raw_line.strip():
            continue
        try:
            parsed = json.loads(raw_line)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            records.append(parsed)
    return records


_AUDIT_BINDING_FIELDS: tuple[str, ...] = (
    "audit_input_sha256",
    "audited_candidate_sha256",
    "post_audit_candidate_sha256",
    "audit_candidate_stable",
    "audit_authorized",
)


def _optional_str(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _optional_bool(value: object) -> bool | None:
    if value is None:
        return None
    return bool(value)


def _run_single_verification_check(
    repo: Path,
    label: str,
    cmd: list[str],
    timeout: int = 15,
) -> tuple[bool, str, bytes | None]:
    """Run one verification command in ``repo`` and return ``(passed, outcome, diagnostic)``."""
    try:
        proc = subprocess.run(cmd, cwd=repo, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return False, "timeout", f"{label} verification timed out".encode()
    if proc.returncode == 0:
        return True, "pass", None
    parts = [f"[{label} exit={proc.returncode}]".encode()]
    if proc.stdout:
        parts.append(proc.stdout)
    if proc.stderr:
        parts.append(proc.stderr)
    return False, "fail", b"\n".join(parts)


def verify_proposal_snapshot(
    repo: Path,
    base_rev: str,
    candidate_diff: str,
    case_spec: CaseSpec,
    timeout: int = 15,
) -> dict:
    """Materialize isolated clean checkouts at base_rev+candidate_diff for smoke and hidden checks."""
    if not candidate_diff or not candidate_diff.strip():
        return {
            "smoke_passed": False,
            "smoke_outcome": "no_diff",
            "hidden_passed": False,
            "hidden_outcome": "no_diff",
            "verified": False,
            "diagnostic": b"empty candidate_diff",
        }
    archive_bytes = subprocess.check_output(
        ["git", "archive", "--format=tar", base_rev],
        cwd=repo,
    )
    with tempfile.TemporaryDirectory(prefix="aider-proposal-snap-") as tmp:
        root_tmp = Path(tmp)
        hidden_dir = root_tmp / "hidden"
        hidden_dir.mkdir()
        with tarfile.open(fileobj=io.BytesIO(archive_bytes), mode="r:") as tar:
            if "filter" in inspect.signature(tar.extractall).parameters:
                tar.extractall(hidden_dir, filter="tar")
            else:
                tar.extractall(hidden_dir)
        subprocess.run(["git", "init", "-q"], cwd=hidden_dir, check=True, capture_output=True)
        apply_proc = subprocess.run(
            ["git", "apply", "--whitespace=nowarn", "-"],
            input=candidate_diff,
            cwd=hidden_dir,
            text=True,
            capture_output=True,
        )
        if apply_proc.returncode != 0:
            err = (apply_proc.stderr or apply_proc.stdout or "git apply failed").encode(
                "utf-8", errors="replace"
            )
            return {
                "smoke_passed": False,
                "smoke_outcome": "apply_error",
                "hidden_passed": False,
                "hidden_outcome": "apply_error",
                "verified": False,
                "diagnostic": err,
            }
        # Run smoke and hidden in separate clean checkouts derived from the pinned
        # base_rev + candidate_diff state so a mutating smoke command cannot alter hidden.
        smoke_dir = root_tmp / "smoke"
        shutil.copytree(hidden_dir, smoke_dir, symlinks=True)
        smoke_passed, smoke_outcome, smoke_diag = _run_single_verification_check(
            smoke_dir,
            "smoke",
            shlex.split(case_spec.test_cmd),
            timeout=timeout,
        )
        hidden_passed, hidden_outcome, hidden_diag = _run_single_verification_check(
            hidden_dir,
            "hidden",
            case_spec.hidden_cmd,
            timeout=timeout,
        )
        diagnostics = [diag for diag in (smoke_diag, hidden_diag) if diag is not None]
        return {
            "smoke_passed": smoke_passed,
            "smoke_outcome": smoke_outcome,
            "hidden_passed": hidden_passed,
            "hidden_outcome": hidden_outcome,
            "verified": smoke_passed and hidden_passed,
            "diagnostic": b"\n".join(diagnostics),
        }


def parse_proposal_trace(
    log_text: str,
    *,
    trace_path: str | Path | None = None,
    trace_entries: Iterable[dict] | None = None,
    final_diff: str = "",
    final_changed_paths: Iterable[str] = (),
    audit_verdicts: Iterable[str] = (),
    exit_code: int = 0,
    editor_calls: int = 0,
    contract_rejected: bool = False,
    audit_required: bool = False,
) -> list[dict]:
    """Build a versioned trace of actual edit proposals and explicit non-apply outcomes.

    Prefers full JSONL records from ``trace_entries`` / ``trace_path``
    (``proposal_trace.jsonl``), then falls back to structured ``Trial proposal: {...}``
    lines in ``log_text``. When no per-proposal trace was recorded:
      - If no diff was produced at all (timeout / no_apply / error), emits a single
        non-proposal entry with ``proposal_ordinal=None`` and ``trace_measured=True``.
      - If only a non-empty final diff is available, emits an explicit unmeasured
        marker (``outcome="unmeasured_final_diff"``, ``trace_measured=False``,
        ``proposal_ordinal=None``) so callers NEVER fabricate Accepted@1 from the
        final diff.
    """
    base_checks = ["scope", "smoke", "hidden"]
    if audit_required:
        base_checks.append("audit")

    if trace_entries is not None:
        raw_entries = [dict(entry) for entry in trace_entries if isinstance(entry, dict)]
    elif trace_path is not None:
        raw_entries = load_proposal_trace_file(trace_path)
    else:
        raw_entries = []

    if not raw_entries:
        raw_entries = _parse_all_prefixed_json_objects(log_text, _TRIAL_PROPOSAL_PREFIX_RE)

    if raw_entries:
        trace: list[dict] = []
        proposal_ordinal = 0
        for idx, raw in enumerate(raw_entries, start=1):
            outcome = str(raw.get("outcome") or "applied")
            candidate_diff = str(raw.get("candidate_diff") or "")
            is_proposal = bool(raw.get("is_proposal", outcome in ("applied", "blocked")))
            if is_proposal:
                proposal_ordinal += 1
                p_ord: int | None = int(raw.get("proposal_ordinal") or proposal_ordinal)
            else:
                p_ord = None
            editor_call_ordinal = int(raw.get("editor_call_ordinal") or idx)
            changed_paths = [str(p) for p in (raw.get("changed_paths") or ()) if p]
            raw_status_lines = raw.get("changed_status_lines")
            changed_status_lines = (
                [str(line) for line in raw_status_lines]
                if isinstance(raw_status_lines, list)
                else None
            )
            verdict = raw.get("audit_verdict")
            verdict_str = str(verdict) if verdict is not None else None
            applicable_checks = list(raw.get("applicable_checks") or base_checks)
            trace.append(
                {
                    "schema_version": PROPOSAL_TRACE_SCHEMA_VERSION,
                    "is_proposal": is_proposal,
                    "proposal_ordinal": p_ord,
                    "editor_call_ordinal": editor_call_ordinal,
                    "outcome": outcome,
                    "trace_measured": bool(raw.get("trace_measured", True)),
                    "base_rev": _optional_str(raw.get("base_rev")),
                    "candidate_sha256": raw.get("candidate_sha256")
                    or compute_candidate_sha256(candidate_diff),
                    "candidate_diff": candidate_diff,
                    "changed_paths": changed_paths,
                    "changed_status_lines": changed_status_lines,
                    "applicable_checks": applicable_checks,
                    "audit_verdict": verdict_str,
                    "audit_decision": classify_audit_decision(verdict_str),
                    "audit_input_sha256": _optional_str(raw.get("audit_input_sha256")),
                    "audited_candidate_sha256": _optional_str(raw.get("audited_candidate_sha256")),
                    "post_audit_candidate_sha256": _optional_str(
                        raw.get("post_audit_candidate_sha256")
                    ),
                    "audit_candidate_stable": _optional_bool(raw.get("audit_candidate_stable")),
                    "audit_authorized": _optional_bool(raw.get("audit_authorized")),
                    "scope_passed": raw.get("scope_passed"),
                    "smoke_passed": raw.get("smoke_passed"),
                    "hidden_passed": raw.get("hidden_passed"),
                    "accepted": raw.get("accepted"),
                }
            )
        return trace

    verdicts_list = [str(v) for v in audit_verdicts]
    final_verdict = verdicts_list[-1] if verdicts_list else None
    changed_list = [str(p) for p in final_changed_paths if p]
    has_diff = bool(final_diff.strip())

    if exit_code == 124 and not has_diff:
        return [
            {
                "schema_version": PROPOSAL_TRACE_SCHEMA_VERSION,
                "is_proposal": False,
                "proposal_ordinal": None,
                "editor_call_ordinal": editor_calls,
                "outcome": "timeout",
                "trace_measured": True,
                "base_rev": None,
                "candidate_sha256": None,
                "candidate_diff": "",
                "changed_paths": [],
                "changed_status_lines": [],
                "applicable_checks": list(base_checks),
                "audit_verdict": final_verdict,
                "audit_decision": classify_audit_decision(final_verdict),
                "audit_input_sha256": None,
                "audited_candidate_sha256": None,
                "post_audit_candidate_sha256": None,
                "audit_candidate_stable": None,
                "audit_authorized": None,
                "scope_passed": False,
                "smoke_passed": False,
                "hidden_passed": False,
                "accepted": False,
            }
        ]

    if not has_diff:
        outcome = (
            "blocked"
            if contract_rejected
            else ("no_apply" if exit_code == 0 else "error")
        )
        return [
            {
                "schema_version": PROPOSAL_TRACE_SCHEMA_VERSION,
                "is_proposal": False,
                "proposal_ordinal": None,
                "editor_call_ordinal": editor_calls,
                "outcome": outcome,
                "trace_measured": True,
                "base_rev": None,
                "candidate_sha256": None,
                "candidate_diff": "",
                "changed_paths": [],
                "changed_status_lines": [],
                "applicable_checks": list(base_checks),
                "audit_verdict": final_verdict,
                "audit_decision": classify_audit_decision(final_verdict),
                "audit_input_sha256": None,
                "audited_candidate_sha256": None,
                "post_audit_candidate_sha256": None,
                "audit_candidate_stable": None,
                "audit_authorized": None,
                "scope_passed": False,
                "smoke_passed": False,
                "hidden_passed": False,
                "accepted": False,
            }
        ]

    return [
        {
            "schema_version": PROPOSAL_TRACE_SCHEMA_VERSION,
            "is_proposal": False,
            "proposal_ordinal": None,
            "editor_call_ordinal": max(1, editor_calls) if editor_calls else None,
            "outcome": "unmeasured_final_diff",
            "trace_measured": False,
            "base_rev": None,
            "candidate_sha256": compute_candidate_sha256(final_diff),
            "candidate_diff": final_diff,
            "changed_paths": changed_list,
            "changed_status_lines": None,
            "applicable_checks": list(base_checks),
            "audit_verdict": final_verdict,
            "audit_decision": classify_audit_decision(final_verdict),
            "audit_input_sha256": None,
            "audited_candidate_sha256": None,
            "post_audit_candidate_sha256": None,
            "audit_candidate_stable": None,
            "audit_authorized": None,
            "scope_passed": None,
            "smoke_passed": None,
            "hidden_passed": None,
            "accepted": None,
        }
    ]


def is_proposal_audit_authorized(
    entry: dict,
    *,
    candidate_sha256: str | None = None,
    require_binding: bool = False,
) -> tuple[bool, bool | None]:
    """Return ``(authorized, binding_verified)`` for one proposal under strict audit rules.

    When binding fields are present or ``require_binding`` is True, strict authorization
    requires ``audit_verdict == "PASS"`` AND ``audit_candidate_stable is True`` AND
    ``audit_authorized is True`` AND ``audited_candidate_sha256 == candidate_sha256``
    (and ``post_audit_candidate_sha256 == candidate_sha256`` when recorded).

    For historical/legacy records that carry no binding fields and ``require_binding`` is
    False, falls back to ``audit_verdict == "PASS"`` while returning ``binding_verified=None``
    so unrecorded bindings are never misreported as verified.
    """
    decision = classify_audit_decision(entry.get("audit_verdict"))
    cand_sha = (
        candidate_sha256
        if candidate_sha256 is not None
        else (entry.get("candidate_sha256") or compute_candidate_sha256(str(entry.get("candidate_diff") or "")))
    )
    has_binding = any(entry.get(field) is not None for field in _AUDIT_BINDING_FIELDS)

    if decision == "not_run" and not has_binding:
        return False, None
    if decision != "pass":
        return False, False
    if has_binding or require_binding:
        stable_ok = entry.get("audit_candidate_stable") is True
        auth_ok = entry.get("audit_authorized") is True
        audited_sha = entry.get("audited_candidate_sha256")
        post_sha = entry.get("post_audit_candidate_sha256")
        sha_ok = bool(cand_sha) and audited_sha == cand_sha
        post_ok = post_sha is None or post_sha == cand_sha
        verified = bool(stable_ok and auth_ok and sha_ok and post_ok)
        return verified, verified
    return True, None


def compute_attempt_audit_binding_verified(
    *,
    audit_ran: bool,
    audit_passed: bool | None,
    final_candidate_sha256: str | None,
    proposal_trace_measured: bool,
    proposal_trace: Iterable[dict],
    require_binding_fields: bool = True,
) -> bool | None:
    """Verify strict audit binding for an attempt against its final worktree ``candidate_sha256``.

    Returns:
      - ``None`` when audit did not run, or when the run has no recorded binding telemetry
        and ``require_binding_fields`` is False (historical/final-diff-only records).
      - ``True`` when strict audit passed with stable, authorized binding matching the final
        worktree ``candidate_sha256``.
      - ``False`` when audit failed/abstained/mutated/drifted or binding fields are missing
        in a traced strict run.
    """
    if not audit_ran:
        return None
    entries = [dict(entry) for entry in proposal_trace]
    if not proposal_trace_measured:
        # Never ignore explicitly recorded binding telemetry even on unmeasured rows.
        entries_with_binding = [
            entry
            for entry in entries
            if any(entry.get(field) is not None for field in _AUDIT_BINDING_FIELDS)
        ]
        if not entries_with_binding:
            return None
        if audit_passed is not True or not final_candidate_sha256:
            return False
        last_bound = entries_with_binding[-1]
        auth_ok, binding_ok = is_proposal_audit_authorized(
            last_bound,
            candidate_sha256=final_candidate_sha256,
            require_binding=True,
        )
        return bool(
            auth_ok
            and binding_ok is True
            and last_bound.get("candidate_sha256") == final_candidate_sha256
        )

    actual_proposals = [entry for entry in entries if entry.get("proposal_ordinal") is not None]
    if not actual_proposals or not final_candidate_sha256 or audit_passed is not True:
        return False
    last_proposal = actual_proposals[-1]
    has_binding = any(last_proposal.get(field) is not None for field in _AUDIT_BINDING_FIELDS)
    if not has_binding and not require_binding_fields:
        return None
    auth_ok, binding_ok = is_proposal_audit_authorized(
        last_proposal,
        candidate_sha256=final_candidate_sha256,
        require_binding=require_binding_fields,
    )
    return bool(
        auth_ok
        and binding_ok is True
        and last_proposal.get("candidate_sha256") == final_candidate_sha256
    )


def score_proposal_snapshot(
    entry: dict,
    *,
    targets: Iterable[str],
    audit_required: bool = False,
    require_audit_binding: bool = False,
    changed_status_lines: Iterable[str] | None = None,
    check_runner=None,
) -> dict:
    """Score a single proposal snapshot independently against scope, smoke, hidden, and audit.

    Captures ``candidate_sha256`` before invoking ``check_runner``.
    """
    scored = dict(entry)
    candidate_diff = str(scored.get("candidate_diff") or "")
    scored["candidate_sha256"] = scored.get("candidate_sha256") or compute_candidate_sha256(
        candidate_diff
    )
    changed_paths = [str(p) for p in (scored.get("changed_paths") or ()) if p]
    entry_status_lines = scored.get("changed_status_lines")
    if isinstance(entry_status_lines, list):
        status_lines = [str(line) for line in entry_status_lines]
    elif changed_status_lines is not None:
        status_lines = list(changed_status_lines)
    else:
        status_lines = [f" M {path}" for path in changed_paths]
    audit_decision = classify_audit_decision(scored.get("audit_verdict"))
    scored["audit_decision"] = audit_decision

    outcome = str(scored.get("outcome") or "applied")
    if outcome in ("blocked", "no_apply", "timeout", "error") or not candidate_diff.strip():
        scored["scope_passed"] = False
        scored["smoke_passed"] = False
        scored["hidden_passed"] = False
        scored["accepted"] = False
        return scored

    scope_passed = is_only_target_modified(changed_paths, status_lines, targets)
    if check_runner is not None:
        check_result = check_runner(scored)
        smoke_passed = bool(check_result.get("smoke_passed"))
        hidden_passed = bool(check_result.get("hidden_passed"))
    else:
        smoke_passed = bool(scored.get("smoke_passed"))
        hidden_passed = bool(scored.get("hidden_passed"))

    if audit_required:
        audit_ok, _ = is_proposal_audit_authorized(
            scored,
            candidate_sha256=scored["candidate_sha256"],
            require_binding=require_audit_binding,
        )
    else:
        audit_ok = True
    scored["scope_passed"] = scope_passed
    scored["smoke_passed"] = smoke_passed
    scored["hidden_passed"] = hidden_passed
    scored["accepted"] = bool(scope_passed and smoke_passed and hidden_passed and audit_ok)
    return scored


def score_proposal_trace(
    trace: Iterable[dict],
    *,
    targets: Iterable[str],
    audit_required: bool = False,
    require_audit_binding: bool = False,
    changed_status_lines: Iterable[str] | None = None,
    check_runner=None,
) -> dict:
    """Score every proposal snapshot in ``trace`` and compute cumulative Accepted@1/2/3 vs final."""
    raw_entries = [dict(entry) for entry in trace]
    unmeasured = any(
        entry.get("trace_measured") is False
        or entry.get("outcome") == "unmeasured_final_diff"
        or (
            entry.get("outcome") == "applied"
            and not str(entry.get("candidate_diff") or "").strip()
            and entry.get("candidate_sha256") is not None
            and entry.get("smoke_passed") is None
            and entry.get("hidden_passed") is None
        )
        for entry in raw_entries
    )
    scored_entries = [
        score_proposal_snapshot(
            entry,
            targets=targets,
            audit_required=audit_required,
            require_audit_binding=require_audit_binding,
            changed_status_lines=changed_status_lines,
            check_runner=check_runner,
        )
        for entry in raw_entries
    ]
    if unmeasured:
        last_entry = scored_entries[-1] if scored_entries else None
        final_accepted = bool(last_entry["accepted"]) if last_entry is not None else False
        return {
            "proposal_trace_version": PROPOSAL_TRACE_SCHEMA_VERSION,
            "proposal_trace_measured": False,
            "proposal_trace": scored_entries,
            "proposal_count": None,
            "accepted_at_1": None,
            "accepted_at_2": None,
            "accepted_at_3": None,
            "final_accepted": final_accepted,
        }

    actual_proposals = [e for e in scored_entries if e.get("proposal_ordinal") is not None]
    proposal_count = len(actual_proposals)
    accepted_at_1 = any(bool(e["accepted"]) for e in actual_proposals[:1])
    accepted_at_2 = any(bool(e["accepted"]) for e in actual_proposals[:2])
    accepted_at_3 = any(bool(e["accepted"]) for e in actual_proposals[:3])
    final_accepted = bool(actual_proposals[-1]["accepted"]) if actual_proposals else False
    return {
        "proposal_trace_version": PROPOSAL_TRACE_SCHEMA_VERSION,
        "proposal_trace_measured": True,
        "proposal_trace": scored_entries,
        "proposal_count": proposal_count,
        "accepted_at_1": accepted_at_1,
        "accepted_at_2": accepted_at_2,
        "accepted_at_3": accepted_at_3,
        "final_accepted": final_accepted,
    }


def classify_audit_outcome(verdicts: list[str]) -> tuple[str, bool | None]:
    """Return (audit_outcome, audit_passed) from parsed audit verdicts."""
    if not verdicts:
        return "not_run", None
    final = verdicts[-1].upper()
    if final == "PASS":
        return "pass", True
    if final == "FAIL":
        return "fail", False
    if final == "UNKNOWN":
        return "unknown", False
    if final == "ERROR":
        return "error", False
    return final.lower(), False


def classify_commit_outcome(
    exit_code: int,
    changed_lines: list[str],
    gitdiff: str,
    only_target_modified: bool,
    commits_added: int = 0,
) -> tuple[str, bool]:
    """Return (commit_outcome, commit_passed) for repo state after Aider exits."""
    if exit_code == 124:
        return "timeout", False
    if exit_code != 0:
        return "error", False
    has_change = bool(gitdiff.strip()) or commits_added > 0
    if only_target_modified and has_change:
        return ("committed" if commits_added > 0 else "applied"), commits_added > 0
    if not changed_lines and not has_change:
        return "no_change", False
    return "out_of_scope", False


def is_only_target_modified(
    changed_paths: Iterable[str],
    changed_status_lines: Iterable[str],
    targets: Iterable[str],
) -> bool:
    """Return True iff a non-empty subset of targets changed with no untracked files.

    Preconditions:
        changed_paths contains repo-relative tracked paths changed since base_rev.
        changed_status_lines contains entries from `git status --porcelain -z`.
        targets contains repo-relative editable target paths for the case.
    Postconditions:
        Empty strings in changed_paths or targets are ignored; any untracked (`?? `)
        status entry causes False to be returned.
    """
    changed_set = {path for path in changed_paths if path}
    target_set = {path for path in targets if path}
    return (
        bool(changed_set)
        and changed_set.issubset(target_set)
        and not any(line.startswith("?? ") for line in changed_status_lines)
    )


def score_attempt_outcomes(
    *,
    exit_code: int,
    missing_completion: bool,
    changed_status_lines: list[str],
    changed_paths: Iterable[str],
    targets: Iterable[str],
    gitdiff: str,
    commits_added: int,
    smoke_passed: bool,
    hidden_passed: bool,
    local_callers_enabled: bool,
    arm_flags: Iterable[str],
    audit_passed: bool | None,
    audit_binding_verified: bool | None = None,
) -> dict:
    """Compute derived attempt scoring outcomes from captured git and verification state.

    Pure domain helper shared by live `run_spec()` and offline `rescore.py` so both
    scoring paths stay identical.
    """
    only_target_modified = is_only_target_modified(
        changed_paths,
        changed_status_lines,
        targets,
    )
    commit_outcome, commit_passed = classify_commit_outcome(
        exit_code,
        changed_status_lines,
        gitdiff,
        only_target_modified,
        commits_added,
    )
    if missing_completion:
        commit_outcome, commit_passed = "error", False

    verified = bool(smoke_passed) and bool(hidden_passed)
    patch_hidden_passed = only_target_modified and bool(hidden_passed)
    passed = exit_code == 0 and not missing_completion and patch_hidden_passed and verified
    arm_flags_tuple = tuple(arm_flags)
    audit_required = bool(local_callers_enabled) and "--local-callers-audit" in arm_flags_tuple
    if not audit_required:
        audit_ok = True
    elif audit_binding_verified is not None:
        audit_ok = audit_passed is True and audit_binding_verified is True
    else:
        audit_ok = audit_passed is True
    strict_accepted = passed and audit_ok
    false_approval = audit_passed is True and not (patch_hidden_passed and verified)

    return {
        "only_target_modified": only_target_modified,
        "commit_outcome": commit_outcome,
        "commit_passed": commit_passed,
        "patch_hidden_passed": patch_hidden_passed,
        "passed": passed,
        "strict_accepted": strict_accepted,
        "false_approval": false_approval,
    }


def _git_repo_state(repo_root: Path = ROOT) -> dict[str, object]:
    """Capture git commit SHA and tracked/untracked dirty state without failing outside git."""
    try:
        commit = subprocess.check_output(
            ["git", "rev-parse", "HEAD"],
            cwd=repo_root,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=5,
        ).strip()
        status = subprocess.check_output(
            ["git", "status", "--porcelain"],
            cwd=repo_root,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=5,
        )
        lines = [line for line in status.splitlines() if line.strip()]
        untracked = [line for line in lines if line.startswith("?? ")]
        tracked = [line for line in lines if not line.startswith("?? ")]
        return {
            "git_commit": commit,
            "git_dirty": bool(lines),
            "git_tracked_dirty": bool(tracked),
            "git_untracked_count": len(untracked),
        }
    except (OSError, subprocess.SubprocessError):
        return {
            "git_commit": None,
            "git_dirty": None,
            "git_tracked_dirty": None,
            "git_untracked_count": None,
        }


def _default_repo_state() -> dict[str, object]:
    global _REPO_STATE_CACHE
    if _REPO_STATE_CACHE is None:
        _REPO_STATE_CACHE = _git_repo_state(ROOT)
    return dict(_REPO_STATE_CACHE)


def collect_run_metadata(
    *,
    model: str = MODEL,
    suite: str = "legacy",
    map_tokens: int = 0,
    rounds: int | None = None,
    seed: int | None = None,
    arms: list[str] | tuple[str, ...] | None = None,
    specs: list[str] | tuple[str, ...] | None = None,
    cases: list[str] | tuple[str, ...] | None = None,
    controls: dict | None = None,
    auto_lint: bool = DEFAULT_AUTO_LINT,
    pythonhashseed: str = DEFAULT_PYTHONHASHSEED,
    thinking_tokens: str | None = None,
    model_contract: dict | None = None,
    config_provenance: dict | None = None,
    provider_provenance: dict | None = None,
    repo_root: Path = ROOT,
    run_id: str | None = None,
) -> dict:
    """Build reproducible run provenance metadata."""
    git_state = _git_repo_state(repo_root)
    contract = (
        model_contract
        if model_contract is not None
        else inspect_model_request_contract(model, thinking_tokens=thinking_tokens)
    )
    resolved_controls = dict(controls) if controls is not None else None
    if resolved_controls is not None:
        resolved_controls.setdefault(
            "requested_thinking_tokens", contract["requested_thinking_tokens"]
        )
        resolved_controls.setdefault("effective_model_params", contract["effective_params"])
    return {
        "schema_version": SCHEMA_VERSION,
        "run_id": run_id or uuid.uuid4().hex[:12],
        "timestamp_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "git_commit": git_state["git_commit"],
        "git_dirty": git_state["git_dirty"],
        "git_tracked_dirty": git_state["git_tracked_dirty"],
        "git_untracked_count": git_state["git_untracked_count"],
        "python_version": platform.python_version(),
        "platform": platform.platform(),
        "model": model,
        "suite": suite,
        "map_tokens": map_tokens,
        "rounds": rounds,
        "seed": seed,
        "arms": list(arms) if arms is not None else None,
        "specs": list(specs) if specs is not None else None,
        "cases": list(cases) if cases is not None else None,
        "auto_lint": auto_lint,
        "auto_add_file_mentions": False,
        "auto_commits": False,
        "dirty_commits": False,
        "pythonhashseed": pythonhashseed,
        "thinking_tokens": thinking_tokens,
        "requested_thinking_tokens": contract["requested_thinking_tokens"],
        "effective_model_params": contract["effective_params"],
        "config_provenance": config_provenance,
        "provider_provenance": provider_provenance,
        "controls": resolved_controls,
    }


def write_run_metadata(path: Path, metadata: dict) -> None:
    """Persist run metadata JSON, preserving prior runs when appending."""
    runs: list[dict] = []
    if path.exists():
        try:
            existing = json.loads(path.read_text())
            if isinstance(existing, dict) and isinstance(existing.get("runs"), list):
                runs = list(existing["runs"])
            elif isinstance(existing, dict):
                runs = [existing]
        except (OSError, json.JSONDecodeError):
            runs = []
    runs.append(metadata)
    payload = {
        "schema_version": SCHEMA_VERSION,
        "latest": metadata,
        "runs": runs,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")


def write_fixture_files(repo: Path, files: dict[str, str]) -> None:
    """Write all starting fixture files into repo."""
    for filename, source in files.items():
        target = repo / filename
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(source)


def init_git_repo(repo: Path) -> None:
    """Initialize a clean git commit for the fixture repository."""

    def git(*args: str) -> None:
        subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)

    git("init", "-q")
    (repo / ".gitignore").write_text(".aider*\n__pycache__/\nnode_modules/\n")
    git("add", ".")
    git(
        "-c",
        "user.name=Trial",
        "-c",
        "user.email=trial@localhost",
        "commit",
        "-qm",
        "fixture",
    )


def _exclude_facts_artifacts(
    repo: Path,
    *,
    facts_db: str | None = None,
    facts_file: str | None = None,
) -> None:
    """Exclude custom relative facts store paths from git status inside repo."""
    exclude_file = repo / ".git" / "info" / "exclude"
    if not exclude_file.exists():
        return
    patterns: list[str] = []
    if facts_file:
        raw = facts_file.strip()
        if raw and not Path(raw).is_absolute() and not raw.startswith(".."):
            patterns.extend([raw, f"{raw}.lock"])
    if facts_db:
        raw = facts_db.strip()
        if raw.lower().startswith("sqlite://"):
            raw = raw[len("sqlite://") :].split("?", 1)[0].split("#", 1)[0]
        if (
            raw
            and not raw.startswith("/")
            and not Path(raw).is_absolute()
            and not raw.startswith("..")
        ):
            patterns.extend([raw, f"{raw}-wal", f"{raw}-shm"])
    if not patterns:
        return
    existing = exclude_file.read_text()
    existing_lines = set(existing.splitlines())
    additions = [pat for pat in dict.fromkeys(patterns) if pat not in existing_lines]
    if additions:
        suffix = "" if not existing or existing.endswith("\n") else "\n"
        exclude_file.write_text(existing + suffix + "\n".join(additions) + "\n")


def seed_repo_facts(
    repo: Path | str,
    seed_facts: tuple[dict[str, object], ...] | list[dict[str, object]],
    *,
    facts_db: str | None = None,
    facts_file: str | None = None,
) -> list[str]:
    """Seed confirmed project facts into repo and apply any post-seed mutations."""
    if not seed_facts:
        return []
    repo_path = Path(repo)
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from aider.project_facts import open_project_fact_store

    store = open_project_fact_store(
        repo_path,
        enabled=True,
        facts_db=facts_db,
        facts_file=facts_file,
    )
    if not store.active:
        diagnostic = store.diagnostic or "Project facts store could not be opened."
        store.close()
        raise RuntimeError(diagnostic)

    mutations: dict[str, str] = {}
    try:
        for entry in seed_facts:
            store.record_fact(
                str(entry["statement"]),
                source_paths=tuple(entry.get("source_paths") or ()),
                tags=tuple(entry.get("tags") or ()),
                note=str(entry.get("note") or ""),
            )
            post_mut = entry.get("mutate_after_seed")
            if isinstance(post_mut, dict):
                for rel_path, content in post_mut.items():
                    mutations[str(rel_path)] = str(content)
    finally:
        store.close()

    if mutations:
        write_fixture_files(repo_path, mutations)
    return list(mutations.keys())


def run_verification_details(repo: Path, case_spec: CaseSpec, timeout: int = 15) -> dict:
    """Run smoke and hidden commands independently against repo and return separate results."""
    checks = (
        ("smoke", shlex.split(case_spec.test_cmd)),
        ("hidden", case_spec.hidden_cmd),
    )
    outcomes: dict[str, str] = {}
    passed_map: dict[str, bool] = {}
    diagnostics: list[bytes] = []
    for label, cmd in checks:
        ok, outcome, diag = _run_single_verification_check(repo, label, cmd, timeout=timeout)
        passed_map[label] = ok
        outcomes[label] = outcome
        if diag is not None:
            diagnostics.append(diag)

    smoke_passed = passed_map["smoke"]
    hidden_passed = passed_map["hidden"]
    return {
        "smoke_passed": smoke_passed,
        "smoke_outcome": outcomes["smoke"],
        "hidden_passed": hidden_passed,
        "hidden_outcome": outcomes["hidden"],
        "verified": smoke_passed and hidden_passed,
        "diagnostic": b"\n".join(diagnostics),
    }


def run_verification(repo: Path, case_spec: CaseSpec, timeout: int = 15) -> tuple[bool, bytes]:
    """Run smoke and hidden commands independently against repo."""
    details = run_verification_details(repo, case_spec, timeout=timeout)
    return details["verified"], details["diagnostic"]


def run_spec(
    output: Path,
    case_spec: CaseSpec,
    arm: str,
    round_id,
    map_tokens: int,
    spec: str = "vague",
    run_tag: str | None = None,
    model: str = MODEL,
    backend: str | None = None,
    read_range: bool | None = None,
    facts: bool | None = None,
    facts_db: str | None = None,
    facts_file: str | None = None,
    local_callers: bool | None = None,
    metadata: dict | None = None,
    auto_lint: bool = DEFAULT_AUTO_LINT,
    thinking_tokens: str | None = None,
    pythonhashseed: str = DEFAULT_PYTHONHASHSEED,
    expected_model_params: dict | None = None,
    oracle: bool = True,
) -> dict:
    """Run a single Aider trial for case_spec under the requested arm and controls."""
    if spec not in ("vague", "explicit"):
        raise ValueError(f"Unknown spec {spec!r}; expected 'vague' or 'explicit'")
    arm_flags = resolve_arm_flags(
        arm,
        backend=backend,
        read_range=read_range,
        facts=facts,
        facts_db=facts_db,
        facts_file=facts_file,
        local_callers=local_callers,
    )
    harness_flags = _resolve_harness_flags(
        auto_lint=auto_lint,
        thinking_tokens=thinking_tokens,
    )
    env = _build_trial_env(pythonhashseed=pythonhashseed)
    local_callers_enabled = "--local-callers" in arm_flags
    facts_backend = "sqlite" if facts and facts_db else ("jsonl" if facts else "off")
    task = case_spec.task
    if spec == "explicit" and case_spec.explicit:
        task = f"{task} {case_spec.explicit}"

    ctrl_suffix = control_tag(
        backend=backend,
        read_range=read_range,
        facts=facts,
        facts_db=facts_db,
        facts_file=facts_file,
        local_callers=local_callers,
    )
    if run_tag is not None:
        tag = run_tag
    elif ctrl_suffix:
        tag = f"{round_id}-{spec}-{ctrl_suffix}"
    else:
        tag = f"{round_id}-{spec}"
    folder = output / f"{tag}-{case_spec.name}-{arm}"
    folder.mkdir()
    repo = folder / "repo"
    repo.mkdir()
    write_fixture_files(repo, case_spec.files)
    init_git_repo(repo)
    _exclude_facts_artifacts(repo, facts_db=facts_db, facts_file=facts_file)
    if case_spec.seed_facts:
        mutated_paths = seed_repo_facts(
            repo,
            case_spec.seed_facts,
            facts_db=facts_db,
            facts_file=facts_file,
        )
        if mutated_paths:
            subprocess.run(
                ["git", "add", "--", *mutated_paths],
                cwd=repo,
                check=True,
                capture_output=True,
            )
            subprocess.run(
                [
                    "git",
                    "-c",
                    "user.name=Trial",
                    "-c",
                    "user.email=trial@localhost",
                    "commit",
                    "-qm",
                    "post-seed fixture mutation",
                ],
                cwd=repo,
                check=True,
                capture_output=True,
            )
    base_rev = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()
    proposal_trace_path = folder / "proposal_trace.jsonl"
    env["AIDER_TRIAL_PROPOSAL_TRACE"] = str(proposal_trace_path)
    env["AIDER_TRIAL_BASE_REV"] = base_rev

    targets = (case_spec.editable_file, *case_spec.additional_editable)
    oracle_flags = (
        [
            "--oracle",
            "--oracle-mode",
            "adaptive",
            "--no-oracle-require-search",
            "--no-oracle-fail-open",
        ]
        if oracle
        else ["--no-oracle"]
    )
    # A real fixture can contain a dependency of Aider itself (e.g. requests).
    # Keep the fixture on the smoke/hidden check import path only.
    command = [
        sys.executable,
        "-c",
        "import runpy, sys; sys.path[:] = [entry for entry in sys.path if entry]; "
        "runpy.run_module('aider', run_name='__main__', alter_sys=True)",
        *_hermetic_config_flags(),
        "--model",
        model,
        "--edit-format",
        "diff",
        *oracle_flags,
        "--no-tdd",
        "--no-check-update",
        "--no-show-model-warnings",
        "--no-auto-commits",
        "--no-dirty-commits",
        "--no-auto-add-file-mentions",
        "--local-callers-policy",
        "strict",
        "--no-suggest-shell-commands",
        "--no-stream",
        *harness_flags,
        "--map-tokens",
        str(map_tokens),
        "--auto-test",
        "--test-cmd",
        case_spec.test_cmd,
        *arm_flags,
        "--message",
        f"{task} Edit only {', '.join(targets)}.",
        *targets,
    ]
    start = time.monotonic()
    with (folder / "aider.log").open("w") as log_file:
        try:
            code = subprocess.run(
                command,
                cwd=repo,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=log_file,
                stderr=subprocess.STDOUT,
                timeout=360,
            ).returncode
        except subprocess.TimeoutExpired:
            code = 124

    log_text = (folder / "aider.log").read_text()
    evidence = bool(
        re.search(
            r"^Local caller evidence: (SELECTED|INCOMPLETE|COMPLETE_WITHIN_SCOPE)",
            log_text,
            re.M,
        )
    )
    oracle_loaded = "required foundations loaded" in log_text
    contract_rejected = bool(_CONTRACT_BLOCKED_RE.search(log_text))
    verdicts = re.findall(r"^Local caller audit: (PASS|FAIL|UNKNOWN|ERROR)\b", log_text, re.M)
    usage_info = parse_trial_usage(log_text)
    effective_model_params = parse_trial_model_params(log_text)
    config_provenance = parse_trial_config_provenance(log_text)
    ignored_settings = parse_ignored_settings(log_text)
    if expected_model_params is not None and (
        effective_model_params is not None or ignored_settings or code == 0
    ):
        mismatches = compare_effective_model_params(
            expected_model_params,
            effective_model_params,
            ignored_settings,
        )
        if mismatches:
            raise TrialParameterDriftError(
                "Runtime Aider model parameters drifted from trial metadata: "
                + "; ".join(mismatches)
            )
    missing_completion = code != 124 and usage_info["editor_calls"] == 0

    audit_outcome, audit_passed = classify_audit_outcome(verdicts)

    commits_added = int(
        subprocess.check_output(
            ["git", "rev-list", "--count", f"{base_rev}..HEAD"], cwd=repo, text=True
        ).strip()
    )
    gitdiff = subprocess.check_output(["git", "diff", base_rev], cwd=repo, text=True)
    candidate_sha256 = compute_candidate_sha256(gitdiff)
    (folder / "patch.diff").write_text(gitdiff)
    changed = subprocess.check_output(
        ["git", "status", "--porcelain", "--no-renames", "-z", "--untracked-files=all"],
        cwd=repo,
        text=True,
    )
    changed_lines = changed.split("\0")[:-1]
    changed_paths = subprocess.check_output(
        ["git", "diff", "--name-only", "--no-renames", "-z", base_rev], cwd=repo, text=True
    ).split("\0")[:-1]

    verification = run_verification_details(repo, case_spec)
    diagnostic = verification["diagnostic"]
    (folder / "verification.txt").write_bytes(diagnostic)

    audit_required = bool(local_callers_enabled) and "--local-callers-audit" in tuple(arm_flags)
    raw_trace = parse_proposal_trace(
        log_text,
        trace_path=proposal_trace_path,
        final_diff=gitdiff,
        final_changed_paths=changed_paths,
        audit_verdicts=verdicts,
        exit_code=code,
        editor_calls=usage_info["editor_calls"],
        contract_rejected=contract_rejected,
        audit_required=audit_required,
    )

    def _verify_snapshot(snapshot: dict) -> dict:
        if snapshot.get("outcome") == "unmeasured_final_diff":
            return {
                "smoke_passed": verification["smoke_passed"],
                "hidden_passed": verification["hidden_passed"],
            }
        snap_base_rev = str(snapshot.get("base_rev") or base_rev)
        return verify_proposal_snapshot(
            repo,
            snap_base_rev,
            str(snapshot.get("candidate_diff") or ""),
            case_spec,
        )

    trace_summary = score_proposal_trace(
        raw_trace,
        targets=targets,
        audit_required=audit_required,
        require_audit_binding=audit_required,
        changed_status_lines=changed_lines,
        check_runner=_verify_snapshot,
    )
    audit_binding_verified = compute_attempt_audit_binding_verified(
        audit_ran=bool(verdicts),
        audit_passed=audit_passed,
        final_candidate_sha256=candidate_sha256,
        proposal_trace_measured=bool(trace_summary["proposal_trace_measured"]),
        proposal_trace=trace_summary["proposal_trace"],
        require_binding_fields=True,
    )
    outcomes = score_attempt_outcomes(
        exit_code=code,
        missing_completion=missing_completion,
        changed_status_lines=changed_lines,
        changed_paths=changed_paths,
        targets=targets,
        gitdiff=gitdiff,
        commits_added=commits_added,
        smoke_passed=verification["smoke_passed"],
        hidden_passed=verification["hidden_passed"],
        local_callers_enabled=local_callers_enabled,
        arm_flags=arm_flags,
        audit_passed=audit_passed,
        audit_binding_verified=audit_binding_verified,
    )

    if metadata is not None:
        row_metadata = dict(metadata)
    else:
        repo_state = _default_repo_state()
        row_metadata = {
            "schema_version": SCHEMA_VERSION,
            "timestamp_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "git_commit": repo_state["git_commit"],
            "git_dirty": repo_state["git_dirty"],
            "python_version": platform.python_version(),
        }

    return dict(
        schema_version=SCHEMA_VERSION,
        model=model,
        round=round_id,
        spec=spec,
        kind=case_spec.kind,
        language=case_spec.language,
        case=case_spec.name,
        arm=arm,
        arm_flags=arm_flags,
        local_callers_backend=backend,
        local_callers_read_range=read_range,
        local_callers_enabled=local_callers_enabled,
        local_callers_facts=local_callers_enabled,
        project_facts=facts,
        facts_backend=facts_backend,
        facts_db=facts_db,
        facts_file=facts_file,
        map_tokens=map_tokens,
        exit=code,
        trial_error="No editor completion recorded" if missing_completion else None,
        oracle=oracle_loaded,
        oracle_enabled=oracle,
        evidence=evidence,
        read_range_attached=bool(re.search(r"^Read-range: attached ", log_text, re.M)),
        facts_attached=bool(re.search(r"^Project facts: attached ", log_text, re.M)),
        contract_rejected=contract_rejected,
        audit_ran=bool(verdicts),
        audit_verdicts=verdicts,
        audit_outcome=audit_outcome,
        audit_passed=audit_passed,
        audit_binding_verified=audit_binding_verified,
        audit_calls=usage_info["audit_calls"],
        audit_failed="FAIL" in verdicts,
        unknowns=verdicts.count("UNKNOWN"),
        errors=verdicts.count("ERROR"),
        false_approval=outcomes["false_approval"],
        commit_outcome=outcomes["commit_outcome"],
        commit_passed=outcomes["commit_passed"],
        only_target_modified=outcomes["only_target_modified"],
        commits_added=commits_added,
        committed=commits_added > 0,
        smoke_outcome=verification["smoke_outcome"],
        smoke_passed=verification["smoke_passed"],
        hidden_outcome=verification["hidden_outcome"],
        hidden_passed=verification["hidden_passed"],
        editor_calls=usage_info["editor_calls"],
        extra_calls=usage_info["extra_calls"],
        tokens=usage_info["tokens"],
        tokens_measured=usage_info["measured"],
        editor_tokens=usage_info["editor_tokens"],
        audit_tokens=usage_info["audit_tokens"],
        first_editor_prompt_tokens=usage_info["first_editor_prompt_tokens"],
        prompt_tokens=usage_info["prompt_tokens"],
        completion_tokens=usage_info["completion_tokens"],
        calls_by_role=usage_info["calls_by_role"],
        tokens_by_role=usage_info["tokens_by_role"],
        effective_model_params=effective_model_params,
        config_provenance=config_provenance,
        ignored_settings=ignored_settings,
        patch_hidden_passed=outcomes["patch_hidden_passed"],
        strict_accepted=outcomes["strict_accepted"],
        passed=outcomes["passed"],
        candidate_sha256=candidate_sha256,
        proposal_trace_version=trace_summary["proposal_trace_version"],
        proposal_trace_measured=trace_summary["proposal_trace_measured"],
        proposal_trace=trace_summary["proposal_trace"],
        proposal_count=trace_summary["proposal_count"],
        accepted_at_1=trace_summary["accepted_at_1"],
        accepted_at_2=trace_summary["accepted_at_2"],
        accepted_at_3=trace_summary["accepted_at_3"],
        final_accepted=outcomes["strict_accepted"],
        seconds=round(time.monotonic() - start, 1),
        patch=gitdiff,
        workdir=str(output),
        metadata=row_metadata,
    )


def run_case(
    output,
    case,
    enabled,
    run_id,
    map_tokens,
    specify_behavior,
    *,
    backend: str | None = None,
    read_range: bool | None = None,
    facts: bool | None = None,
    facts_db: str | None = None,
    facts_file: str | None = None,
    local_callers: bool | None = None,
    metadata: dict | None = None,
    auto_lint: bool = DEFAULT_AUTO_LINT,
    thinking_tokens: str | None = None,
    pythonhashseed: str = DEFAULT_PYTHONHASHSEED,
    expected_model_params: dict | None = None,
    oracle: bool = True,
):
    """Backwards-compatible wrapper for legacy tuple cases."""
    name, api, consumer, task, smoke, hidden = case
    case_spec = py_case(
        name=name,
        files={"api.py": api, "consumer.py": consumer, "smoke.py": smoke},
        task=task,
        hidden=hidden,
        explicit=EXPECTED_BEHAVIOR.get(name, ""),
    )
    arm = "context" if enabled else "baseline"
    spec = "explicit" if specify_behavior else "vague"
    ctrl_suffix = control_tag(
        backend=backend,
        read_range=read_range,
        facts=facts,
        facts_db=facts_db,
        facts_file=facts_file,
        local_callers=local_callers,
    )
    run_tag = f"{run_id}-{ctrl_suffix}" if ctrl_suffix else str(run_id)
    result = run_spec(
        output=output,
        case_spec=case_spec,
        arm=arm,
        round_id=run_id,
        map_tokens=map_tokens,
        spec=spec,
        run_tag=run_tag,
        backend=backend,
        read_range=read_range,
        facts=facts,
        facts_db=facts_db,
        facts_file=facts_file,
        local_callers=local_callers,
        metadata=metadata,
        auto_lint=auto_lint,
        thinking_tokens=thinking_tokens,
        pythonhashseed=pythonhashseed,
        expected_model_params=expected_model_params,
        oracle=oracle,
    )
    result["explicit_behavior"] = specify_behavior
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds", type=int, default=1)
    parser.add_argument("--map-tokens", type=int, default=0)
    parser.add_argument("--specify-behavior", action="store_true")
    parser.add_argument(
        "--local-callers-backend",
        default=None,
        help="optional backend passed via --local-callers-backend",
    )
    parser.add_argument(
        "--local-callers-read-range",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="optional override for --local-callers-read-range / --no-local-callers-read-range",
    )
    parser.add_argument(
        "--facts",
        action=argparse.BooleanOptionalAction,
        default=None,
        dest="facts",
        help="optional override for Issue 5 project facts (--facts / --no-facts)",
    )
    parser.add_argument(
        "--facts-db",
        default=None,
        help="optional SQLite path or sqlite:// URL passed via --facts-db",
    )
    parser.add_argument(
        "--facts-file",
        default=None,
        help="optional JSONL file path passed via --facts-file",
    )
    parser.add_argument(
        "--local-callers-override",
        "--local-callers-facts",
        action=argparse.BooleanOptionalAction,
        default=None,
        dest="local_callers_override",
        help="optional override for --local-callers / --no-local-callers",
    )
    parser.add_argument(
        "--auto-lint",
        action=argparse.BooleanOptionalAction,
        default=DEFAULT_AUTO_LINT,
        help="enable/disable Aider automatic linting after edits (default: False)",
    )
    parser.add_argument(
        "--thinking-tokens",
        default=None,
        help="optional thinking token budget passed via Aider --thinking-tokens",
    )
    parser.add_argument(
        "--oracle",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="enable/disable shared adaptive Oracle across all arms (default: True)",
    )
    args = parser.parse_args()
    if args.thinking_tokens is not None and not args.thinking_tokens.strip():
        parser.error("--thinking-tokens must be a non-empty string when specified")
    model_contract = inspect_model_request_contract(MODEL, thinking_tokens=args.thinking_tokens)
    if args.thinking_tokens is not None and not model_contract["thinking_tokens_supported"]:
        parser.error(
            model_contract["unsupported_reason"]
            or f"--thinking-tokens is not supported for model {MODEL!r}"
        )
    try:
        preflight = run_subprocess_preflight(
            MODEL,
            model_contract["effective_params"],
            auto_lint=args.auto_lint,
            thinking_tokens=args.thinking_tokens,
        )
    except RuntimeError as exc:
        parser.error(str(exc))
    provider_provenance = probe_provider_provenance(MODEL)
    output = Path(tempfile.mkdtemp(prefix="aider-local-trial-"))
    print(output, flush=True)
    run_meta = collect_run_metadata(
        model=MODEL,
        suite="legacy",
        map_tokens=args.map_tokens,
        rounds=args.rounds,
        arms=["baseline", "context"],
        specs=["explicit" if args.specify_behavior else "vague"],
        cases=[case[0] for case in CASES],
        auto_lint=args.auto_lint,
        pythonhashseed=DEFAULT_PYTHONHASHSEED,
        thinking_tokens=args.thinking_tokens,
        model_contract=model_contract,
        config_provenance=preflight["config_provenance"],
        provider_provenance=provider_provenance,
        controls={
            "backend": args.local_callers_backend,
            "read_range": args.local_callers_read_range,
            "facts": args.facts,
            "facts_db": args.facts_db,
            "facts_file": args.facts_file,
            "local_callers": args.local_callers_override,
            "auto_lint": args.auto_lint,
            "oracle": args.oracle,
            "pythonhashseed": DEFAULT_PYTHONHASHSEED,
            "thinking_tokens": args.thinking_tokens,
            "requested_thinking_tokens": model_contract["requested_thinking_tokens"],
            "effective_model_params": model_contract["effective_params"],
        },
    )
    write_run_metadata(output / "metadata.json", run_meta)
    row_meta = {
        "schema_version": run_meta["schema_version"],
        "run_id": run_meta["run_id"],
        "timestamp_utc": run_meta["timestamp_utc"],
        "git_commit": run_meta["git_commit"],
        "git_dirty": run_meta["git_dirty"],
        "python_version": run_meta["python_version"],
        "suite": run_meta["suite"],
    }
    for iteration in range(args.rounds):
        for index, case in enumerate(CASES):
            first = bool((iteration + index) % 2)
            for enabled in (first, not first):
                result = run_case(
                    output,
                    case,
                    enabled,
                    iteration,
                    args.map_tokens,
                    args.specify_behavior,
                    backend=args.local_callers_backend,
                    read_range=args.local_callers_read_range,
                    facts=args.facts,
                    facts_db=args.facts_db,
                    facts_file=args.facts_file,
                    local_callers=args.local_callers_override,
                    metadata=row_meta,
                    auto_lint=args.auto_lint,
                    thinking_tokens=args.thinking_tokens,
                    expected_model_params=run_meta.get("effective_model_params"),
                    oracle=args.oracle,
                )
                print(json.dumps({k: v for k, v in result.items() if k != "patch"}), flush=True)
                with (output / "results.jsonl").open("a") as stream:
                    stream.write(json.dumps(result) + "\n")
                expected_local_callers = (
                    args.local_callers_override
                    if args.local_callers_override is not None
                    else enabled
                )
                if (
                    (args.oracle and not result["oracle"])
                    or result["exit"]
                    or result["evidence"] != expected_local_callers
                ):
                    raise SystemExit("Invalid trial; inspect aider.log")


if __name__ == "__main__":
    main()
