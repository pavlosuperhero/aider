"""Frozen local-Qwen provenance schema and static preflight validator (WP11).

Enforces local-only Qwen execution provenance, concurrency=1 default,
zero cloud fallback (never Gemini/Claude/GPT), and zero live inference
during static preflight checks.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import hashlib
import json
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlparse

STATUS_DEFERRED_OWNER_APPROVAL = "DEFERRED_OWNER_APPROVAL"
STATUS_BLOCKED_LOCAL_QWEN = "BLOCKED_LOCAL_QWEN"

FORBIDDEN_CLOUD_KEYWORDS = (
    "openai.com",
    "anthropic.com",
    "googleapis.com",
    "generativelanguage",
    "vertexai",
    "bedrock",
    "azure.com",
    "gemini",
    "claude",
    "gpt-4",
    "gpt-5",
    "o1-",
    "o3-",
)

LOCAL_HOSTNAMES = {"localhost", "127.0.0.1", "::1"}


@dataclass(frozen=True)
class QwenBaselineProfile:
    """Frozen provenance configuration for local Qwen baseline trials."""

    model_artifact: str
    model_revision: str
    quantization: str
    serving_engine: str
    serving_version: str
    effective_endpoint: str
    hardware: str
    vram_gb: float
    context_length: int
    decoding_params: dict[str, Any]
    thinking_config: dict[str, Any]
    seed_support: dict[str, Any]
    token_accounting_semantics: dict[str, Any]
    cache_policy: dict[str, Any]
    concurrency: int = 1
    cloud_fallback_allowed: bool = False
    live_preflight_status: str = STATUS_DEFERRED_OWNER_APPROVAL
    profile_id: str = "qwen-local-baseline-v1"
    notes: str = ""

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "QwenBaselineProfile":
        if not isinstance(data, Mapping):
            raise ValueError("QwenBaselineProfile must be a JSON object")
        return cls(
            profile_id=str(data.get("profile_id", "qwen-local-baseline-v1")).strip(),
            model_artifact=str(data.get("model_artifact", "")).strip(),
            model_revision=str(data.get("model_revision", "")).strip(),
            quantization=str(data.get("quantization", "")).strip(),
            serving_engine=str(data.get("serving_engine", "")).strip(),
            serving_version=str(data.get("serving_version", "")).strip(),
            effective_endpoint=str(data.get("effective_endpoint", "")).strip(),
            hardware=str(data.get("hardware", "")).strip(),
            vram_gb=float(data.get("vram_gb", 0.0)),
            context_length=int(data.get("context_length", 0)),
            decoding_params=dict(data.get("decoding_params") or {}),
            thinking_config=dict(data.get("thinking_config") or {}),
            seed_support=dict(data.get("seed_support") or {}),
            token_accounting_semantics=dict(data.get("token_accounting_semantics") or {}),
            cache_policy=dict(data.get("cache_policy") or {}),
            concurrency=int(data.get("concurrency", 1)),
            cloud_fallback_allowed=bool(data.get("cloud_fallback_allowed", False)),
            live_preflight_status=str(
                data.get("live_preflight_status", STATUS_DEFERRED_OWNER_APPROVAL)
            ).strip(),
            notes=str(data.get("notes", "")).strip(),
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def config_digest(self) -> str:
        payload = json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class QwenPreflightReport:
    """Static provenance validation result (zero live inference calls)."""

    status: str
    valid: bool
    errors: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    config_digest: str = ""
    live_inference_calls: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "valid": self.valid,
            "errors": list(self.errors),
            "warnings": list(self.warnings),
            "config_digest": self.config_digest,
            "live_inference_calls": self.live_inference_calls,
        }


def _is_forbidden_cloud_reference(text: str) -> bool:
    lowered = text.lower()
    return any(keyword in lowered for keyword in FORBIDDEN_CLOUD_KEYWORDS)


def validate_qwen_provenance(profile: QwenBaselineProfile) -> QwenPreflightReport:
    """Validate static local-Qwen provenance without making any network/LLM calls.

    Returns ``DEFERRED_OWNER_APPROVAL`` when static provenance is complete and valid,
    or ``BLOCKED_LOCAL_QWEN`` if any prerequisite is missing or violates local-only policy.
    """
    errors: list[str] = []
    warnings: list[str] = []

    required_strings = {
        "model_artifact": profile.model_artifact,
        "model_revision": profile.model_revision,
        "quantization": profile.quantization,
        "serving_engine": profile.serving_engine,
        "serving_version": profile.serving_version,
        "effective_endpoint": profile.effective_endpoint,
        "hardware": profile.hardware,
    }
    for name, value in required_strings.items():
        if not value:
            errors.append(f"Missing required Qwen provenance field: {name}")

    if profile.cloud_fallback_allowed:
        errors.append("cloud_fallback_allowed must be False; cloud fallback is prohibited")

    if _is_forbidden_cloud_reference(profile.model_artifact):
        errors.append(
            f"model_artifact '{profile.model_artifact}' references a forbidden cloud provider/model"
        )

    if _is_forbidden_cloud_reference(profile.effective_endpoint):
        errors.append(
            f"effective_endpoint '{profile.effective_endpoint}' references a forbidden cloud endpoint"
        )

    if profile.effective_endpoint:
        parsed = urlparse(profile.effective_endpoint)
        if parsed.scheme not in ("http", "https"):
            errors.append(
                f"effective_endpoint must use http/https scheme, got '{parsed.scheme}'"
            )
        if parsed.hostname not in LOCAL_HOSTNAMES:
            errors.append(
                f"effective_endpoint hostname must be local ({sorted(LOCAL_HOSTNAMES)}), "
                f"got '{parsed.hostname}'"
            )

    if profile.vram_gb <= 0:
        errors.append("vram_gb must be > 0")

    if profile.context_length < 4096:
        errors.append("context_length must be >= 4096")

    if profile.concurrency != 1:
        errors.append(f"concurrency must be 1 for local Qwen baseline, got {profile.concurrency}")

    if not profile.decoding_params:
        errors.append("decoding_params must be specified")

    if not profile.thinking_config:
        errors.append("thinking_config must be specified")

    if not profile.seed_support:
        errors.append("seed_support must be specified")

    if not profile.token_accounting_semantics:
        errors.append("token_accounting_semantics must be specified")

    if not profile.cache_policy:
        errors.append("cache_policy must be specified")

    if profile.live_preflight_status not in (
        STATUS_DEFERRED_OWNER_APPROVAL,
        STATUS_BLOCKED_LOCAL_QWEN,
    ):
        warnings.append(
            f"Unexpected live_preflight_status '{profile.live_preflight_status}'; "
            f"static preflight reports '{STATUS_DEFERRED_OWNER_APPROVAL}' when valid."
        )

    if errors:
        return QwenPreflightReport(
            status=STATUS_BLOCKED_LOCAL_QWEN,
            valid=False,
            errors=tuple(errors),
            warnings=tuple(warnings),
            config_digest=profile.config_digest(),
            live_inference_calls=0,
        )

    return QwenPreflightReport(
        status=STATUS_DEFERRED_OWNER_APPROVAL,
        valid=True,
        errors=(),
        warnings=tuple(warnings),
        config_digest=profile.config_digest(),
        live_inference_calls=0,
    )


def load_qwen_baseline(path: Path | str) -> QwenBaselineProfile:
    """Load a QwenBaselineProfile from a JSON file."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return QwenBaselineProfile.from_dict(data)
