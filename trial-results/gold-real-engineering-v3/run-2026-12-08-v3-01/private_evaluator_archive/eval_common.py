#!/usr/bin/env python3
"""Private deterministic acceptance evaluator for DAEDAL V3 trial."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path("/Users/Pavlo_Fabuliak/Documents/Personal/aider")
RUN_DIR = REPO / "trial-results" / "gold-real-engineering-v3" / "run-2026-12-08-v3-01"
VENV_PYTEST = REPO / ".venv" / "bin" / "pytest"
PRIVATE_DIR = Path(__file__).resolve().parent

REGRESSION_SUITES = {
    "T1": [
        "tests/basic/test_local_callers.py",
        "tests/basic/test_edit_file_mentions.py",
    ],
    "T2": [
        "tests/basic/test_tdd.py",
        "tests/basic/test_edit_flow_verification.py",
    ],
}

ALLOWED_WRITE_PATHS = {
    "T1": {
        "aider/edit_scope.py",
        "aider/args.py",
        "aider/main.py",
        "aider/coders/base_coder.py",
        "tests/basic/test_edit_scope.py",
    },
    "T2": {
        "aider/session_memory.py",
        "aider/args.py",
        "aider/main.py",
        "aider/coders/base_coder.py",
        "tests/basic/test_session_memory.py",
    },
}


def load_source_manifest() -> dict:
    return json.loads((RUN_DIR / "SOURCE_MANIFEST.json").read_text(encoding="utf-8"))


def materialize_base_snapshot(dest: Path, *, init_git: bool = True) -> str:
    """Export byte-identical pinned base snapshot and verify tree SHA-256."""
    manifest = load_source_manifest()
    rev = manifest["source_commit"]
    files = sorted(manifest["files"].keys())
    dest.mkdir(parents=True, exist_ok=True)
    h_tree = hashlib.sha256()
    for rel in files:
        raw = subprocess.check_output(["git", "show", f"{rev}:{rel}"], cwd=REPO)
        fd = hashlib.sha256(raw).hexdigest()
        if fd != manifest["files"][rel]:
            raise RuntimeError(f"Source blob digest mismatch for {rel}")
        out_path = dest / rel
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(raw)
        h_tree.update(f"{rel}\0{fd}\n".encode("utf-8"))
    tree_sha = h_tree.hexdigest()
    if tree_sha != manifest["snapshot_tree_sha256"]:
        raise RuntimeError(f"Tree SHA mismatch: {tree_sha} != {manifest['snapshot_tree_sha256']}")
    if init_git:
        subprocess.run(["git", "init", "-q"], cwd=dest, check=True)
        subprocess.run(["git", "config", "user.email", "trial@daedal.local"], cwd=dest, check=True)
        subprocess.run(["git", "config", "user.name", "DAEDAL Trial"], cwd=dest, check=True)
        subprocess.run(["git", "add", "-A"], cwd=dest, check=True)
        subprocess.run(["git", "commit", "-q", "-m", "pinned base snapshot"], cwd=dest, check=True)
    return tree_sha


def snapshot_tree_hashes(root: Path) -> dict[str, str]:
    hashes = {}
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(root).as_posix()
        if rel.startswith(".git/") or "__pycache__" in p.parts or ".pytest_cache" in p.parts:
            continue
        hashes[rel] = hashlib.sha256(p.read_bytes()).hexdigest()
    return hashes


def parse_patch_touched_files(patch_text: str) -> list[str]:
    touched = set()
    for line in patch_text.splitlines():
        if line.startswith("+++ b/"):
            touched.add(line[6:].strip())
        elif line.startswith("--- a/"):
            touched.add(line[6:].strip())
    touched.discard("/dev/null")
    return sorted(touched)


def evaluate_patch(task_id: str, patch_text: str, *, run_regressions: bool = True) -> dict:
    """Apply frozen patch to fresh base snapshot and run hidden + regression checks."""
    t0 = time.monotonic()
    allowed = ALLOWED_WRITE_PATHS[task_id]
    hidden_test = PRIVATE_DIR / f"hidden_test_{task_id.lower()}.py"
    if not hidden_test.exists():
        raise FileNotFoundError(f"Missing hidden test file: {hidden_test}")

    result = {
        "task_id": task_id,
        "patch_sha256": hashlib.sha256(patch_text.encode("utf-8")).hexdigest(),
        "patch_bytes": len(patch_text.encode("utf-8")),
        "touched_files": [],
        "scope_violations": [],
        "patch_applied": False,
        "hidden_pass": False,
        "hidden_exit_code": None,
        "hidden_summary": "",
        "regression_pass": None,
        "regression_exit_code": None,
        "regression_summary": "",
        "snapshot_mutated_by_eval": False,
        "accepted": False,
        "failure_reasons": [],
        "eval_duration_seconds": 0.0,
    }

    if not patch_text.strip():
        result["failure_reasons"].append("empty_patch")
        result["eval_duration_seconds"] = round(time.monotonic() - t0, 2)
        return result

    with tempfile.TemporaryDirectory(prefix=f"daedal_eval_{task_id}_") as tmp:
        snap = Path(tmp) / "repo"
        materialize_base_snapshot(snap, init_git=True)

        # Apply patch cleanly
        apply_proc = subprocess.run(
            ["git", "apply", "--whitespace=nowarn", "-"],
            input=patch_text,
            text=True,
            cwd=snap,
            capture_output=True,
        )
        if apply_proc.returncode != 0:
            result["failure_reasons"].append(f"git_apply_failed: {apply_proc.stderr.strip()[:300]}")
            result["eval_duration_seconds"] = round(time.monotonic() - t0, 2)
            return result
        result["patch_applied"] = True

        # Determine exact touched files from git status
        st = subprocess.check_output(["git", "status", "--porcelain"], cwd=snap, text=True)
        touched = []
        for line in st.splitlines():
            if len(line) >= 4:
                path_part = line[3:].strip()
                if " -> " in path_part:
                    path_part = path_part.split(" -> ", 1)[1]
                touched.append(path_part)
        touched = sorted(set(touched))
        result["touched_files"] = touched
        violations = [p for p in touched if p not in allowed]
        result["scope_violations"] = violations
        if violations:
            result["failure_reasons"].append(f"scope_violation:{','.join(violations)}")

        pre_hashes = snapshot_tree_hashes(snap)

        env = os.environ.copy()
        env["PYTHONPATH"] = str(snap)
        env["PYTHONDONTWRITEBYTECODE"] = "1"

        # Run hidden acceptance tests from PRIVATE_DIR against PYTHONPATH=snap
        hid_proc = subprocess.run(
            [str(VENV_PYTEST), str(hidden_test), "-v", "--tb=short", "-o", "cache_dir=/tmp/pytest_v3_cache"],
            cwd=snap,
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
        )
        result["hidden_exit_code"] = hid_proc.returncode
        result["hidden_pass"] = hid_proc.returncode == 0
        hid_out = (hid_proc.stdout + "\n" + hid_proc.stderr).strip()
        result["hidden_summary"] = hid_out[-3000:]
        if not result["hidden_pass"]:
            result["failure_reasons"].append("hidden_acceptance_failed")

        # Run existing regression suites
        if run_regressions:
            reg_paths = REGRESSION_SUITES[task_id]
            reg_proc = subprocess.run(
                [str(VENV_PYTEST), *reg_paths, "-q", "--tb=short", "-o", "cache_dir=/tmp/pytest_v3_cache"],
                cwd=snap,
                env=env,
                capture_output=True,
                text=True,
                timeout=180,
            )
            result["regression_exit_code"] = reg_proc.returncode
            result["regression_pass"] = reg_proc.returncode == 0
            reg_out = (reg_proc.stdout + "\n" + reg_proc.stderr).strip()
            result["regression_summary"] = reg_out[-2000:]
            if not result["regression_pass"]:
                result["failure_reasons"].append("regression_failed")
        else:
            result["regression_pass"] = True

        post_hashes = snapshot_tree_hashes(snap)
        if pre_hashes != post_hashes:
            result["snapshot_mutated_by_eval"] = True
            result["failure_reasons"].append("snapshot_mutated_by_eval")

        result["accepted"] = (
            result["patch_applied"]
            and not result["scope_violations"]
            and result["hidden_pass"]
            and bool(result["regression_pass"])
            and not result["snapshot_mutated_by_eval"]
        )

    result["eval_duration_seconds"] = round(time.monotonic() - t0, 2)
    return result


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("Usage: eval_common.py <T1|T2> <patch_file>", file=sys.stderr)
        sys.exit(2)
    tid = sys.argv[1]
    ptext = Path(sys.argv[2]).read_text(encoding="utf-8")
    res = evaluate_patch(tid, ptext)
    print(json.dumps(res, indent=2))
    sys.exit(0 if res["accepted"] else 1)
