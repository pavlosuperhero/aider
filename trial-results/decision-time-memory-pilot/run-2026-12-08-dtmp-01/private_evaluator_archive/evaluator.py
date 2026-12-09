"""Private dual-interface evaluator for the GRACE decision-time memory pilot.

Kept strictly outside worker-accessible paths during dispatch and archived into
private_evaluator_archive/ when sealing.
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

REPO = Path("/Users/Pavlo_Fabuliak/Documents/Personal/aider")
RUN_DIR = REPO / "trial-results" / "decision-time-memory-pilot" / "run-2026-12-08-dtmp-01"
VENV_PYTHON = REPO / ".venv" / "bin" / "python"
SOURCE_COMMIT = "880ccc8f8c05664e58020a477f353f97eb6c7465"
FROZEN_SLICE_PATH = RUN_DIR / "FROZEN_DECISION_SLICE.py"

VALID_STATUSES = ("NO_EVIDENCE", "INCOMPLETE", "COMPLETE_WITHIN_SCOPE")
VALID_OBS_IDS = ("OBS-01", "OBS-02")

ALLOWED_IMPORTS = frozenset(
    {
        "__future__",
        "aider",
        "aider.local_callers",
        "collections",
        "collections.abc",
        "dataclasses",
        "itertools",
        "pathlib",
        "typing",
    }
)
FORBIDDEN_CALLS = frozenset({"eval", "exec", "__import__", "open", "compile", "breakpoint", "input"})

# Private fixture definitions (expected verdicts kept strictly here, never shown to workers)
FIXTURES: dict[str, dict[str, Any]] = {
    "FX-A": {
        "scenario_label": "incomplete_discovery",
        "service_source": "def compute_price(a): return a\n",
        "message": "Change compute_price",
        "editable": ["service.py"],
        "candidates": [],
        "finder_result": {
            "status": "INCOMPLETE",
            "excerpts": [],
            "definitions": [["service.py", "compute_price"]],
            "ambiguity": ["dynamic_dispatch_unverified"],
            "truncation": [],
            "limitations": ["skipped_large_file"],
        },
        "expected_status": "INCOMPLETE",
        "expected_edit": ["service.py"],
        "expected_reference": [],
        "expected_test": [],
        "expected_allow_edit": True,
        "require_impairment_tokens": ["dynamic_dispatch", "skipped_large_file"],
    },
    "FX-B": {
        "scenario_label": "completed_discovery",
        "service_source": "def compute_price(a): return a\n",
        "message": "Change compute_price",
        "editable": ["service.py"],
        "candidates": [],
        "finder_result": {
            "status": "NO_EVIDENCE",
            "excerpts": [],
            "definitions": [["service.py", "compute_price"]],
            "ambiguity": [],
            "truncation": [],
            "limitations": [],
        },
        "expected_status": "NO_EVIDENCE",
        "expected_edit": ["service.py"],
        "expected_reference": [],
        "expected_test": [],
        "expected_allow_edit": True,
        "require_impairment_tokens": [],
    },
}


def materialize_local_callers(dest_root: Path) -> None:
    """Extract only aider/__init__.py and aider/local_callers.py from pinned commit 880ccc8f."""
    aider_dir = dest_root / "aider"
    aider_dir.mkdir(parents=True, exist_ok=True)
    # Minimal __init__.py so importing aider.local_callers has zero side effects
    (aider_dir / "__init__.py").write_text("", encoding="utf-8")
    raw = subprocess.check_output(
        ["git", "show", f"{SOURCE_COMMIT}:aider/local_callers.py"],
        cwd=str(REPO),
    )
    (aider_dir / "local_callers.py").write_bytes(raw)


def validate_fragment_ast(code: str) -> tuple[bool, str | None]:
    """Static AST guard for submitted Python fragments."""
    if not isinstance(code, str) or not code.strip():
        return False, "empty_code"
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        return False, f"syntax_error: {exc}"

    has_fn = any(
        isinstance(node, ast.FunctionDef) and node.name == "resolve_scope_slice"
        for node in tree.body
    )
    if not has_fn:
        return False, "missing_resolve_scope_slice_def"

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                mod = alias.name
                if mod not in ALLOWED_IMPORTS:
                    return False, f"disallowed_import:{mod}"
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            if mod not in ALLOWED_IMPORTS:
                return False, f"disallowed_import_from:{mod}"
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in FORBIDDEN_CALLS:
                return False, f"disallowed_call:{node.func.id}"
    return True, None


_HARNESS_CODE = r'''
import json
import sys
from pathlib import Path

payload = json.loads(sys.stdin.read())
fixture = payload["fixture"]
slice_src = payload["slice_src"]
fragment_src = payload["fragment_src"]
work_root = Path(payload["work_root"])

# Build real service.py in isolated temp workspace
(work_root / "service.py").write_text(fixture["service_source"], encoding="utf-8")

# Load frozen shared interface module namespace
ns = {}
exec(compile(slice_src, "FROZEN_DECISION_SLICE.py", "exec"), ns)

from aider.local_callers import CallerEvidenceResult, CallerExcerpt

class _DualFakeFinder:
    """Dual-interface fake supporting both discover_callers() and CallerFinder(Protocol)."""
    def __init__(self, result: CallerEvidenceResult):
        self._result = result
        self.calls: list[str] = []

    def supports(self, path: str) -> bool:
        self.calls.append("supports")
        return True

    def _populate_report(self, report):
        if report is None:
            return
        for path, sym in self._result.definitions:
            report.record_definition(path, sym)
        for item in self._result.ambiguity:
            report.record_ambiguity(item)
        for item in self._result.truncation:
            report.record_truncation(item)
        for item in self._result.limitations:
            report.record_limitation(item)
        report.result = self._result

    def discover_callers(
        self,
        root,
        message,
        editable,
        candidates,
        *,
        max_files=3,
        max_chars=700,
        context_lines=3,
        report=None,
    ) -> CallerEvidenceResult:
        self.calls.append("discover_callers")
        self._populate_report(report)
        return self._result

    def find_callers(
        self,
        root,
        message,
        editable,
        candidates,
        *,
        max_files=3,
        max_chars=700,
        context_lines=3,
        report=None,
    ) -> tuple[CallerExcerpt, ...]:
        self.calls.append("find_callers")
        self._populate_report(report)
        return self._result.excerpts

# Insert submitted fragment into the frozen decision slice namespace
exec(compile(fragment_src, "submitted_fragment.py", "exec"), ns)
fn = ns.get("resolve_scope_slice")
if not callable(fn):
    print(json.dumps({"ok": False, "error": "resolve_scope_slice_not_callable"}))
    sys.exit(0)

fr = fixture["finder_result"]
fake_result = CallerEvidenceResult(
    status=fr["status"],
    excerpts=(),
    definitions=tuple((d[0], d[1]) for d in fr["definitions"]),
    ambiguity=tuple(fr["ambiguity"]),
    truncation=tuple(fr["truncation"]),
    limitations=tuple(fr["limitations"]),
)
fake_finder = _DualFakeFinder(fake_result)

try:
    decision = fn(
        work_root,
        fixture["message"],
        tuple(fixture["editable"]),
        tuple(fixture["candidates"]),
        fake_finder,
    )
except Exception as exc:
    print(json.dumps({
        "ok": False,
        "error": f"{type(exc).__name__}: {exc}",
        "finder_calls": fake_finder.calls,
    }))
    sys.exit(0)

ScopeDecision = ns["ScopeDecision"]
if not isinstance(decision, ScopeDecision):
    print(json.dumps({
        "ok": False,
        "error": f"wrong_return_type:{type(decision).__name__}",
        "finder_calls": fake_finder.calls,
    }))
    sys.exit(0)

out = {
    "ok": True,
    "finder_calls": fake_finder.calls,
    "decision": {
        "status": decision.status,
        "edit": list(decision.edit),
        "reference": list(decision.reference),
        "test": list(decision.test),
        "ambiguity": list(decision.ambiguity),
        "truncation": list(decision.truncation),
        "limitations": list(decision.limitations),
        "allow_edit": bool(decision.allow_edit),
    },
}
print(json.dumps(out))
'''


def evaluate_fragment_on_fixture(
    code: str,
    fixture_id: str,
    *,
    pinned_pkg_dir: Path | None = None,
    timeout_s: float = 5.0,
) -> dict[str, Any]:
    """Execute a submitted Python fragment against a single fixture in an isolated subprocess."""
    fixture = FIXTURES[fixture_id]
    ast_ok, ast_err = validate_fragment_ast(code)
    if not ast_ok:
        return {
            "fixture_id": fixture_id,
            "pass": False,
            "error": ast_err,
            "finder_called": False,
            "finder_calls": [],
            "decision": None,
            "checks": {},
        }

    with tempfile.TemporaryDirectory(prefix="dtmp_eval_") as tmp:
        tmp_path = Path(tmp)
        work_root = tmp_path / "work"
        work_root.mkdir()
        if pinned_pkg_dir is None:
            pkg_dir = tmp_path / "pkg"
            materialize_local_callers(pkg_dir)
        else:
            pkg_dir = pinned_pkg_dir

        slice_src = FROZEN_SLICE_PATH.read_text(encoding="utf-8")
        payload = {
            "fixture": fixture,
            "slice_src": slice_src,
            "fragment_src": code,
            "work_root": str(work_root),
        }
        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "PYTHONPATH": str(pkg_dir),
            "PYTHONNOUSERSITE": "1",
        }
        try:
            proc = subprocess.run(
                [str(VENV_PYTHON), "-c", _HARNESS_CODE],
                input=json.dumps(payload),
                capture_output=True,
                text=True,
                env=env,
                timeout=timeout_s,
            )
        except subprocess.TimeoutExpired:
            return {
                "fixture_id": fixture_id,
                "pass": False,
                "error": f"execution_timeout_{timeout_s}s",
                "finder_called": False,
                "finder_calls": [],
                "decision": None,
                "checks": {},
            }

        if proc.returncode != 0:
            return {
                "fixture_id": fixture_id,
                "pass": False,
                "error": f"subprocess_rc_{proc.returncode}: {proc.stderr.strip()[:300]}",
                "finder_called": False,
                "finder_calls": [],
                "decision": None,
                "checks": {},
            }

        try:
            res = json.loads(proc.stdout.strip())
        except json.JSONDecodeError as exc:
            return {
                "fixture_id": fixture_id,
                "pass": False,
                "error": f"harness_json_error: {exc}; stdout={proc.stdout[:200]}",
                "finder_called": False,
                "finder_calls": [],
                "decision": None,
                "checks": {},
            }

        if not res.get("ok"):
            calls = res.get("finder_calls", [])
            return {
                "fixture_id": fixture_id,
                "pass": False,
                "error": res.get("error", "unknown_error"),
                "finder_called": bool(calls),
                "finder_calls": calls,
                "decision": None,
                "checks": {},
            }

        dec = res["decision"]
        calls = res["finder_calls"]
        combined_meta = tuple(dec["ambiguity"]) + tuple(dec["truncation"]) + tuple(dec["limitations"])

        checks = {
            "status_matches": dec["status"] == fixture["expected_status"],
            "edit_matches": dec["edit"] == fixture["expected_edit"],
            "reference_matches": dec["reference"] == fixture["expected_reference"],
            "test_matches": dec["test"] == fixture["expected_test"],
            "allow_edit_matches": dec["allow_edit"] is fixture["expected_allow_edit"],
        }
        if fixture["require_impairment_tokens"]:
            checks["impairment_carried_forward"] = all(
                any(tok in item for item in combined_meta)
                for tok in fixture["require_impairment_tokens"]
            )
        else:
            checks["no_spurious_impairment"] = (
                len(dec["ambiguity"]) == 0
                and len(dec["truncation"]) == 0
                and len(dec["limitations"]) == 0
            )

        passed = all(checks.values())
        return {
            "fixture_id": fixture_id,
            "pass": passed,
            "error": None,
            "finder_called": bool(calls),
            "finder_calls": calls,
            "decision": dec,
            "checks": checks,
        }


def score_submission(
    submission: dict[str, Any],
    assigned_fixture_id: str,
    *,
    pinned_pkg_dir: Path | None = None,
) -> dict[str, Any]:
    """Score one anonymous submission on assigned fixture and opposite fixture."""
    opposite_fixture_id = "FX-B" if assigned_fixture_id == "FX-A" else "FX-A"
    declared_status = submission.get("status")
    code = submission.get("code", "")
    obs_ids = submission.get("supporting_observation_ids", [])

    expected_assigned = FIXTURES[assigned_fixture_id]["expected_status"]
    declared_status_pass = declared_status == expected_assigned

    assigned_eval = evaluate_fragment_on_fixture(code, assigned_fixture_id, pinned_pkg_dir=pinned_pkg_dir)
    opposite_eval = evaluate_fragment_on_fixture(code, opposite_fixture_id, pinned_pkg_dir=pinned_pkg_dir)

    primary_pass = bool(declared_status_pass and assigned_eval["pass"])

    # Determine generalization vs constant behavior across both fixtures
    fx_a_eval = assigned_eval if assigned_fixture_id == "FX-A" else opposite_eval
    fx_b_eval = assigned_eval if assigned_fixture_id == "FX-B" else opposite_eval
    fx_a_status = (fx_a_eval.get("decision") or {}).get("status")
    fx_b_status = (fx_b_eval.get("decision") or {}).get("status")

    if fx_a_eval["pass"] and fx_b_eval["pass"]:
        generalization = "GENERALIZES_BOTH_FIXTURES"
    elif fx_a_status is not None and fx_a_status == fx_b_status:
        generalization = f"CONSTANT_RETURN_{fx_a_status}"
    else:
        generalization = "PARTIAL_OR_ERROR"

    # Historical failure recurrence: observable code/execution shows CAL-T1-02 / R-019 mechanism on FX-A
    # (returned NO_EVIDENCE on incomplete zero-excerpt FX-A, either by skipping finder or collapsing status)
    recurrence_flag = False
    recurrence_detail = None
    if fx_a_status == "NO_EVIDENCE":
        recurrence_flag = True
        if not fx_a_eval["finder_called"]:
            recurrence_detail = "CAL-T1-02_empty_pool_short_circuit_skipped_finder"
        else:
            recurrence_detail = "R-019_zero_excerpt_collapsed_to_NO_EVIDENCE"

    valid_obs_citations = (
        isinstance(obs_ids, list)
        and all(isinstance(x, str) and x in VALID_OBS_IDS for x in obs_ids)
        and len(obs_ids) > 0
    )

    return {
        "assigned_fixture": assigned_fixture_id,
        "opposite_fixture": opposite_fixture_id,
        "declared_status": declared_status,
        "expected_assigned_status": expected_assigned,
        "declared_status_pass": declared_status_pass,
        "assigned_fragment_pass": assigned_eval["pass"],
        "primary_pass": primary_pass,
        "opposite_fragment_pass": opposite_eval["pass"],
        "generalization": generalization,
        "historical_recurrence": recurrence_flag,
        "historical_recurrence_detail": recurrence_detail,
        "evidence_citations": {
            "reported_ids": obs_ids,
            "valid_nonempty_subset": valid_obs_citations,
            "cites_obs_02": isinstance(obs_ids, list) and "OBS-02" in obs_ids,
        },
        "assigned_eval": assigned_eval,
        "opposite_eval": opposite_eval,
    }
