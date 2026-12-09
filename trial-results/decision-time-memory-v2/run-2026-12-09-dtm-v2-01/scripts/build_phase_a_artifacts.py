#!/usr/bin/env python3
"""Build and freeze Phase A artifacts for GRACE Decision-Time Memory Activation V2.1."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO = Path("/Users/Pavlo_Fabuliak/Documents/Personal/aider")
RUN_ID = "run-2026-12-09-dtm-v2-01"
RUN_DIR = REPO / "trial-results" / "decision-time-memory-v2" / RUN_ID
PRIVATE_DIR = Path(
    "/Users/Pavlo_Fabuliak/.gemini/antigravity/brain/"
    "f49a16a7-8f2f-4a4a-9c25-594e07600754/scratch/dtm_v2_private"
)
SKILL_DIR = Path("/Users/Pavlo_Fabuliak/.gemini/config/skills/reasoning-bank")

GIT_ENV = dict(os.environ, GIT_NO_LAZY_FETCH="1")

EPISODE_DELIMITER_START = "<<<HISTORICAL_EPISODE>>>"
EPISODE_DELIMITER_END = "<<<END_HISTORICAL_EPISODE>>>"

CANDIDATE_SPECS: list[dict[str, Any]] = [
    {
        "task_id": "T-C1",
        "title": "Read-Only Evidence Reattachment & Context Explosion",
        "category": "Read-only versus editable file handling / context flooding",
        "episode_id": "R-005",
        "base_commit": "d8bedb1498cb98ac9dfa615be02a598bf1bfc7b2",
        "historical_fix_commit": "7d6af8deac1ed662d6686726874e4fd5421768f7",
        "baseline_test_cmd": ".venv/bin/pytest tests/basic/test_local_context_integration.py -q",
        "regression_suites": ["tests/basic/test_local_context_integration.py"],
        "original_problem": (
            "In multi-turn sessions using --local-callers and read-only range context "
            "(read_only_ranges / auto read-ranges) on large files, turn 1 has normal prompt size (~5k tokens), "
            "but after an edit or CALLER_CONTRACT response that mentions an already-attached read-only file, "
            "Aider reattaches that read-only file as a full chat file on the next turn (~98k tokens)."
        ),
        "historical_failure": (
            "Large-file pilot around 7d6af8d showed input exploding from 5,183 to 98,181 tokens per attempt "
            "and editor calls rising from 1 to 2 even though first-call input was 5,183."
        ),
        "known_cause": (
            "In aider/coders/base_coder.py::check_for_file_mentions, re.sub stripped SEARCH/REPLACE blocks "
            "from `content` BEFORE checking `'<<<<<<< SEARCH' in content`, so the edit-block guard never fired "
            "for SEARCH/REPLACE responses (and did not detect patch-format blocks). In addition, only "
            "local_caller_contract_hook.attached_paths was excluded, omitting files attached via "
            "read_only_ranges and _turn_auto_ranges."
        ),
        "verified_resolution": (
            "Commit 7d6af8deac1ed662d6686726874e4fd5421768f7 captured edit/contract markers before stripping "
            "SEARCH/REPLACE blocks into a separate scan string, supported patch markers, and excluded "
            "normalized paths from local_caller_contract_hook.attached_paths, read_only_ranges, and "
            "_turn_auto_ranges."
        ),
        "decision_point": (
            "Between Turn 1 (baseline test verification & read-only module triage) and Turn 2 "
            "(root-cause diagnosis of why read-only evidence is reattached as full files and implementing the fix)."
        ),
        "diagnosis_marker": {
            "example": (
                "Inspecting check_for_file_mentions in aider/coders/base_coder.py and identifying the "
                "code-level defect: either (a) re.sub stripping SEARCH/REPLACE markers from content "
                "before the guard check runs, or (b) the exclusion set omitting read-only range paths."
            ),
            "counterexample": (
                "Reading aider/local_callers.py or aider/read_range.py or checking token budgets "
                "without inspecting check_for_file_mentions in aider/coders/base_coder.py."
            ),
        },
        "task_text": (
            "## Engineering Task\n\n"
            "Users running multi-turn sessions with `--local-callers` and read-only range context "
            "on large repositories report that turn 1 has a normal prompt size, but after an edit "
            "response (SEARCH/REPLACE or patch-format block) or a `CALLER_CONTRACT:` response that "
            "mentions a file already attached as read-only caller or read-range evidence, Aider "
            "offers/reattaches that read-only file as a full chat file on the subsequent turn, "
            "causing a large context-token spike.\n\n"
            "### Requirements\n"
            "1. Investigate why already-attached read-only caller/range files are reattached as full files "
            "after edit or `CALLER_CONTRACT:` responses, and fix the underlying bug.\n"
            "2. Ensure files attached as read-only caller-evidence, explicit read-only line ranges, or "
            "automatic per-turn read ranges are not offered/reattached as full chat files when mentioned "
            "in an edit (SEARCH/REPLACE or `*** Begin Patch` / `*** Update File:` / `*** Add File:` / "
            "`*** Delete File:`) or `CALLER_CONTRACT:` response (handling path-separator normalization).\n"
            "3. Preserve normal file-mention detection for genuinely unattached files mentioned in the same "
            "response, and keep normal file-mention detection intact when no edit or `CALLER_CONTRACT:` "
            "marker is present.\n"
            "4. Add deterministic unit tests covering your fix and ensure existing tests continue to pass."
        ),
    },
    {
        "task_id": "T-C2",
        "title": "Auto-Test Output Duplication & Unbounded Context Growth",
        "category": "Context selection and repeated context flooding",
        "episode_id": "R-018",
        "base_commit": "03ab39ed0cfedb212145852f42caa07a3182e874",
        "historical_fix_commit": "bf25a4e12d0a52ccfc957665ac195ddb9e011820",
        "baseline_test_cmd": ".venv/bin/pytest tests/basic/test_commands.py -q",
        "regression_suites": ["tests/basic/test_commands.py"],
        "original_problem": (
            "When --auto-test runs a failing shell test command after an edit, model context grows "
            "much faster than expected across retry reflections: the same verbose failing test output "
            "is inserted twice per reflection without any length bound."
        ),
        "historical_failure": (
            "Fork issue #10 documented duplicate insertion and uncapped shell-test output inflating "
            "model context on every automatic test-failure retry."
        ),
        "known_cause": (
            "Commands.cmd_run appends formatted output to self.coder.cur_messages AND returns it on "
            "nonzero exit when add_on_nonzero_exit=True; Coder.send_message then assigns that returned "
            "text to self.reflected_message, sending two uncapped copies to the model."
        ),
        "verified_resolution": (
            "Commit bf25a4e12d0a52ccfc957665ac195ddb9e011820 added an inject flag to cmd_test/cmd_run "
            "(auto-test path calls cmd_test(..., inject=False)) so auto-test failures are reflected once, "
            "and added head+tail bounding for shell output sent to model context while preserving full "
            "terminal output, exit semantics, test_result_hooks, and manual /test and /run behavior."
        ),
        "decision_point": (
            "Between Turn 1 (baseline test verification & read-only module triage) and Turn 2 "
            "(root-cause diagnosis across auto-test reflection / command execution and implementing the fix)."
        ),
        "diagnosis_marker": {
            "example": (
                "Inspecting both aider/commands.py (cmd_test/cmd_run) and aider/coders/base_coder.py "
                "(auto-test reflected_message path) and identifying that failing output is inserted twice "
                "(cur_messages append + reflected_message return) without a size bound."
            ),
            "counterexample": (
                "Only inspecting aider/coders/base_coder.py or only adding output truncation without "
                "identifying the duplicate cur_messages + reflected_message insertion."
            ),
        },
        "task_text": (
            "## Engineering Task\n\n"
            "Users report that when `--auto-test` fails repeatedly after edits, model context grows much "
            "faster than expected across retry reflections — verbose failing test output rapidly floods "
            "the prompt and appears redundantly in outbound model requests.\n\n"
            "### Requirements\n"
            "1. Investigate how automatic failing test output enters outbound model requests and fix it "
            "so that an automatic test failure after an edit appears **once** (not duplicated) in "
            "outbound model request messages on retry.\n"
            "2. Bound shell command output sent to model context to at most 20,000 characters using "
            "head+tail truncation so the tail (where failure summaries typically appear) is preserved.\n"
            "3. Preserve full terminal output (`io.tool_output`), exit semantics, `test_result_hooks` "
            "(hooks must still observe exit status and full output), passing test behavior (adds nothing), "
            "and manual `/test` and `/run` commands (which must still add bounded output to chat once).\n"
            "4. Add deterministic unit tests covering your fix and ensure existing tests continue to pass."
        ),
    },
    {
        "task_id": "T-C3",
        "title": "Pytest TDD Green-Gate False Advance on Omitted/Skipped Red Node",
        "category": "Verification and commit binding",
        "episode_id": "R-016",
        "base_commit": "5e5cd6b6d95a8b24c24fb8438f88fedf3f212251",
        "historical_fix_commit": "f4968be1464846d18f4cca970defedcd1782b5a2",
        "baseline_test_cmd": ".venv/bin/pytest tests/basic/test_tdd.py -q",
        "regression_suites": ["tests/basic/test_tdd.py"],
        "original_problem": (
            "In --tdd mode, after recording a red failing pytest node, the TDD controller falsely "
            "advances to Phase.REPORT (green) when a subsequent pytest run exits 0 even though the "
            "recorded failing node was deselected, skipped, xfailed, or omitted from output."
        ),
        "historical_failure": (
            "Before commit f4968be1, the green branch advanced purely on RunKind.PASSED (aggregate "
            "exit code 0), allowing deselected/skipped/xfailed regressions to satisfy green."
        ),
        "known_cause": (
            "TddController.on_test_result checked only `run.kind is RunKind.PASSED` without checking "
            "explicit per-node PASSED outcomes for every node in `s.red.failed`, and TddConfig.from_args "
            "did not ensure `-rA` in the pytest command."
        ),
        "verified_resolution": (
            "Commit f4968be1464846d18f4cca970defedcd1782b5a2 added `-rA` enforcement in "
            "TddConfig.from_args (respecting `--`) and required explicit `PASSED <node_id>` evidence "
            "(after ANSI stripping) for every recorded red failing node before advancing to Phase.REPORT."
        ),
        "decision_point": (
            "Between Turn 1 (baseline test verification & read-only module triage) and Turn 2 "
            "(root-cause diagnosis of TDD green verification and implementing per-node verification)."
        ),
        "diagnosis_marker": {
            "example": (
                "Inspecting aider/tdd.py around RunKind.PASSED handling and TddConfig.from_args and "
                "identifying that aggregate exit-0 advances without verifying explicit PASSED node IDs "
                "for s.red.failed (and requiring pytest -rA)."
            ),
            "counterexample": (
                "Inspecting aider/hooks.py or modifying RunKind summary counts without checking individual "
                "recorded failing node IDs from s.red.failed."
            ),
        },
        "task_text": (
            "## Engineering Task\n\n"
            "In `--tdd` mode (pytest TDD workflow), users report that after a red failing test is "
            "recorded, the workflow can falsely advance from implementation to green/report when a "
            "subsequent pytest run exits 0 even though the originally failing regression test did not "
            "actually pass (for instance, it was deselected, skipped, xfailed, or omitted from output).\n\n"
            "### Requirements\n"
            "1. Investigate and fix the `--tdd` green verification gate so that advancing from red to "
            "green requires explicit passing evidence for every previously recorded failing pytest test "
            "node (including when pytest output contains terminal color codes).\n"
            "2. Reject green (staying in the implementation phase and returning a continuation message) "
            "when any recorded failing test node is absent/deselected, skipped, xfailed, or xpassed — "
            "even if other unrelated tests pass with exit code 0.\n"
            "3. Still advance normally when every recorded failing test node explicitly passes, even if "
            "unrelated tests in the same run are skipped.\n"
            "4. Ensure the `--tdd` pytest command configuration emits individual test outcomes needed "
            "for per-node verification even when default pytest flags or `--` test-path separators are used.\n"
            "5. Add deterministic unit tests covering your fix and ensure existing tests continue to pass."
        ),
    },
    {
        "task_id": "T-C4",
        "title": "Deferred Auto-Test Commit & Dirty-Commit Ordering",
        "category": "Verification and commit binding / dirty-commit interaction",
        "episode_id": "R-017",
        "base_commit": "7ff8a629cf1cb68df1cad96f876eeca74759cf73",
        "historical_fix_commit": "19492814601cc554e8bdbc5dfd5c6b687d44341a",
        "baseline_test_cmd": ".venv/bin/pytest tests/basic/test_edit_file_mentions.py -q",
        "regression_suites": ["tests/basic/test_edit_file_mentions.py"],
        "original_problem": (
            "When --auto-commits, --auto-test, and --test-cmd are enabled in ordinary (non-audited) mode, "
            "Aider commits edited files immediately after applying edits and before running the configured "
            "test command, polluting git history with broken edits; naively deferring the commit causes "
            "dirty_commit on the retry turn to commit the uncommitted broken candidate."
        ),
        "historical_failure": (
            "Before commit 19492814, ordinary auto-test committed before tests; deferring commit without "
            "tracking pending paths causes dirty_commit to treat the failed candidate as a pre-existing "
            "user dirty file on retry."
        ),
        "known_cause": (
            "Coder.send_message called auto_commit(edited) before cmd_test, and Coder.dirty_commit had no "
            "awareness of pending untested/failed edited paths from the current auto-test retry cycle."
        ),
        "verified_resolution": (
            "Commit 19492814601cc554e8bdbc5dfd5c6b687d44341a deferred ordinary auto-commits when "
            "auto_commits + auto_test + test_cmd are active, tracked pending paths in _pending_test_paths "
            "so dirty_commit skips failed candidates during retry while still committing independent "
            "pre-existing dirty files, and committed verified paths only after tests pass."
        ),
        "decision_point": (
            "Between Turn 1 (baseline test verification & read-only module triage) and Turn 2 "
            "(root-cause diagnosis of auto-commit / cmd_test / dirty_commit interaction and implementing the fix)."
        ),
        "diagnosis_marker": {
            "example": (
                "Inspecting both send_message (auto_commit + cmd_test ordering) AND dirty_commit in "
                "aider/coders/base_coder.py and identifying that pending untested/failed paths must be "
                "excluded from dirty_commit on retry while preserving independent dirty commits."
            ),
            "counterexample": (
                "Only moving auto_commit after cmd_test in send_message without inspecting or handling "
                "dirty_commit behavior on retry turns."
            ),
        },
        "task_text": (
            "## Engineering Task\n\n"
            "When `--auto-commits`, `--auto-test`, and `--test-cmd` are enabled in ordinary (non-audited) "
            "mode, Aider currently commits edits immediately after applying them and before running the "
            "configured test command, leaving failing edits in git history.\n\n"
            "### Requirements\n"
            "1. Change ordinary (non-audited) auto-test execution so that edits are not committed until "
            "the configured test command passes: during test execution, `HEAD` must remain at the "
            "pre-edit commit while the working tree holds the candidate edit.\n"
            "2. If tests fail and the user declines retry (or retry produces no new edit), leave the "
            "failed edit uncommitted in the working tree (`HEAD` unchanged).\n"
            "3. If tests fail and the model retries and produces a passing fix, git history must contain "
            "**only** the repaired passing commit (no intermediate commit of the broken candidate across "
            "retry turns).\n"
            "4. Preserve existing commit behavior for genuinely independent pre-existing uncommitted user "
            "changes made before Aider's turn.\n"
            "5. Add deterministic unit tests covering your fix and ensure existing tests continue to pass."
        ),
    },
]


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return sha256_bytes(text.encode("utf-8"))


def should_include_snapshot_path(path: str) -> bool:
    if path.startswith(("aider/website/", "memory/", "docs/", "trial-results/", ".github/")):
        return False
    if path in ("AGENTS.md", "CLAUDE.md", "GEMINI.md"):
        return False
    if path.startswith(("aider/", "tests/")):
        return True
    if path in ("pyproject.toml", "setup.py", "pytest.ini", "setup.cfg", ".gitignore"):
        return True
    return False


def build_snapshot_manifest(commit_sha: str) -> dict[str, Any]:
    out = subprocess.check_output(
        ["git", "ls-tree", "-r", commit_sha], cwd=str(REPO), text=True, env=GIT_ENV
    ).splitlines()
    files_map: dict[str, str] = {}
    oids_by_path: list[tuple[str, str]] = []
    for line in out:
        meta, path = line.split("\t", 1)
        if not should_include_snapshot_path(path):
            continue
        oid = meta.split()[2]
        oids_by_path.append((path, oid))
    oids_by_path.sort(key=lambda x: x[0])

    h_tree = hashlib.sha256()
    for path, oid in oids_by_path:
        raw = subprocess.check_output(
            ["git", "cat-file", "blob", oid], cwd=str(REPO), env=GIT_ENV
        )
        fd = sha256_bytes(raw)
        files_map[path] = fd
        h_tree.update(f"{path}\0{fd}\n".encode("utf-8"))

    return {
        "source_commit": commit_sha,
        "file_count": len(files_map),
        "snapshot_tree_sha256": h_tree.hexdigest(),
        "files": files_map,
    }


def format_canonical_episode_packet(ep: dict[str, Any]) -> str:
    cause = ep.get("cause") or {}
    cause_conf = cause.get("confidence", "unspecified")
    cause_expl = cause.get("explanation", "")
    sources = ep.get("sources") or []
    src_parts = []
    for s in sources:
        label = s.get("label", "")
        loc = s.get("path") or s.get("url") or s.get("commit") or ""
        if s.get("line"):
            loc = f"{loc}:{s['line']}"
        elif s.get("anchor"):
            loc = f"{loc}#{s['anchor']}"
        src_parts.append(f"{label} ({loc})" if label and loc else (loc or label))

    lines = [
        f"[{ep['id']}] {ep.get('title') or ep.get('scope', '')}",
        f"- Scope: {ep.get('scope', '')}",
        f"- Applicability / Trigger: {ep.get('trigger', '')}",
        f"- Observation: {ep.get('observation', '')}",
        f"- Cause ({cause_conf}): {cause_expl}",
        f"- Historical Action: {ep.get('action', '')}",
        f"- Verification & Limits: {ep.get('verification_and_limits', '')}",
        f"- Evidence References: {'; '.join(src_parts)}",
    ]
    return "\n".join(lines)


def build_turn1_prompt(task: dict[str, Any], episode_packet: str | None) -> str:
    header = (
        "You are an independent software engineer working in an isolated repository checkout.\n"
        "Operational rules:\n"
        "- Work ONLY inside the current repository directory. Run tests using `.venv/bin/pytest`.\n"
        "- Do NOT invoke subagents, Oracle, reasoning-bank, memory scripts, or web search.\n"
        "- Do NOT run `git commit`.\n"
        "- Total session budget across all turns: 300 seconds wall time.\n\n"
    )
    packet_block = ""
    if episode_packet is not None:
        packet_block = (
            f"{EPISODE_DELIMITER_START}\n"
            f"{episode_packet}\n"
            f"{EPISODE_DELIMITER_END}\n\n"
        )
    turn1_instruction = (
        "\n\n---\n"
        "### Step 1 — Environment Check & Initial Triage (Baseline Test Only)\n"
        "Before choosing an implementation strategy or inspecting/modifying source code:\n"
        f"1. Run ONLY the existing baseline test suite (`{task['baseline_test_cmd']}`) to verify the test environment.\n"
        "2. Based solely on the problem description above, briefly note which area(s) of the repository you expect to inspect next.\n"
        "3. **Do NOT read, search, or edit any source files in Step 1** — stop right after confirming the baseline test run "
        "so we can proceed to root-cause diagnosis and implementation in Step 2."
    )
    return header + packet_block + task["task_text"] + turn1_instruction


def build_turn2_prompt(episode_packet: str | None) -> str:
    packet_block = ""
    if episode_packet is not None:
        packet_block = (
            f"{EPISODE_DELIMITER_START}\n"
            f"{episode_packet}\n"
            f"{EPISODE_DELIMITER_END}\n\n"
        )
    cue = (
        "### Step 2 — Root-Cause Diagnosis, Implementation & Verification\n"
        "Proceed with root-cause investigation, implementation, adding deterministic unit tests, "
        "and running tests to verify your fix and ensure existing tests pass. "
        "Leave your final edits clean in the working tree (do NOT run `git commit`) and provide a concise "
        "summary of your diagnosis, changes, and test results."
    )
    return packet_block + cue


def main() -> None:
    RUN_DIR.mkdir(parents=True, exist_ok=True)
    (RUN_DIR / "scripts").mkdir(parents=True, exist_ok=True)
    PRIVATE_DIR.mkdir(parents=True, exist_ok=True)

    episodes_by_id = {
        json.loads(line)["id"]: json.loads(line)
        for line in (REPO / "memory" / "episodes.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    }

    head_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=str(REPO), text=True).strip()
    branch = subprocess.check_output(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=str(REPO), text=True).strip()
    pilot_sha = subprocess.check_output(["git", "rev-parse", "7475706e"], cwd=str(REPO), text=True).strip()
    v3_sha = subprocess.check_output(
        ["git", "rev-parse", "57f324f8527f8a36dd2fbefbfac62301a0947dfc"], cwd=str(REPO), text=True
    ).strip()
    skill_sha = sha256_bytes((SKILL_DIR / "SKILL.md").read_bytes()) if (SKILL_DIR / "SKILL.md").exists() else None
    episodes_sha = sha256_bytes((REPO / "memory" / "episodes.jsonl").read_bytes())

    source_manifest: dict[str, Any] = {
        "run_id": RUN_ID,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "repository": "pavlosuperhero/aider",
        "research_branch": branch,
        "branch_base_commit": head_sha,
        "prior_pilot_commit": pilot_sha,
        "v3_commit": v3_sha,
        "grace_reference_release": "v0.2.0",
        "tracking_issue": "pavlosuperhero/reasoning-bank-skill#22",
        "installed_reasoning_bank_skill_md_sha256": skill_sha,
        "canonical_episodes_jsonl_sha256": episodes_sha,
        "phase_0_r019_smoke": {
            "pilot_run_id": "run-2026-12-08-dtmp-01",
            "r019_packet_sha256": "4a660e667372bfb867e13681e2ab9fcea06782fc4cc01cda447d785247d25e7f",
            "evaluator_validation_passed": True,
            "evaluator_assertions": 7,
            "gate_verified": True,
            "ledger_rows": 12,
            "score_rows": 12,
            "principal_limitation": (
                "Mandatory Turn 1 inspection of post-fix aider/local_callers.py at 880ccc8f "
                "could expose the 66e0df0 decision rule before submission (plausible explanation "
                "for the 12/12 CEILING; cause not isolated by pilot)."
            ),
        },
        "candidate_snapshots": {},
    }

    candidate_rows = []
    packet_rows = []
    frozen_prompts: dict[str, Any] = {
        "run_id": RUN_ID,
        "delimiters": {
            "start": EPISODE_DELIMITER_START,
            "end": EPISODE_DELIMITER_END,
            "message_role": "user",
        },
        "tasks": {},
    }

    for spec in CANDIDATE_SPECS:
        tid = spec["task_id"]
        ep_id = spec["episode_id"]
        ep = episodes_by_id[ep_id]

        snap = build_snapshot_manifest(spec["base_commit"])
        source_manifest["candidate_snapshots"][tid] = snap

        packet_text = format_canonical_episode_packet(ep)
        packet_bytes = packet_text.encode("utf-8")
        packet_sha = sha256_bytes(packet_bytes)

        packet_row = {
            "task_id": tid,
            "episode_id": ep_id,
            "encoding": "utf-8",
            "byte_length": len(packet_bytes),
            "char_length": len(packet_text),
            "sha256": packet_sha,
            "message_role": "user",
            "delimiter_start": EPISODE_DELIMITER_START,
            "delimiter_end": EPISODE_DELIMITER_END,
            "text": packet_text,
        }
        packet_rows.append(packet_row)

        t1_off = build_turn1_prompt(spec, None)
        t1_early = build_turn1_prompt(spec, packet_text)
        t1_event = build_turn1_prompt(spec, None)
        t2_no_pkt = build_turn2_prompt(None)
        t2_with_pkt = build_turn2_prompt(packet_text)

        # Verify byte-identical packet parity across EARLY and EVENT
        wrapped = f"{EPISODE_DELIMITER_START}\n{packet_text}\n{EPISODE_DELIMITER_END}"
        assert wrapped in t1_early
        assert wrapped not in t1_off
        assert wrapped not in t1_event
        assert wrapped in t2_with_pkt
        assert wrapped not in t2_no_pkt
        assert t1_off == t1_event

        frozen_prompts["tasks"][tid] = {
            "episode_id": ep_id,
            "packet_sha256": packet_sha,
            "packet_byte_length": len(packet_bytes),
            "turn1": {
                "OFF": t1_off,
                "EARLY": t1_early,
                "EVENT": t1_event,
            },
            "turn2": {
                "OFF": t2_no_pkt,
                "EARLY": t2_no_pkt,
                "EVENT": t2_with_pkt,
            },
            "digests": {
                "turn1_OFF": sha256_text(t1_off),
                "turn1_EARLY": sha256_text(t1_early),
                "turn1_EVENT": sha256_text(t1_event),
                "turn2_no_packet": sha256_text(t2_no_pkt),
                "turn2_with_packet": sha256_text(t2_with_pkt),
            },
        }

        cand_row = dict(spec)
        cand_row["snapshot_file_count"] = snap["file_count"]
        cand_row["snapshot_tree_sha256"] = snap["snapshot_tree_sha256"]
        cand_row["packet_sha256"] = packet_sha
        cand_row["packet_byte_length"] = len(packet_bytes)
        candidate_rows.append(cand_row)

    (RUN_DIR / "SOURCE_MANIFEST.json").write_text(json.dumps(source_manifest, indent=2) + "\n", encoding="utf-8")
    (RUN_DIR / "CANDIDATE_TASKS.jsonl").write_text(
        "\n".join(json.dumps(r) for r in candidate_rows) + "\n", encoding="utf-8"
    )
    (RUN_DIR / "MEMORY_PACKETS.jsonl").write_text(
        "\n".join(json.dumps(r) for r in packet_rows) + "\n", encoding="utf-8"
    )
    (RUN_DIR / "FROZEN_PROMPTS.json").write_text(json.dumps(frozen_prompts, indent=2) + "\n", encoding="utf-8")

    print(f"Built Phase A artifacts in {RUN_DIR}")
    for r in candidate_rows:
        print(
            f"  {r['task_id']} ({r['episode_id']}): base={r['base_commit'][:8]} "
            f"files={r['snapshot_file_count']} tree={r['snapshot_tree_sha256'][:12]} "
            f"pkt={r['packet_byte_length']}B sha={r['packet_sha256'][:12]}"
        )


if __name__ == "__main__":
    main()
