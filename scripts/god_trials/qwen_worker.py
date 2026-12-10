"""Local-Qwen worker adapter for the unified GOD trial harness (DAEDAL #22).

Connects ``scripts/god_trials`` ``run``/``resume`` to a strictly local
OpenAI-compatible Qwen serving endpoint (e.g. LM Studio at ``http://127.0.0.1:1234/v1``)
with:
  - Fail-closed local-only endpoint validation (zero cloud fallback per GRACE F-016)
  - Concurrency = 1 enforcement
  - Scrubbed single-commit snapshot + macOS Seatbelt isolation profile per slot
  - Candidate-digest verification receipt binding (including uncommitted edits)
  - Injectable subprocess & evaluator runners for 100% offline deterministic testing.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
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

ALLOWED_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
from .schema import ArmConfig, ExperimentProfile
from .verification import TestVerificationReceipt, compute_candidate_digest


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
    timeout_seconds: float = 300.0
    concurrency: int = 1
    grace_cli_path: str | None = None
    oracle_base_url: str = "http://127.0.0.1:8742"
    python_executable: str = sys.executable
    cloud_fallback_allowed: bool = False
    use_seatbelt: bool = False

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
    seatbelt_path: Path | None = None,
) -> list[str]:
    """Build the exact argument-array command for one isolated DAEDAL arm."""
    model_arg = (
        config.model_id
        if config.model_id.startswith("openai/")
        else f"openai/{config.model_id}"
    )
    cmd: list[str] = []
    if config.use_seatbelt and seatbelt_path is not None:
        cmd.extend(["sandbox-exec", "-f", str(seatbelt_path)])

    cmd.extend(
        [
            config.python_executable,
            "-m",
            "aider",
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
    else:
        cmd.append("--no-grace")

    if arm.legacy_facts:
        cmd.append("--facts")
    else:
        cmd.append("--no-facts")

    cmd.extend(["--message", task_prompt])
    return cmd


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
        seatbelt_text = generate_seatbelt_profile(
            workspace_dir,
            main_repo_root=self.config.source_repo_root,
        )
        seatbelt_path.write_text(seatbelt_text, encoding="utf-8")

        task_prompt = self.task_prompts.get(
            slot.task_id,
            f"Complete task {slot.task_id} cleanly without modifying unrelated files.",
        )
        timeout = float(
            profile.resource_budget.get(
                "max_wall_seconds_per_slot", self.config.timeout_seconds
            )
        )
        cmd = build_aider_command(
            config=self.config,
            arm=arm,
            task_prompt=task_prompt,
            seatbelt_path=seatbelt_path,
        )
        env = dict(os.environ)
        env["OPENAI_API_KEY"] = env.get("OPENAI_API_KEY", "local-qwen-placeholder")
        env["OPENAI_API_BASE"] = self.config.endpoint_base_url

        t0 = time.monotonic()
        completed = self.subprocess_runner(cmd, workspace_dir, env, timeout)
        worker_wall = max(0.0, time.monotonic() - t0)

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
            ),
            resource_efficiency=ResourceEfficiencyMetrics(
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
            "command": cmd,
            "notes": f"worker_rc={completed.returncode}; accepted={outcome.accepted}",
        }
