"""Stratified statistical report generator for Issue #5 Section C2 replay trials.

Loads a frozen replay corpus manifest, verifies its canonical ``manifest_sha256``
preregistration digest, ingests Stage 1 (5 arms) and Stage 2 (one-factor-at-a-time
ablations) JSONL outputs plus ``.meta.json`` sidecars for one or more models, and
renders a rigorous stratified Markdown (and optional JSON) evaluation report.

Methodological grounding:
- Strict train/dev vs. unseen test separation (``ir-textbook``, p. 320,
  ``069dc983a616649ad3adc765``).
- Stratified heterogeneous evaluation & reproducibility (``beir-guide``,
  lines 414-438, ``90905b05c622807ee5f8a78d``).
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass
import json
import math
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any, Mapping, Sequence

_THIS_DIR = Path(__file__).resolve().parent
if str(_THIS_DIR) not in sys.path:
    sys.path.insert(0, str(_THIS_DIR))

import heldout  # noqa: E402
import replay_corpus  # noqa: E402

summarize_auditor_axes = heldout.summarize_auditor_axes
summarize_timeout_latency = heldout.summarize_timeout_latency

STAGE1_ARM_ORDER: tuple[str, ...] = (
    "baseline",
    "passive",
    "contract",
    "audit",
    "contract+audit",
)
STAGE2_FACTOR_ORDER: tuple[str, ...] = (
    "cymbal",
    "read_range",
    "facts",
)
STAGE2_FACTOR_LABELS: dict[str, str] = {
    "cymbal": "cymbal (backend=cymbal)",
    "read_range": "read-range=on",
    "facts": "facts=on",
}
CATEGORY_ORDER: tuple[str, ...] = (
    "direct_caller",
    "indirect_caller",
    "control",
)
LANGUAGE_ORDER: tuple[str, ...] = (
    "python",
    "javascript",
    "typescript",
    "cpp",
    "bash",
    "c",
    "rust",
)

DEFAULT_CONTROL_MARGIN = 0.10
DEFAULT_ALPHA = 0.05
_Z_95 = 1.959963984540054


class ManifestVerificationError(ValueError):
    """Raised when a frozen replay manifest fails integrity or freeze verification."""


@dataclass(frozen=True)
class ModelRunSpec:
    """Input JSONL specification for a single model evaluation run."""

    label: str
    stage1_paths: tuple[Path, ...] = ()
    stage2_paths: tuple[Path, ...] = ()


# ---------------------------------------------------------------------------
# Statistical helpers (exact & standard stdlib-only implementations)
# ---------------------------------------------------------------------------


def wilson_ci(
    successes: int,
    total: int,
    *,
    z: float = _Z_95,
) -> tuple[float | None, float | None]:
    """Compute the two-sided Wilson score confidence interval for ``successes / total``."""
    if total < 0 or successes < 0 or successes > total:
        raise ValueError(f"Invalid binomial counts: successes={successes}, total={total}")
    if total == 0:
        return None, None
    p = successes / total
    z2 = z * z
    denom = 1.0 + z2 / total
    center = (p + z2 / (2.0 * total)) / denom
    radicand = max(0.0, (p * (1.0 - p)) / total + z2 / (4.0 * total * total))
    margin = (z * math.sqrt(radicand)) / denom
    return max(0.0, center - margin), min(1.0, center + margin)


def exact_mcnemar_p(wins: int, losses: int) -> float:
    """Return the exact two-sided McNemar / binomial sign-test p-value on discordant pairs."""
    if wins < 0 or losses < 0:
        raise ValueError(f"Discordant counts must be non-negative: wins={wins}, losses={losses}")
    return heldout.sign_test(wins, losses)


def newcombe_paired_ci(
    both_pass: int,
    wins: int,
    losses: int,
    both_fail: int,
    *,
    z: float = _Z_95,
) -> tuple[float | None, float | None, float | None]:
    """Return ``(delta, ci_low, ci_high)`` via Newcombe (1998) Method 10 paired 95% CI.

    Contingency cells for ``(treatment, reference)`` pairs:
      - ``both_pass``: (1, 1)
      - ``wins``:      (1, 0)
      - ``losses``:    (0, 1)
      - ``both_fail``: (0, 0)
    """
    if min(both_pass, wins, losses, both_fail) < 0:
        raise ValueError(
            "Paired contingency cells must be non-negative: "
            f"a={both_pass}, b={wins}, c={losses}, d={both_fail}"
        )
    n = both_pass + wins + losses + both_fail
    if n == 0:
        return None, None, None

    a = both_pass
    b = wins
    c = losses
    d = both_fail
    p1 = (a + b) / n
    p2 = (a + c) / n
    delta = p1 - p2

    l1, u1 = wilson_ci(a + b, n, z=z)
    l2, u2 = wilson_ci(a + c, n, z=z)
    assert l1 is not None and u1 is not None and l2 is not None and u2 is not None

    denom_sq = (a + b) * (c + d) * (a + c) * (b + d)
    if denom_sq == 0:
        phi = 0.0
    else:
        cross = a * d - b * c
        if cross > 0:
            phi = max(cross - n / 2.0, 0.0) / math.sqrt(denom_sq)
        else:
            phi = cross / math.sqrt(denom_sq)

    dl1 = p1 - l1
    du2 = u2 - p2
    du1 = u1 - p1
    dl2 = p2 - l2

    rad_low = max(0.0, dl1 * dl1 - 2.0 * phi * dl1 * du2 + du2 * du2)
    rad_high = max(0.0, du1 * du1 - 2.0 * phi * du1 * dl2 + dl2 * dl2)

    ci_low = max(-1.0, delta - math.sqrt(rad_low))
    ci_high = min(1.0, delta + math.sqrt(rad_high))
    return delta, ci_low, ci_high


def _binom_cdf(k: int, n: int, p: float) -> float:
    """Compute P(X <= k) for X ~ Binomial(n, p)."""
    if p <= 0.0:
        return 1.0
    if p >= 1.0:
        return 1.0 if k >= n else 0.0
    q = 1.0 - p
    return sum(math.comb(n, i) * (p**i) * (q ** (n - i)) for i in range(k + 1))


def exact_binomial_upper_bound(k: int, n: int, *, alpha: float = DEFAULT_ALPHA) -> float | None:
    """Return the exact one-sided ``(1 - alpha)`` upper confidence bound for ``k / n``."""
    if n < 0 or k < 0 or k > n:
        raise ValueError(f"Invalid binomial counts: k={k}, n={n}")
    if n == 0:
        return None
    if k == n:
        return 1.0
    if k == 0:
        return 1.0 - (alpha ** (1.0 / n))
    lo, hi = k / n, 1.0
    for _ in range(80):
        mid = (lo + hi) / 2.0
        if _binom_cdf(k, n, mid) > alpha:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2.0


def clopper_pearson_ci(
    k: int,
    n: int,
    *,
    alpha: float = DEFAULT_ALPHA,
) -> tuple[float | None, float | None]:
    """Return the exact two-sided ``(1 - alpha)`` Clopper-Pearson interval for ``k / n``."""
    if n < 0 or k < 0 or k > n:
        raise ValueError(f"Invalid binomial counts: k={k}, n={n}")
    if n == 0:
        return None, None

    half_alpha = alpha / 2.0
    if k == 0:
        lower = 0.0
    else:
        lo, hi = 0.0, k / n
        for _ in range(80):
            mid = (lo + hi) / 2.0
            upper_tail = 1.0 - _binom_cdf(k - 1, n, mid)
            if upper_tail < half_alpha:
                lo = mid
            else:
                hi = mid
        lower = (lo + hi) / 2.0

    upper = exact_binomial_upper_bound(k, n, alpha=half_alpha)
    assert upper is not None
    return lower, upper


def paired_numeric_delta(
    records: Sequence[tuple[float | None, float | None, bool, bool]],
) -> dict[str, Any]:
    """Compute matched-pair numeric deltas while tracking missing and timeout counts.

    Each element of ``records`` is ``(treat_val, ref_val, treat_timeout, ref_timeout)``.
    """
    n_total = len(records)
    diffs: list[float] = []
    t_vals: list[float] = []
    r_vals: list[float] = []
    n_missing_t = 0
    n_missing_r = 0
    n_missing_either = 0
    n_timeout_t = 0
    n_timeout_r = 0
    n_timeout_either = 0

    for t_val, r_val, t_to, r_to in records:
        if t_to:
            n_timeout_t += 1
        if r_to:
            n_timeout_r += 1
        if t_to or r_to:
            n_timeout_either += 1
        if t_val is None:
            n_missing_t += 1
        if r_val is None:
            n_missing_r += 1
        if t_val is None or r_val is None:
            n_missing_either += 1
            continue
        tf = float(t_val)
        rf = float(r_val)
        t_vals.append(tf)
        r_vals.append(rf)
        diffs.append(tf - rf)

    n_matched = len(diffs)
    if n_matched == 0:
        return {
            "n_total_pairs": n_total,
            "n_matched_pairs": 0,
            "n_missing_treatment": n_missing_t,
            "n_missing_reference": n_missing_r,
            "n_missing_either": n_missing_either,
            "n_timeout_treatment": n_timeout_t,
            "n_timeout_reference": n_timeout_r,
            "n_timeout_either": n_timeout_either,
            "treatment_mean": None,
            "reference_mean": None,
            "mean_diff": None,
            "ci_low": None,
            "ci_high": None,
            "delta_pct": None,
        }

    mean_diff, ci_low, ci_high = heldout.paired_mean_diff_ci(diffs)
    t_sum = sum(t_vals)
    r_sum = sum(r_vals)
    delta_pct = ((t_sum - r_sum) / r_sum) * 100.0 if r_sum != 0.0 else None
    return {
        "n_total_pairs": n_total,
        "n_matched_pairs": n_matched,
        "n_missing_treatment": n_missing_t,
        "n_missing_reference": n_missing_r,
        "n_missing_either": n_missing_either,
        "n_timeout_treatment": n_timeout_t,
        "n_timeout_reference": n_timeout_r,
        "n_timeout_either": n_timeout_either,
        "treatment_mean": t_sum / n_matched,
        "reference_mean": r_sum / n_matched,
        "mean_diff": mean_diff,
        "ci_low": ci_low,
        "ci_high": ci_high,
        "delta_pct": delta_pct,
    }


# ---------------------------------------------------------------------------
# Manifest verification & JSONL / sidecar loading
# ---------------------------------------------------------------------------


def _parse_preregistered_notes(notes: str) -> dict[str, str]:
    parsed: dict[str, str] = {}
    for chunk in (notes or "").split(";"):
        part = chunk.strip()
        if not part or "=" not in part:
            continue
        key, val = part.split("=", 1)
        parsed[key.strip()] = val.strip()
    return parsed


def load_and_verify_manifest(
    manifest_path: str | Path,
    *,
    require_frozen: bool = True,
) -> dict[str, Any]:
    """Load a replay manifest, verify ``manifest_sha256``, and extract case strata."""
    path = Path(manifest_path).resolve()
    manifest, _base_dir = replay_corpus.load_manifest(path)
    computed_sha = replay_corpus.compute_manifest_digest(manifest)
    prereg = manifest.preregistration
    declared_sha = prereg.manifest_sha256

    if declared_sha is not None and declared_sha != computed_sha:
        raise ManifestVerificationError(
            "Frozen manifest_sha256 mismatch: "
            f"declared={declared_sha}, computed={computed_sha}"
        )
    if require_frozen:
        if not prereg.frozen:
            raise ManifestVerificationError(
                f"Manifest {path} is not frozen (preregistration.frozen=false)"
            )
        if declared_sha is None:
            raise ManifestVerificationError(
                f"Manifest {path} is frozen=true but preregistration.manifest_sha256 is null"
            )

    cases_by_id: dict[str, dict[str, Any]] = {}
    category_counts: Counter[str] = Counter()
    language_counts: Counter[str] = Counter()
    difficulty_counts: Counter[str] = Counter()
    scope_counts: Counter[str] = Counter()

    for entry in manifest.cases:
        notes_meta = _parse_preregistered_notes(entry.preregistration.preregistered_notes)
        category = notes_meta.get("category") or "unknown"
        language = notes_meta.get("language") or "unknown"
        repo = notes_meta.get("repo") or entry.preregistration.source_origin
        cases_by_id[entry.case_id] = {
            "case_id": entry.case_id,
            "category": category,
            "language": language,
            "repo": repo,
            "difficulty": entry.preregistration.expected_difficulty,
            "file_scope": entry.preregistration.file_scope_category,
            "base_commit": entry.source.base_commit,
            "fix_commit": entry.source.fix_commit,
            "source_origin": entry.preregistration.source_origin,
        }
        category_counts[category] += 1
        language_counts[language] += 1
        difficulty_counts[entry.preregistration.expected_difficulty] += 1
        scope_counts[entry.preregistration.file_scope_category] += 1

    return {
        "manifest_path": str(path),
        "schema_version": manifest.schema_version,
        "preregistration_id": prereg.preregistration_id,
        "protocol_version": prereg.protocol_version,
        "registered_at": prereg.registered_at,
        "frozen": prereg.frozen,
        "declared_sha256": declared_sha,
        "computed_sha256": computed_sha,
        "sha256_verified": declared_sha == computed_sha and prereg.frozen,
        "case_count": len(manifest.cases),
        "category_counts": dict(category_counts),
        "language_counts": dict(language_counts),
        "difficulty_counts": dict(difficulty_counts),
        "scope_counts": dict(scope_counts),
        "cases_by_id": cases_by_id,
    }


def resolve_sidecar_path(jsonl_path: Path) -> Path | None:
    """Resolve the companion ``.meta.json`` path, including ``.rescored.jsonl`` fallback."""
    direct = jsonl_path.with_suffix(".meta.json")
    if direct.is_file():
        return direct
    if jsonl_path.stem.endswith(".rescored"):
        base_stem = jsonl_path.stem.removesuffix(".rescored")
        fallback = jsonl_path.with_name(f"{base_stem}.meta.json")
        if fallback.is_file():
            return fallback
    return None


def load_sidecar_metadata(jsonl_path: Path) -> dict[str, Any] | None:
    """Load the ``.meta.json`` sidecar adjacent to ``jsonl_path``, if present."""
    sidecar = resolve_sidecar_path(jsonl_path)
    if sidecar is None:
        return None
    raw = json.loads(sidecar.read_text(encoding="utf-8"))
    if isinstance(raw, dict):
        latest = raw.get("latest")
        if isinstance(latest, dict):
            return dict(latest)
        return dict(raw)
    return None


def detect_cymbal_version(
    *,
    explicit_version: str | None = None,
    sidecars: Sequence[Mapping[str, Any]] = (),
    probe_host: bool = True,
) -> str:
    """Resolve the cymbal version from CLI override, sidecar metadata, or host binary."""
    if explicit_version and explicit_version.strip():
        return explicit_version.strip()
    for meta in sidecars:
        if not isinstance(meta, Mapping):
            continue
        direct = meta.get("cymbal_version")
        if isinstance(direct, str) and direct.strip():
            return direct.strip()
        controls = meta.get("controls")
        if isinstance(controls, Mapping):
            nested = controls.get("cymbal_version")
            if isinstance(nested, str) and nested.strip():
                return nested.strip()
    if probe_host:
        binary = shutil.which("cymbal")
        if binary:
            try:
                proc = subprocess.run(
                    [binary, "--version"],
                    capture_output=True,
                    text=True,
                    timeout=5,
                    check=False,
                )
                out = (proc.stdout or proc.stderr or "").strip()
                if proc.returncode == 0 and out:
                    return out.splitlines()[0].strip()
            except (OSError, subprocess.SubprocessError):
                pass
    return "unavailable"


def load_jsonl_rows_and_meta(path: Path) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    """Load JSONL rows via ``heldout.load_results`` plus any adjacent ``.meta.json`` sidecar."""
    rows = heldout.load_results(path)
    sidecar = load_sidecar_metadata(path)
    return rows, sidecar


def classify_stage2_factor(raw: Mapping[str, Any]) -> str:
    """Classify a Stage 2 JSONL row into its one-factor-at-a-time ablation factor."""
    base_arm = heldout.normalize_arm(str(raw.get("arm") or "passive"))
    backend = str(raw.get("local_callers_backend") or "builtin").strip().lower()
    read_range = bool(raw.get("local_callers_read_range"))
    facts = bool(raw.get("project_facts"))

    toggles: list[str] = []
    if backend not in ("builtin", ""):
        toggles.append("cymbal" if backend == "cymbal" else f"backend={backend}")
    if read_range:
        toggles.append("read_range")
    if facts:
        toggles.append("facts")

    if base_arm != "passive":
        suffix = "+".join(toggles) if toggles else "default"
        return f"{base_arm}:{suffix}"
    if not toggles:
        return "passive_ref"
    if len(toggles) == 1:
        return toggles[0]
    return "+".join(toggles)


def normalize_row(
    raw: Mapping[str, Any],
    cases_by_id: Mapping[str, Mapping[str, Any]],
    *,
    stage: str,
    source_file: str,
) -> dict[str, Any]:
    """Normalize a raw JSONL trial row using authoritative manifest strata."""
    case_id = str(raw["case"])
    spec = str(raw.get("spec") or "vague")
    round_id = raw.get("round", 0)
    arm = heldout.normalize_arm(str(raw["arm"]))
    factor = classify_stage2_factor(raw) if stage == "stage2" else arm

    case_info = cases_by_id.get(case_id)
    in_manifest = case_info is not None
    category = str(case_info["category"]) if case_info else str(raw.get("kind") or "unknown")
    language = str(case_info["language"]) if case_info else str(raw.get("language") or "unknown")

    outcomes = heldout._extract_row_outcomes(dict(raw))
    hidden_passed = outcomes["hidden_passed"]
    if hidden_passed is None and raw.get("passed") is not None:
        hidden_passed = bool(raw["passed"])
    smoke_passed = outcomes["smoke_passed"]
    strict_passed = bool(raw["passed"]) if raw.get("passed") is not None else bool(hidden_passed)

    exit_code = raw.get("exit")
    commit_outcome = outcomes["commit_outcome"]
    hidden_outcome = outcomes["hidden_outcome"]
    smoke_outcome = raw.get("smoke_outcome")
    only_target_modified = raw.get("only_target_modified")

    is_timeout = (
        exit_code == 124
        or commit_outcome == "timeout"
        or hidden_outcome == "timeout"
        or smoke_outcome == "timeout"
    )
    is_out_of_scope = commit_outcome == "out_of_scope" or (
        only_target_modified is False
        and commit_outcome not in ("no_change", "timeout", "error")
    )

    verdicts = [str(v).upper() for v in (raw.get("audit_verdicts") or [])]
    audit_outcome = str(outcomes["audit_outcome"]).lower()
    audit_passed = outcomes["audit_passed"]
    audit_ran = bool(raw.get("audit_ran")) or audit_outcome != "not_run" or bool(verdicts)
    audit_required = heldout._is_audit_required(raw)

    eval_outcomes = dict(outcomes, hidden_passed=hidden_passed)
    false_approval = heldout._is_false_approval_row(raw, eval_outcomes)
    false_abstention = bool(audit_outcome == "unknown" and hidden_passed is True)

    unknown_verdicts = max(
        int(raw.get("unknowns") or 0),
        verdicts.count("UNKNOWN"),
        1 if audit_outcome == "unknown" else 0,
    )
    unknown_final = audit_outcome == "unknown"
    audit_errors = max(
        int(raw.get("errors") or 0),
        verdicts.count("ERROR"),
        1 if audit_outcome == "error" else 0,
    )
    trial_error = raw.get("trial_error")
    is_error = (
        (exit_code is not None and exit_code not in (0, 124))
        or commit_outcome == "error"
        or audit_errors > 0
        or bool(trial_error)
    )

    tokens_measured = bool(outcomes["tokens_measured"])
    tokens = float(outcomes["tokens"]) if outcomes["tokens"] is not None else None
    first_prompt = (
        float(raw["first_editor_prompt_tokens"])
        if raw.get("first_editor_prompt_tokens") is not None
        else None
    )
    prompt_tokens = (
        float(outcomes["prompt_tokens"]) if outcomes["prompt_tokens"] is not None else None
    )
    completion_tokens = (
        float(outcomes["completion_tokens"])
        if outcomes["completion_tokens"] is not None
        else None
    )

    raw_calls_by_role = raw.get("calls_by_role")
    calls_by_role = raw_calls_by_role if isinstance(raw_calls_by_role, Mapping) else {}
    editor_calls_raw = outcomes["editor_calls"]
    if editor_calls_raw is None and "editor" in calls_by_role:
        editor_calls_raw = calls_by_role["editor"]
    editor_calls = int(editor_calls_raw) if editor_calls_raw is not None else None

    if raw.get("reflections") is not None:
        reflections: int | None = int(raw["reflections"])
    elif editor_calls is not None:
        reflections = max(0, editor_calls - 1)
    elif raw.get("extra_calls") is not None:
        reflections = int(raw["extra_calls"])
    else:
        reflections = None

    seconds = float(raw["seconds"]) if raw.get("seconds") is not None else None
    raw_emp = raw.get("effective_model_params")
    effective_model_params = dict(raw_emp) if isinstance(raw_emp, Mapping) else None
    raw_cfg = raw.get("config_provenance")
    config_provenance = dict(raw_cfg) if isinstance(raw_cfg, Mapping) else None
    raw_prov = raw.get("provider_provenance")
    provider_provenance = dict(raw_prov) if isinstance(raw_prov, Mapping) else None
    raw_ign = raw.get("ignored_settings")
    ignored_settings = (
        [str(s) for s in raw_ign if s] if isinstance(raw_ign, (list, tuple)) else []
    )

    return {
        "case_id": case_id,
        "spec": spec,
        "round": round_id,
        "pair_key": (case_id, spec, round_id),
        "stage": stage,
        "arm": arm,
        "factor": factor,
        "category": category,
        "language": language,
        "in_manifest": in_manifest,
        "source_file": source_file,
        "model": raw.get("model"),
        "map_tokens": raw.get("map_tokens"),
        "exit": exit_code,
        "trial_error": str(trial_error) if trial_error else None,
        "hidden_passed": hidden_passed,
        "hidden_outcome": hidden_outcome,
        "patch_hidden_passed": outcomes["patch_hidden_passed"],
        "strict_accepted": outcomes["strict_accepted"],
        "proposal_trace_measured": outcomes["proposal_trace_measured"],
        "proposal_count": raw.get("proposal_count"),
        "accepted_at_1": outcomes["accepted_at_1"],
        "accepted_at_2": outcomes["accepted_at_2"],
        "accepted_at_3": outcomes["accepted_at_3"],
        "final_accepted": outcomes["final_accepted"],
        "smoke_passed": smoke_passed,
        "smoke_outcome": smoke_outcome,
        "strict_passed": strict_passed,
        "commit_passed": outcomes["commit_passed"],
        "commit_outcome": commit_outcome,
        "only_target_modified": only_target_modified,
        "is_timeout": is_timeout,
        "is_error": is_error,
        "is_out_of_scope": is_out_of_scope,
        "audit_ran": audit_ran,
        "audit_required": audit_required,
        "audit_passed": audit_passed,
        "audit_outcome": audit_outcome,
        "audit_verdicts": verdicts,
        "false_approval": false_approval,
        "false_abstention": false_abstention,
        "unknown_final": unknown_final,
        "unknown_verdicts": unknown_verdicts,
        "audit_errors": audit_errors,
        "evidence": bool(raw.get("evidence")),
        "read_range_attached": bool(raw.get("read_range_attached")),
        "facts_attached": bool(raw.get("facts_attached")),
        "contract_rejected": bool(raw.get("contract_rejected")),
        "tokens_measured": tokens_measured,
        "tokens": tokens,
        "first_editor_prompt_tokens": first_prompt,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "editor_calls": editor_calls,
        "reflections": reflections,
        "extra_calls": int(raw["extra_calls"]) if raw.get("extra_calls") is not None else None,
        "seconds": seconds,
        "effective_model_params": effective_model_params,
        "config_provenance": config_provenance,
        "provider_provenance": provider_provenance,
        "ignored_settings": ignored_settings,
        "row_metadata": raw.get("metadata") if isinstance(raw.get("metadata"), Mapping) else {},
    }


# ---------------------------------------------------------------------------
# Aggregation, pairing, control non-inferiority & shipping gate
# ---------------------------------------------------------------------------


def _mean_summary(values: Sequence[float | None], total_n: int) -> dict[str, Any]:
    measured = [float(v) for v in values if v is not None]
    n = len(measured)
    return {
        "mean": (sum(measured) / n) if n else None,
        "p50": heldout._percentile(measured, 50.0) if n else None,
        "p95": heldout._percentile(measured, 95.0) if n else None,
        "total": sum(measured) if n else None,
        "measured_n": n,
        "total_n": total_n,
    }


def compute_arm_metrics(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Compute standalone descriptive, 4-axis auditor, timeout censoring, token, and latency metrics."""
    n = len(rows)
    axes = summarize_auditor_axes(rows)
    to_lat = summarize_timeout_latency(rows)

    hidden_n = int(axes["hidden_n"])
    hidden_pass = int(axes["hidden_passed"])
    w_lo, w_hi = wilson_ci(hidden_pass, hidden_n)

    smoke_known = [r for r in rows if r["smoke_passed"] is not None]
    smoke_pass = sum(1 for r in smoke_known if r["smoke_passed"])
    strict_pass = sum(1 for r in rows if r["strict_passed"])
    strict_acc_recorded = [r for r in rows if r.get("strict_accepted") is not None]
    if strict_acc_recorded:
        strict_accepted = sum(1 for r in strict_acc_recorded if r["strict_accepted"])
        strict_accepted_n = len(strict_acc_recorded)
    else:
        strict_accepted = sum(
            1
            for r in rows
            if r["strict_passed"] and (not r.get("audit_required") or r.get("audit_passed") is True)
        )
        strict_accepted_n = n

    proposal_trace_measured_n = sum(1 for r in rows if r.get("proposal_trace_measured") is True)
    acc1_measured = [r for r in rows if r.get("accepted_at_1") is not None]
    acc1_passed = sum(1 for r in acc1_measured if r["accepted_at_1"])
    acc2_measured = [r for r in rows if r.get("accepted_at_2") is not None]
    acc2_passed = sum(1 for r in acc2_measured if r["accepted_at_2"])
    acc3_measured = [r for r in rows if r.get("accepted_at_3") is not None]
    acc3_passed = sum(1 for r in acc3_measured if r["accepted_at_3"])
    final_acc_recorded = [r for r in rows if r.get("final_accepted") is not None]
    if final_acc_recorded:
        final_accepted = sum(1 for r in final_acc_recorded if r["final_accepted"])
        final_accepted_n = len(final_acc_recorded)
    else:
        final_accepted = strict_accepted
        final_accepted_n = strict_accepted_n
    commit_known = [r for r in rows if r["commit_passed"] is not None]
    commit_pass = sum(1 for r in commit_known if r["commit_passed"])

    audit_ran = int(axes["audit_ran"])
    audit_outcomes: Counter[str] = Counter(str(r["audit_outcome"]) for r in rows)
    false_approvals = int(axes["false_approval_count"])
    unknown_rows = sum(1 for r in rows if r["unknown_final"] or r["unknown_verdicts"] > 0)
    unknown_final_rows = sum(1 for r in rows if r["unknown_final"])
    unknown_verdicts = sum(int(r["unknown_verdicts"]) for r in rows)
    timeouts = int(to_lat["timeout_count"])
    errors = sum(1 for r in rows if r["is_error"])
    out_of_scope = sum(1 for r in rows if r["is_out_of_scope"])
    evidence_count = sum(1 for r in rows if r["evidence"])

    first_prompt = _mean_summary([r["first_editor_prompt_tokens"] for r in rows], n)
    cum_prompt = _mean_summary([r["prompt_tokens"] for r in rows], n)
    completion = _mean_summary([r["completion_tokens"] for r in rows], n)
    total_tok = _mean_summary([r["tokens"] for r in rows], n)
    editor_calls = _mean_summary(
        [float(r["editor_calls"]) if r["editor_calls"] is not None else None for r in rows],
        n,
    )
    reflections = _mean_summary(
        [float(r["reflections"]) if r["reflections"] is not None else None for r in rows],
        n,
    )
    latency = _mean_summary([r["seconds"] for r in rows], n)

    tokens_per_solved = (
        (total_tok["total"] / hidden_pass)
        if hidden_pass > 0 and total_tok["measured_n"] == n and total_tok["total"] is not None
        else None
    )

    return {
        "n": n,
        "hidden_n": hidden_n,
        "hidden_passed": hidden_pass,
        "hidden_pass_rate": axes["hidden_pass_rate"],
        "wilson_ci_low": w_lo,
        "wilson_ci_high": w_hi,
        "smoke_n": len(smoke_known),
        "smoke_passed": smoke_pass,
        "strict_passed": strict_pass,
        "strict_accepted": strict_accepted,
        "strict_accepted_n": strict_accepted_n,
        "proposal_trace_measured_n": proposal_trace_measured_n,
        "accepted_at_1": acc1_passed,
        "accepted_at_1_n": len(acc1_measured),
        "accepted_at_1_rate": (acc1_passed / len(acc1_measured)) if acc1_measured else None,
        "accepted_at_2": acc2_passed,
        "accepted_at_2_n": len(acc2_measured),
        "accepted_at_2_rate": (acc2_passed / len(acc2_measured)) if acc2_measured else None,
        "accepted_at_3": acc3_passed,
        "accepted_at_3_n": len(acc3_measured),
        "accepted_at_3_rate": (acc3_passed / len(acc3_measured)) if acc3_measured else None,
        "final_accepted": final_accepted,
        "final_accepted_n": final_accepted_n,
        "final_accepted_rate": (final_accepted / final_accepted_n) if final_accepted_n else None,
        "commit_n": len(commit_known),
        "commit_passed": commit_pass,
        "evidence_attached": evidence_count,
        "audit_ran": audit_ran,
        "audit_eligible_n": int(axes["audit_eligible_n"]),
        "audit_pass_count": int(axes["audit_pass_count"]),
        "audit_pass_rate": axes["audit_pass_rate"],
        "audit_outcomes": dict(sorted(audit_outcomes.items())),
        "false_approval_count": false_approvals,
        "false_approval_rate": axes["false_approval_rate"],
        "false_approval_rate_all": (false_approvals / n) if n else None,
        "false_abstention_count": int(axes["false_abstention_count"]),
        "false_abstention_eligible_n": int(axes["false_abstention_eligible_n"]),
        "false_abstention_rate": axes["false_abstention_rate"],
        "auditor_axes": axes,
        "unknown_row_count": unknown_rows,
        "unknown_final_count": unknown_final_rows,
        "unknown_verdict_count": unknown_verdicts,
        "unknown_rate": (unknown_rows / audit_ran) if audit_ran else None,
        "unknown_final_rate": (unknown_final_rows / audit_ran) if audit_ran else None,
        "timeouts": timeouts,
        "timeout_count": timeouts,
        "timeout_rate": to_lat["timeout_rate"],
        "non_timeout_n": int(to_lat["non_timeout_n"]),
        "non_timeout_seconds_mean": to_lat["non_timeout_seconds_mean"],
        "non_timeout_seconds_p50": to_lat["non_timeout_seconds_p50"],
        "non_timeout_seconds_p95": to_lat["non_timeout_seconds_p95"],
        "timeout_latency": to_lat,
        "errors": errors,
        "out_of_scope": out_of_scope,
        "first_prompt_tokens": first_prompt,
        "cumulative_prompt_tokens": cum_prompt,
        "completion_tokens": completion,
        "total_tokens": total_tok,
        "tokens_per_solved": tokens_per_solved,
        "editor_calls": editor_calls,
        "reflections": reflections,
        "latency_seconds": latency,
    }


def compute_task_clustered_paired_diff(
    treat_by_key: Mapping[tuple[Any, ...], Mapping[str, Any]],
    ref_by_key: Mapping[tuple[Any, ...], Mapping[str, Any]],
    *,
    keys: Sequence[tuple[Any, ...]] | None = None,
    field: str = "hidden_passed",
) -> dict[str, Any]:
    """Compute task-clustered paired rate differences across repeated rounds.

    Groups matched ``(case_id, spec, round)`` pairs by ``case_id`` so repeated rounds on
    the same task are averaged within each task cluster before applying a two-sided 95%
    paired Student-t interval and exact task-level sign test.
    """
    selected = set(keys) if keys is not None else set(treat_by_key) | set(ref_by_key)
    shared_keys = sorted(selected.intersection(treat_by_key) & selected.intersection(ref_by_key))

    by_task: dict[str, list[tuple[float, float]]] = defaultdict(list)
    n_pairs = 0
    for key in shared_keys:
        t_row = treat_by_key[key]
        r_row = ref_by_key[key]
        t_val = t_row.get(field)
        r_val = r_row.get(field)
        if t_val is None or r_val is None:
            continue
        case_id = str(t_row.get("case_id") or key[0])
        by_task[case_id].append((1.0 if bool(t_val) else 0.0, 1.0 if bool(r_val) else 0.0))
        n_pairs += 1

    task_diffs: list[float] = []
    task_wins = 0
    task_losses = 0
    task_ties = 0
    for case_id in sorted(by_task):
        pairs = by_task[case_id]
        t_mean = sum(t for t, _ in pairs) / len(pairs)
        r_mean = sum(r for _, r in pairs) / len(pairs)
        diff = t_mean - r_mean
        task_diffs.append(diff)
        if diff > 1e-12:
            task_wins += 1
        elif diff < -1e-12:
            task_losses += 1
        else:
            task_ties += 1

    n_tasks = len(task_diffs)
    mean_diff, ci_low, ci_high = heldout.paired_mean_diff_ci(task_diffs)
    return {
        "n_tasks": n_tasks,
        "n_pairs": n_pairs,
        "repeated_rounds": n_pairs > n_tasks,
        "mean_diff": mean_diff,
        "ci_low": ci_low,
        "ci_high": ci_high,
        "task_wins": task_wins,
        "task_losses": task_losses,
        "task_ties": task_ties,
        "sign_p_value": exact_mcnemar_p(task_wins, task_losses) if n_tasks else None,
    }


def _compute_paired_binary_field(
    treat_by_key: Mapping[tuple[Any, ...], Mapping[str, Any]],
    ref_by_key: Mapping[tuple[Any, ...], Mapping[str, Any]],
    shared_keys: Sequence[tuple[Any, ...]],
    field: str,
) -> dict[str, Any]:
    """Compute paired binary stats + task-clustered stats for a nullable boolean row field."""
    both_pass = wins = losses = both_fail = 0
    for key in shared_keys:
        t_ok = treat_by_key[key].get(field)
        r_ok = ref_by_key[key].get(field)
        if t_ok is None or r_ok is None:
            continue
        if t_ok and r_ok:
            both_pass += 1
        elif t_ok and not r_ok:
            wins += 1
        elif not t_ok and r_ok:
            losses += 1
        else:
            both_fail += 1

    n_pairs = both_pass + wins + losses + both_fail
    delta, ci_low, ci_high = newcombe_paired_ci(both_pass, wins, losses, both_fail)
    p_value = exact_mcnemar_p(wins, losses) if n_pairs else None
    return {
        "n_pairs": n_pairs,
        "both_pass": both_pass,
        "wins": wins,
        "losses": losses,
        "both_fail": both_fail,
        "net_wins": wins - losses,
        "treatment_rate": ((both_pass + wins) / n_pairs) if n_pairs else None,
        "reference_rate": ((both_pass + losses) / n_pairs) if n_pairs else None,
        "delta": delta,
        "ci_low": ci_low,
        "ci_high": ci_high,
        "p_value": p_value,
        "task_clustered": compute_task_clustered_paired_diff(
            treat_by_key,
            ref_by_key,
            keys=shared_keys,
            field=field,
        ),
    }


def compute_paired_comparison(
    treat_by_key: Mapping[tuple[Any, ...], Mapping[str, Any]],
    ref_by_key: Mapping[tuple[Any, ...], Mapping[str, Any]],
    *,
    keys: Sequence[tuple[Any, ...]] | None = None,
) -> dict[str, Any]:
    """Compute paired binary (McNemar + Newcombe 95% CI), task-clustered, and numeric deltas."""
    selected = set(keys) if keys is not None else set(treat_by_key) | set(ref_by_key)
    treatment_keys = selected.intersection(treat_by_key)
    reference_keys = selected.intersection(ref_by_key)
    shared_keys = sorted(treatment_keys & reference_keys)

    both_pass = wins = losses = both_fail = 0
    for key in shared_keys:
        t_row = treat_by_key[key]
        r_row = ref_by_key[key]
        t_ok = t_row["hidden_passed"]
        r_ok = r_row["hidden_passed"]
        if t_ok is None or r_ok is None:
            continue
        if t_ok and r_ok:
            both_pass += 1
        elif t_ok and not r_ok:
            wins += 1
        elif not t_ok and r_ok:
            losses += 1
        else:
            both_fail += 1

    n_pairs = both_pass + wins + losses + both_fail
    delta, ci_low, ci_high = newcombe_paired_ci(both_pass, wins, losses, both_fail)
    p_value = exact_mcnemar_p(wins, losses) if n_pairs else None
    treat_rate = ((both_pass + wins) / n_pairs) if n_pairs else None
    ref_rate = ((both_pass + losses) / n_pairs) if n_pairs else None

    def _pair_records(field: str) -> list[tuple[float | None, float | None, bool, bool]]:
        return [
            (
                treat_by_key[k][field],
                ref_by_key[k][field],
                bool(treat_by_key[k]["is_timeout"]),
                bool(ref_by_key[k]["is_timeout"]),
            )
            for k in shared_keys
        ]

    return {
        "n_pairs": n_pairs,
        "new_timeouts": sum(
            bool(treat_by_key[k]["is_timeout"]) and not ref_by_key[k]["is_timeout"]
            for k in shared_keys
        ),
        "treatment_only": len(treatment_keys - reference_keys),
        "reference_only": len(reference_keys - treatment_keys),
        "both_pass": both_pass,
        "wins": wins,
        "losses": losses,
        "both_fail": both_fail,
        "net_wins": wins - losses,
        "treatment_pass_rate": treat_rate,
        "reference_pass_rate": ref_rate,
        "delta": delta,
        "ci_low": ci_low,
        "ci_high": ci_high,
        "p_value": p_value,
        "task_clustered": compute_task_clustered_paired_diff(
            treat_by_key,
            ref_by_key,
            keys=shared_keys,
            field="hidden_passed",
        ),
        "accepted_at_1": _compute_paired_binary_field(
            treat_by_key,
            ref_by_key,
            shared_keys,
            "accepted_at_1",
        ),
        "first_prompt_tokens": paired_numeric_delta(_pair_records("first_editor_prompt_tokens")),
        "cumulative_prompt_tokens": paired_numeric_delta(_pair_records("prompt_tokens")),
        "completion_tokens": paired_numeric_delta(_pair_records("completion_tokens")),
        "total_tokens": paired_numeric_delta(_pair_records("tokens")),
        "latency_seconds": paired_numeric_delta(_pair_records("seconds")),
    }


def evaluate_control_non_inferiority(
    treat_by_key: Mapping[tuple[Any, ...], Mapping[str, Any]],
    ref_by_key: Mapping[tuple[Any, ...], Mapping[str, Any]],
    control_keys: Sequence[tuple[Any, ...]],
    *,
    margin: float = DEFAULT_CONTROL_MARGIN,
) -> dict[str, Any]:
    """Evaluate control-task non-inferiority with exact power and upper-bound caveats."""
    paired = compute_paired_comparison(treat_by_key, ref_by_key, keys=control_keys)
    n_pairs = int(paired["n_pairs"])
    wins = int(paired["wins"])
    losses = int(paired["losses"])
    net_regressions = losses - wins
    delta = paired["delta"]
    ci_low = paired["ci_low"]
    ci_high = paired["ci_high"]

    shared_ctrl = [k for k in control_keys if k in treat_by_key and k in ref_by_key]
    ctrl_false_approvals = sum(1 for k in shared_ctrl if treat_by_key[k]["false_approval"])
    ctrl_errors = sum(1 for k in shared_ctrl if treat_by_key[k]["is_error"])
    ctrl_out_of_scope = sum(1 for k in shared_ctrl if treat_by_key[k]["is_out_of_scope"])
    ctrl_timeouts = sum(1 for k in shared_ctrl if treat_by_key[k]["is_timeout"])
    new_ctrl_timeouts = paired["new_timeouts"]
    catastrophic_failures = (
        ctrl_false_approvals + ctrl_errors + ctrl_out_of_scope + new_ctrl_timeouts
    )

    upper_95_one_sided = exact_binomial_upper_bound(losses, n_pairs, alpha=0.05)
    cp_low, cp_high = clopper_pearson_ci(losses, n_pairs, alpha=0.05)

    operational_pass = (
        n_pairs > 0
        and delta is not None
        and (delta + 1e-12) >= -margin
        and catastrophic_failures == 0
    )
    ci_non_inferior = ci_low is not None and (ci_low + 1e-12) >= -margin
    stat_sig_degradation = ci_high is not None and ci_high < 0.0

    if n_pairs == 0:
        power_note = (
            "No paired control tasks available; control non-inferiority cannot be evaluated."
        )
    else:
        ub_pct = f"{upper_95_one_sided * 100.0:.1f}%" if upper_95_one_sided is not None else "n/a"
        cp_str = (
            f"[{cp_low * 100.0:.1f}%, {cp_high * 100.0:.1f}%]"
            if cp_low is not None and cp_high is not None
            else "n/a"
        )
        if operational_pass:
            status_phrase = (
                f"within the preregistered <= {margin * 100.0:.0f}% operational control tolerance "
                f"(losses={losses}/{n_pairs}, net_regressions={net_regressions}/{n_pairs})"
            )
        else:
            status_phrase = (
                f"FAILED preregistered <= {margin * 100.0:.0f}% operational control tolerance "
                f"(losses={losses}/{n_pairs}, net_regressions={net_regressions}/{n_pairs}, "
                f"catastrophic={catastrophic_failures})"
            )
        power_note = (
            f"Control n={n_pairs}: {status_phrase}; exact one-sided 95% upper bound on control "
            f"regression rate is {ub_pct} (two-sided 95% Clopper-Pearson {cp_str}). "
            "Observing 0 regressions on n=10 is NOT proof of zero degradation "
            "(bounding true regression rate below 5% at 95% confidence with 0 losses "
            "requires n >= 59 independent control tasks)."
        )

    return {
        "n_pairs": n_pairs,
        "wins": wins,
        "losses": losses,
        "net_regressions": net_regressions,
        "delta": delta,
        "ci_low": ci_low,
        "ci_high": ci_high,
        "p_value": paired["p_value"],
        "margin": margin,
        "one_sided_95_upper_bound": upper_95_one_sided,
        "clopper_pearson_95_low": cp_low,
        "clopper_pearson_95_high": cp_high,
        "control_false_approvals": ctrl_false_approvals,
        "control_errors": ctrl_errors,
        "control_out_of_scope": ctrl_out_of_scope,
        "control_timeouts": ctrl_timeouts,
        "new_control_timeouts": new_ctrl_timeouts,
        "catastrophic_failures": catastrophic_failures,
        "operational_pass": operational_pass,
        "ci_non_inferior": ci_non_inferior,
        "stat_sig_degradation": stat_sig_degradation,
        "power_limitation_note": power_note,
    }


def evaluate_shipping_gate(
    *,
    arm_name: str,
    stage: str,
    arm_metrics: Mapping[str, Any],
    required_pairs: int,
    frozen: bool,
    overall_paired: Mapping[str, Any],
    caller_paired: Mapping[str, Any],
    control_ni: Mapping[str, Any],
    alpha: float = DEFAULT_ALPHA,
) -> dict[str, Any]:
    """Emit an evidence-only OPT_IN / DEFAULT_ON / BLOCKED / INCOMPLETE shipping gate verdict."""
    false_approvals = int(arm_metrics["false_approval_count"])
    errors = int(arm_metrics["errors"])
    out_of_scope = int(arm_metrics["out_of_scope"])
    new_timeouts = int(overall_paired["new_timeouts"])
    safety_ok = (
        false_approvals == 0
        and errors == 0
        and out_of_scope == 0
        and new_timeouts == 0
    )

    n_pairs = int(overall_paired["n_pairs"])
    treatment_only = int(overall_paired.get("treatment_only", 0))
    reference_only = int(overall_paired.get("reference_only", 0))
    manifest_frozen = bool(frozen)
    coverage_complete = (
        required_pairs > 0
        and n_pairs == required_pairs
        and treatment_only == 0
        and reference_only == 0
    )

    control_operational_ok = bool(control_ni["operational_pass"])
    control_blocked = (not control_operational_ok) and (
        coverage_complete or int(control_ni.get("n_pairs", 0)) > 0
    )
    control_ci_ok = bool(control_ni["ci_non_inferior"])

    caller_delta = caller_paired.get("delta")
    caller_p = caller_paired.get("p_value")
    overall_delta = overall_paired.get("delta")
    overall_p = overall_paired.get("p_value")

    sig_caller_lift = (
        caller_delta is not None
        and caller_delta > 0.0
        and caller_p is not None
        and caller_p < alpha
    )
    sig_regression = (
        (
            caller_delta is not None
            and caller_delta < 0.0
            and caller_p is not None
            and caller_p < alpha
        )
        or (
            overall_delta is not None
            and overall_delta < 0.0
            and overall_p is not None
            and overall_p < alpha
        )
        or bool(control_ni["stat_sig_degradation"])
    )

    is_unseeded_facts = stage == "stage2" and arm_name == "facts"
    efficiency_lift = False
    if stage == "stage2" and not is_unseeded_facts:
        non_degrading_accuracy = (
            (caller_delta is None or caller_delta >= 0.0)
            and (overall_delta is None or overall_delta >= 0.0)
        )
        tok_stat = overall_paired.get("total_tokens") or {}
        lat_stat = overall_paired.get("latency_seconds") or {}
        tok_sig_drop = (
            tok_stat.get("delta_pct") is not None
            and tok_stat["delta_pct"] < 0.0
            and tok_stat.get("ci_high") is not None
            and tok_stat["ci_high"] < 0.0
        )
        lat_sig_drop = (
            lat_stat.get("delta_pct") is not None
            and lat_stat["delta_pct"] < 0.0
            and lat_stat.get("ci_high") is not None
            and lat_stat["ci_high"] < 0.0
        )
        efficiency_lift = non_degrading_accuracy and (tok_sig_drop or lat_sig_drop)

    empirical_lift_ok = (not is_unseeded_facts) and (sig_caller_lift or efficiency_lift)

    reasons: list[str] = []
    if not safety_ok:
        reasons.append(
            "Critical safety regression(s): "
            f"false_approvals={false_approvals}, errors={errors}, "
            f"out_of_scope={out_of_scope}, new_timeouts={new_timeouts}"
        )
    if control_blocked:
        reasons.append(
            "Control operational non-inferiority gate failed "
            f"(net_regressions={control_ni['net_regressions']}/{control_ni['n_pairs']}, "
            f"delta={_fmt_signed_pct(control_ni['delta'])}, "
            f"catastrophic={control_ni['catastrophic_failures']})"
        )
    if sig_regression:
        reasons.append(
            "Statistically significant regression observed "
            f"(caller_delta={_fmt_signed_pct(caller_delta)}, "
            f"overall_delta={_fmt_signed_pct(overall_delta)})"
        )
    if not manifest_frozen or not coverage_complete:
        reasons.append(
            f"Frozen manifest and complete paired coverage required "
            f"(frozen={manifest_frozen}); matched hidden outcomes "
            f"{n_pairs}/{required_pairs}, "
            f"treatment_only={treatment_only}, "
            f"reference_only={reference_only}."
        )

    if not safety_ok or control_blocked or sig_regression:
        verdict = "BLOCKED"
    elif not manifest_frozen or not coverage_complete:
        verdict = "INCOMPLETE"
    elif control_ci_ok and empirical_lift_ok:
        verdict = "DEFAULT_ON"
        reasons.append(
            "All gates met: zero critical safety regressions, control 95% CI within "
            f"-{control_ni['margin'] * 100.0:.0f}% margin "
            f"({_fmt_ci_pct(control_ni['ci_low'], control_ni['ci_high'])}), "
            "and statistically significant empirical lift."
        )
    else:
        verdict = "OPT_IN"
        if not control_ci_ok:
            reasons.append(
                "Control 95% paired CI "
                f"{_fmt_ci_pct(control_ni['ci_low'], control_ni['ci_high'])} "
                f"crosses -{control_ni['margin'] * 100.0:.0f}% non-inferiority margin "
                f"(n={control_ni['n_pairs']} underpowered for default-on proof)"
            )
        if is_unseeded_facts:
            reasons.append(
                "Unseeded replay corpus tests zero-regression/overhead for facts=on only; "
                "positive fact-retrieval lift must be established on seeded convention suites"
            )
        elif not empirical_lift_ok:
            reasons.append(
                "No statistically significant empirical lift on caller-dependent tasks "
                f"(caller_delta={_fmt_signed_pct(caller_delta)}, "
                f"p={_fmt_p(caller_p)})"
            )

    return {
        "arm": arm_name,
        "stage": stage,
        "verdict": verdict,
        "checks": {
            "frozen": manifest_frozen,
            "coverage_complete": coverage_complete,
            "safety_ok": safety_ok,
            "control_operational_ok": control_operational_ok,
            "control_ci_ok": control_ci_ok,
            "empirical_lift_ok": empirical_lift_ok,
            "sig_regression": sig_regression,
        },
        "reasons": reasons,
    }


def build_failure_catalog(
    model_label: str,
    rows: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """List every observed failure, timeout, false approval, UNKNOWN verdict, or error."""
    catalog: list[dict[str, Any]] = []
    for r in rows:
        tags: list[str] = []
        if r["hidden_passed"] is False:
            tags.append("HIDDEN_FAIL")
        if r["smoke_passed"] is False:
            tags.append("SMOKE_FAIL")
        if r["is_timeout"]:
            tags.append("TIMEOUT")
        if r["false_approval"]:
            tags.append("FALSE_APPROVAL")
        if r.get("false_abstention"):
            tags.append("FALSE_ABSTENTION")
        if r["unknown_final"] or int(r["unknown_verdicts"]) > 0:
            tags.append("UNKNOWN_VERDICT")
        if r["is_error"]:
            tags.append("ERROR")
        if r["is_out_of_scope"]:
            tags.append("OUT_OF_SCOPE")
        if not tags:
            continue
        catalog.append(
            {
                "model_label": model_label,
                "stage": r["stage"],
                "arm": r["factor"] if r["stage"] == "stage2" else r["arm"],
                "case_id": r["case_id"],
                "spec": r["spec"],
                "round": r["round"],
                "category": r["category"],
                "language": r["language"],
                "tags": tags,
                "hidden_outcome": r["hidden_outcome"]
                or ("pass" if r["hidden_passed"] else "fail"),
                "smoke_outcome": r["smoke_outcome"]
                or (
                    "n/a"
                    if r["smoke_passed"] is None
                    else ("pass" if r["smoke_passed"] else "fail")
                ),
                "audit_outcome": r["audit_outcome"],
                "unknown_verdicts": int(r["unknown_verdicts"]),
                "commit_outcome": r["commit_outcome"] or "n/a",
                "exit": r["exit"],
                "trial_error": r.get("trial_error"),
                "seconds": r["seconds"],
            }
        )
    catalog.sort(
        key=lambda item: (
            item["model_label"],
            item["stage"],
            item["arm"],
            item["case_id"],
            item["spec"],
            str(item["round"]),
        )
    )
    return catalog


def _index_rows_by_key(
    rows: Sequence[Mapping[str, Any]],
) -> tuple[dict[tuple[Any, ...], Mapping[str, Any]], list[tuple[Any, ...]]]:
    indexed: dict[tuple[Any, ...], Mapping[str, Any]] = {}
    duplicates: list[tuple[Any, ...]] = []
    for row in rows:
        key = row["pair_key"]
        if key in indexed:
            duplicates.append(key)
        indexed[key] = row
    return indexed, duplicates


def _ordered_categories(rows: Sequence[Mapping[str, Any]]) -> list[str]:
    present = {str(r["category"]) for r in rows}
    return [c for c in CATEGORY_ORDER if c in present] + sorted(present - set(CATEGORY_ORDER))


def _ordered_languages(rows: Sequence[Mapping[str, Any]]) -> list[str]:
    present = {str(r["language"]) for r in rows}
    return [lg for lg in LANGUAGE_ORDER if lg in present] + sorted(present - set(LANGUAGE_ORDER))


def _stratified_analysis(
    arms_order: Sequence[str],
    reference_arm: str,
    by_arm_key: Mapping[str, Mapping[tuple[Any, ...], Mapping[str, Any]]],
    key_to_meta: Mapping[tuple[Any, ...], tuple[str, str]],
    strata_values: Sequence[str],
    *,
    meta_index: int,
    include_caller_combined: bool = False,
) -> list[dict[str, Any]]:
    """Compute stratified standalone + paired tables by category or language."""
    ref_map = by_arm_key.get(reference_arm, {})
    results: list[dict[str, Any]] = []

    def _add_stratum(name: str, selected_keys: list[tuple[Any, ...]]) -> None:
        arm_rows: dict[str, dict[str, Any]] = {}
        for arm in arms_order:
            arm_map = by_arm_key.get(arm, {})
            subset = [arm_map[k] for k in selected_keys if k in arm_map]
            metrics = compute_arm_metrics(subset)
            paired = (
                None
                if arm == reference_arm
                else compute_paired_comparison(arm_map, ref_map, keys=selected_keys)
            )
            arm_rows[arm] = {
                "metrics": metrics,
                "paired": paired,
            }
        results.append(
            {
                "stratum": name,
                "n_keys": len(selected_keys),
                "arms": arm_rows,
            }
        )

    for value in strata_values:
        keys = sorted(k for k, meta in key_to_meta.items() if meta[meta_index] == value)
        _add_stratum(value, keys)
        if include_caller_combined and value == "indirect_caller":
            caller_keys = sorted(
                k
                for k, meta in key_to_meta.items()
                if meta[meta_index] in ("direct_caller", "indirect_caller")
            )
            if caller_keys:
                _add_stratum("caller_dependent", caller_keys)

    return results


def _dedupe_mappings(items: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Return distinct mapping dicts preserving first-seen order via canonical JSON keys."""
    seen: set[str] = set()
    unique: list[dict[str, Any]] = []
    for item in items:
        normalized = dict(item)
        key = json.dumps(normalized, sort_keys=True)
        if key not in seen:
            seen.add(key)
            unique.append(normalized)
    return unique


def extract_run_provenance(
    rows: Sequence[Mapping[str, Any]],
    *,
    sidecars: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """Pure provenance extractor merging JSONL rows and optional sidecar ``.meta.json`` dicts."""
    commits: set[str] = set()
    dirty_flags: set[bool] = set()
    tracked_dirty_flags: set[bool] = set()
    untracked_counts: set[int] = set()
    sidecar_params: list[dict[str, Any]] = []
    row_params_all: list[dict[str, Any] | None] = []
    config_provs: list[dict[str, Any]] = []
    provider_provs: list[dict[str, Any]] = []
    ignored_settings_rows = 0
    ignored_settings_names: set[str] = set()
    rescore_source: dict[str, int] = {"repo": 0, "patch_only": 0, "none": 0}

    for meta in sidecars:
        if not isinstance(meta, Mapping):
            continue
        if meta.get("git_commit"):
            commits.add(str(meta["git_commit"]))
        if meta.get("git_dirty") is not None:
            dirty_flags.add(bool(meta["git_dirty"]))
        if meta.get("git_tracked_dirty") is not None:
            tracked_dirty_flags.add(bool(meta["git_tracked_dirty"]))
        if meta.get("git_untracked_count") is not None:
            untracked_counts.add(int(meta["git_untracked_count"]))
        emp = meta.get("effective_model_params")
        if not isinstance(emp, Mapping):
            controls = meta.get("controls")
            if isinstance(controls, Mapping) and isinstance(
                controls.get("effective_model_params"), Mapping
            ):
                emp = controls["effective_model_params"]
        if isinstance(emp, Mapping):
            sidecar_params.append(dict(emp))
        cfg = meta.get("config_provenance")
        if isinstance(cfg, Mapping):
            config_provs.append(dict(cfg))
        prov = meta.get("provider_provenance")
        if isinstance(prov, Mapping):
            provider_provs.append(dict(prov))

    for row in rows:
        rmeta = row.get("row_metadata")
        if not isinstance(rmeta, Mapping):
            raw_meta = row.get("metadata")
            rmeta = raw_meta if isinstance(raw_meta, Mapping) else {}
        if rmeta.get("git_commit"):
            commits.add(str(rmeta["git_commit"]))
        if rmeta.get("git_dirty") is not None:
            dirty_flags.add(bool(rmeta["git_dirty"]))
        if rmeta.get("git_tracked_dirty") is not None:
            tracked_dirty_flags.add(bool(rmeta["git_tracked_dirty"]))
        if rmeta.get("git_untracked_count") is not None:
            untracked_counts.add(int(rmeta["git_untracked_count"]))

        row_emp = row.get("effective_model_params")
        row_params_all.append(dict(row_emp) if isinstance(row_emp, Mapping) else None)

        row_cfg = row.get("config_provenance")
        if isinstance(row_cfg, Mapping):
            config_provs.append(dict(row_cfg))
        row_prov = row.get("provider_provenance") or rmeta.get("provider_provenance")
        if isinstance(row_prov, Mapping):
            provider_provs.append(dict(row_prov))

        ign = row.get("ignored_settings")
        if isinstance(ign, (list, tuple)) and any(ign):
            ignored_settings_rows += 1
            for name in ign:
                if name:
                    ignored_settings_names.add(str(name))

        raw_src = rmeta.get("rescore_source") or row.get("rescore_source")
        src_key = str(raw_src).strip() if raw_src else "none"
        if not src_key:
            src_key = "none"
        rescore_source[src_key] = rescore_source.get(src_key, 0) + 1

    unique_sidecar_params = _dedupe_mappings(sidecar_params)
    non_null_row_params = [p for p in row_params_all if p is not None]
    unique_row_params = _dedupe_mappings(non_null_row_params)

    canonical_params: dict[str, Any] | list[dict[str, Any]] | None
    if unique_sidecar_params:
        reference_params = unique_sidecar_params[0]
        canonical_params = (
            unique_sidecar_params[0]
            if len(unique_sidecar_params) == 1
            else unique_sidecar_params
        )
    elif unique_row_params:
        reference_params = unique_row_params[0]
        canonical_params = (
            unique_row_params[0] if len(unique_row_params) == 1 else unique_row_params
        )
    else:
        reference_params = None
        canonical_params = None

    total_rows = len(rows)
    recorded_rows = len(non_null_row_params)
    if reference_params is None:
        matched_rows = 0
        mismatched_rows = 0
        all_matched: bool | None = None
    else:
        expected_keys = (
            {json.dumps(p, sort_keys=True) for p in unique_sidecar_params}
            if unique_sidecar_params
            else {json.dumps(reference_params, sort_keys=True)}
        )
        matched_rows = sum(
            1
            for p in row_params_all
            if p is not None and json.dumps(p, sort_keys=True) in expected_keys
        )
        mismatched_rows = sum(
            1
            for p in row_params_all
            if p is not None and json.dumps(p, sort_keys=True) not in expected_keys
        )
        if total_rows == 0:
            all_matched = None
        elif recorded_rows == 0:
            all_matched = None
        else:
            all_matched = matched_rows == total_rows and mismatched_rows == 0

    unique_commits = sorted(commits)
    if len(unique_commits) == 1:
        git_commit: str | None = unique_commits[0]
    elif unique_commits:
        git_commit = ", ".join(unique_commits)
    else:
        git_commit = None

    if True in tracked_dirty_flags:
        git_tracked_dirty: bool | None = True
    elif False in tracked_dirty_flags:
        git_tracked_dirty = False
    else:
        git_tracked_dirty = None

    unique_cfgs = _dedupe_mappings(config_provs)
    if not unique_cfgs:
        config_provenance: dict[str, Any] | list[dict[str, Any]] | None = None
    elif len(unique_cfgs) == 1:
        config_provenance = unique_cfgs[0]
    else:
        config_provenance = unique_cfgs

    unique_provs = _dedupe_mappings(provider_provs)
    if not unique_provs:
        provider_provenance: dict[str, Any] | list[dict[str, Any]] | None = None
    elif len(unique_provs) == 1:
        provider_provenance = unique_provs[0]
    else:
        provider_provenance = unique_provs

    return {
        "git_commit": git_commit,
        "git_commits": unique_commits,
        "git_dirty": sorted(dirty_flags),
        "git_tracked_dirty": git_tracked_dirty,
        "git_untracked_counts": sorted(untracked_counts),
        "effective_model_params": canonical_params,
        "effective_model_params_recorded_rows": recorded_rows,
        "effective_model_params_matched_rows": matched_rows,
        "effective_model_params_mismatched_rows": mismatched_rows,
        "effective_model_params_all_matched": all_matched,
        "ignored_settings_rows": ignored_settings_rows,
        "ignored_settings_names": sorted(ignored_settings_names),
        "config_provenance": config_provenance,
        "provider_provenance": provider_provenance,
        "rescore_source": rescore_source,
        "total_rows": total_rows,
    }


def _collect_run_provenance(
    label: str,
    paths: Sequence[Path],
    sidecars: Sequence[tuple[Path, Mapping[str, Any] | None]],
    rows: Sequence[Mapping[str, Any]],
    cymbal_version: str,
) -> dict[str, Any]:
    """Summarize exact run provenance from sidecar ``.meta.json`` files and rows."""
    models: set[str] = set()
    pythons: set[str] = set()
    seeds: set[Any] = set()
    map_tokens_set: set[Any] = set()
    suites: set[str] = set()
    timestamps: set[str] = set()
    sidecar_files: list[str] = []
    sidecar_dicts: list[Mapping[str, Any]] = []

    for path, meta in sidecars:
        if meta is None:
            continue
        sidecar_dicts.append(meta)
        resolved = resolve_sidecar_path(path)
        sidecar_files.append(str(resolved if resolved is not None else path.with_suffix(".meta.json")))
        if meta.get("model"):
            models.add(str(meta["model"]))
        if meta.get("python_version"):
            pythons.add(str(meta["python_version"]))
        if meta.get("seed") is not None:
            seeds.add(meta["seed"])
        if meta.get("map_tokens") is not None:
            map_tokens_set.add(meta["map_tokens"])
        if meta.get("suite"):
            suites.add(str(meta["suite"]))
        if meta.get("timestamp_utc"):
            timestamps.add(str(meta["timestamp_utc"]))

    for row in rows:
        if row.get("model"):
            models.add(str(row["model"]))
        if row.get("map_tokens") is not None:
            map_tokens_set.add(row["map_tokens"])
        rmeta = row.get("row_metadata") or {}
        if rmeta.get("python_version"):
            pythons.add(str(rmeta["python_version"]))
        if rmeta.get("seed") is not None:
            seeds.add(rmeta["seed"])
        if rmeta.get("suite"):
            suites.add(str(rmeta["suite"]))

    extracted = extract_run_provenance(rows, sidecars=sidecar_dicts)
    return {
        "label": label,
        "input_files": [str(p) for p in paths],
        "sidecar_files": sidecar_files,
        "models": sorted(models),
        "python_versions": sorted(pythons),
        "seeds": sorted(seeds, key=str),
        "map_tokens": sorted(map_tokens_set, key=str),
        "suites": sorted(suites),
        "timestamps_utc": sorted(timestamps),
        "cymbal_version": cymbal_version,
        **extracted,
    }


def analyze_run(
    run_spec: ModelRunSpec,
    manifest_info: Mapping[str, Any],
    *,
    control_margin: float = DEFAULT_CONTROL_MARGIN,
    cymbal_version: str | None = None,
    probe_host_cymbal: bool = True,
) -> dict[str, Any]:
    """Analyze Stage 1 and Stage 2 JSONL results for a single model run."""
    cases_by_id = manifest_info["cases_by_id"]

    stage1_rows: list[dict[str, Any]] = []
    stage2_rows: list[dict[str, Any]] = []
    sidecars: list[tuple[Path, dict[str, Any] | None]] = []

    for path in run_spec.stage1_paths:
        raw_rows, meta = load_jsonl_rows_and_meta(path)
        sidecars.append((path, meta))
        for raw in raw_rows:
            stage1_rows.append(
                normalize_row(raw, cases_by_id, stage="stage1", source_file=str(path))
            )

    for path in run_spec.stage2_paths:
        raw_rows, meta = load_jsonl_rows_and_meta(path)
        sidecars.append((path, meta))
        for raw in raw_rows:
            stage2_rows.append(
                normalize_row(raw, cases_by_id, stage="stage2", source_file=str(path))
            )

    all_rows = stage1_rows + stage2_rows
    resolved_cymbal = detect_cymbal_version(
        explicit_version=cymbal_version,
        sidecars=[m for _, m in sidecars if m is not None],
        probe_host=probe_host_cymbal,
    )
    provenance = _collect_run_provenance(
        run_spec.label,
        list(run_spec.stage1_paths) + list(run_spec.stage2_paths),
        sidecars,
        all_rows,
        resolved_cymbal,
    )

    warnings: list[str] = []
    unmatched_cases = sorted({r["case_id"] for r in all_rows if not r["in_manifest"]})
    if unmatched_cases:
        raise ManifestVerificationError(
            f"Found {len(unmatched_cases)} case_id(s) not present in manifest: "
            + ", ".join(unmatched_cases)
        )

    def required_pairs(treatment, reference):
        rounds = {(spec, round_id) for _, spec, round_id in treatment.keys() | reference.keys()}
        return len(cases_by_id) * len(rounds)

    # --- Stage 1 analysis ---
    s1_rows_by_arm: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in stage1_rows:
        s1_rows_by_arm[row["arm"]].append(row)

    s1_arms = [a for a in STAGE1_ARM_ORDER if a in s1_rows_by_arm] + sorted(
        set(s1_rows_by_arm.keys()) - set(STAGE1_ARM_ORDER)
    )
    s1_by_arm_key: dict[str, dict[tuple[Any, ...], Mapping[str, Any]]] = {}
    for arm in s1_arms:
        indexed, dups = _index_rows_by_key(s1_rows_by_arm[arm])
        s1_by_arm_key[arm] = indexed
        if dups:
            warnings.append(
                f"Stage 1 arm {arm!r} had {len(dups)} duplicate (case, spec, round) row(s); "
                "kept last occurrence."
            )

    s1_key_meta: dict[tuple[Any, ...], tuple[str, str]] = {
        r["pair_key"]: (r["category"], r["language"]) for r in stage1_rows
    }
    s1_all_keys = sorted(s1_key_meta.keys())
    s1_caller_keys = sorted(
        k
        for k, (cat, _lang) in s1_key_meta.items()
        if cat in ("direct_caller", "indirect_caller")
    )
    s1_control_keys = sorted(
        k for k, (cat, _lang) in s1_key_meta.items() if cat == "control"
    )

    s1_ref_arm = "baseline"
    s1_ref_map = s1_by_arm_key.get(s1_ref_arm, {})

    s1_table: list[dict[str, Any]] = []
    s1_control_ni: dict[str, dict[str, Any]] = {}
    s1_gates: list[dict[str, Any]] = []
    for arm in s1_arms:
        arm_map = s1_by_arm_key[arm]
        metrics = compute_arm_metrics(list(arm_map.values()))
        paired_vs_ref = (
            None
            if arm == s1_ref_arm
            else compute_paired_comparison(arm_map, s1_ref_map, keys=s1_all_keys)
        )
        caller_paired = (
            None
            if arm == s1_ref_arm
            else compute_paired_comparison(arm_map, s1_ref_map, keys=s1_caller_keys)
        )
        s1_table.append(
            {
                "arm": arm,
                "is_reference": arm == s1_ref_arm,
                "reference_arm": s1_ref_arm,
                "metrics": metrics,
                "paired": paired_vs_ref,
                "caller_paired": caller_paired,
            }
        )
        if arm != s1_ref_arm and s1_ref_map:
            assert paired_vs_ref is not None and caller_paired is not None
            ctrl_ni = evaluate_control_non_inferiority(
                arm_map,
                s1_ref_map,
                s1_control_keys,
                margin=control_margin,
            )
            s1_control_ni[arm] = ctrl_ni
            s1_gates.append(
                evaluate_shipping_gate(
                    arm_name=arm,
                    stage="stage1",
                    arm_metrics=metrics,
                    required_pairs=required_pairs(arm_map, s1_ref_map),
                    frozen=manifest_info["sha256_verified"],
                    overall_paired=paired_vs_ref,
                    caller_paired=caller_paired,
                    control_ni=ctrl_ni,
                )
            )

    s1_categories = _ordered_categories(stage1_rows)
    s1_languages = _ordered_languages(stage1_rows)
    s1_by_category = (
        _stratified_analysis(
            s1_arms,
            s1_ref_arm,
            s1_by_arm_key,
            s1_key_meta,
            s1_categories,
            meta_index=0,
            include_caller_combined=True,
        )
        if s1_arms
        else []
    )
    s1_by_language = (
        _stratified_analysis(
            s1_arms,
            s1_ref_arm,
            s1_by_arm_key,
            s1_key_meta,
            s1_languages,
            meta_index=1,
            include_caller_combined=False,
        )
        if s1_arms
        else []
    )

    # --- Stage 2 analysis (one-factor-at-a-time ablations vs Stage 1 passive) ---
    s2_rows_by_factor: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in stage2_rows:
        s2_rows_by_factor[row["factor"]].append(row)

    # Build passive reference: prefer Stage 1 passive, fill missing keys from Stage 2 passive_ref
    s2_ref_map: dict[tuple[Any, ...], Mapping[str, Any]] = {}
    if "passive_ref" in s2_rows_by_factor:
        s2_passive_idx, _ = _index_rows_by_key(s2_rows_by_factor["passive_ref"])
        s2_ref_map.update(s2_passive_idx)
    if "passive" in s1_by_arm_key:
        s2_ref_map.update(s1_by_arm_key["passive"])

    s2_factor_keys = [f for f in s2_rows_by_factor.keys() if f != "passive_ref"]
    s2_factors = [f for f in STAGE2_FACTOR_ORDER if f in s2_factor_keys] + sorted(
        set(s2_factor_keys) - set(STAGE2_FACTOR_ORDER)
    )

    s2_by_arm_key: dict[str, dict[tuple[Any, ...], Mapping[str, Any]]] = {}
    if s2_ref_map:
        s2_by_arm_key["passive"] = s2_ref_map
    for factor in s2_factors:
        indexed, dups = _index_rows_by_key(s2_rows_by_factor[factor])
        s2_by_arm_key[factor] = indexed
        if dups:
            warnings.append(
                f"Stage 2 factor {factor!r} had {len(dups)} duplicate (case, spec, round) row(s); "
                "kept last occurrence."
            )

    s2_key_meta: dict[tuple[Any, ...], tuple[str, str]] = {}
    for row in stage2_rows:
        s2_key_meta[row["pair_key"]] = (row["category"], row["language"])
    for key, row in s2_ref_map.items():
        s2_key_meta.setdefault(key, (row["category"], row["language"]))

    s2_all_keys = sorted(s2_key_meta.keys())
    s2_caller_keys = sorted(
        k
        for k, (cat, _lang) in s2_key_meta.items()
        if cat in ("direct_caller", "indirect_caller")
    )
    s2_control_keys = sorted(
        k for k, (cat, _lang) in s2_key_meta.items() if cat == "control"
    )

    s2_ref_metrics = compute_arm_metrics(list(s2_ref_map.values())) if s2_ref_map else {}
    s2_table: list[dict[str, Any]] = []
    s2_control_ni: dict[str, dict[str, Any]] = {}
    s2_gates: list[dict[str, Any]] = []
    s2_display_arms = (["passive"] if s2_ref_map else []) + s2_factors

    if s2_factors:
        if s2_ref_map:
            s2_table.append(
                {
                    "factor": "passive",
                    "display_label": "passive (Stage 1 ref)",
                    "is_reference": True,
                    "reference_arm": "passive",
                    "metrics": s2_ref_metrics,
                    "paired": None,
                    "caller_paired": None,
                }
            )
        for factor in s2_factors:
            f_map = s2_by_arm_key[factor]
            metrics = compute_arm_metrics(list(f_map.values()))
            paired_vs_passive = (
                compute_paired_comparison(f_map, s2_ref_map, keys=s2_all_keys)
                if s2_ref_map
                else None
            )
            caller_paired = (
                compute_paired_comparison(f_map, s2_ref_map, keys=s2_caller_keys)
                if s2_ref_map
                else None
            )
            s2_table.append(
                {
                    "factor": factor,
                    "display_label": STAGE2_FACTOR_LABELS.get(factor, factor),
                    "is_reference": False,
                    "reference_arm": "passive",
                    "metrics": metrics,
                    "paired": paired_vs_passive,
                    "caller_paired": caller_paired,
                }
            )
            if s2_ref_map and paired_vs_passive is not None and caller_paired is not None:
                ctrl_ni = evaluate_control_non_inferiority(
                    f_map,
                    s2_ref_map,
                    s2_control_keys,
                    margin=control_margin,
                )
                s2_control_ni[factor] = ctrl_ni
                s2_gates.append(
                    evaluate_shipping_gate(
                        arm_name=factor,
                        stage="stage2",
                        arm_metrics=metrics,
                        required_pairs=required_pairs(f_map, s2_ref_map),
                        frozen=manifest_info["sha256_verified"],
                        overall_paired=paired_vs_passive,
                        caller_paired=caller_paired,
                        control_ni=ctrl_ni,
                    )
                )

    s2_strata_rows = list(s2_ref_map.values()) + [
        r for f in s2_factors for r in s2_by_arm_key[f].values()
    ]
    s2_categories = _ordered_categories(s2_strata_rows)
    s2_languages = _ordered_languages(s2_strata_rows)
    s2_by_category = (
        _stratified_analysis(
            s2_display_arms,
            "passive",
            s2_by_arm_key,
            s2_key_meta,
            s2_categories,
            meta_index=0,
            include_caller_combined=True,
        )
        if s2_factors and s2_ref_map
        else []
    )
    s2_by_language = (
        _stratified_analysis(
            s2_display_arms,
            "passive",
            s2_by_arm_key,
            s2_key_meta,
            s2_languages,
            meta_index=1,
            include_caller_combined=False,
        )
        if s2_factors and s2_ref_map
        else []
    )

    failure_catalog = build_failure_catalog(run_spec.label, all_rows)

    return {
        "label": run_spec.label,
        "provenance": provenance,
        "warnings": warnings,
        "stage1": {
            "reference_arm": s1_ref_arm,
            "arms": s1_arms,
            "table": s1_table,
            "by_category": s1_by_category,
            "by_language": s1_by_language,
            "control_non_inferiority": s1_control_ni,
        },
        "stage2": {
            "reference_arm": "passive",
            "factors": s2_factors,
            "has_facts_factor": "facts" in s2_factors,
            "table": s2_table,
            "by_category": s2_by_category,
            "by_language": s2_by_language,
            "control_non_inferiority": s2_control_ni,
        },
        "failure_catalog": failure_catalog,
        "shipping_gates": {
            "stage1": s1_gates,
            "stage2": s2_gates,
        },
    }


def _aggregate_shipping_gates(model_reports: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Aggregate shipping gate verdicts conservatively across all evaluated models."""
    grouped: dict[tuple[str, str], list[tuple[str, Mapping[str, Any]]]] = defaultdict(list)
    order: list[tuple[str, str]] = []
    for rep in model_reports:
        label = str(rep["label"])
        for stage_key in ("stage1", "stage2"):
            for gate in rep["shipping_gates"][stage_key]:
                pair = (stage_key, str(gate["arm"]))
                if pair not in grouped:
                    order.append(pair)
                grouped[pair].append((label, gate))

    summary: list[dict[str, Any]] = []
    for stage_key, arm_name in order:
        entries = grouped[(stage_key, arm_name)]
        verdicts = {label: str(gate["verdict"]) for label, gate in entries}
        if any(v == "BLOCKED" for v in verdicts.values()):
            overall = "BLOCKED"
        elif "INCOMPLETE" in verdicts.values():
            overall = "INCOMPLETE"
        elif verdicts and all(v == "DEFAULT_ON" for v in verdicts.values()):
            overall = "DEFAULT_ON"
        else:
            overall = "OPT_IN"
        summary.append(
            {
                "stage": stage_key,
                "arm": arm_name,
                "overall_verdict": overall,
                "per_model_verdicts": verdicts,
                "reasons": [
                    f"{label}: {reason}"
                    for label, gate in entries
                    for reason in gate["reasons"]
                ],
            }
        )
    return summary


def _aggregate_report_provenance(model_reports: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Aggregate runtime provenance across one or more evaluated model runs."""
    by_model = {str(rep["label"]): rep["provenance"] for rep in model_reports}
    if len(model_reports) == 1:
        p = dict(model_reports[0]["provenance"])
        p["by_model"] = by_model
        return p

    commits: set[str] = set()
    dirty_flags: set[bool] = set()
    tracked_dirty_flags: set[bool] = set()
    emp_items: list[dict[str, Any]] = []
    cfg_items: list[dict[str, Any]] = []
    prov_items: list[dict[str, Any]] = []
    all_matched_vals: list[bool] = []
    recorded_rows = 0
    matched_rows = 0
    mismatched_rows = 0
    ignored_rows = 0
    ignored_names: set[str] = set()
    rescore_source: dict[str, int] = {"repo": 0, "patch_only": 0, "none": 0}
    total_rows = 0

    for rep in model_reports:
        p = rep["provenance"]
        commits.update(p.get("git_commits") or ())
        dirty_flags.update(p.get("git_dirty") or ())
        if p.get("git_tracked_dirty") is not None:
            tracked_dirty_flags.add(bool(p["git_tracked_dirty"]))
        emp = p.get("effective_model_params")
        if isinstance(emp, Mapping):
            emp_items.append(dict(emp))
        elif isinstance(emp, list):
            emp_items.extend(dict(x) for x in emp if isinstance(x, Mapping))
        cfg = p.get("config_provenance")
        if isinstance(cfg, Mapping):
            cfg_items.append(dict(cfg))
        elif isinstance(cfg, list):
            cfg_items.extend(dict(x) for x in cfg if isinstance(x, Mapping))
        pr = p.get("provider_provenance")
        if isinstance(pr, Mapping):
            prov_items.append(dict(pr))
        elif isinstance(pr, list):
            prov_items.extend(dict(x) for x in pr if isinstance(x, Mapping))
        if p.get("effective_model_params_all_matched") is not None:
            all_matched_vals.append(bool(p["effective_model_params_all_matched"]))
        recorded_rows += int(p.get("effective_model_params_recorded_rows") or 0)
        matched_rows += int(p.get("effective_model_params_matched_rows") or 0)
        mismatched_rows += int(p.get("effective_model_params_mismatched_rows") or 0)
        ignored_rows += int(p.get("ignored_settings_rows") or 0)
        ignored_names.update(p.get("ignored_settings_names") or ())
        for k, v in (p.get("rescore_source") or {}).items():
            rescore_source[k] = rescore_source.get(k, 0) + int(v)
        total_rows += int(p.get("total_rows") or 0)

    unique_commits = sorted(commits)
    unique_emps = _dedupe_mappings(emp_items)
    unique_cfgs = _dedupe_mappings(cfg_items)
    unique_provs = _dedupe_mappings(prov_items)
    return {
        "git_commit": (
            unique_commits[0]
            if len(unique_commits) == 1
            else (", ".join(unique_commits) if unique_commits else None)
        ),
        "git_commits": unique_commits,
        "git_dirty": sorted(dirty_flags),
        "git_tracked_dirty": (
            True
            if True in tracked_dirty_flags
            else (False if False in tracked_dirty_flags else None)
        ),
        "effective_model_params": (
            unique_emps[0] if len(unique_emps) == 1 else (unique_emps or None)
        ),
        "effective_model_params_recorded_rows": recorded_rows,
        "effective_model_params_matched_rows": matched_rows,
        "effective_model_params_mismatched_rows": mismatched_rows,
        "effective_model_params_all_matched": (
            all(all_matched_vals) if all_matched_vals else None
        ),
        "ignored_settings_rows": ignored_rows,
        "ignored_settings_names": sorted(ignored_names),
        "config_provenance": unique_cfgs[0] if len(unique_cfgs) == 1 else (unique_cfgs or None),
        "provider_provenance": (
            unique_provs[0] if len(unique_provs) == 1 else (unique_provs or None)
        ),
        "rescore_source": rescore_source,
        "total_rows": total_rows,
        "by_model": by_model,
    }


def analyze_report(
    manifest_path: str | Path,
    runs: Sequence[ModelRunSpec],
    *,
    require_frozen: bool = True,
    control_margin: float = DEFAULT_CONTROL_MARGIN,
    cymbal_version: str | None = None,
    probe_host_cymbal: bool = True,
) -> dict[str, Any]:
    """Run full verified C2 statistical analysis across one or more model runs."""
    manifest_info = load_and_verify_manifest(manifest_path, require_frozen=require_frozen)
    model_reports = [
        analyze_run(
            run_spec,
            manifest_info,
            control_margin=control_margin,
            cymbal_version=cymbal_version,
            probe_host_cymbal=probe_host_cymbal,
        )
        for run_spec in runs
    ]
    all_failures = [
        entry for rep in model_reports for entry in rep["failure_catalog"]
    ]
    overall_gates = _aggregate_shipping_gates(model_reports)
    report_provenance = _aggregate_report_provenance(model_reports)
    return {
        "schema_version": "c2-report-1.0",
        "methodological_grounding": {
            "train_test_separation": (
                "ir-textbook p. 320 (passage 069dc983a616649ad3adc765): "
                "strict separation of dev tuning from frozen unseen test corpus."
            ),
            "stratified_evaluation": (
                "beir-guide lines 414-438 (passage 90905b05c622807ee5f8a78d): "
                "report heterogeneous benchmarks stratified by task category and language "
                "with paired CIs rather than collapsing into one opaque average."
            ),
        },
        "manifest": {k: v for k, v in manifest_info.items() if k != "cases_by_id"},
        "provenance": report_provenance,
        "control_margin": control_margin,
        "models": model_reports,
        "failure_catalog": all_failures,
        "overall_shipping_gates": overall_gates,
    }


# ---------------------------------------------------------------------------
# Markdown formatting helpers
# ---------------------------------------------------------------------------


def _fmt_rate(passed: int, total: int) -> str:
    if total == 0:
        return "n/a"
    return f"{passed}/{total} ({(passed / total) * 100.0:.1f}%)"


def _fmt_wilson(lo: float | None, hi: float | None) -> str:
    if lo is None or hi is None:
        return "n/a"
    return f"[{lo * 100.0:.1f}%, {hi * 100.0:.1f}%]"


def _fmt_signed_pct(val: float | None) -> str:
    if val is None:
        return "n/a"
    return f"{val * 100.0:+.1f}pp"


def _fmt_ci_pct(lo: float | None, hi: float | None) -> str:
    if lo is None or hi is None:
        return "n/a"
    return f"[{lo * 100.0:+.1f}pp, {hi * 100.0:+.1f}pp]"


def _fmt_p(p_val: float | None) -> str:
    if p_val is None:
        return "n/a"
    return f"{p_val:.4f}"


def _fmt_num(val: float | None, precision: int = 1) -> str:
    if val is None:
        return "n/a"
    return f"{val:.{precision}f}"


def _fmt_measured_mean(stat: Mapping[str, Any], precision: int = 0) -> str:
    mean = stat.get("mean")
    m = int(stat.get("measured_n") or 0)
    t = int(stat.get("total_n") or 0)
    if mean is None:
        return f"n/a (0/{t})"
    suffix = f" ({m}/{t})" if m < t else ""
    return f"{mean:.{precision}f}{suffix}"


def _fmt_paired_pct_delta(stat: Mapping[str, Any] | None) -> str:
    if stat is None:
        return "ref"
    m = int(stat["n_matched_pairs"])
    t = int(stat["n_total_pairs"])
    timeouts = int(stat["n_timeout_either"])
    pct = stat["delta_pct"]
    if pct is None:
        return f"n/a ({m}/{t})"
    notes = [f"{m}/{t}"]
    if timeouts > 0:
        notes.append(f"to={timeouts}")
    return f"{pct:+.1f}% ({', '.join(notes)})"


def _fmt_audit_rate(count: int, audit_ran: int) -> str:
    if audit_ran == 0:
        return f"{count}/0 (n/a)"
    return f"{count}/{audit_ran} ({(count / audit_ran) * 100.0:.1f}%)"


def _fmt_paired_wl(paired: Mapping[str, Any] | None) -> str:
    if paired is None:
        return "ref"
    treat_only = int(paired.get("treatment_only") or 0)
    ref_only = int(paired.get("reference_only") or 0)
    if treat_only > 0 or ref_only > 0:
        return (
            f"+{paired['wins']}/-{paired['losses']} "
            f"(n={paired['n_pairs']}, treat_only={treat_only}, ref_only={ref_only})"
        )
    return f"+{paired['wins']}/-{paired['losses']} (n={paired['n_pairs']})"


def _fmt_timeouts(metrics: Mapping[str, Any], paired: Mapping[str, Any] | None) -> str:
    total = int(metrics["timeouts"])
    if paired is None:
        return str(total)
    new_to = int(paired.get("new_timeouts") or 0)
    return f"{total} (new={new_to})"


def _append_pairing_notes(
    lines: list[str],
    table_rows: Sequence[Mapping[str, Any]],
    *,
    label_key: str,
) -> None:
    unmatched_notes: list[str] = []
    timeout_notes: list[str] = []
    for row in table_rows:
        paired = row.get("paired")
        if paired is None:
            continue
        name = row[label_key]
        treat_only = int(paired.get("treatment_only") or 0)
        ref_only = int(paired.get("reference_only") or 0)
        new_to = int(paired.get("new_timeouts") or 0)
        if treat_only > 0 or ref_only > 0:
            unmatched_notes.append(
                f"`{name}` (treatment_only={treat_only}, reference_only={ref_only})"
            )
        if new_to > 0:
            timeout_notes.append(f"`{name}` (new_timeouts={new_to})")
    if unmatched_notes:
        lines.append(f"> **Unmatched Attempts:** {', '.join(unmatched_notes)}")
        lines.append("")
    if timeout_notes:
        lines.append(f"> **Matched-Pair Timeout Regressions:** {', '.join(timeout_notes)}")
        lines.append("")


def _render_stratified_table(
    lines: list[str],
    title: str,
    strata: Sequence[Mapping[str, Any]],
    arms_order: Sequence[str],
    reference_arm: str,
    label_map: Mapping[str, str] | None = None,
) -> None:
    lines.append(f"#### {title}")
    lines.append("")
    if not strata:
        lines.append("_No stratified data available._")
        lines.append("")
        return

    header = ["Stratum", "n"]
    for arm in arms_order:
        disp = label_map.get(arm, arm) if label_map else arm
        if arm == reference_arm:
            header.append(f"`{disp}` (ref)")
        else:
            header.append(f"`{disp}` (pass; +w/-l, p)")
    lines.append("| " + " | ".join(header) + " |")
    lines.append("| " + " | ".join(["---", "---:"] + ["---"] * len(arms_order)) + " |")

    for entry in strata:
        row_cells = [f"`{entry['stratum']}`", str(entry["n_keys"])]
        for arm in arms_order:
            cell = entry["arms"][arm]
            m = cell["metrics"]
            rate_str = _fmt_rate(m["hidden_passed"], m["hidden_n"])
            paired = cell["paired"]
            if paired is None:
                row_cells.append(rate_str)
            else:
                row_cells.append(
                    f"{rate_str}; +{paired['wins']}/-{paired['losses']} "
                    f"({_fmt_signed_pct(paired['delta'])}, p={_fmt_p(paired['p_value'])})"
                )
        lines.append("| " + " | ".join(row_cells) + " |")
    lines.append("")


def _fmt_effective_params_summary(prov: Mapping[str, Any]) -> str:
    emp = prov.get("effective_model_params")
    if emp is None:
        return "n/a"
    if isinstance(emp, list):
        base = f"{len(emp)} distinct param sets"
    else:
        bits = []
        if emp.get("temperature") is not None:
            bits.append(f"temp={emp['temperature']}")
        if emp.get("max_tokens") is not None:
            bits.append(f"max_tok={emp['max_tokens']}")
        if emp.get("thinking_tokens") is not None:
            bits.append(f"thinking={emp['thinking_tokens']}")
        if emp.get("reasoning_effort") is not None:
            bits.append(f"reasoning={emp['reasoning_effort']}")
        base = ", ".join(bits) if bits else "recorded"
    matched = int(prov.get("effective_model_params_matched_rows") or 0)
    total = int(prov.get("total_rows") or 0)
    all_ok = prov.get("effective_model_params_all_matched")
    if all_ok is True:
        status = f"100% match ({matched}/{total})"
    elif all_ok is False:
        status = f"MISMATCH ({matched}/{total})"
    else:
        status = "row-level unrecorded"
    return f"{base} [{status}]"


def _fmt_config_provenance(cfg: Any) -> str:
    if cfg is None:
        return "n/a"
    if isinstance(cfg, list):
        return f"{len(cfg)} distinct configs"
    if isinstance(cfg, Mapping):
        bits = []
        if "config_file" in cfg:
            bits.append(f"config={cfg['config_file']}")
        if "default_model_settings" in cfg:
            bits.append(f"default_settings={cfg['default_model_settings']}")
        msf = cfg.get("model_settings_files")
        if isinstance(msf, list):
            bits.append(f"settings_files={len(msf)}")
        return ", ".join(bits) if bits else "recorded"
    return str(cfg)


def _fmt_provider_provenance(provider: Any) -> str:
    if provider is None:
        return "n/a"
    if isinstance(provider, list):
        return f"{len(provider)} providers"
    if isinstance(provider, Mapping):
        bits = []
        if provider.get("quantization"):
            bits.append(f"quant={provider['quantization']}")
        if provider.get("loaded_context_length") is not None:
            bits.append(f"loaded_ctx={provider['loaded_context_length']}")
        if provider.get("max_context_length") is not None:
            bits.append(f"max_ctx={provider['max_context_length']}")
        if provider.get("state"):
            bits.append(f"state={provider['state']}")
        return ", ".join(bits) if bits else "recorded"
    return str(provider)


def _fmt_rescore_source(rescore_src: Mapping[str, Any] | None) -> str:
    if not rescore_src:
        return "repo=0, patch_only=0, none=0"
    ordered = ["repo", "patch_only", "none"] + sorted(
        k for k in rescore_src if k not in ("repo", "patch_only", "none")
    )
    return ", ".join(f"{k}={int(rescore_src.get(k, 0))}" for k in ordered)


def _fmt_proposal_rate(passed: int, measured_n: int, total_n: int) -> str:
    if measured_n == 0:
        return "n/a (unmeasured)"
    base = _fmt_rate(passed, measured_n)
    if measured_n < total_n:
        return f"{base} [measured={measured_n}/{total_n}]"
    return base


def _render_proposal_acceptance_table(
    lines: list[str],
    title: str,
    table_rows: Sequence[Mapping[str, Any]],
    *,
    label_key: str,
) -> None:
    if not table_rows:
        return
    has_paired_acc1 = any(
        isinstance(row.get("paired"), Mapping)
        and isinstance(row["paired"].get("accepted_at_1"), Mapping)
        and int(row["paired"]["accepted_at_1"].get("n_pairs") or 0) > 0
        for row in table_rows
    )
    lines.append(f"#### {title}")
    lines.append("")
    if has_paired_acc1:
        lines.append(
            "| Arm / Factor | Measured Traces | Accepted@1 | Paired Accepted@1 vs Ref | "
            "Accepted@2 | Accepted@3 | Final Accepted |"
        )
        lines.append("| --- | ---: | --- | --- | --- | --- | --- |")
    else:
        lines.append(
            "| Arm / Factor | Measured Traces | Accepted@1 | Accepted@2 | Accepted@3 | Final Accepted |"
        )
        lines.append("| --- | ---: | --- | --- | --- | --- |")
    clustered_notes: list[str] = []
    for row in table_rows:
        m = row["metrics"]
        total_n = int(m["n"])
        measured_n = int(m.get("proposal_trace_measured_n") or 0)
        acc1 = _fmt_proposal_rate(
            int(m.get("accepted_at_1") or 0), int(m.get("accepted_at_1_n") or 0), total_n
        )
        acc2 = _fmt_proposal_rate(
            int(m.get("accepted_at_2") or 0), int(m.get("accepted_at_2_n") or 0), total_n
        )
        acc3 = _fmt_proposal_rate(
            int(m.get("accepted_at_3") or 0), int(m.get("accepted_at_3_n") or 0), total_n
        )
        final_str = _fmt_rate(
            int(m.get("final_accepted") or 0), int(m.get("final_accepted_n") or 0)
        )
        paired = row.get("paired")
        if isinstance(paired, Mapping):
            tc = paired.get("task_clustered")
            if isinstance(tc, Mapping) and tc.get("repeated_rounds"):
                clustered_notes.append(
                    f"`{row[label_key]}`: {_fmt_signed_pct(tc.get('mean_diff'))} "
                    f"{_fmt_ci_pct(tc.get('ci_low'), tc.get('ci_high'))} "
                    f"(tasks={tc['n_tasks']}, pairs={tc['n_pairs']}, "
                    f"task +w/-l=+{tc['task_wins']}/-{tc['task_losses']}, "
                    f"p={_fmt_p(tc.get('sign_p_value'))})"
                )
        if has_paired_acc1:
            if not isinstance(paired, Mapping):
                p_acc1_str = "ref"
            else:
                p_acc1 = paired.get("accepted_at_1")
                if not isinstance(p_acc1, Mapping) or int(p_acc1.get("n_pairs") or 0) == 0:
                    p_acc1_str = "n/a (unmeasured)"
                else:
                    p_acc1_str = (
                        f"+{p_acc1['wins']}/-{p_acc1['losses']} "
                        f"({_fmt_signed_pct(p_acc1['delta'])}, p={_fmt_p(p_acc1['p_value'])})"
                    )
            lines.append(
                f"| `{row[label_key]}` | {measured_n}/{total_n} | {acc1} | {p_acc1_str} | "
                f"{acc2} | {acc3} | {final_str} |"
            )
        else:
            lines.append(
                f"| `{row[label_key]}` | {measured_n}/{total_n} | {acc1} | {acc2} | {acc3} | {final_str} |"
            )
    lines.append("")
    if clustered_notes:
        lines.append(
            "> **Task-Clustered Paired Hidden-Pass (Repeated Rounds):** "
            + "; ".join(clustered_notes)
        )
        lines.append("")


def _render_auditor_axes_table(
    lines: list[str],
    title: str,
    table_rows: Sequence[Mapping[str, Any]],
    *,
    label_key: str,
) -> None:
    if not any(int(r["metrics"].get("audit_eligible_n") or 0) > 0 for r in table_rows):
        return
    lines.append(f"#### {title}")
    lines.append("")
    lines.append(
        "| Arm | Hidden Pass (Patch Quality) | Audit Pass (Auth Rate) | "
        "False Approvals | False Abstentions (UNKNOWN on Valid) | Strict Accepted |"
    )
    lines.append("| --- | --- | --- | --- | --- | --- |")
    for row in table_rows:
        m = row["metrics"]
        hidden_str = _fmt_rate(int(m["hidden_passed"]), int(m["hidden_n"]))
        audit_elig = int(m.get("audit_eligible_n") or 0)
        audit_pass_str = (
            _fmt_rate(int(m["audit_pass_count"]), audit_elig) if audit_elig else "n/a"
        )
        fa_str = _fmt_audit_rate(int(m["false_approval_count"]), int(m["audit_ran"]))
        fab_elig = int(m.get("false_abstention_eligible_n") or 0)
        fab_str = (
            _fmt_rate(int(m["false_abstention_count"]), fab_elig) if fab_elig else "n/a"
        )
        strict_str = _fmt_rate(int(m["strict_accepted"]), int(m["strict_accepted_n"]))
        lines.append(
            f"| `{row[label_key]}` | {hidden_str} | {audit_pass_str} | "
            f"{fa_str} | {fab_str} | {strict_str} |"
        )
    lines.append("")


def _render_timeout_censoring_table(
    lines: list[str],
    title: str,
    table_rows: Sequence[Mapping[str, Any]],
    *,
    label_key: str,
) -> None:
    if not any(int(r["metrics"].get("timeout_count") or 0) > 0 for r in table_rows):
        return
    lines.append(f"#### {title}")
    lines.append("")
    lines.append(
        "| Arm / Factor | Timeouts (Rate) | ITT Latency Mean / p50 (s) | "
        "Non-Timeout n | Non-Timeout Mean / p50 (s) |"
    )
    lines.append("| --- | --- | ---: | ---: | ---: |")
    for row in table_rows:
        m = row["metrics"]
        to_str = _fmt_rate(int(m["timeout_count"]), int(m["n"]))
        itt_str = (
            f"{_fmt_num(m['latency_seconds']['mean'], 1)} / "
            f"{_fmt_num(m['latency_seconds']['p50'], 1)}"
        )
        nt_str = (
            f"{_fmt_num(m['non_timeout_seconds_mean'], 1)} / "
            f"{_fmt_num(m['non_timeout_seconds_p50'], 1)}"
        )
        lines.append(
            f"| `{row[label_key]}` | {to_str} | {itt_str} | "
            f"{int(m['non_timeout_n'])} | {nt_str} |"
        )
    lines.append("")


def render_markdown(report: Mapping[str, Any]) -> str:
    """Render the complete Issue #5 Section C2 stratified statistical report as Markdown."""
    manifest = report["manifest"]
    lines: list[str] = []

    lines.append("# Issue #5 Section C2 — Stratified Replay Evaluation Report")
    lines.append("")
    lines.append(
        "> **Methodological Grounding:** Strict separation of development tuning from the frozen "
        "unseen test corpus (`ir-textbook`, p. 320, `069dc983a616649ad3adc765`), and mandatory "
        "stratified reporting by task category and language rather than collapsing heterogeneous "
        "strata into one opaque average (`beir-guide`, lines 414-438, `90905b05c622807ee5f8a78d`)."
    )
    lines.append("")

    # 1. Manifest verification
    lines.append("## 1. Frozen Manifest Verification")
    lines.append("")
    lines.append("| Field | Value |")
    lines.append("| --- | --- |")
    lines.append(f"| **Manifest Path** | `{manifest['manifest_path']}` |")
    lines.append(f"| **Preregistration ID** | `{manifest['preregistration_id']}` |")
    lines.append(f"| **Protocol Version** | `{manifest['protocol_version']}` |")
    lines.append(f"| **Registered At** | `{manifest['registered_at']}` |")
    lines.append(f"| **Frozen** | `{str(manifest['frozen']).lower()}` |")
    lines.append(f"| **Declared `manifest_sha256`** | `{manifest['declared_sha256']}` |")
    lines.append(f"| **Computed `manifest_sha256`** | `{manifest['computed_sha256']}` |")
    lines.append(
        f"| **Digest Verified** | `{'PASS' if manifest['sha256_verified'] else 'UNVERIFIED'}` |"
    )
    lines.append(f"| **Total Tasks** | `{manifest['case_count']}` |")
    cat_summary = ", ".join(
        f"{c}={manifest['category_counts'].get(c, 0)}"
        for c in CATEGORY_ORDER
        if c in manifest["category_counts"]
    )
    lang_summary = ", ".join(
        f"{lg}={manifest['language_counts'].get(lg, 0)}"
        for lg in LANGUAGE_ORDER
        if lg in manifest["language_counts"]
    )
    lines.append(f"| **Category Balance** | `{cat_summary}` |")
    lines.append(f"| **Language Balance** | `{lang_summary}` |")
    lines.append("")

    # 2. Run metadata
    lines.append("## 2. Run Metadata & Provenance")
    lines.append("")
    lines.append(
        "| Run Label | Model | Git Commit | Python | Seed | `map_tokens` | Cymbal | Rows |"
    )
    lines.append("| --- | --- | --- | --- | --- | --- | --- | ---: |")
    for mrep in report["models"]:
        prov = mrep["provenance"]
        model_str = ", ".join(prov["models"]) or "n/a"
        commit_str = ", ".join(c[:12] for c in prov["git_commits"]) or "n/a"
        if True in prov["git_dirty"]:
            commit_str += " (dirty)"
        py_str = ", ".join(prov["python_versions"]) or "n/a"
        seed_str = ", ".join(str(s) for s in prov["seeds"]) or "n/a"
        map_str = ", ".join(str(mt) for mt in prov["map_tokens"]) or "n/a"
        lines.append(
            f"| `{prov['label']}` | `{model_str}` | `{commit_str}` | `{py_str}` | "
            f"`{seed_str}` | `{map_str}` | `{prov['cymbal_version']}` | {prov['total_rows']} |"
        )
    lines.append("")

    # 2b. Provenance & Runtime Integrity
    lines.append("## Provenance & Runtime Integrity")
    lines.append("")
    lines.append(
        "| Run Label | Git Commit & Tracked Dirty | Effective Model Params | "
        "Ignored Settings Rows | Config Provenance | Provider Provenance | Rescore Source |"
    )
    lines.append("| --- | --- | --- | ---: | --- | --- | --- |")
    for mrep in report["models"]:
        prov = mrep["provenance"]
        commit_short = ", ".join(c[:12] for c in prov.get("git_commits") or ()) or "n/a"
        td = prov.get("git_tracked_dirty")
        td_str = "n/a" if td is None else f"tracked_dirty={td}"
        ign_rows = int(prov.get("ignored_settings_rows") or 0)
        ign_names = prov.get("ignored_settings_names") or []
        ign_str = f"{ign_rows} ({', '.join(ign_names)})" if ign_rows and ign_names else str(ign_rows)
        lines.append(
            f"| `{prov['label']}` | `{commit_short}` ({td_str}) | "
            f"`{_fmt_effective_params_summary(prov)}` | {ign_str} | "
            f"`{_fmt_config_provenance(prov.get('config_provenance'))}` | "
            f"`{_fmt_provider_provenance(prov.get('provider_provenance'))}` | "
            f"`{_fmt_rescore_source(prov.get('rescore_source'))}` |"
        )
    lines.append("")

    # 3. Per-model sections
    for idx, mrep in enumerate(report["models"], start=1):
        label = mrep["label"]
        lines.append(f"## 3.{idx}. Model Evaluation: `{label}`")
        lines.append("")
        if mrep["warnings"]:
            for warn in mrep["warnings"]:
                lines.append(f"> **Warning:** {warn}")
            lines.append("")

        # Stage 1 table
        s1 = mrep["stage1"]
        lines.append(
            "### Stage 1 — Five Context/Audit Arms (`builtin`, `read-range=off`, `facts=off`)"
        )
        lines.append("")
        if not s1["table"]:
            lines.append("_No Stage 1 JSONL rows provided._")
            lines.append("")
        else:
            lines.append(
                "_Aggregate 30-task metrics are descriptive context only; interpret jointly "
                "with the stratified Category and Language tables below._"
            )
            lines.append("")
            lines.append(
                "| Arm | Hidden Pass | Wilson 95% CI | Paired vs Ref (+w/-l) | "
                "Diff (Newcombe 95% CI) | McNemar p | False Approvals | UNKNOWN Verdicts | "
                "Mean 1st-Prompt | Mean Cum-Prompt | Mean Compl | Mean Calls / Refl | "
                "Latency p50 / p95 (s) | Timeouts (New) |"
            )
            lines.append(
                "| --- | --- | --- | --- | --- | ---: | --- | --- | ---: | ---: | ---: | "
                "---: | ---: | ---: |"
            )
            for row in s1["table"]:
                m = row["metrics"]
                p = row["paired"]
                paired_wl = _fmt_paired_wl(p)
                paired_ci = (
                    "ref"
                    if p is None
                    else f"{_fmt_signed_pct(p['delta'])} {_fmt_ci_pct(p['ci_low'], p['ci_high'])}"
                )
                p_str = "ref" if p is None else _fmt_p(p["p_value"])
                fa_str = _fmt_audit_rate(m["false_approval_count"], m["audit_ran"])
                unk_str = _fmt_audit_rate(m["unknown_row_count"], m["audit_ran"])
                if m["unknown_verdict_count"] > m["unknown_row_count"]:
                    unk_str += f" [{m['unknown_verdict_count']}v]"
                calls_refl = (
                    f"{_fmt_num(m['editor_calls']['mean'], 2)} / "
                    f"{_fmt_num(m['reflections']['mean'], 2)}"
                )
                lat_p50_p95 = (
                    f"{_fmt_num(m['latency_seconds']['p50'], 1)} / "
                    f"{_fmt_num(m['latency_seconds']['p95'], 1)}"
                )
                lines.append(
                    f"| `{row['arm']}` | {_fmt_rate(m['hidden_passed'], m['hidden_n'])} | "
                    f"{_fmt_wilson(m['wilson_ci_low'], m['wilson_ci_high'])} | "
                    f"{paired_wl} | {paired_ci} | {p_str} | {fa_str} | {unk_str} | "
                    f"{_fmt_measured_mean(m['first_prompt_tokens'])} | "
                    f"{_fmt_measured_mean(m['cumulative_prompt_tokens'])} | "
                    f"{_fmt_measured_mean(m['completion_tokens'])} | "
                    f"{calls_refl} | {lat_p50_p95} | {_fmt_timeouts(m, p)} |"
                )
            lines.append("")
            _append_pairing_notes(lines, s1["table"], label_key="arm")
            _render_proposal_acceptance_table(
                lines,
                "Stage 1 — Proposal-Level Acceptance (Accepted@1/2/3 vs. Final Accepted)",
                s1["table"],
                label_key="arm",
            )
            _render_auditor_axes_table(
                lines,
                "Stage 1 — 4-Axis Auditor Breakdown",
                s1["table"],
                label_key="arm",
            )
            _render_timeout_censoring_table(
                lines,
                "Stage 1 — Timeout Censoring Sensitivity (ITT vs. Non-Timed-Out Latency)",
                s1["table"],
                label_key="arm",
            )

            _render_stratified_table(
                lines,
                "Stage 1 — Stratified by Category (Never Collapsing Heterogeneous Strata)",
                s1["by_category"],
                s1["arms"],
                s1["reference_arm"],
            )
            _render_stratified_table(
                lines,
                "Stage 1 — Stratified by Language (All Covered Languages)",
                s1["by_language"],
                s1["arms"],
                s1["reference_arm"],
            )

        # Stage 2 table
        s2 = mrep["stage2"]
        lines.append("### Stage 2 — One-Factor-at-a-Time Ablations vs. Stage 1 `passive`")
        lines.append("")
        if not s2["factors"]:
            lines.append("_No Stage 2 ablation JSONL rows provided._")
            lines.append("")
        else:
            if s2["has_facts_factor"]:
                lines.append(
                    "> **Scope Note (`facts=on`):** Unseeded replay repositories have no "
                    "pre-seeded facts store (`seed_facts=()`), so `facts=on` here measures "
                    "zero-regression and empty-store token/latency overhead only. Positive "
                    "fact-retrieval lift is evaluated separately on seeded convention suites."
                )
                lines.append("")
            lines.append(
                "| Factor | Hidden Pass | Wilson 95% CI | Paired vs `passive` (+w/-l) | "
                "Diff (Newcombe 95% CI) | McNemar p | Paired 1st-Prompt Delta | "
                "Paired Total-Tok Delta | Paired Latency Delta | Latency p50 / p95 (s) | "
                "Timeouts (New) |"
            )
            lines.append(
                "| --- | --- | --- | --- | --- | ---: | --- | --- | --- | ---: | ---: |"
            )
            for row in s2["table"]:
                m = row["metrics"]
                p = row["paired"]
                paired_wl = _fmt_paired_wl(p)
                paired_ci = (
                    "ref"
                    if p is None
                    else f"{_fmt_signed_pct(p['delta'])} {_fmt_ci_pct(p['ci_low'], p['ci_high'])}"
                )
                p_str = "ref" if p is None else _fmt_p(p["p_value"])
                d_first = _fmt_paired_pct_delta(p["first_prompt_tokens"] if p else None)
                d_tok = _fmt_paired_pct_delta(p["total_tokens"] if p else None)
                d_lat = _fmt_paired_pct_delta(p["latency_seconds"] if p else None)
                lat_p50_p95 = (
                    f"{_fmt_num(m['latency_seconds']['p50'], 1)} / "
                    f"{_fmt_num(m['latency_seconds']['p95'], 1)}"
                )
                lines.append(
                    f"| `{row['display_label']}` | "
                    f"{_fmt_rate(m['hidden_passed'], m['hidden_n'])} | "
                    f"{_fmt_wilson(m['wilson_ci_low'], m['wilson_ci_high'])} | "
                    f"{paired_wl} | {paired_ci} | {p_str} | {d_first} | {d_tok} | {d_lat} | "
                    f"{lat_p50_p95} | {_fmt_timeouts(m, p)} |"
                )
            lines.append("")
            _append_pairing_notes(lines, s2["table"], label_key="display_label")
            _render_proposal_acceptance_table(
                lines,
                "Stage 2 — Proposal-Level Acceptance (Accepted@1/2/3 vs. Final Accepted)",
                s2["table"],
                label_key="display_label",
            )
            _render_timeout_censoring_table(
                lines,
                "Stage 2 — Timeout Censoring Sensitivity (ITT vs. Non-Timed-Out Latency)",
                s2["table"],
                label_key="display_label",
            )

            has_s2_ref = any(r["is_reference"] for r in s2["table"])
            s2_arms_order = (["passive"] if has_s2_ref else []) + s2["factors"]
            _render_stratified_table(
                lines,
                "Stage 2 — Stratified by Category",
                s2["by_category"],
                s2_arms_order,
                "passive",
                label_map=STAGE2_FACTOR_LABELS,
            )
            _render_stratified_table(
                lines,
                "Stage 2 — Stratified by Language",
                s2["by_language"],
                s2_arms_order,
                "passive",
                label_map=STAGE2_FACTOR_LABELS,
            )

        # Control non-inferiority section
        lines.append(f"### Control Non-Inferiority Check (`{label}`)")
        lines.append("")
        ni_rows: list[tuple[str, str, Mapping[str, Any]]] = []
        for arm, ni in s1["control_non_inferiority"].items():
            ni_rows.append(("Stage 1", arm, ni))
        for factor, ni in s2["control_non_inferiority"].items():
            ni_rows.append(("Stage 2", STAGE2_FACTOR_LABELS.get(factor, factor), ni))

        if not ni_rows:
            lines.append("_No paired control-stratum comparisons available._")
            lines.append("")
        else:
            lines.append(
                "| Stage | Arm / Factor | n | +w/-l (net reg) | Paired Diff (95% CI) | "
                "1-Sided 95% UB (Reg Rate) | Clopper-Pearson 95% CI | Catastrophic | "
                "Operational Gate | Strict CI Gate |"
            )
            lines.append(
                "| --- | --- | ---: | --- | --- | ---: | --- | ---: | --- | --- |"
            )
            for stg, name, ni in ni_rows:
                ub = (
                    f"{ni['one_sided_95_upper_bound'] * 100.0:.1f}%"
                    if ni["one_sided_95_upper_bound"] is not None
                    else "n/a"
                )
                cp = _fmt_wilson(ni["clopper_pearson_95_low"], ni["clopper_pearson_95_high"])
                op_str = "PASS" if ni["operational_pass"] else "FAIL"
                ci_str = "PASS" if ni["ci_non_inferior"] else "UNDERPOWERED/FAIL"
                lines.append(
                    f"| {stg} | `{name}` | {ni['n_pairs']} | "
                    f"+{ni['wins']}/-{ni['losses']} ({ni['net_regressions']}) | "
                    f"{_fmt_signed_pct(ni['delta'])} {_fmt_ci_pct(ni['ci_low'], ni['ci_high'])} | "
                    f"{ub} | {cp} | {ni['catastrophic_failures']} | {op_str} | {ci_str} |"
                )
            lines.append("")
            lines.append(
                "> **Sample-Size Power Limitation:** On `n = 10` control tasks, even `0/10` "
                "paired regressions has an exact one-sided 95% upper confidence bound of `25.9%` "
                "(two-sided Clopper-Pearson `[0.0%, 30.8%]`), and `1/10` regressions has an "
                "upper bound of `39.4%`. Passing the operational `<= 1/10` tolerance is **never** "
                "proof of zero degradation; bounding true regression rate below `5%` at 95% "
                "confidence with `0` losses requires `n >= 59` independent control tasks."
            )
            lines.append("")

    # 4. Failure catalog
    lines.append("## 4. Failure, Timeout, False-Approval & UNKNOWN Verdict Catalog")
    lines.append("")
    failures = report["failure_catalog"]
    if not failures:
        lines.append(
            "_No failures, timeouts, audit false approvals, or UNKNOWN verdicts observed._"
        )
        lines.append("")
    else:
        tag_counts: Counter[str] = Counter()
        for item in failures:
            for tag in item["tags"]:
                tag_counts[tag] += 1
        summary_bits = ", ".join(f"`{k}={v}`" for k, v in sorted(tag_counts.items()))
        lines.append(
            f"**Observed anomaly counts:** {summary_bits} "
            f"(total flagged rows: {len(failures)})"
        )
        lines.append("")
        lines.append(
            "| Model | Stage | Arm | Case ID | Category | Language | Flags | "
            "Hidden | Smoke | Audit | Commit | Exit | Seconds |"
        )
        lines.append(
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | ---: | ---: |"
        )
        for item in failures:
            exit_str = item["exit"] if item["exit"] is not None else "n/a"
            lines.append(
                f"| `{item['model_label']}` | {item['stage']} | `{item['arm']}` | "
                f"`{item['case_id']}` | `{item['category']}` | `{item['language']}` | "
                f"`{', '.join(item['tags'])}` | {item['hidden_outcome']} | "
                f"{item['smoke_outcome']} | {item['audit_outcome']} | "
                f"{item['commit_outcome']} | {exit_str} | "
                f"{_fmt_num(item['seconds'], 1)} |"
            )
        lines.append("")

    # 5. Explicit Opt-In vs Default-On Shipping Gate Verdict
    lines.append("## 5. Shipping Gate Verdict (`OPT_IN`, `DEFAULT_ON`, `BLOCKED`, or `INCOMPLETE`)")
    lines.append("")
    gates = report["overall_shipping_gates"]
    if not gates:
        lines.append("_No treatment comparisons available to adjudicate shipping gates._")
        lines.append("")
    else:
        lines.append(
            "| Stage | Candidate | Overall Verdict | Per-Model Verdicts | Evidence Rationale |"
        )
        lines.append("| --- | --- | --- | --- | --- |")
        for gate in gates:
            per_model = ", ".join(
                f"`{ml}={v}`" for ml, v in sorted(gate["per_model_verdicts"].items())
            )
            rationale = "; ".join(gate["reasons"])
            lines.append(
                f"| {gate['stage']} | `{gate['arm']}` | **{gate['overall_verdict']}** | "
                f"{per_model} | {rationale} |"
            )
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def parse_run_spec(raw: str) -> ModelRunSpec:
    """Parse ``LABEL:STAGE1[:STAGE2_CSV]`` into a ``ModelRunSpec``."""
    parts = raw.split(":", 2)
    if len(parts) < 2:
        raise ValueError(
            f"Invalid --run specification {raw!r}; expected LABEL:STAGE1[:STAGE2_CSV]"
        )
    label = parts[0].strip()
    if not label:
        raise ValueError(f"Empty model label in --run specification {raw!r}")
    stage1_raw = [p.strip() for p in parts[1].split(",") if p.strip()]
    stage2_raw = [p.strip() for p in parts[2].split(",") if p.strip()] if len(parts) == 3 else []
    if not stage1_raw and not stage2_raw:
        raise ValueError(f"--run {raw!r} must include at least one Stage 1 or Stage 2 JSONL path")
    return ModelRunSpec(
        label=label,
        stage1_paths=tuple(Path(p) for p in stage1_raw),
        stage2_paths=tuple(Path(p) for p in stage2_raw),
    )


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Generate the Issue #5 Section C2 stratified statistical evaluation report "
            "from frozen manifest and Stage 1 / Stage 2 replay trial JSONLs."
        )
    )
    parser.add_argument(
        "--manifest",
        required=True,
        type=Path,
        help="Path to frozen replay corpus manifest JSON.",
    )
    parser.add_argument(
        "--stage1-jsonl",
        action="append",
        default=[],
        type=Path,
        help="Path to Stage 1 JSONL file (repeatable).",
    )
    parser.add_argument(
        "--stage2-jsonl",
        action="append",
        default=[],
        type=Path,
        help="Path to Stage 2 ablation JSONL file (repeatable for cymbal, readrange, facts).",
    )
    parser.add_argument(
        "--model-label",
        default=None,
        help="Display label for the model when using --stage1-jsonl / --stage2-jsonl.",
    )
    parser.add_argument(
        "--run",
        action="append",
        default=[],
        metavar="LABEL:STAGE1[:STAGE2_CSV]",
        help=(
            "Repeatable multi-model run specification: LABEL:STAGE1_JSONL[:STAGE2_CSV]. "
            "Cannot be combined with --stage1-jsonl / --stage2-jsonl."
        ),
    )
    parser.add_argument(
        "--out-md",
        required=True,
        type=Path,
        help="Output path for the Markdown report.",
    )
    parser.add_argument(
        "--out-json",
        default=None,
        type=Path,
        help="Optional output path for the structured JSON report.",
    )
    parser.add_argument(
        "--control-margin",
        type=float,
        default=DEFAULT_CONTROL_MARGIN,
        help=f"Preregistered control non-inferiority margin (default: {DEFAULT_CONTROL_MARGIN}).",
    )
    parser.add_argument(
        "--cymbal-version",
        default=None,
        help="Optional explicit cymbal version string for run metadata.",
    )
    parser.add_argument(
        "--allow-unfrozen",
        action="store_true",
        help="Allow analyzing an unfrozen draft manifest (still checks manifest_sha256 if set).",
    )
    return parser


def _infer_single_model_label(paths: Sequence[Path]) -> str:
    for path in paths:
        sidecar = load_sidecar_metadata(path)
        if sidecar and sidecar.get("model"):
            return str(sidecar["model"])
    for path in paths:
        rows = heldout.load_results(path)
        for row in rows:
            if row.get("model"):
                return str(row["model"])
    return "model"


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    has_single = bool(args.stage1_jsonl or args.stage2_jsonl)
    has_runs = bool(args.run)
    if has_single and has_runs:
        parser.error("Use either --run or --stage1-jsonl/--stage2-jsonl, not both.")
    if not has_single and not has_runs:
        parser.error("Provide at least one --stage1-jsonl/--stage2-jsonl or --run input.")

    runs: list[ModelRunSpec] = []
    if has_runs:
        for spec_str in args.run:
            try:
                runs.append(parse_run_spec(spec_str))
            except ValueError as exc:
                parser.error(str(exc))
    else:
        all_paths = list(args.stage1_jsonl) + list(args.stage2_jsonl)
        label = args.model_label or _infer_single_model_label(all_paths)
        runs.append(
            ModelRunSpec(
                label=label,
                stage1_paths=tuple(args.stage1_jsonl),
                stage2_paths=tuple(args.stage2_jsonl),
            )
        )

    report = analyze_report(
        args.manifest,
        runs,
        require_frozen=not args.allow_unfrozen,
        control_margin=args.control_margin,
        cymbal_version=args.cymbal_version,
    )
    markdown = render_markdown(report)

    args.out_md.parent.mkdir(parents=True, exist_ok=True)
    args.out_md.write_text(markdown, encoding="utf-8")
    if args.out_json is not None:
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_json.write_text(
            json.dumps(report, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
