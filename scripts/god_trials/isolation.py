"""Workspace snapshot scrubbing and macOS Seatbelt isolation profile generation (WP10).

Ensures experimental workers execute against a clean, pre-fix single-commit Git
snapshot with zero access to future history, private evaluators, sibling worktrees,
main repository memory/docs, agent brain artifacts, or skill roots.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
from typing import Iterable, Sequence

DEFAULT_SCRUBBED_PATHS: tuple[str, ...] = (
    "trial-results",
    "docs/tasks",
    "docs/research",
    "docs/grace-integration",
    "memory",
    ".evaluators",
    "evaluators_private",
)

DEFAULT_DENIED_SUBPATH_PATTERNS: tuple[str, ...] = (
    ".worktrees",
    ".gemini/antigravity/brain",
    ".gemini/config/skills",
    ".gemini/antigravity/builtin/skills",
    ".agents/skills",
    ".claude/skills",
    "trial-results",
    "docs/tasks",
    "memory",
)


@dataclass(frozen=True)
class ScrubbedSnapshotResult:
    """Metadata for a materialized, pre-fix scrubbed single-commit Git snapshot."""

    snapshot_dir: Path
    source_commit: str
    snapshot_commit: str
    tree_sha256: str
    scrubbed_paths: tuple[str, ...]


def _run_git(args: Sequence[str], cwd: Path) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def compute_directory_tree_digest(root: Path) -> str:
    """Compute a deterministic SHA-256 digest over all non-.git files under root."""
    hasher = hashlib.sha256()
    files: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d != ".git")
        for filename in sorted(filenames):
            files.append(Path(dirpath) / filename)

    for file_path in files:
        rel = file_path.relative_to(root).as_posix()
        hasher.update(rel.encode("utf-8"))
        hasher.update(b"\0")
        if file_path.is_symlink():
            hasher.update(b"SYMLINK:")
            hasher.update(os.readlink(file_path).encode("utf-8"))
        else:
            hasher.update(file_path.read_bytes())
        hasher.update(b"\0")
    return hasher.hexdigest()


def build_scrubbed_snapshot(
    source_repo: Path | str,
    base_commit: str,
    dest_dir: Path | str,
    *,
    extra_scrub_paths: Iterable[str] = (),
    author_name: str = "GOD Trial Harness",
    author_email: str = "god-trials@localhost",
) -> ScrubbedSnapshotResult:
    """Materialize a pre-fix scrubbed single-commit Git repository at ``dest_dir``.

    1. Exports the exact tree of ``base_commit`` using ``git archive`` so no
       post-fix commits, reflogs, tags, or future Git history exist.
    2. Strips research reports, ``trial-results/``, ``docs/tasks/``, ``memory/``,
       and any hidden evaluator paths.
    3. Initializes a fresh single-commit Git repository so DAEDAL has a clean
       working tree with deterministic commit provenance.
    """
    repo_path = Path(source_repo).resolve()
    target_path = Path(dest_dir).resolve()
    resolved_commit = _run_git(["rev-parse", "--verify", f"{base_commit}^{{commit}}"], cwd=repo_path)

    if target_path.exists():
        shutil.rmtree(target_path)
    target_path.mkdir(parents=True, exist_ok=True)

    # Stream git archive into tar extraction so only the base_commit tree is copied.
    archive_proc = subprocess.Popen(
        ["git", "archive", "--format=tar", resolved_commit],
        cwd=str(repo_path),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    assert archive_proc.stdout is not None
    extract_proc = subprocess.run(
        ["tar", "-xf", "-", "-C", str(target_path)],
        stdin=archive_proc.stdout,
        capture_output=True,
        check=False,
    )
    archive_proc.stdout.close()
    archive_stderr = archive_proc.stderr.read().decode("utf-8", errors="replace") if archive_proc.stderr else ""
    archive_rc = archive_proc.wait()
    if archive_rc != 0:
        raise RuntimeError(f"git archive failed for {resolved_commit}: {archive_stderr}")
    if extract_proc.returncode != 0:
        raise RuntimeError(
            f"tar extract failed: {extract_proc.stderr.decode('utf-8', errors='replace')}"
        )

    scrub_targets = list(dict.fromkeys([*DEFAULT_SCRUBBED_PATHS, *extra_scrub_paths]))
    removed: list[str] = []
    for rel_str in scrub_targets:
        rel_path = Path(rel_str)
        if rel_path.is_absolute() or ".." in rel_path.parts:
            raise ValueError(f"Unsafe scrub path: {rel_str!r}")
        candidate = target_path / rel_path
        if candidate.is_dir() and not candidate.is_symlink():
            shutil.rmtree(candidate)
            removed.append(rel_str)
        elif candidate.exists() or candidate.is_symlink():
            candidate.unlink()
            removed.append(rel_str)

    _run_git(["init", "-q", "-b", "main"], cwd=target_path)
    _run_git(["config", "user.name", author_name], cwd=target_path)
    _run_git(["config", "user.email", author_email], cwd=target_path)
    _run_git(["add", "-A"], cwd=target_path)
    env = dict(os.environ)
    env["GIT_AUTHOR_DATE"] = "2026-01-01T00:00:00Z"
    env["GIT_COMMITTER_DATE"] = "2026-01-01T00:00:00Z"
    subprocess.run(
        ["git", "commit", "-q", "--allow-empty", "-m", f"Pre-fix scrubbed snapshot of {resolved_commit[:12]}"],
        cwd=str(target_path),
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    snapshot_commit = _run_git(["rev-parse", "HEAD"], cwd=target_path)
    tree_digest = compute_directory_tree_digest(target_path)
    return ScrubbedSnapshotResult(
        snapshot_dir=target_path,
        source_commit=resolved_commit,
        snapshot_commit=snapshot_commit,
        tree_sha256=tree_digest,
        scrubbed_paths=tuple(removed),
    )


def _sb_escape(path_str: str) -> str:
    return path_str.replace("\\", "\\\\").replace('"', '\\"')


def generate_seatbelt_profile(
    workspace_dir: Path | str,
    *,
    main_repo_root: Path | str | None = None,
    private_evaluator_dirs: Iterable[Path | str] = (),
    sibling_worktree_roots: Iterable[Path | str] = (),
    extra_denied_paths: Iterable[Path | str] = (),
    readonly_allowed_paths: Iterable[Path | str] = (),
    writable_allowed_files: Iterable[Path | str] = (),
    home_dir: Path | str | None = None,
    allow_localhost_port: int | None = None,
    allow_localhost_ports: Iterable[int] = (),
) -> str:
    """Generate a macOS Seatbelt (``.sb``) sandbox profile for isolated trial execution.

    Explicitly denies read/write access to:
    - private evaluator directories
    - sibling worktrees
    - main repository ``memory/`` and ``docs/``
    - ``~/.gemini/antigravity/brain/``
    - all skill roots (``~/.gemini/config/skills``, ``~/.gemini/antigravity/builtin/skills``,
      ``~/.agents/skills``, ``~/.claude/skills``)
    """
    ws = Path(workspace_dir).resolve()
    home = Path(home_dir).resolve() if home_dir is not None else Path.home().resolve()

    denied_subpaths: list[str] = []

    def _add_denied(p: Path | str) -> None:
        resolved = str(Path(p).resolve())
        if resolved not in denied_subpaths:
            denied_subpaths.append(resolved)

    for ev_dir in private_evaluator_dirs:
        _add_denied(ev_dir)

    for wt_dir in sibling_worktree_roots:
        wt_resolved = Path(wt_dir).resolve()
        if wt_resolved != ws:
            _add_denied(wt_resolved)

    if main_repo_root is not None:
        repo_root = Path(main_repo_root).resolve()
        _add_denied(repo_root / "memory")
        _add_denied(repo_root / "docs")
        _add_denied(repo_root / "trial-results")
        _add_denied(repo_root / ".worktrees")

    # Always deny brain artifacts and all skill roots under home
    _add_denied(home / ".gemini" / "antigravity" / "brain")
    _add_denied(home / ".gemini" / "config" / "skills")
    _add_denied(home / ".gemini" / "antigravity" / "builtin" / "skills")
    _add_denied(home / ".agents" / "skills")
    _add_denied(home / ".claude" / "skills")

    for extra in extra_denied_paths:
        _add_denied(extra)

    lines: list[str] = [
        "(version 1)",
        ";; GOD Trial Harness macOS Seatbelt isolation profile (WP10)",
        ";; Generated deterministically; denies evaluators, sibling worktrees, memory/docs, brain, and skill roots.",
        "(allow default)",
        "",
        ";; Deny all outbound network by default (zero cloud fallback)",
        "(deny network-outbound)",
    ]

    ports: list[int] = []
    if allow_localhost_port is not None:
        ports.append(int(allow_localhost_port))
    for p in allow_localhost_ports:
        ip = int(p)
        if ip not in ports:
            ports.append(ip)
    for port in ports:
        lines.append(f'(allow network-outbound (remote ip "localhost:{port}"))')

    lines.append("")
    lines.append(";; Explicit read/write denials for contamination boundaries")
    for denied in denied_subpaths:
        escaped = _sb_escape(denied)
        lines.append(f'(deny file-read* file-write* (subpath "{escaped}"))')

    if readonly_allowed_paths:
        lines.append("")
        lines.append(";; Explicit read-only allowances (pinned runner / isolated GRACE bank)")
        for ro in readonly_allowed_paths:
            ro_resolved = _sb_escape(str(Path(ro).resolve()))
            lines.append(f'(allow file-read* (subpath "{ro_resolved}"))')
            lines.append(f'(deny file-write* (subpath "{ro_resolved}"))')

    if writable_allowed_files:
        lines.append("")
        lines.append(";; Explicit single-file write allowances (e.g., per-slot GRACE store.jsonl.lock)")
        for wf in writable_allowed_files:
            wf_resolved = _sb_escape(str(Path(wf).resolve()))
            lines.append(f'(allow file-read* file-write* (literal "{wf_resolved}"))')

    lines.append("")
    lines.append(";; Explicit workspace allowance")
    lines.append(f'(allow file-read* file-write* (subpath "{_sb_escape(str(ws))}"))')
    lines.append("")
    return "\n".join(lines)


def write_seatbelt_profile(output_path: Path | str, profile_text: str) -> Path:
    """Write a Seatbelt profile to disk with deterministic UTF-8 encoding."""
    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(profile_text, encoding="utf-8")
    return target
