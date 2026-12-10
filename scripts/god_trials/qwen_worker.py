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

    def __post_init__(self) -> None:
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

    # Lock down read-only permissions so worker processes cannot mutate the bank.
    for fn in dst_mem.iterdir():
        if fn.is_file():
            os.chmod(fn, 0o444)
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
    env["AIDER_TRIAL_SEED"] = str(profile.seed)
    env["AIDER_TRIAL_TEMPERATURE"] = str(profile.sampling.get("temperature", 0.0))
    env["AIDER_TRIAL_TOP_P"] = str(profile.sampling.get("top_p", 1.0))
    env["AIDER_TRIAL_MAX_TOKENS"] = str(profile.sampling.get("max_tokens", 4096))
    rcfg = resolve_runtime_config(profile)
    env["AIDER_TRIAL_MAX_REFLECTIONS"] = str(
        profile.resource_budget.get("max_reflections_per_slot", rcfg["max_reflections"])
    )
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
    if config.use_seatbelt and seatbelt_path is not None and shutil.which("sandbox-exec"):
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

    # Config and .env isolation
    if empty_config_path is not None:
        cmd.extend(["--config", str(empty_config_path)])
    if empty_env_path is not None:
        cmd.extend(["--env-file", str(empty_env_path)])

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

    if mismatches:
        raise ValueError(
            "EFFECTIVE_RUNTIME_CONFIG_MISMATCH: " + "; ".join(mismatches)
        )

    digest = hashlib.sha256(
        json.dumps(effective, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return {
        "verified": True,
        "config_digest": f"sha256:{digest}",
        "effective_config": effective,
    }


_TOKEN_SENT_RE = re.compile(r"Tokens:\s*([0-9,]+)\s+sent,\s*([0-9,]+)\s+received", re.IGNORECASE)


def _parse_delivery_and_usage(stdout: str, stderr: str) -> dict[str, Any]:
    combined = f"{stdout}\n{stderr}"
    grace_delivered = "GRACE: attached " in combined
    oracle_delivered = (
        "Oracle: required foundations loaded" in combined
        or "<oracle_evidence>" in combined
        or "Oracle: continuing after intercepting" in combined
    )
    match = _TOKEN_SENT_RE.search(combined)
    if match:
        input_tokens: int | str = int(match.group(1).replace(",", ""))
        output_tokens: int | str = int(match.group(2).replace(",", ""))
    else:
        input_tokens = UNKNOWN
        output_tokens = UNKNOWN
    return {
        "grace_delivery_verified": grace_delivered,
        "oracle_delivery_verified": oracle_delivered,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "thinking_tokens": UNKNOWN,
    }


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
            grace_store_path = provision_readonly_grace_bank(
                source_repo_root=self.config.effective_runner_root,
                dest_bank_dir=bank_dir,
                expected_bank_digest=profile.grace_bank_digest,
            )
            readonly_allowed.append(bank_dir)

        qwen_port = urlparse(self.config.endpoint_base_url).port or 1234
        oracle_port = urlparse(self.config.oracle_base_url).port or 8742
        allowed_ports = [qwen_port] + ([oracle_port] if arm.oracle else [])

        seatbelt_text = generate_seatbelt_profile(
            workspace_dir,
            main_repo_root=self.config.source_repo_root,
            readonly_allowed_paths=readonly_allowed,
            allow_localhost_ports=allowed_ports,
        )
        seatbelt_path.write_text(seatbelt_text, encoding="utf-8")

        timeout = float(
            profile.resource_budget.get(
                "max_wall_seconds_per_slot", self.config.timeout_seconds
            )
        )
        rcfg = resolve_runtime_config(profile)
        cmd = build_aider_command(
            config=self.config,
            arm=arm,
            task_prompt=task_prompt,
            editable_files=editable_files,
            grace_store_path=grace_store_path,
            seatbelt_path=seatbelt_path,
            runtime_config=rcfg,
            empty_config_path=empty_conf,
            empty_env_path=empty_env,
        )

        env = build_sanitized_worker_env(
            config=self.config,
            profile=profile,
            isolated_home=isolated_home,
        )

        # Verify the TRUE effective runtime configuration via aider.args parser
        # under the sanitized environment and workspace BEFORE dispatch.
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
        completed = self.subprocess_runner(cmd, workspace_dir, env, timeout)
        worker_wall = max(0.0, time.monotonic() - t0)

        # Preserve full worker artifacts on disk.
        (slot_dir / "worker_stdout.txt").write_text(completed.stdout or "", encoding="utf-8")
        (slot_dir / "worker_stderr.txt").write_text(completed.stderr or "", encoding="utf-8")
        patch_text = _capture_git_diff(workspace_dir)
        (slot_dir / "candidate.patch").write_text(patch_text, encoding="utf-8")

        delivery_info = _parse_delivery_and_usage(completed.stdout or "", completed.stderr or "")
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
                input_tokens=delivery_info["input_tokens"],
                output_tokens=delivery_info["output_tokens"],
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
        return {
            "state": "COMPLETED" if completed.returncode == 0 else "FAILED",
            "metrics": slot_metrics.to_dict(),
            "verification_receipt": receipt.to_dict(),
            "candidate_digest": candidate_digest,
            "workspace_dir": str(workspace_dir),
            "delivery_receipts": delivery_info,
            "grace_store_path": str(grace_store_path) if grace_store_path else None,
            "seatbelt_path": str(seatbelt_path),
            "command": cmd,
            "notes": f"worker_rc={completed.returncode}; accepted={outcome.accepted}",
        }
