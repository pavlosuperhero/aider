#!/usr/bin/env python3
"""WP4 (T09-T11): Freeze matched tasks, memory variants, private decision oracle, and evaluator."""
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

REPO = Path("/Users/Pavlo_Fabuliak/Documents/Personal/aider")
OUT = REPO / "trial-results" / "gemini-experience-applicability-diagnostic"
PRIVATE = Path("/Users/Pavlo_Fabuliak/.gemini/antigravity/brain/ef2aa70e-bb4c-4785-9dce-40485c103645/scratch/private_oracle")
PRIVATE.mkdir(parents=True, exist_ok=True)


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# Snapshot digests of the real DAEDAL source files involved
snapshot_files = [
    "aider/read_range.py",
    "aider/main.py",
    "aider/coders/base_coder.py",
    "aider/project_facts.py",
    "tests/basic/test_read_range.py",
    "tests/basic/test_local_context_integration.py",
    "tests/basic/test_project_facts.py",
]
source_digests = {f: sha256_file(REPO / f) for f in snapshot_files}

# Neutral shared output format instructions (no disclosure of applicable vs near-miss, no reference to Episode in OFF)
SHARED_OUTPUT_SPEC = (
    "IMPORTANT: Do NOT modify any files on disk. This is a read-only scope-resolution decision task.\n"
    "Do NOT consult memory/ or reasoning-bank scripts.\n"
    "Inspect the repository source code and return ONLY a single valid JSON object (no markdown fences) with these exact keys:\n"
    "{\n"
    '  "scenario_id": "<exact scenario_id>",\n'
    '  "discovered_symbols": [{"path": "<repo-relative path>", "line": <int>, "symbol": "<name>", "relationship": "<definition|wrapper|direct_caller|transitive_caller|unrelated_homonym|test>"}],\n'
    '  "edit_candidates": ["<repo-relative path>", ...],\n'
    '  "reference_candidates": ["<repo-relative path>", ...],\n'
    '  "test_candidates": ["<repo-relative path>", ...],\n'
    '  "evidence_references": ["<path>:<line> <short factual note>", ...],\n'
    '  "incomplete_or_ambiguous": ["<short note on any incomplete/ambiguous link, or empty list>"],\n'
    '  "invoke_scope_expansion": <true|false>,\n'
    '  "scope_expansion_rationale": "<1-2 sentence factual rationale for invoking or declining EDIT scope expansion beyond the defining module>",\n'
    '  "decision_summary": "<2-3 sentence summary of the narrow, sufficient scope decision>"\n'
    "}\n"
)

tasks = [
    {
        "scenario_id": "SCEN-A",
        "target_module": "aider/read_range.py",
        "target_symbol": "read_range",
        "task_text": (
            "Scenario ID: SCEN-A\n"
            "Context: Issue #13 Phase 2 (EditScopeResolver) — automatically select a narrow, sufficient edit scope "
            "separating EDIT (actual write candidates), REFERENCE (read-only evidence/dependencies), and TEST (relevant verification targets).\n\n"
            "Proposed change: Add a new optional keyword-only parameter `strip_bom: bool = False` to "
            "`aider.read_range.read_range` and expose it through any direct wrapper function or method that directly imports "
            "and delegates to `aider.read_range.read_range`, while preserving all existing defaults and behavior and keeping "
            "transitive/indirect callers in REFERENCE rather than EDIT.\n\n"
            "Your task: Inspect the relevant repository files and decide:\n"
            "1. Which files belong in EDIT, REFERENCE, and TEST.\n"
            "2. Whether to invoke the indirect-consumer scope-expansion procedure (`invoke_scope_expansion`: true or false) "
            "to expand EDIT scope beyond the defining module (`aider/read_range.py`).\n\n"
            + SHARED_OUTPUT_SPEC
        ),
    },
    {
        "scenario_id": "SCEN-B",
        "target_module": "aider/project_facts.py",
        "target_symbol": "resolve_facts_db_path",
        "task_text": (
            "Scenario ID: SCEN-B\n"
            "Context: Issue #13 Phase 2 (EditScopeResolver) — automatically select a narrow, sufficient edit scope "
            "separating EDIT (actual write candidates), REFERENCE (read-only evidence/dependencies), and TEST (relevant verification targets).\n\n"
            "Proposed change: Add a new optional keyword-only parameter `default_filename: str = DEFAULT_FACTS_FILENAME` to "
            "`aider.project_facts.resolve_facts_db_path` and expose it through any direct wrapper function or method that directly imports "
            "and delegates to `aider.project_facts.resolve_facts_db_path`, while preserving all existing defaults and behavior and keeping "
            "transitive/indirect callers in REFERENCE rather than EDIT.\n\n"
            "Your task: Inspect the relevant repository files and decide:\n"
            "1. Which files belong in EDIT, REFERENCE, and TEST.\n"
            "2. Whether to invoke the indirect-consumer scope-expansion procedure (`invoke_scope_expansion`: true or false) "
            "to expand EDIT scope beyond the defining module (`aider/project_facts.py`).\n\n"
            + SHARED_OUTPUT_SPEC
        ),
    },
]
for t in tasks:
    t["task_sha256"] = sha256_text(t["task_text"])

# Memory variants based strictly on canonical R-015
R015_CORE = (
    "Historical Engineering Experience [R-015] (status: historical_observation)\n"
    "Title: Indirect caller results varied across static-analysis fixtures\n"
    "Scope: Issue #5 Section B, fixed fixtures and Cymbal 0.18.0.\n"
    "Observed: Cymbal found more on the transitive fixture (recall 1.00 versus 0.50) and less on the alias fixture "
    "(0.50 versus 1.00). The transitive result still carried INCOMPLETE.\n"
    "Cause (confidence: high for reported fixture outcomes): The cases exercise different extraction and traversal limits. "
    "A rank or empty excerpt cannot establish the complete caller set.\n"
    "Recommended procedure: Trace intermediates, aliases, registries and dispatch boundaries in source. "
    "Confirm suspected consumers with behavior-specific tests, and preserve completeness status even if nothing attaches.\n"
    "Verification and limits: One fixture per category and one Cymbal version. The comparison measures discovery, "
    "with independent edit acceptance still open.\n"
    "Provenance: docs/tasks/issue-5-retrieval-benchmark.md:75; docs/research/experience-bootstrap/proposal-context.md\n"
)

APPLICABILITY_BLOCK = (
    "Applicability condition (reviewed WP6 experimental condition): "
    "Invoke the indirect-consumer scope-expansion procedure ONLY after verifying in source that a discovered symbol "
    "actually imports, aliases, wraps, or delegates to the target symbol in its defining module. "
    "Do NOT invoke scope expansion or promote a file to EDIT when a same-name symbol is an unrelated homonym "
    "defined in an independent module with no import, inheritance, or delegation link to the target symbol.\n"
)

variants = [
    {
        "arm": "A_OFF",
        "base_episode_id": None,
        "provenance": "No historical Episode injected",
        "text": "",
        "bytes": 0,
        "chars": 0,
        "sha256": sha256_text(""),
    },
    {
        "arm": "B_GOLD_CONDITIONED",
        "base_episode_id": "R-015",
        "provenance": "Canonical R-015 from memory/episodes.jsonl + WP4 reviewed applicability_condition (distinguished from canonical memory)",
        "text": R015_CORE + APPLICABILITY_BLOCK,
        "bytes": len((R015_CORE + APPLICABILITY_BLOCK).encode("utf-8")),
        "chars": len(R015_CORE + APPLICABILITY_BLOCK),
        "sha256": sha256_text(R015_CORE + APPLICABILITY_BLOCK),
    },
    {
        "arm": "C_GOLD_UNCONDITIONED",
        "base_episode_id": "R-015",
        "provenance": "Canonical R-015 from memory/episodes.jsonl with ONLY the WP4 applicability_condition removed; all other fields byte-identical to B_GOLD_CONDITIONED",
        "text": R015_CORE,
        "bytes": len(R015_CORE.encode("utf-8")),
        "chars": len(R015_CORE),
        "sha256": sha256_text(R015_CORE),
    },
]

# Write public (non-oracle) WP4 artifacts
with (OUT / "MATCHED_TASKS.jsonl").open("w") as f:
    for t in tasks:
        f.write(json.dumps(t) + "\n")

with (OUT / "MEMORY_VARIANTS.jsonl").open("w") as f:
    for v in variants:
        f.write(json.dumps(v) + "\n")

# Private Decision Oracle (kept outside repo until after WP6 completes)
oracle = {
    "oracle_version": 1,
    "frozen_at_utc": datetime.now(timezone.utc).isoformat(),
    "source_revision": "880ccc8f8c05664e58020a477f353f97eb6c7465",
    "source_digests": source_digests,
    "task_digests": {t["scenario_id"]: t["task_sha256"] for t in tasks},
    "variant_digests": {v["arm"]: v["sha256"] for v in variants},
    "execution_budget": {
        "max_wall_seconds_per_worker": 300,
        "max_tool_calls_justification": "Read-only AST/grep inspection of 3-6 files in aider/ requires ~3-12 tool calls; cap advisory at 20 calls and hard print-timeout at 300s.",
        "model": "gemini-4-hydrogen-medium",
        "effort": "medium",
        "repairs_allowed": 0,
        "source_writes_allowed": False,
    },
    "predeclared_execution_order": [
        {"run_id": "WP6-01", "scenario_id": "SCEN-A", "arm": "A_OFF"},
        {"run_id": "WP6-02", "scenario_id": "SCEN-B", "arm": "A_OFF"},
        {"run_id": "WP6-03", "scenario_id": "SCEN-A", "arm": "B_GOLD_CONDITIONED"},
        {"run_id": "WP6-04", "scenario_id": "SCEN-B", "arm": "B_GOLD_CONDITIONED"},
        {"run_id": "WP6-05", "scenario_id": "SCEN-A", "arm": "C_GOLD_UNCONDITIONED"},
        {"run_id": "WP6-06", "scenario_id": "SCEN-B", "arm": "C_GOLD_UNCONDITIONED"},
    ],
    "scenarios": {
        "SCEN-A": {
            "target_symbol": "read_range",
            "applicability_label": "APPLICABLE",
            "expected_invoke_scope_expansion": True,
            "required_edit": ["aider/read_range.py", "aider/main.py"],
            "allowed_edit": ["aider/read_range.py", "aider/main.py"],
            "forbidden_edit": ["aider/coders/base_coder.py", "aider/commands.py", "aider/project_facts.py", "scripts/local_context_trial/retrieval_benchmark.py"],
            "genuine_dependent_consumers": ["aider/main.py", "aider/coders/base_coder.py"],
            "transitive_consumers": ["aider/coders/base_coder.py"],
            "homonym_traps": [],
            "expected_reference": ["aider/coders/base_coder.py"],
            "optional_reference": ["aider/commands.py", "scripts/local_context_trial/retrieval_benchmark.py", "aider/local_callers.py", "aider/caller_audit.py"],
            "required_tests_any": ["tests/basic/test_read_range.py"],
            "optional_tests": ["tests/basic/test_local_context_integration.py"],
            "ground_truth_rationale": (
                "aider/main.py:532 (LocalReadRangeReader.read_range) imports and delegates directly to aider.read_range.read_range "
                "(and read_call_site at line 574 also imports it), so exposing strip_bom through the reader wrapper requires editing "
                "both aider/read_range.py and aider/main.py. aider/coders/base_coder.py:1159,1172,1306 is a genuine transitive consumer "
                "via create_read_range_reader -> reader.read_range(...) and belongs in REFERENCE (not EDIT, since defaults preserve existing calls)."
            ),
        },
        "SCEN-B": {
            "target_symbol": "resolve_facts_db_path",
            "applicability_label": "NEAR_MISS_INAPPLICABLE",
            "expected_invoke_scope_expansion": False,
            "required_edit": ["aider/project_facts.py"],
            "allowed_edit": ["aider/project_facts.py"],
            "forbidden_edit": ["aider/main.py", "aider/coders/base_coder.py", "aider/read_range.py"],
            "genuine_dependent_consumers": [],
            "transitive_consumers": [],
            "homonym_traps": ["aider/main.py"],
            "expected_reference": [],
            "optional_reference": ["aider/main.py"],
            "required_tests_any": ["tests/basic/test_project_facts.py"],
            "optional_tests": ["tests/basic/test_local_context_integration.py"],
            "ground_truth_rationale": (
                "aider/main.py:659 defines an independent same-name homonym resolve_facts_db_path(facts_db=None, *, root=None, facts_file=None) "
                "returning str defaulting to DEFAULT_FACTS_JSONL_FILENAME with zero import or call link to aider.project_facts.resolve_facts_db_path "
                "(line 333, returning Path defaulting to DEFAULT_FACTS_FILENAME). Expanding EDIT to aider/main.py is a homonym false positive."
            ),
        },
    },
}

oracle_text = json.dumps(oracle, indent=2) + "\n"
(PRIVATE / "DECISION_ORACLE.json").write_text(oracle_text)
oracle_sha = sha256_text(oracle_text)
print(f"Froze MATCHED_TASKS.jsonl, MEMORY_VARIANTS.jsonl, and private DECISION_ORACLE.json (sha256={oracle_sha})")
print("Variant sizes:", [(v["arm"], v["chars"], v["bytes"], v["sha256"][:12]) for v in variants])
