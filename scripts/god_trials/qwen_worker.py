"""Local-Qwen worker adapter for the unified GOD trial harness (DAEDAL #22).

Connects ``scripts/god_trials`` ``run``/``resume`` to a strictly local
OpenAI-compatible Qwen serving endpoint (e.g. LM Studio at ``http://127.0.0.1:1234/v1``)
with:
  - Fail-closed local-only endpoint validation (zero cloud fallback per GRACE F-016)
  - Pinned integrated DAEDAL runtime launcher (never shadowed by snapshot aider/)
  - Frozen task prompt & editable-file scope (fail-closed; no generic fallback)
  - Isolated read-only GRACE bank provisioning ONLY for GRACE/GOD arms with digest check
  - Seatbelt isolation with per-arm allowed local ports (Qwen only vs Qwen + Oracle)
  - Full artifact preservation (stdout, stderr, candidate.patch, delivery_receipts, eval_receipt)
  - Unknown token consumption recorded as UNKNOWN (never 0)
  - Injectable subprocess & evaluator runners for 100% offline deterministic E2E testing.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
from typing import Any, Callable, Mapping, Sequence
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from .evaluators import EvaluationOutcome
from .http_capture import (
    SMOKE_INTERPRETATION_GUARD,
    LocalHttpCaptureProxy,
    verify_captured_http_requests,
    write_captured_requests_jsonl,
)
from .isolation import build_scrubbed_snapshot, generate_seatbelt_profile
from .ledger import SlotRecord
from .metrics import (
    UNKNOWN,
    CorrectnessMetrics,
    KnowledgePipelineMetrics,
    ResourceEfficiencyMetrics,
    SlotMetrics,
)
from .qwen_profile import STATUS_BLOCKED_LOCAL_QWEN
from .schema import ArmConfig, ExperimentProfile
from .verification import TestVerificationReceipt, compute_candidate_digest

ALLOWED_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})

SubprocessRunner = Callable[
    [Sequence[str], Path, Mapping[str, str], float],
    subprocess.CompletedProcess[str],
]
SlotEvaluator = Callable[[SlotRecord, Path, ExperimentProfile], EvaluationOutcome]


@dataclass(frozen=True)
class LocalQwenWorkerConfig:
    """Validated local-Qwen execution configuration (no cloud fallback)."""

    endpoint_base_url: str
    model_id: str
    source_repo_root: str
    workspace_base_dir: str
    runner_repo_root: str | None = None
    timeout_seconds: float = 300.0
    concurrency: int = 1
    grace_cli_path: str | None = None
    oracle_base_url: str = "http://127.0.0.1:8742"
    python_executable: str = sys.executable
    cloud_fallback_allowed: bool = False
    use_seatbelt: bool = True
    context_limit: int = 32768
    capture_http_requests: bool = True
    request_token_counter: Callable[[Mapping[str, Any]], int] | None = None
    private_evaluator_dirs: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.capture_http_requests:
            raise ValueError("CAPPED_CAPTURE_PROXY_REQUIRED")
        parsed = urlparse(self.endpoint_base_url)
        host = (parsed.hostname or "").lower()
        if parsed.scheme not in ("http", "https") or host not in ALLOWED_LOCAL_HOSTS:
            raise ValueError(
                f"{STATUS_BLOCKED_LOCAL_QWEN}: endpoint_base_url must target a local host "
                f"({sorted(ALLOWED_LOCAL_HOSTS)}), got {self.endpoint_base_url!r}"
            )
        if self.cloud_fallback_allowed:
            raise ValueError(
                f"{STATUS_BLOCKED_LOCAL_QWEN}: cloud_fallback_allowed must be False."
            )
        if self.concurrency != 1:
            raise ValueError(
                f"{STATUS_BLOCKED_LOCAL_QWEN}: default concurrency must be 1 on shared local hardware."
            )
        if not self.model_id.strip():
            raise ValueError(f"{STATUS_BLOCKED_LOCAL_QWEN}: model_id must be nonempty.")
        if self.timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive.")

    @property
    def effective_runner_root(self) -> Path:
        if self.runner_repo_root:
            return Path(self.runner_repo_root).resolve()
        return Path(__file__).resolve().parents[2]


def probe_local_qwen_environment(
    endpoint_base_url: str,
    *,
    expected_model_id: str | None = None,
    timeout_seconds: float = 2.0,
) -> dict[str, Any]:
    """Non-generative GET /v1/models health & catalog probe (0 inference calls)."""
    parsed = urlparse(endpoint_base_url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in ("http", "https") or host not in ALLOWED_LOCAL_HOSTS:
        return {
            "status": STATUS_BLOCKED_LOCAL_QWEN,
            "reachable": False,
            "live_inference_calls": 0,
            "error": f"Refusing non-local endpoint: {endpoint_base_url!r}",
            "available_models": [],
        }

    models_url = endpoint_base_url.rstrip("/")
    if not models_url.endswith("/models"):
        models_url = f"{models_url}/models"

    try:
        req = Request(models_url, headers={"Accept": "application/json"}, method="GET")
        with urlopen(req, timeout=timeout_seconds) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except Exception as exc:
        return {
            "status": STATUS_BLOCKED_LOCAL_QWEN,
            "reachable": False,
            "live_inference_calls": 0,
            "endpoint": models_url,
            "error": f"Unable to reach local Qwen endpoint: {exc}",
            "available_models": [],
        }

    raw_models = payload.get("data", []) if isinstance(payload, dict) else []
    model_ids = [
        str(item.get("id", "")).strip()
        for item in raw_models
        if isinstance(item, dict) and str(item.get("id", "")).strip()
    ]
    normalized_expected = (expected_model_id or "").removeprefix("openai/")
    model_present = (
        True
        if not normalized_expected
        else any(
            m == normalized_expected or m == expected_model_id for m in model_ids
        )
    )
    return {
        "status": "REACHABLE" if model_present else STATUS_BLOCKED_LOCAL_QWEN,
        "reachable": True,
        "model_present": model_present,
        "expected_model_id": expected_model_id,
        "endpoint": models_url,
        "available_models": model_ids,
        "live_inference_calls": 0,
    }


def compute_canonical_grace_bank_digest(repo_root: Path | str) -> str:
    """Compute the canonical SHA-256 digest over memory/facts.jsonl + memory/episodes.jsonl."""
    root = Path(repo_root).resolve()
    hasher = hashlib.sha256()
    for rel in ("memory/facts.jsonl", "memory/episodes.jsonl"):
        target = root / rel
        if not target.is_file():
            raise FileNotFoundError(f"GRACE_BANK_MISSING: {target}")
        data = target.read_bytes()
        hasher.update(f"{rel}:{hashlib.sha256(data).hexdigest()}\n".encode("utf-8"))
    return f"sha256:{hasher.hexdigest()}"


def provision_readonly_grace_bank(
    *,
    source_repo_root: Path | str,
    dest_bank_dir: Path | str,
    expected_bank_digest: str,
) -> Path:
    """Provision an isolated read-only GRACE bank verified against ``expected_bank_digest``.

    Only called for GRACE and GOD arms; BASELINE and ORACLE never receive a bank.
    """
    actual_digest = compute_canonical_grace_bank_digest(source_repo_root)
    if expected_bank_digest and expected_bank_digest.startswith("sha256:"):
        if actual_digest != expected_bank_digest:
            raise ValueError(
                f"GRACE_BANK_DIGEST_MISMATCH: expected {expected_bank_digest}, observed {actual_digest}"
            )

    src_mem = Path(source_repo_root).resolve() / "memory"
    dst_mem = Path(dest_bank_dir).resolve() / "memory"
    if dst_mem.exists():
        for root_dir, dirs, files in os.walk(dst_mem):
            os.chmod(root_dir, 0o700)
            for fn in files:
                os.chmod(Path(root_dir) / fn, 0o600)
        shutil.rmtree(dst_mem)
    dst_mem.mkdir(parents=True, exist_ok=True)

    for name in ("facts.jsonl", "episodes.jsonl"):
        shutil.copy2(src_mem / name, dst_mem / name)

    store_src = src_mem / "store.jsonl"
    store_dst = dst_mem / "store.jsonl"
    if store_src.is_file():
        shutil.copy2(store_src, store_dst)
    else:
        store_dst.write_text("", encoding="utf-8")

    # Pre-create per-slot lock file required by GRACE v0.2.0 (memory_core/store.py:435
    # opens store.jsonl.lock in 'a+' mode during read-only query). Keep all three
    # memory data files (facts.jsonl, episodes.jsonl, store.jsonl) and the directory
    # strictly read-only so memory cannot be mutated.
    lock_dst = dst_mem / "store.jsonl.lock"
    lock_dst.write_text("", encoding="utf-8")

    for name in ("facts.jsonl", "episodes.jsonl", "store.jsonl"):
        os.chmod(dst_mem / name, 0o444)
    os.chmod(lock_dst, 0o644)
    os.chmod(dst_mem, 0o555)
    return store_dst


def resolve_frozen_task_spec(
    profile: ExperimentProfile,
    task_id: str,
    override_prompts: Mapping[str, str] | None = None,
) -> tuple[str, tuple[str, ...]]:
    """Resolve frozen task prompt and editable-file scope; fail closed if missing."""
    task_specs = profile.task_corpus.get("task_specs")
    if isinstance(task_specs, Mapping) and task_id in task_specs:
        spec = task_specs[task_id]
        if isinstance(spec, Mapping):
            prompt = str(spec.get("prompt", "")).strip()
            editable = tuple(
                str(f).strip() for f in (spec.get("editable_files") or ()) if str(f).strip()
            )
            if prompt and editable:
                return prompt, editable
    if override_prompts and task_id in override_prompts and str(override_prompts[task_id]).strip():
        raise ValueError(
            f"MISSING_FROZEN_TASK_SPEC: task {task_id!r} must define prompt and editable_files in profile.task_corpus.task_specs."
        )
    raise ValueError(
        f"MISSING_FROZEN_TASK_SPEC: no frozen prompt/editable_files configured for task {task_id!r}; "
        "generic task-ID fallback prompts are forbidden."
    )


def _default_subprocess_runner(
    cmd: Sequence[str],
    cwd: Path,
    env: Mapping[str, str],
    timeout_seconds: float,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        list(cmd),
        cwd=str(cwd),
        env=dict(env),
        capture_output=True,
        text=True,
        timeout=timeout_seconds,
        shell=False,
        check=False,
    )


DEFAULT_FROZEN_RUNTIME_CONFIG: dict[str, Any] = {
    "map_tokens": 1024,
    "map_refresh": "manual",
    "edit_format": "diff",
    "auto_test": False,
    "auto_lint": False,
    "auto_commits": False,
    "dirty_commits": False,
    "auto_add_file_mentions": False,
    "detect_urls": False,
    "suggest_shell_commands": False,
    "restore_chat_history": False,
    "max_reflections": 3,
    "max_chat_history_tokens": 4096,
    "oracle_max_context_tokens": 4096,
    "grace_max_context_chars": 1800,
    "cache_prompts": False,
    "cache_keepalive_pings": 0,
}

_SAFE_PASSTHROUGH_ENV_KEYS = (
    "PATH",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "TERM",
    "USER",
    "LOGNAME",
    "TMPDIR",
)

_CONTAMINATING_WORKSPACE_DOTFILES = (
    ".aider.conf.yml",
    ".aider.model.settings.yml",
    ".aider.model.metadata.json",
    ".env",
)


def resolve_runtime_config(profile: ExperimentProfile | None) -> dict[str, Any]:
    """Merge frozen default runtime settings with profile.runtime_config."""
    merged = dict(DEFAULT_FROZEN_RUNTIME_CONFIG)
    if profile is not None and isinstance(profile.runtime_config, Mapping):
        for k, v in profile.runtime_config.items():
            if k in merged:
                merged[k] = v
    return merged


def prepare_isolated_config_dir(slot_dir: Path) -> tuple[Path, Path, Path]:
    """Create a clean per-slot HOME with empty read-only config and .env files."""
    iso_home = Path(slot_dir).resolve() / "isolated_home"
    iso_home.mkdir(parents=True, exist_ok=True)
    empty_conf = iso_home / "empty.aider.conf.yml"
    empty_env = iso_home / "empty.env"
    for fp in (empty_conf, empty_env):
        if fp.exists():
            os.chmod(fp, 0o600)
        fp.write_text("", encoding="utf-8")
        os.chmod(fp, 0o444)
    return iso_home, empty_conf, empty_env


def strip_inherited_workspace_dotfiles(workspace_dir: Path) -> list[str]:
    """Remove any inherited Aider config or .env dotfiles from the worker workspace."""
    removed: list[str] = []
    ws = Path(workspace_dir).resolve()
    for name in _CONTAMINATING_WORKSPACE_DOTFILES:
        target = ws / name
        if target.exists() and target.is_file():
            target.unlink()
            removed.append(name)
    return removed


def prepare_model_config_files(
    isolated_home: Path,
    *,
    model_id: str,
    edit_format: str,
    sampling: Mapping[str, Any],
    seed: int,
    context_limit: int,
) -> tuple[Path, Path]:
    """Write read-only Aider model settings YAML and model metadata JSON.

    Applies sampling (temperature, top_p, max_tokens), seed, and context limits
    through Aider's supported ``--model-settings-file`` and ``--model-metadata-file``
    interfaces rather than unconsumed environment variables.
    """
    model_arg = model_id if model_id.startswith("openai/") else f"openai/{model_id}"
    temperature = float(sampling.get("temperature", 0.0))
    top_p = float(sampling.get("top_p", 1.0))
    max_tokens = int(sampling.get("max_tokens", 4096))
    ctx_limit = int(context_limit)
    if max_tokens <= 0 or max_tokens >= ctx_limit:
        raise ValueError("INVALID_COMPLETION_RESERVATION")

    ms_path = Path(isolated_home).resolve() / "model_settings.yml"
    mm_path = Path(isolated_home).resolve() / "model_metadata.json"

    for fp in (ms_path, mm_path):
        if fp.exists():
            os.chmod(fp, 0o600)

    ms_yaml = (
        f"- name: {model_arg}\n"
        f"  edit_format: {edit_format}\n"
        f"  use_temperature: {temperature}\n"
        f"  extra_params:\n"
        f"    temperature: {temperature}\n"
        f"    top_p: {top_p}\n"
        f"    seed: {int(seed)}\n"
        f"    max_tokens: {max_tokens}\n"
    )
    ms_path.write_text(ms_yaml, encoding="utf-8")

    mm_json = (
        json.dumps(
            {
                model_arg: {
                    "max_input_tokens": ctx_limit - max_tokens,
                    "max_output_tokens": max_tokens,
                    "litellm_provider": "openai",
                    "mode": "chat",
                }
            },
            indent=2,
            sort_keys=True,
        )
        + "\n"
    )
    mm_path.write_text(mm_json, encoding="utf-8")

    os.chmod(ms_path, 0o444)
    os.chmod(mm_path, 0o444)
    return ms_path, mm_path


def build_sanitized_worker_env(
    *,
    config: LocalQwenWorkerConfig,
    profile: ExperimentProfile,
    isolated_home: Path,
    base_env: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Build a contamination-free environment for the worker subprocess.

    Drops all host AIDER_*, OPENAI_*, ANTHROPIC_*, GEMINI_*, ORACLE_*, GRACE_*,
    LITELLM_*, proxy, and XDG/HOME config variables so inherited shell settings
    and ~/.aider.conf.yml cannot contaminate experimental arms.
    Enables Aider's existing ``AIDER_TRIAL_USAGE=1`` per-message usage telemetry.
    """
    src = os.environ if base_env is None else base_env
    env: dict[str, str] = {}
    for key in _SAFE_PASSTHROUGH_ENV_KEYS:
        if key in src:
            env[key] = str(src[key])
    iso_str = str(Path(isolated_home).resolve())
    env["HOME"] = iso_str
    env["XDG_CONFIG_HOME"] = iso_str
    env["PYTHONPATH"] = str(config.effective_runner_root)
    env["OPENAI_API_KEY"] = "local-qwen-placeholder"
    env["OPENAI_API_BASE"] = config.endpoint_base_url
    env["AIDER_TRIAL_USAGE"] = "1"
    return env


def build_aider_command(
    *,
    config: LocalQwenWorkerConfig,
    arm: ArmConfig,
    task_prompt: str,
    editable_files: Sequence[str] = (),
    grace_store_path: Path | None = None,
    seatbelt_path: Path | None = None,
    runtime_config: Mapping[str, Any] | None = None,
    empty_config_path: Path | None = None,
    empty_env_path: Path | None = None,
    model_settings_path: Path | None = None,
    model_metadata_path: Path | None = None,
) -> list[str]:
    """Build the exact argument-array command running the pinned integrated DAEDAL runtime."""
    rcfg = dict(DEFAULT_FROZEN_RUNTIME_CONFIG)
    if runtime_config:
        for k, v in runtime_config.items():
            if k in rcfg:
                rcfg[k] = v

    model_arg = (
        config.model_id
        if config.model_id.startswith("openai/")
        else f"openai/{config.model_id}"
    )
    runner_root = str(config.effective_runner_root)
    launcher_code = (
        f"import sys; sys.path.insert(0, {runner_root!r}); "
        "from aider.main import main; raise SystemExit(main(sys.argv[1:]))"
    )

    cmd: list[str] = []
    if config.use_seatbelt:
        if seatbelt_path is None:
            raise RuntimeError(
                "SEATBELT_PROFILE_MISSING: use_seatbelt=True requires a generated Seatbelt profile."
            )
        if not shutil.which("sandbox-exec"):
            raise RuntimeError(
                "SEATBELT_UNAVAILABLE: sandbox-exec is required by isolation_policy but not found on PATH."
            )
        cmd.extend(["sandbox-exec", "-f", str(seatbelt_path)])

    cmd.extend(
        [
            config.python_executable,
            "-c",
            launcher_code,
            "--model",
            model_arg,
            "--openai-api-base",
            config.endpoint_base_url,
            "--yes-always",
            "--no-stream",
            "--no-pretty",
            "--no-check-update",
            "--no-show-model-warnings",
        ]
    )

    # Config, .env, and supported model settings/metadata files
    if empty_config_path is not None:
        cmd.extend(["--config", str(empty_config_path)])
    if empty_env_path is not None:
        cmd.extend(["--env-file", str(empty_env_path)])
    if model_settings_path is not None:
        cmd.extend(["--model-settings-file", str(model_settings_path)])
    if model_metadata_path is not None:
        cmd.extend(["--model-metadata-file", str(model_metadata_path)])

    # Frozen identical runtime controls across all arms
    cmd.extend(["--edit-format", str(rcfg["edit_format"])])
    cmd.extend(["--map-tokens", str(int(rcfg["map_tokens"]))])
    cmd.extend(["--map-refresh", str(rcfg["map_refresh"])])
    cmd.append("--auto-commits" if rcfg["auto_commits"] else "--no-auto-commits")
    cmd.append("--dirty-commits" if rcfg["dirty_commits"] else "--no-dirty-commits")
    cmd.append("--auto-test" if rcfg["auto_test"] else "--no-auto-test")
    cmd.append("--auto-lint" if rcfg["auto_lint"] else "--no-auto-lint")
    cmd.append(
        "--auto-add-file-mentions"
        if rcfg["auto_add_file_mentions"]
        else "--no-auto-add-file-mentions"
    )
    cmd.append("--detect-urls" if rcfg["detect_urls"] else "--no-detect-urls")
    cmd.append(
        "--suggest-shell-commands"
        if rcfg["suggest_shell_commands"]
        else "--no-suggest-shell-commands"
    )
    cmd.append(
        "--restore-chat-history"
        if rcfg["restore_chat_history"]
        else "--no-restore-chat-history"
    )
    cmd.extend(["--max-chat-history-tokens", str(int(rcfg["max_chat_history_tokens"]))])
    cmd.extend(["--oracle-max-context-tokens", str(int(rcfg["oracle_max_context_tokens"]))])
    cmd.extend(["--grace-max-context-chars", str(int(rcfg["grace_max_context_chars"]))])
    cmd.append("--cache-prompts" if rcfg["cache_prompts"] else "--no-cache-prompts")
    cmd.extend(["--cache-keepalive-pings", str(int(rcfg["cache_keepalive_pings"]))])

    # Experimental treatment factors (Oracle & GRACE)
    if arm.oracle:
        cmd.extend(["--oracle", "--oracle-base-url", config.oracle_base_url])
    else:
        cmd.append("--no-oracle")

    if arm.grace:
        mode = arm.grace_mode if arm.grace_mode in ("early", "event") else "early"
        cmd.extend(["--grace", "--grace-mode", mode])
        if config.grace_cli_path:
            cmd.extend(["--grace-cli", config.grace_cli_path])
        if grace_store_path is not None:
            cmd.extend(["--grace-store", str(grace_store_path)])
    else:
        cmd.append("--no-grace")

    # Explicit toggles for all other experimental DAEDAL components
    # (disabled in Track A; preserved for Track G calibration)
    cmd.append("--facts" if arm.legacy_facts else "--no-facts")
    if arm.local_callers:
        cmd.append("--local-callers")
        backend = arm.local_callers_backend if arm.local_callers_backend in ("builtin", "cymbal") else "builtin"
        cmd.extend(["--local-callers-backend", backend])
    else:
        cmd.append("--no-local-callers")
    caller_mode = arm.local_callers_mode if arm.local_callers_mode in ("passive", "contract") else "passive"
    cmd.extend(["--local-callers-mode", caller_mode])
    cmd.append(
        "--local-callers-read-range"
        if arm.read_range
        else "--no-local-callers-read-range"
    )
    cmd.append(
        "--local-callers-audit"
        if arm.caller_audit
        else "--no-local-callers-audit"
    )
    cmd.append("--tdd" if arm.tdd else "--no-tdd")

    for rel in editable_files:
        cmd.extend(["--file", str(rel)])

    cmd.extend(["--message", task_prompt])
    return cmd


def extract_aider_argv(cmd: Sequence[str]) -> list[str]:
    """Extract the argument vector passed to ``aider.main.main(sys.argv[1:])``."""
    items = list(cmd)
    for idx, token in enumerate(items):
        if token == "-c" and idx + 1 < len(items):
            return items[idx + 2 :]
    raise ValueError("Cannot extract aider argv from command without '-c <launcher>'")


def verify_effective_runtime_config(
    *,
    cmd: Sequence[str],
    env: Mapping[str, str],
    workspace_dir: Path,
    arm: ArmConfig,
    profile: ExperimentProfile,
    grace_store_path: Path | None = None,
) -> dict[str, Any]:
    """Parse ``aider.args.get_parser`` under the exact sanitized worker env & cwd.

    Verifies the TRUE effective runtime configuration that DAEDAL will execute —
    not merely the declared profile or generated command — and fails closed if any
    experimental component or frozen runtime setting diverges.
    """
    from aider.args import get_parser

    aider_argv = extract_aider_argv(cmd)
    rcfg = resolve_runtime_config(profile)

    # Parse under the exact sanitized worker environment and workspace cwd.
    saved_env = dict(os.environ)
    saved_cwd = os.getcwd()
    try:
        os.environ.clear()
        os.environ.update({k: str(v) for k, v in env.items()})
        os.chdir(str(workspace_dir))
        parser = get_parser([], str(workspace_dir))
        parsed = parser.parse_args(aider_argv)
    finally:
        os.chdir(saved_cwd)
        os.environ.clear()
        os.environ.update(saved_env)

    # Effective max_reflections mirrors BaseCoder (3 default, 4 for caller contract/audit, 8 for tdd).
    effective_max_reflections = 3
    if parsed.local_callers and (parsed.local_callers_audit or parsed.local_callers_mode == "contract"):
        effective_max_reflections = max(effective_max_reflections, 4)
    if parsed.tdd:
        effective_max_reflections = max(effective_max_reflections, 8)

    effective = {
        "oracle": bool(parsed.oracle),
        "grace": bool(parsed.grace),
        "grace_mode": str(parsed.grace_mode),
        "grace_store": str(parsed.grace_store) if parsed.grace_store else None,
        "facts": bool(parsed.facts),
        "local_callers": bool(parsed.local_callers),
        "local_callers_backend": str(parsed.local_callers_backend),
        "local_callers_mode": str(parsed.local_callers_mode),
        "local_callers_read_range": bool(parsed.local_callers_read_range),
        "local_callers_audit": bool(parsed.local_callers_audit),
        "tdd": bool(parsed.tdd),
        "map_tokens": parsed.map_tokens,
        "map_refresh": str(parsed.map_refresh),
        "edit_format": str(parsed.edit_format),
        "auto_test": bool(parsed.auto_test),
        "auto_lint": bool(parsed.auto_lint),
        "auto_commits": bool(parsed.auto_commits),
        "dirty_commits": bool(parsed.dirty_commits),
        "auto_add_file_mentions": bool(parsed.auto_add_file_mentions),
        "detect_urls": bool(parsed.detect_urls),
        "suggest_shell_commands": bool(parsed.suggest_shell_commands),
        "restore_chat_history": bool(parsed.restore_chat_history),
        "max_reflections": effective_max_reflections,
        "max_chat_history_tokens": parsed.max_chat_history_tokens,
        "oracle_max_context_tokens": parsed.oracle_max_context_tokens,
        "grace_max_context_chars": parsed.grace_max_context_chars,
        "cache_prompts": bool(parsed.cache_prompts),
        "cache_keepalive_pings": int(parsed.cache_keepalive_pings),
        "env_home": str(env.get("HOME", "")),
        "env_xdg_config_home": str(env.get("XDG_CONFIG_HOME", "")),
        "leaked_aider_env_keys": sorted(
            k for k in env if k.startswith("AIDER_") and not k.startswith("AIDER_TRIAL_")
        ),
    }

    mismatches: list[str] = []
    if effective["leaked_aider_env_keys"]:
        mismatches.append(f"leaked_aider_env_keys={effective['leaked_aider_env_keys']}")

    expected_arm = {
        "oracle": bool(arm.oracle),
        "grace": bool(arm.grace),
        "facts": bool(arm.legacy_facts),
        "local_callers": bool(arm.local_callers),
        "local_callers_mode": str(arm.local_callers_mode),
        "local_callers_read_range": bool(arm.read_range),
        "local_callers_audit": bool(arm.caller_audit),
        "tdd": bool(arm.tdd),
    }
    for k, exp in expected_arm.items():
        if effective[k] != exp:
            mismatches.append(f"arm.{k}: expected {exp!r}, got {effective[k]!r}")

    if arm.grace and grace_store_path is not None and effective["grace_store"] != str(grace_store_path):
        mismatches.append(
            f"grace_store: expected {str(grace_store_path)!r}, got {effective['grace_store']!r}"
        )
    if not arm.grace and effective["grace_store"] is not None:
        mismatches.append(f"grace_store must be None when grace=False, got {effective['grace_store']!r}")

    if profile.track == "A":
        for forbidden in ("facts", "local_callers", "local_callers_read_range", "local_callers_audit", "tdd"):
            if effective[forbidden]:
                mismatches.append(f"Track A forbids {forbidden}=True")
        if effective["local_callers_mode"] != "passive":
            mismatches.append(f"Track A forbids local_callers_mode={effective['local_callers_mode']!r}")

    for k, exp in rcfg.items():
        if effective.get(k) != exp:
            mismatches.append(f"runtime_config.{k}: expected {exp!r}, got {effective.get(k)!r}")

    # Verify effective completion parameters via aider.models registration when files are configured.
    effective_completion_params: dict[str, Any] = {}
    ms_file = getattr(parsed, "model_settings_file", None)
    mm_file = getattr(parsed, "model_metadata_file", None)
    if ms_file and Path(ms_file).is_file() and mm_file and Path(mm_file).is_file():
        from aider import models as aider_models

        aider_models.register_models([str(ms_file)])
        aider_models.register_litellm_models([str(mm_file)])
        resolved_model = aider_models.Model(parsed.model)
        extra_params = dict(getattr(resolved_model, "extra_params", None) or {})
        effective_completion_params = {
            "model_name": resolved_model.name,
            "use_temperature": resolved_model.use_temperature,
            "extra_params": extra_params,
            "max_input_tokens": resolved_model.info.get("max_input_tokens"),
            "max_output_tokens": resolved_model.info.get("max_output_tokens"),
        }
        exp_temp = float(profile.sampling.get("temperature", 0.0))
        exp_top_p = float(profile.sampling.get("top_p", 1.0))
        exp_max_tokens = int(profile.sampling.get("max_tokens", 4096))
        exp_seed = int(profile.seed)
        if extra_params.get("temperature") != exp_temp:
            mismatches.append(f"completion.temperature: expected {exp_temp!r}, got {extra_params.get('temperature')!r}")
        if extra_params.get("top_p") != exp_top_p:
            mismatches.append(f"completion.top_p: expected {exp_top_p!r}, got {extra_params.get('top_p')!r}")
        if extra_params.get("seed") != exp_seed:
            mismatches.append(f"completion.seed: expected {exp_seed!r}, got {extra_params.get('seed')!r}")
        if extra_params.get("max_tokens") != exp_max_tokens:
            mismatches.append(f"completion.max_tokens: expected {exp_max_tokens!r}, got {extra_params.get('max_tokens')!r}")
        if resolved_model.use_temperature != exp_temp:
            mismatches.append(f"completion.use_temperature: expected {exp_temp!r}, got {resolved_model.use_temperature!r}")
        if resolved_model.info.get("max_output_tokens") != exp_max_tokens:
            mismatches.append(
                f"completion.max_output_tokens: expected {exp_max_tokens!r}, got {resolved_model.info.get('max_output_tokens')!r}"
            )
        expected_input = 32768 - exp_max_tokens
        if resolved_model.info.get("max_input_tokens") != expected_input:
            mismatches.append(f"completion.max_input_tokens: expected {expected_input}")

    if mismatches:
        raise ValueError(
            "EFFECTIVE_RUNTIME_CONFIG_MISMATCH: " + "; ".join(mismatches)
        )

    effective["effective_completion_params"] = effective_completion_params
    digest = hashlib.sha256(
        json.dumps(effective, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return {
        "verified": True,
        "config_digest": f"sha256:{digest}",
        "effective_config": effective,
    }


_TRIAL_USAGE_LINE_RE = re.compile(
    r"Trial usage:\s*(editor|audit)\s+prompt=(\d+|None)\s+completion=(\d+|None)\s+total=(\d+|None)",
    re.IGNORECASE,
)
_TOKENS_CACHE_WRITE_RE = re.compile(r"([0-9]+(?:\.[0-9]+)?[kKmM]?)\s+cache\s+write", re.IGNORECASE)
_TOKENS_CACHE_HIT_RE = re.compile(r"([0-9]+(?:\.[0-9]+)?[kKmM]?)\s+cache\s+hit", re.IGNORECASE)


def _parse_human_token_count(raw: str) -> int:
    s = raw.strip().replace(",", "")
    if s.lower().endswith("k"):
        return int(round(float(s[:-1]) * 1000))
    if s.lower().endswith("m"):
        return int(round(float(s[:-1]) * 1_000_000))
    return int(round(float(s)))


def parse_trial_usage_and_delivery(stdout: str, stderr: str) -> dict[str, Any]:
    """Aggregate exact per-message ``AIDER_TRIAL_USAGE=1`` telemetry without double-counting.

    Aider resets ``message_tokens_sent`` / ``message_tokens_received`` immediately after
    ``show_usage_report()``, so each ``Trial usage: editor ...`` and ``Trial usage: audit ...``
    line represents one disjoint message or repair/audit call. Never uses the first or last
    human-readable ``Tokens:`` line as session usage.
    """
    combined = f"{stdout}\n{stderr}"
    grace_delivered = "GRACE: attached " in combined
    oracle_delivered = (
        "Oracle: required foundations loaded" in combined
        or "<oracle_evidence>" in combined
        or "Oracle: continuing after intercepting" in combined
    )

    per_message: list[dict[str, Any]] = []
    editor_calls = 0
    audit_calls = 0
    total_prompt = 0
    total_completion = 0
    saw_numeric_prompt = False
    saw_numeric_completion = False
    saw_none_usage = False

    for match in _TRIAL_USAGE_LINE_RE.finditer(combined):
        role = match.group(1).lower()
        p_raw, c_raw, t_raw = match.group(2), match.group(3), match.group(4)
        p_val = None if p_raw == "None" else int(p_raw)
        c_val = None if c_raw == "None" else int(c_raw)
        t_val = None if t_raw == "None" else int(t_raw)
        if role == "editor":
            editor_calls += 1
        else:
            audit_calls += 1
        if p_val is None or c_val is None:
            saw_none_usage = True
        else:
            total_prompt += p_val
            total_completion += c_val
            saw_numeric_prompt = True
            saw_numeric_completion = True
        per_message.append(
            {
                "role": role,
                "prompt_tokens": p_val if p_val is not None else UNKNOWN,
                "completion_tokens": c_val if c_val is not None else UNKNOWN,
                "total_tokens": t_val if t_val is not None else UNKNOWN,
            }
        )

    if saw_numeric_prompt and saw_numeric_completion and not saw_none_usage:
        input_tokens: int | str = total_prompt
        output_tokens: int | str = total_completion
        total_tokens: int | str = total_prompt + total_completion
        usage_source = "server_reported_exact"
    elif saw_numeric_prompt and saw_numeric_completion and saw_none_usage:
        # Partial telemetry: some calls lacked server-reported usage -> do not claim exact session total.
        input_tokens = UNKNOWN
        output_tokens = UNKNOWN
        total_tokens = UNKNOWN
        usage_source = "partial_unknown"
    else:
        input_tokens = UNKNOWN
        output_tokens = UNKNOWN
        total_tokens = UNKNOWN
        usage_source = UNKNOWN

    # Cache fields from Aider's Tokens: lines (explicitly labeled as human-summary estimate when present).
    cache_writes = [_parse_human_token_count(m.group(1)) for m in _TOKENS_CACHE_WRITE_RE.finditer(combined)]
    cache_hits = [_parse_human_token_count(m.group(1)) for m in _TOKENS_CACHE_HIT_RE.finditer(combined)]
    cache_write_tokens: int | str = sum(cache_writes) if cache_writes else UNKNOWN
    cache_hit_tokens: int | str = sum(cache_hits) if cache_hits else UNKNOWN
    cache_usage_source = "human_summary_estimate" if (cache_writes or cache_hits) else UNKNOWN

    return {
        "grace_delivery_verified": grace_delivered,
        "oracle_delivery_verified": oracle_delivered,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "total_tokens": total_tokens,
        "thinking_tokens": UNKNOWN,
        "usage_source": usage_source,
        "editor_message_count": editor_calls,
        "audit_call_count": audit_calls,
        "per_message_usage": per_message,
        "cache_write_tokens": cache_write_tokens,
        "cache_hit_tokens": cache_hit_tokens,
        "cache_usage_source": cache_usage_source,
    }


_parse_delivery_and_usage = parse_trial_usage_and_delivery


def _capture_git_diff(workspace_dir: Path) -> str:
    proc = subprocess.run(
        ["git", "diff", "HEAD"],
        cwd=str(workspace_dir),
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.stdout if proc.returncode == 0 else ""


class LocalQwenWorkerAdapter:
    """Isolated single-slot worker adapter for local Qwen trials (concurrency=1)."""

    def __init__(
        self,
        config: LocalQwenWorkerConfig,
        *,
        task_prompts: Mapping[str, str] | None = None,
        subprocess_runner: SubprocessRunner | None = None,
        evaluator: SlotEvaluator | None = None,
    ) -> None:
        self.config = config
        self.task_prompts = dict(task_prompts or {})
        self.subprocess_runner: SubprocessRunner = (
            subprocess_runner or _default_subprocess_runner
        )
        self.evaluator = evaluator

    def __call__(
        self, slot: SlotRecord, profile: ExperimentProfile
    ) -> dict[str, Any]:
        arm = next((a for a in profile.arms if a.arm_id == slot.arm_id), None)
        if arm is None:
            raise ValueError(f"Unknown arm_id {slot.arm_id!r} for profile {profile.experiment_id}")

        task_prompt, editable_files = resolve_frozen_task_spec(
            profile, slot.task_id, self.task_prompts
        )

        slot_dir = Path(self.config.workspace_base_dir) / slot.slot_id
        workspace_dir = slot_dir / "workspace"
        seatbelt_path = slot_dir / "isolation.sb"
        slot_dir.mkdir(parents=True, exist_ok=True)

        base_rev = profile.worker_task_snapshot_rev or profile.daedal_revision or "HEAD"
        snapshot_info = build_scrubbed_snapshot(
            self.config.source_repo_root,
            base_rev,
            workspace_dir,
        )

        strip_inherited_workspace_dotfiles(workspace_dir)
        isolated_home, empty_conf, empty_env = prepare_isolated_config_dir(slot_dir)

        # Provision isolated read-only GRACE bank ONLY for GRACE / GOD arms.
        grace_store_path: Path | None = None
        readonly_allowed: list[Path] = [self.config.effective_runner_root, isolated_home]
        if arm.grace:
            bank_dir = slot_dir / "grace_bank"
            configured_bank_src = str(
                profile.task_corpus.get("grace_bank_source_dir", "")
            ).strip()
            if configured_bank_src:
                bank_source_root = Path(configured_bank_src)
                if not bank_source_root.is_absolute():
                    bank_source_root = self.config.effective_runner_root / bank_source_root
            else:
                bank_source_root = self.config.effective_runner_root
            grace_store_path = provision_readonly_grace_bank(
                source_repo_root=bank_source_root,
                dest_bank_dir=bank_dir,
                expected_bank_digest=profile.grace_bank_digest,
            )
            # Symlink read-only bank into workspace/memory (ignored by git) so GRACE v0.2.0
            # verifies canonical source hashes cleanly on the scrubbed snapshot without
            # modifying canonical engineering memory or polluting candidate_digest.
            ws_memory_link = workspace_dir / "memory"
            if ws_memory_link.is_symlink() or ws_memory_link.exists():
                if ws_memory_link.is_symlink() or ws_memory_link.is_file():
                    ws_memory_link.unlink()
                else:
                    shutil.rmtree(ws_memory_link)
            os.symlink(bank_dir / "memory", ws_memory_link)
            exclude_file = workspace_dir / ".git" / "info" / "exclude"
            if exclude_file.is_file():
                existing_excl = exclude_file.read_text(encoding="utf-8")
                if "memory/" not in existing_excl:
                    exclude_file.write_text(
                        existing_excl.rstrip("\n") + "\nmemory\nmemory/\n",
                        encoding="utf-8",
                    )
            readonly_allowed.append(bank_dir)

        qwen_port = urlparse(self.config.endpoint_base_url).port or 1234
        oracle_port = urlparse(self.config.oracle_base_url).port or 8742
        timeout = float(
            profile.resource_budget.get(
                "max_wall_seconds_per_slot", self.config.timeout_seconds
            )
        )

        capture_proxy: LocalHttpCaptureProxy | None = None
        effective_endpoint = self.config.endpoint_base_url
        if self.config.capture_http_requests:
            capture_proxy = LocalHttpCaptureProxy(
                self.config.endpoint_base_url,
                timeout_seconds=timeout,
                max_generation_calls=int(
                    profile.resource_budget.get("max_model_calls_per_slot", 8)
                ),
                request_token_counter=self.config.request_token_counter
                or count_loaded_qwen_request_tokens,
                max_input_tokens=self.config.context_limit
                - int(profile.sampling.get("max_tokens", 4096)),
                reserved_completion_tokens=int(profile.sampling.get("max_tokens", 4096)),
            ).start()
            effective_endpoint = capture_proxy.base_url

        allowed_ports = ([] if capture_proxy is not None else [qwen_port]) + (
            [oracle_port] if arm.oracle else []
        )
        if capture_proxy is not None and capture_proxy.port not in allowed_ports:
            allowed_ports.append(capture_proxy.port)

        writable_files: list[Path] = []
        if grace_store_path is not None:
            writable_files.append(grace_store_path.parent / "store.jsonl.lock")

        seatbelt_text = generate_seatbelt_profile(
            workspace_dir,
            main_repo_root=self.config.source_repo_root,
            readonly_allowed_paths=readonly_allowed,
            writable_allowed_files=writable_files,
            allow_localhost_ports=allowed_ports,
        )
        # Final denials must follow the broad runtime read allowance.
        private_paths = [
            Path(self.config.effective_runner_root) / "scripts/local_context_trial",
            Path(self.config.effective_runner_root) / "tests",
            Path(self.config.effective_runner_root) / "scripts/god_trials/__pycache__",
            Path(self.config.effective_runner_root)
            / "scripts/god_trials/evaluators_track_a_smoke.py",
            *[Path(p) for p in self.config.private_evaluator_dirs],
        ]
        runner_root = Path(self.config.effective_runner_root)
        private_paths.extend(runner_root / name for name in ("docs", "memory", "trial-results", ".git"))
        common_git = subprocess.check_output(
            ["git", "rev-parse", "--git-common-dir"], cwd=runner_root, text=True
        ).strip()
        private_paths.append((runner_root / common_git).resolve())
        canonical_root = (runner_root / common_git).resolve().parent
        private_paths.extend(canonical_root / name for name in (
            "scripts/local_context_trial", "tests", "docs", "memory", "trial-results"
        ))
        worktrees = subprocess.check_output(
            ["git", "worktree", "list", "--porcelain"], cwd=runner_root, text=True
        )
        private_paths.extend(
            Path(line.removeprefix("worktree "))
            for line in worktrees.splitlines() if line.startswith("worktree ")
            and Path(line.removeprefix("worktree ")).resolve() not in (runner_root.resolve(), canonical_root)
        )
        private_paths.extend(
            p for p in Path(self.config.workspace_base_dir).iterdir()
            if p.resolve() != slot_dir.resolve()
        )
        for private_path in private_paths:
            escaped = str(private_path.resolve()).replace('"', '\\"')
            seatbelt_text += f'\n(deny file-read* file-write* (subpath "{escaped}"))\n'
        for ancestor in workspace_dir.resolve().parents:
            escaped = str(ancestor).replace('"', '\\"')
            seatbelt_text += f'\n(allow file-read-metadata (literal "{escaped}"))\n'
        # These are the only active-slot data paths reopened after ancestor denials.
        for active_path in (workspace_dir, isolated_home):
            escaped = str(active_path.resolve()).replace('"', '\\"')
            seatbelt_text += f'\n(allow file-read* file-write* (subpath "{escaped}"))\n'
        seatbelt_path.write_text(seatbelt_text, encoding="utf-8")

        effective_worker_cfg = (
            LocalQwenWorkerConfig(
                endpoint_base_url=effective_endpoint,
                model_id=self.config.model_id,
                source_repo_root=self.config.source_repo_root,
                workspace_base_dir=self.config.workspace_base_dir,
                runner_repo_root=self.config.runner_repo_root,
                timeout_seconds=self.config.timeout_seconds,
                concurrency=self.config.concurrency,
                grace_cli_path=self.config.grace_cli_path,
                oracle_base_url=self.config.oracle_base_url,
                python_executable=self.config.python_executable,
                cloud_fallback_allowed=self.config.cloud_fallback_allowed,
                use_seatbelt=self.config.use_seatbelt,
                context_limit=self.config.context_limit,
                capture_http_requests=self.config.capture_http_requests,
            )
            if capture_proxy is not None
            else self.config
        )

        rcfg = resolve_runtime_config(profile)
        model_settings_path, model_metadata_path = prepare_model_config_files(
            isolated_home,
            model_id=effective_worker_cfg.model_id,
            edit_format=str(rcfg["edit_format"]),
            sampling=profile.sampling,
            seed=profile.seed,
            context_limit=effective_worker_cfg.context_limit,
        )
        cmd = build_aider_command(
            config=effective_worker_cfg,
            arm=arm,
            task_prompt=task_prompt,
            editable_files=editable_files,
            grace_store_path=grace_store_path,
            seatbelt_path=seatbelt_path,
            runtime_config=rcfg,
            empty_config_path=empty_conf,
            empty_env_path=empty_env,
            model_settings_path=model_settings_path,
            model_metadata_path=model_metadata_path,
        )

        env = build_sanitized_worker_env(
            config=effective_worker_cfg,
            profile=profile,
            isolated_home=isolated_home,
        )

        try:
            # Verify the TRUE effective runtime configuration via aider.args parser
            # and aider.models registration under the sanitized env & workspace BEFORE dispatch.
            effective_cfg_receipt = verify_effective_runtime_config(
                cmd=cmd,
                env=env,
                workspace_dir=workspace_dir,
                arm=arm,
                profile=profile,
                grace_store_path=grace_store_path,
            )
            (slot_dir / "effective_runtime_config.json").write_text(
                json.dumps(effective_cfg_receipt, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )

            t0 = time.monotonic()
            infra_error: str | None = None
            try:
                completed = self.subprocess_runner(cmd, workspace_dir, env, timeout)
            except subprocess.TimeoutExpired as exc:
                worker_wall = max(0.0, time.monotonic() - t0)
                out_s = exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
                err_s = exc.stderr.decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
                completed = subprocess.CompletedProcess(list(cmd), 124, stdout=out_s, stderr=err_s)
                infra_error = f"WORKER_TIMEOUT: exceeded {timeout}s"
            except Exception as exc:
                worker_wall = max(0.0, time.monotonic() - t0)
                completed = subprocess.CompletedProcess(list(cmd), 1, stdout="", stderr=str(exc))
                infra_error = f"WORKER_SUBPROCESS_ERROR: {exc}"
            else:
                worker_wall = max(0.0, time.monotonic() - t0)
                if completed.returncode != 0:
                    infra_error = f"WORKER_NONZERO_EXIT: returncode={completed.returncode}"
        finally:
            captured_requests = (
                capture_proxy.captured_requests if capture_proxy is not None else []
            )
            if capture_proxy is not None:
                (slot_dir / "proxy_safeguards.json").write_text(
                    json.dumps(
                        {
                            "max_generation_calls": capture_proxy.max_generation_calls,
                            "max_input_tokens": capture_proxy.max_input_tokens,
                            "reserved_completion_tokens": capture_proxy.reserved_completion_tokens,
                            "forwarded_generation_calls": capture_proxy.generation_calls_started,
                            "blocked_generation_calls": capture_proxy.generation_calls_blocked,
                            "context_checks": capture_proxy.context_checks,
                        },
                        indent=2,
                    )
                    + "\n"
                )
                capture_proxy.stop()

        # Persist captured HTTP requests and verify actual model-bound treatment delivery.
        write_captured_requests_jsonl(slot_dir / "captured_http_requests.jsonl", captured_requests)
        task_spec_map = profile.task_corpus.get("task_specs") or {}
        task_spec = task_spec_map.get(slot.task_id) if isinstance(task_spec_map, Mapping) else {}
        expected_evidence = (
            task_spec.get("expected_treatment_evidence")
            if isinstance(task_spec, Mapping)
            else None
        )
        treatment_verification = verify_captured_http_requests(
            captured_requests,
            arm=arm,
            expected_evidence=expected_evidence,
        )
        (slot_dir / "treatment_delivery_verification.json").write_text(
            json.dumps(treatment_verification, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )

        # Preserve full worker artifacts on disk.
        (slot_dir / "worker_stdout.txt").write_text(completed.stdout or "", encoding="utf-8")
        (slot_dir / "worker_stderr.txt").write_text(completed.stderr or "", encoding="utf-8")
        patch_text = _capture_git_diff(workspace_dir)
        (slot_dir / "candidate.patch").write_text(patch_text, encoding="utf-8")

        delivery_info = parse_trial_usage_and_delivery(completed.stdout or "", completed.stderr or "")
        server_http_usage = treatment_verification["server_http_usage"]
        # Keep aggregate server usage UNKNOWN when HTTP capture is active and server HTTP
        # usage is missing; preserve Aider telemetry / estimates separately.
        if server_http_usage["server_usage_source"] == "server_http_exact":
            reported_input_tokens = server_http_usage["input_tokens"]
            reported_output_tokens = server_http_usage["output_tokens"]
        elif self.config.capture_http_requests and treatment_verification["captured_request_count"] > 0:
            reported_input_tokens = UNKNOWN
            reported_output_tokens = UNKNOWN
        else:
            reported_input_tokens = delivery_info["input_tokens"]
            reported_output_tokens = delivery_info["output_tokens"]

        infra_verdict = "PASS" if infra_error is None else "FAIL"
        treatment_verdict = str(treatment_verification["treatment_delivery"])

        (slot_dir / "delivery_receipts.json").write_text(
            json.dumps(
                {
                    "slot_id": slot.slot_id,
                    "arm_id": arm.arm_id,
                    "oracle_enabled": arm.oracle,
                    "grace_enabled": arm.grace,
                    "grace_store_provisioned": str(grace_store_path) if grace_store_path else None,
                    "allowed_localhost_ports": allowed_ports,
                    "sampling": profile.sampling,
                    "seed": profile.seed,
                    "resource_budget": profile.resource_budget,
                    "effective_runtime_config_digest": effective_cfg_receipt["config_digest"],
                    "infrastructure_correctness": infra_verdict,
                    "treatment_delivery": treatment_verdict,
                    "treatment_delivery_violations": treatment_verification["violations"],
                    "captured_request_count": treatment_verification["captured_request_count"],
                    "captured_request_hashes": treatment_verification["request_hashes"],
                    "server_http_usage": server_http_usage,
                    "aider_trial_usage": delivery_info,
                    "infra_failure": infra_error is not None,
                    "infra_error": infra_error,
                    "smoke_interpretation_guard": SMOKE_INTERPRETATION_GUARD,
                    **delivery_info,
                },
                indent=2,
                sort_keys=True,
            )
            + "\n",
            encoding="utf-8",
        )

        candidate_digest = compute_candidate_digest(workspace_dir)
        evaluator_id = str(profile.evaluator.get("evaluator_id", "unknown-evaluator"))
        evaluator_version = str(profile.evaluator.get("version", "1.0"))

        if infra_error is not None:
            failed_metrics = SlotMetrics(
                slot_id=slot.slot_id,
                task_id=slot.task_id,
                arm_id=slot.arm_id,
                correctness=CorrectnessMetrics(
                    accepted_at_1=False,
                    accepted_within_budget=False,
                    final_acceptance=False,
                ),
                knowledge_pipeline=KnowledgePipelineMetrics(
                    knowledge_available=bool(arm.grace or arm.oracle),
                    observed_utilization=bool(
                        delivery_info["grace_delivery_verified"]
                        or delivery_info["oracle_delivery_verified"]
                    ),
                ),
                resource_efficiency=ResourceEfficiencyMetrics(
                    input_tokens=delivery_info["input_tokens"],
                    output_tokens=delivery_info["output_tokens"],
                    thinking_tokens=delivery_info["thinking_tokens"],
                    wall_seconds=worker_wall,
                    verification_overhead_seconds=0.0,
                    rendered_input_tokens=UNKNOWN,
                    local_gpu_seconds=UNKNOWN,
                    local_energy_joules=UNKNOWN,
                    billed_cost_usd=UNKNOWN,
                    tariff_estimate_usd=UNKNOWN,
                ),
            )
            return {
                "state": "FAILED",
                "infra_failure": True,
                "infra_error": infra_error,
                "verdicts": {
                    "infrastructure_correctness": infra_verdict,
                    "treatment_delivery": treatment_verdict,
                    "patch_acceptance": "NOT_EVALUATED",
                },
                "treatment_delivery_verification": treatment_verification,
                "smoke_interpretation_guard": SMOKE_INTERPRETATION_GUARD,
                "metrics": failed_metrics.to_dict(),
                "candidate_digest": candidate_digest,
                "workspace_dir": str(workspace_dir),
                "delivery_receipts": delivery_info,
                "grace_store_path": str(grace_store_path) if grace_store_path else None,
                "seatbelt_path": str(seatbelt_path),
                "command": cmd,
                "notes": f"infra_failure: {infra_error}",
            }

        t_eval0 = time.monotonic()
        if self.evaluator is not None:
            outcome = self.evaluator(slot, workspace_dir, profile)
        else:
            outcome = EvaluationOutcome(
                task_id=slot.task_id,
                accepted=False,
                failed_checks=("no_evaluator_configured",),
                notes="No independent evaluator provided to LocalQwenWorkerAdapter.",
            )
        eval_wall = max(0.0, time.monotonic() - t_eval0)

        snap_sha = str(
            getattr(snapshot_info, "snapshot_commit", "")
            or getattr(snapshot_info, "commit_sha", "")
            or (snapshot_info.get("snapshot_commit_sha", "") if isinstance(snapshot_info, Mapping) else "")
        )
        receipt = TestVerificationReceipt(
            receipt_id=f"{slot.slot_id}:{evaluator_id}",
            candidate_digest=candidate_digest,
            source_snapshot_digest=snap_sha,
            evaluator_id=evaluator_id,
            evaluator_version=evaluator_version,
            command=f"evaluate({evaluator_id})",
            exit_status=0 if outcome.accepted else 1,
            passed=outcome.accepted,
            verification_kind="independent_check",
            artifact_pointer=str(slot_dir / "eval_receipt.json"),
        )
        (slot_dir / "eval_receipt.json").write_text(
            json.dumps(
                {
                    "receipt": receipt.to_dict(),
                    "outcome": outcome.to_dict(),
                    "worker_returncode": completed.returncode,
                    "command": cmd,
                },
                indent=2,
                sort_keys=True,
            )
            + "\n",
            encoding="utf-8",
        )

        slot_metrics = SlotMetrics(
            slot_id=slot.slot_id,
            task_id=slot.task_id,
            arm_id=slot.arm_id,
            correctness=CorrectnessMetrics(
                accepted_at_1=outcome.accepted,
                accepted_within_budget=outcome.accepted,
                final_acceptance=outcome.accepted,
                regression_failures=outcome.regression_failures,
                unauthorized_edits=len(outcome.unauthorized_edits),
                false_acceptance=outcome.false_acceptance_flag,
                historical_error_recurrence=outcome.historical_error_recurred,
            ),
            knowledge_pipeline=KnowledgePipelineMetrics(
                knowledge_available=bool(arm.grace or arm.oracle),
                observed_utilization=bool(
                    delivery_info["grace_delivery_verified"]
                    or delivery_info["oracle_delivery_verified"]
                ),
            ),
            resource_efficiency=ResourceEfficiencyMetrics(
                input_tokens=reported_input_tokens,
                output_tokens=reported_output_tokens,
                thinking_tokens=delivery_info["thinking_tokens"],
                wall_seconds=worker_wall,
                verification_overhead_seconds=eval_wall,
                rendered_input_tokens=UNKNOWN,
                local_gpu_seconds=UNKNOWN,
                local_energy_joules=UNKNOWN,
                billed_cost_usd=UNKNOWN,
                tariff_estimate_usd=UNKNOWN,
            ),
        )
        patch_verdict = "ACCEPTED" if outcome.accepted else "REJECTED"
        return {
            "state": "COMPLETED" if completed.returncode == 0 else "FAILED",
            "verdicts": {
                "infrastructure_correctness": infra_verdict,
                "treatment_delivery": treatment_verdict,
                "patch_acceptance": patch_verdict,
            },
            "treatment_delivery_verification": treatment_verification,
            "smoke_interpretation_guard": SMOKE_INTERPRETATION_GUARD,
            "metrics": slot_metrics.to_dict(),
            "verification_receipt": receipt.to_dict(),
            "candidate_digest": candidate_digest,
            "workspace_dir": str(workspace_dir),
            "delivery_receipts": delivery_info,
            "grace_store_path": str(grace_store_path) if grace_store_path else None,
            "seatbelt_path": str(seatbelt_path),
            "command": cmd,
            "notes": (
                f"worker_rc={completed.returncode}; infra={infra_verdict}; "
                f"treatment_delivery={treatment_verdict}; patch={patch_verdict}"
            ),
        }


def count_loaded_qwen_request_tokens(payload: Mapping[str, Any]) -> int:
    """Use the already-loaded local model's real template/tokenizer; never generate."""
    sdk = (
        Path.home()
        / ".lmstudio/extensions/plugins/local/inject-time/node_modules/@lmstudio/sdk/dist/index.cjs"
    )
    if not sdk.is_file():
        raise ValueError("LOCAL_TOKENIZER_SDK_UNAVAILABLE")
    script = """
const {LMStudioClient}=require(process.argv[1]);
let raw='';process.stdin.on('data',d=>raw+=d);
process.stdin.on('end',async()=>{try{
 const p=JSON.parse(raw);const c=new LMStudioClient();
 const loaded=await c.llm.listLoaded();
 if(!loaded.some(m=>m.identifier===p.model))throw Error('MODEL_NOT_LOADED');
 const m=await c.llm.model(p.model);
 const text=await m.applyPromptTemplate(p.messages);
 console.log(await m.countTokens(text));process.exit(0);
}catch(e){console.error(String(e));process.exit(1)}});
"""
    result = subprocess.run(
        ["node", "-e", script, str(sdk)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    return int(result.stdout.strip())
