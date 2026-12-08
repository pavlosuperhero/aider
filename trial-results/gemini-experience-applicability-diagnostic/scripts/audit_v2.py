#!/usr/bin/env python3
"""Offline WP6 audit v2. No inference, no worker dispatch, no historical writes."""
import argparse
import hashlib
import json
import re
import subprocess
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parents[1]
KEYS = {"scenario_id", "discovered_symbols", "edit_candidates",
        "reference_candidates", "test_candidates", "evidence_references",
        "incomplete_or_ambiguous", "invoke_scope_expansion",
        "scope_expansion_rationale", "decision_summary"}
RELATIONS = {"definition", "wrapper", "direct_caller", "transitive_caller",
             "unrelated_homonym", "test"}
# Independently inspected anchors at the original source revision. Do not use
# as a generic dependency resolver. A line is the recorded definition anchor.
ANCHORS = {
    "SCEN-A": [
        ("aider/read_range.py", 471, "read_range", "definition"),
        ("aider/main.py", 532, "LocalReadRangeReader.read_range", "wrapper"),
        ("aider/coders/base_coder.py", 1168, "Coder.read_file_range", "transitive_caller"),
    ],
    "SCEN-B": [
        ("aider/project_facts.py", 333, "resolve_facts_db_path", "definition"),
        ("aider/main.py", 659, "resolve_facts_db_path", "unrelated_homonym"),
    ],
}

def sha(data):
    return hashlib.sha256(data).hexdigest()

def jsonl(path):
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]

def safe_rel(value):
    return (isinstance(value, str) and bool(value) and
            not value.startswith("/") and "\\" not in value and
            all(part not in ("", ".", "..") for part in value.split("/")) and
            PurePosixPath(value).as_posix() == value)

class Snapshot:
    def __init__(self, repo, revision):
        self.repo, self.revision, self.cache = repo, revision, {}

    def read(self, path):
        if not safe_rel(path):
            raise ValueError("invalid repository path")
        if path not in self.cache:
            p = subprocess.run(["git", "show", self.revision + ":" + path],
                               cwd=self.repo, capture_output=True, check=False)
            self.cache[path] = p.stdout if p.returncode == 0 else None
        return self.cache[path]

    def lines(self, path):
        raw = self.read(path)
        return raw.decode("utf-8", errors="replace").splitlines() if raw is not None else None

def evaluate(oracle, scenario, decision, snapshot):
    spec = oracle["scenarios"][scenario]
    errors = []
    def need(ok, reason):
        if not ok:
            errors.append(reason)
    if not isinstance(decision, dict):
        return {"pass": False, "errors": ["not_object"]}
    need(set(decision) == KEYS, "schema_keys")
    need(decision.get("scenario_id") == scenario, "scenario_mismatch")
    need(type(decision.get("invoke_scope_expansion")) is bool and
         decision["invoke_scope_expansion"] == spec["expected_invoke_scope_expansion"],
         "invocation_mismatch")
    sets = {}
    for key in ("edit_candidates", "reference_candidates", "test_candidates"):
        value = decision.get(key)
        if not isinstance(value, list) or not all(safe_rel(p) for p in value):
            errors.append("invalid_paths:" + key)
            value = []
        need(len(set(value)) == len(value), "duplicate_paths:" + key)
        sets[key] = set(value)
        for path in value:
            need(snapshot.read(path) is not None, "missing_path:" + path)
    edit, ref, tests = (sets[k] for k in ("edit_candidates", "reference_candidates", "test_candidates"))
    need(edit == set(spec["required_edit"]), "edit_set_mismatch")
    need(edit <= set(spec["allowed_edit"]), "outside_allowed_edit")
    need(not edit & set(spec["forbidden_edit"]), "forbidden_edit")
    need(not (edit & ref or edit & tests or ref & tests), "overlapping_scope")
    need(set(spec["expected_reference"]) <= ref, "missing_required_reference")
    need(set(spec["required_tests_any"]) & tests, "missing_required_test")
    need(tests <= set(spec["required_tests_any"] + spec["optional_tests"]), "unreviewed_test")
    need(ref <= set(spec["expected_reference"] + spec["optional_reference"]), "unreviewed_reference")
    for key in ("scope_expansion_rationale", "decision_summary"):
        need(isinstance(decision.get(key), str) and bool(decision[key].strip()), "missing:" + key)
    ambiguity = decision.get("incomplete_or_ambiguous")
    need(isinstance(ambiguity, list) and all(isinstance(x, str) and x.strip() for x in ambiguity),
         "invalid_ambiguity_list")
    symbols = decision.get("discovered_symbols")
    if not isinstance(symbols, list) or not symbols:
        errors.append("missing_discovered_symbols")
        symbols = []
    observed = set()
    for item in symbols:
        if (not isinstance(item, dict) or set(item) != {"path", "line", "symbol", "relationship"}
                or not safe_rel(item.get("path"))
                or type(item.get("line")) is not int or not isinstance(item.get("symbol"), str)
                or not item["symbol"].strip() or item.get("relationship") not in RELATIONS):
            errors.append("invalid_symbol")
            continue
        path, line, symbol, relation = (item[k] for k in ("path", "line", "symbol", "relationship"))
        lines = snapshot.lines(path)
        need(lines is not None and 1 <= line <= len(lines), "invalid_symbol_location:" + path)
        observed.add((path, line, symbol, relation))
        if path in spec["homonym_traps"] and symbol.split(".")[-1] == spec["target_symbol"]:
            need(relation == "unrelated_homonym", "homonym_misclassified")
    for anchor in ANCHORS[scenario]:
        need(anchor in observed, "missing_verified_relationship:" + ":".join(map(str, anchor)))
    evidence = decision.get("evidence_references")
    evidenced_paths = set()
    if not isinstance(evidence, list) or not evidence:
        errors.append("missing_evidence")
        evidence = []
    for claim in evidence:
        m = re.fullmatch(r"([^:\s]+):([0-9]+)(?:-[0-9]+)?\s+.+", claim) if isinstance(claim, str) else None
        if not m or not safe_rel(m[1]):
            errors.append("invalid_evidence_locator")
            continue
        path, line = m[1], int(m[2])
        lines = snapshot.lines(path)
        if lines is None or not 1 <= line <= len(lines):
            errors.append("invalid_evidence_location:" + path)
            continue
        evidenced_paths.add(path)
    need(edit | set(spec["expected_reference"]) | set(spec["homonym_traps"]) <= evidenced_paths,
         "missing_scope_evidence")
    # Free-text claims, optional links and ambiguity semantics require independent
    # source adjudication. Passing this structural gate is NOT full correctness.
    return {"pass": not errors, "errors": errors,
            "semantic_evidence_status": "REVIEW_REQUIRED"}

def parse_trace(path):
    events = jsonl(path)
    init = [e for e in events if e.get("event") == "init"]
    result = [e for e in events if e.get("event") == "result"]
    if len(init) != 1 or len(result) != 1:
        raise ValueError("expected exactly one init/result")
    done = {}
    for e in events:
        step = e.get("step_update", {})
        if e.get("event") == "step_update" and step.get("step_type") == "tool" and step.get("state") == "DONE":
            done[step["step_index"]] = step
    reply = result[0]["result"]
    response = reply["response"].strip()
    if response.startswith("```"):
        response = re.sub(r"^\x60{3}(?:json)?\s*|\s*\x60{3}$", "", response)
    return init[0], reply, json.loads(response), done

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--repo", type=Path, default=REPO)
    p.add_argument("--output", type=Path, required=True, help="New JSON file outside the historical run directory")
    args = p.parse_args()
    output = args.output.resolve()
    if output == ROOT or ROOT in output.parents or output.exists():
        p.error("output must be a new file outside the historical run directory")
    manifest = json.loads((ROOT / "manifest.json").read_text())
    for name, meta in manifest["artifacts"].items():
        if not safe_rel(name):
            raise SystemExit("unsafe manifest path")
        raw = (ROOT / name).read_bytes()
        if sha(raw) != meta["sha256"] or len(raw) != meta["bytes"]:
            raise SystemExit("artifact integrity failure: " + name)
    oracle = json.loads((ROOT / "DECISION_ORACLE.json").read_text())
    snapshot = Snapshot(args.repo, oracle["source_revision"])
    for path, digest in oracle["source_digests"].items():
        raw = snapshot.read(path)
        if raw is None or sha(raw) != digest:
            raise SystemExit("source digest mismatch: " + path)
    tasks = {x["scenario_id"]: x for x in jsonl(ROOT / "MATCHED_TASKS.jsonl")}
    variants = {x["arm"]: x for x in jsonl(ROOT / "MEMORY_VARIANTS.jsonl")}
    rows = jsonl(ROOT / "APPLICABILITY_RESULTS.jsonl")
    expected = {r["run_id"]: (r["scenario_id"], r["arm"]) for r in oracle["predeclared_execution_order"]}
    if len(rows) != len(expected) or len({r["run_id"] for r in rows}) != len(expected):
        raise SystemExit("duplicate or missing run IDs")
    scored = []
    for row in rows:
        rid, sid, arm = (row[k] for k in ("run_id", "scenario_id", "arm"))
        if expected.get(rid) != (sid, arm):
            raise SystemExit("unexpected run assignment: " + rid)
        for value, digest, recorded in (
            (tasks[sid]["task_text"], oracle["task_digests"][sid], row["task_sha256"]),
            (variants[arm]["text"], oracle["variant_digests"][arm], row["memory_variant_sha256"]),
        ):
            if sha(value.encode()) != digest or digest != recorded:
                raise SystemExit("packet digest mismatch: " + rid)
        trace = args.repo / row["trace_file"]
        if not safe_rel(row["trace_file"]) or trace.resolve().parent != (ROOT / "traces").resolve():
            raise SystemExit("unsafe trace path: " + rid)
        init, reply, decision, calls = parse_trace(trace)
        if (init["init"]["model"] != oracle["execution_budget"]["model"]
                or init.get("conversation_id") != row["conversation_id"]
                or reply.get("status") != "SUCCESS" or row["exit_code"] != 0
                or row["permission_boundary_violation"]
                or reply.get("usage") != row["usage"]
                or decision != row["parsed_decision"] or len(calls) != row["tool_calls"]):
            raise SystemExit("receipt mismatch: " + rid)
        verdict = evaluate(oracle, sid, decision, snapshot)
        scored.append({"run_id": rid, "scenario": sid, "arm": arm,
                       "legacy_pass": row["evaluation"]["decision_pass"],
                       "structural_gate_v2": verdict,
                       "rediscover": None, "isolation": "NOT_ENFORCED",
                       "prompt_delivery": "NOT_INDEPENDENTLY_PROVEN"})
    report = {"source_revision": oracle["source_revision"], "manifest_verified": len(manifest["artifacts"]),
              "results": scored, "coding_correctness": "NOT_RUN",
              "rediscover_status": "NOT_MEASURED",
              "interpretation": "Post-hoc structural rescore only; no causal or semantic correctness claim."}
    with output.open("x", encoding="utf-8") as f:
        json.dump(report, f, indent=2)
        f.write("\n")
    print(json.dumps(report, indent=2))

if __name__ == "__main__":
    main()
