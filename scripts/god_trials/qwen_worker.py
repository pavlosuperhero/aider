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


def build_aider_command(
    *,
    config: LocalQwenWorkerConfig,
    arm: ArmConfig,
    task_prompt: str,
    editable_files: Sequence[str] = (),
    grace_store_path: Path | None = None,
    seatbelt_path: Path | None = None,
) -> list[str]:
    """Build the exact argument-array command running the pinned integrated DAEDAL runtime."""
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
            "--no-auto-commits",
            "--no-dirty-commits",
            "--yes-always",
            "--no-stream",
            "--no-pretty",
            "--no-check-update",
            "--no-show-model-warnings",
        ]
    )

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

    if arm.legacy_facts:
        cmd.append("--facts")
    else:
        cmd.append("--no-facts")

    for rel in editable_files:
        cmd.extend(["--file", str(rel)])

    cmd.extend(["--message", task_prompt])
    return cmd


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

        # Provision isolated read-only GRACE bank ONLY for GRACE / GOD arms.
        grace_store_path: Path | None = None
        readonly_allowed: list[Path] = [self.config.effective_runner_root]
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
        cmd = build_aider_command(
            config=self.config,
            arm=arm,
            task_prompt=task_prompt,
            editable_files=editable_files,
            grace_store_path=grace_store_path,
            seatbelt_path=seatbelt_path,
        )

        env = dict(os.environ)
        env["PYTHONPATH"] = str(self.config.effective_runner_root)
        env["OPENAI_API_KEY"] = env.get("OPENAI_API_KEY", "local-qwen-placeholder")
        env["OPENAI_API_BASE"] = self.config.endpoint_base_url
        env["AIDER_TRIAL_SEED"] = str(profile.seed)
        env["AIDER_TRIAL_TEMPERATURE"] = str(profile.sampling.get("temperature", 0.0))
        env["AIDER_TRIAL_TOP_P"] = str(profile.sampling.get("top_p", 1.0))
        env["AIDER_TRIAL_MAX_TOKENS"] = str(profile.sampling.get("max_tokens", 4096))
        env["AIDER_TRIAL_MAX_REFLECTIONS"] = str(
            profile.resource_budget.get("max_reflections_per_slot", 4)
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
