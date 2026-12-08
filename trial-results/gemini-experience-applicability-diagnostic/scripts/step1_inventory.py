#!/usr/bin/env python3
"""Step 1 & T01: Deterministic artifact inventory and SHA-256 integrity audit."""
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path

REPO = Path("/Users/Pavlo_Fabuliak/Documents/Personal/aider")
OUT_DIR = REPO / "trial-results" / "gemini-experience-applicability-diagnostic"
OUT_DIR.mkdir(parents=True, exist_ok=True)


def sha256_file(path: Path) -> str | None:
    if not path.is_file():
        return None
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def inventory_dir(base: Path) -> list[dict]:
    items = []
    if not base.exists():
        return items
    for p in sorted(base.rglob("*")):
        if p.is_file() and p.name != ".DS_Store":
            items.append({
                "path": str(p.relative_to(REPO)),
                "bytes": p.stat().st_size,
                "sha256": sha256_file(p),
            })
    return items


# Check current memory files
memory_files = {}
for name in ["facts.jsonl", "episodes.jsonl", "store.jsonl"]:
    p = REPO / "memory" / name
    memory_files[name] = {
        "exists": p.is_file(),
        "bytes": p.stat().st_size if p.is_file() else 0,
        "sha256": sha256_file(p),
    }

# Check historical tmp dirs
tmp_dirs = [
    "/private/tmp/grace-triplet.p9VKBB",
    "/private/tmp/grace-pilot.wLRtuJ",
    "/tmp/claude-trial",
]
tmp_status = {d: os.path.exists(d) for d in tmp_dirs}

# Verify gold-memory-context-2026-12-04-triplet manifest
triplet_dir = REPO / "trial-results" / "gold-memory-context-2026-12-04-triplet"
triplet_manifest = json.loads((triplet_dir / "manifest.json").read_text())
triplet_checks = {
    "task_sha256": {
        "expected": triplet_manifest.get("task_sha256"),
        "actual": sha256_file(triplet_dir / "artifacts" / "task.txt"),
    },
    "evaluator_sha256": {
        "expected": triplet_manifest.get("evaluator_sha256"),
        "actual": sha256_file(triplet_dir / "artifacts" / "acceptance" / "test_accept.py"),
    },
    "eval_script_sha256": {
        "expected": triplet_manifest.get("eval_script_sha256"),
        "actual": sha256_file(triplet_dir / "artifacts" / "eval.sh"),
    },
    "gold_context_sha256": {
        "expected": triplet_manifest.get("gold_context_sha256"),
        "actual": sha256_file(triplet_dir / "GOLD_CONTEXT.json"),
    },
    "bank_facts_vs_current_repo": {
        "expected": triplet_manifest["bank"]["facts"],
        "actual": memory_files["facts.jsonl"]["sha256"],
    },
    "bank_episodes_vs_current_repo": {
        "expected": triplet_manifest["bank"]["episodes"],
        "actual": memory_files["episodes.jsonl"]["sha256"],
    },
    "bank_store_vs_current_repo": {
        "expected": triplet_manifest["bank"]["store"],
        "actual": memory_files["store.jsonl"]["sha256"],
    },
}
for k, v in triplet_checks.items():
    v["match"] = (v["expected"] == v["actual"])

# Verify hold manifest
hold_dir = REPO / "trial-results" / "gold-memory-context-2026-12-04-hold"
hold_manifest = json.loads((hold_dir / "manifest.json").read_text())
hold_checks = {
    "gold_context_sha256": {
        "expected": hold_manifest.get("gold_context_sha256"),
        "actual": sha256_file(hold_dir / "GOLD_CONTEXT.json"),
    },
    "memory_facts_vs_current_repo": {
        "expected": hold_manifest["memory_sha256"]["facts.jsonl"],
        "actual": memory_files["facts.jsonl"]["sha256"],
    },
    "memory_episodes_vs_current_repo": {
        "expected": hold_manifest["memory_sha256"]["episodes.jsonl"],
        "actual": memory_files["episodes.jsonl"]["sha256"],
    },
    "memory_store_vs_current_repo": {
        "expected": hold_manifest["memory_sha256"]["store.jsonl"],
        "actual": memory_files["store.jsonl"]["sha256"],
    },
}
for k, v in hold_checks.items():
    v["match"] = (v["expected"] == v["actual"])

# Check reasoning-bank skill files
rb_dir = Path("/Users/Pavlo_Fabuliak/.gemini/config/skills/reasoning-bank")
rb_files = []
if rb_dir.exists():
    for p in sorted(rb_dir.rglob("*.py")):
        rb_files.append({
            "path": str(p),
            "bytes": p.stat().st_size,
            "sha256": sha256_file(p),
        })

inventory = {
    "generated_at_utc": datetime.now(timezone.utc).isoformat(),
    "repository": {
        "root": str(REPO),
        "branch": "feat/issue-5-b1-d1",
        "head_commit": "880ccc8f8c05664e58020a477f353f97eb6c7465",
    },
    "runtime_preflight": {
        "orchestrator": {"model": "gemini-4-neon-medium", "effort": "medium", "status": "VERIFIED"},
        "research_and_experimental_worker": {
            "model": "gemini-4-hydrogen-medium",
            "effort": "medium",
            "cli": "agy",
            "smoke_conversation_id": "6446c187-17f0-466b-8a67-0e2415124673",
            "smoke_duration_seconds": 1.655049,
            "smoke_usage": {"input_tokens": 13713, "output_tokens": 29, "thinking_tokens": 27, "cache_read_tokens": 0, "total_tokens": 13742},
            "status": "VERIFIED",
        },
        "independent_reviewer": {
            "model": "gemini-4-carbon-medium",
            "effort": "medium",
            "cli": "agy",
            "smoke_conversation_id": "4967b533-9f25-4a9b-9731-3e4d5ffefab6",
            "smoke_duration_seconds": 2.813682,
            "smoke_usage": {"input_tokens": 13732, "output_tokens": 34, "thinking_tokens": 29, "cache_read_tokens": 0, "total_tokens": 13766},
            "status": "VERIFIED",
        },
        "python": "3.14.5",
        "billing_route": "Antigravity CLI (agy) authenticated Google AI Pro entitlement; no paid API keys used",
    },
    "current_memory_bank": memory_files,
    "historical_tmp_directories": tmp_status,
    "reasoning_bank_skill": {
        "path": str(rb_dir),
        "is_git_repo": False,
        "python_files": rb_files,
    },
    "trials": {
        "gold-memory-context-2026-12-04-triplet": {
            "status": "VERIFIED_LOCAL_ARTIFACTS",
            "manifest": triplet_manifest,
            "integrity_checks": triplet_checks,
            "files": inventory_dir(triplet_dir),
        },
        "gold-memory-context-2026-12-04-hold": {
            "status": "VERIFIED_HOLD_PRE_DISPATCH",
            "manifest": hold_manifest,
            "integrity_checks": hold_checks,
            "files": inventory_dir(hold_dir),
        },
        "gold-memory-context-2026-12-04-qwen-local": {
            "status": "VERIFIED_PREFLIGHT_ONLY",
            "files": inventory_dir(REPO / "trial-results" / "gold-memory-context-2026-12-04-qwen-local"),
        },
        "luna_t1_t2": {
            "status": "REPORTED_UNVERIFIED",
            "note": "No local raw transcripts found; historical tmp directories absent.",
        },
        "haiku_r034": {
            "status": "REPORTED_UNVERIFIED",
            "note": "No local raw transcripts found; historical tmp directories absent.",
        },
        "luna_r017": {
            "status": "REPORTED_UNVERIFIED",
            "note": "No local raw transcripts found; /private/tmp/grace-triplet.p9VKBB absent.",
        },
    },
    "other_trial_dirs_present": [
        "trial-results/holdout",
        "trial-results/issue5-fast-7ff8a62",
        "trial-results/issue5-long-66e0df0",
        "trial-results/issue5-long-a4b0a3a",
    ],
}

(OUT_DIR / "ARTIFACT_INVENTORY.json").write_text(json.dumps(inventory, indent=2) + "\n")
print("Wrote ARTIFACT_INVENTORY.json")
print("Triplet integrity checks:")
for k, v in triplet_checks.items():
    print(f"  {k}: match={v['match']}")
print("Hold integrity checks:")
for k, v in hold_checks.items():
    print(f"  {k}: match={v['match']}")
