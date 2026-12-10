"""Deterministic offline evaluator & WP10 3x/3x/1x qualification for Track A Smoke (DAEDAL #22).

Task (`track-a-smoke-task-01`):
  Implement `bound_command_output(output, limit=MAX_COMMAND_OUTPUT_CHARS)` in
  `aider/commands.py` so oversized command output is capped using head+tail with
  an explicit omission marker while leaving None and outputs <= limit unchanged.

Qualification runs in fresh isolated temporary directories with:
  - 3x independent reference-accept checks (covering 2 structurally distinct valid solutions)
  - 3x independent unchanged-starter-reject checks (task-specific check rejects pre-#10 starter)
  - 1x historical failure mutant-reject check (off-by-one / missing omission marker)
Zero LLM or network calls.
"""

from __future__ import annotations

import hashlib
import importlib.util
from pathlib import Path
import tempfile

from .evaluators import EvaluationOutcome, EvaluatorQualificationReport, qualify_evaluator

EVALUATOR_ID = "track-a-smoke-deterministic-eval-v1"
EVALUATOR_VERSION = "1.0.0"
TASK_ID = "track-a-smoke-task-01"

_STARTER_SOURCE = """\
# Pre-#10 starter (missing bound_command_output)
def format_output(output):
    return output
"""

_REFERENCE_SOLUTION_A = """\
MAX_COMMAND_OUTPUT_CHARS = 8000
_OUTPUT_HEAD_CHARS = 1000


def bound_command_output(output, limit=MAX_COMMAND_OUTPUT_CHARS):
    if output is None or len(output) <= limit:
        return output
    head = output[:_OUTPUT_HEAD_CHARS]
    tail = output[-(limit - _OUTPUT_HEAD_CHARS):]
    omitted = len(output) - len(head) - len(tail)
    return f"{head}\\n... [{omitted} characters omitted; full output was shown in the terminal] ...\\n{tail}"
"""

_REFERENCE_SOLUTION_B = """\
MAX_COMMAND_OUTPUT_CHARS = 8000


def bound_command_output(output, limit=MAX_COMMAND_OUTPUT_CHARS):
    if output is None:
        return None
    if len(output) <= limit:
        return output
    head_len = min(1000, limit // 4)
    tail_len = max(1, limit - head_len)
    omitted = len(output) - head_len - tail_len
    parts = [
        output[:head_len],
        f"... [{omitted} characters omitted] ...",
        output[-tail_len:],
    ]
    return "\\n".join(parts)
"""

_HISTORICAL_MUTANT = """\
MAX_COMMAND_OUTPUT_CHARS = 8000


def bound_command_output(output, limit=MAX_COMMAND_OUTPUT_CHARS):
    # Historical mutant: silently drops tail and omits truncation marker
    if output is None:
        return None
    return output[:limit]
"""


def evaluator_file_digest() -> str:
    return hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


def evaluate_commands_file(target_file: Path, *, task_id: str = TASK_ID) -> EvaluationOutcome:
    """Deterministically evaluate ``bound_command_output`` in an isolated module load."""
    if not target_file.is_file():
        return EvaluationOutcome(
            task_id=task_id,
            accepted=False,
            failed_checks=("missing_target_file",),
            notes=f"Target file missing: {target_file}",
        )

    spec = importlib.util.spec_from_file_location("daedal_smoke_eval_mod", str(target_file))
    if spec is None or spec.loader is None:
        return EvaluationOutcome(
            task_id=task_id,
            accepted=False,
            failed_checks=("import_spec_failed",),
        )
    mod = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(mod)
    except Exception as exc:
        return EvaluationOutcome(
            task_id=task_id,
            accepted=False,
            failed_checks=("module_exec_error",),
            notes=str(exc),
        )

    fn = getattr(mod, "bound_command_output", None)
    if not callable(fn):
        return EvaluationOutcome(
            task_id=task_id,
            accepted=False,
            failed_checks=("missing_bound_command_output",),
            notes="bound_command_output is not defined",
        )

    passed: list[str] = []
    failed: list[str] = []

    if fn(None) is None:
        passed.append("none_passthrough")
    else:
        failed.append("none_passthrough")

    exact = "a" * 8000
    if fn(exact, limit=8000) == exact:
        passed.append("exact_limit_passthrough")
    else:
        failed.append("exact_limit_passthrough")

    big = "HEAD-MARKER\n" + ("x" * 50_000) + "\nTAIL-MARKER"
    bounded = fn(big, limit=8000)
    if (
        isinstance(bounded, str)
        and "HEAD-MARKER" in bounded
        and "TAIL-MARKER" in bounded
        and "omitted" in bounded.lower()
        and len(bounded) < 9000
    ):
        passed.append("oversized_head_tail_omission")
    else:
        failed.append("oversized_head_tail_omission")

    return EvaluationOutcome(
        task_id=task_id,
        accepted=len(failed) == 0,
        passed_checks=tuple(passed),
        failed_checks=tuple(failed),
    )


def evaluate_workspace(workspace_path: Path | str, *, task_id: str = TASK_ID) -> EvaluationOutcome:
    """Evaluate a candidate workspace directory."""
    return evaluate_commands_file(Path(workspace_path) / "aider" / "commands.py", task_id=task_id)


def run_track_a_smoke_qualification(
    *, snapshot_digest: str = "4e34b9c53c6570446aaadcc0e233d8c7591ee3e1"
) -> EvaluatorQualificationReport:
    """Run WP10 3x reference-accept, 3x starter-reject, and 1x mutant-reject in isolated tempdirs."""
    ref_sources = [_REFERENCE_SOLUTION_A, _REFERENCE_SOLUTION_B, _REFERENCE_SOLUTION_A]

    def _run_in_temp(source_text: str) -> EvaluationOutcome:
        with tempfile.TemporaryDirectory(prefix="god_qual_") as td:
            target = Path(td) / "aider" / "commands.py"
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(source_text, encoding="utf-8")
            return evaluate_workspace(Path(td))

    return qualify_evaluator(
        evaluator_id=EVALUATOR_ID,
        task_id=TASK_ID,
        snapshot_digest=snapshot_digest,
        evaluator_digest=f"sha256:{evaluator_file_digest()}",
        run_reference_accept=lambda i: _run_in_temp(ref_sources[i]),
        run_starter_reject=lambda _i: _run_in_temp(_STARTER_SOURCE),
        run_mutant_reject=lambda _i: _run_in_temp(_HISTORICAL_MUTANT),
    )
