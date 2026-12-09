"""Generate full metadata JSONL from the pinned refs in run.json (Git and stdlib only)."""

import argparse
import collections
import hashlib
import json
from pathlib import Path
import re
import subprocess


def git(repo, *args):
    return subprocess.check_output(["git", "-C", str(repo), *args])


def records(repo, revisions):
    if not revisions:
        return
    data = git(
        repo, "log", "--reverse", "--topo-order", "--root", "--diff-merges=first-parent",
        "--no-renames", "--no-ext-diff", "--no-textconv", "--name-only", "-z",
        "--format=%x00AIDER_INVENTORY%x00%H%x00%P%x00%aI%x00%cs%x00%s%x00%b%x00", *revisions, "--",
    )
    for entry in data.split(b"\x00AIDER_INVENTORY\x00")[1:]:
        sha, parents, authored, committed, subject, body, paths = entry.decode(
            "utf-8", errors="replace"
        ).split("\0", 6)
        paths = paths.lstrip("\0").removeprefix("\n").rstrip("\0").split("\0")
        yield {
            "sha": sha, "parents": parents.split(), "author_date": authored,
            "committer_date": committed, "subject": subject, "body": body,
            "paths": sorted({path for path in paths if path}),
            "pr_numbers": sorted({int(number) for match in re.findall(
                r"Merge pull request #(\d+)|\(#(\d+)\)", subject
            ) for number in match if number}),
        }


def write_population(repo, target, revisions):
    expected = set(git(repo, "rev-list", *revisions).decode().splitlines()) if revisions else set()
    seen = set()
    stats = collections.Counter()
    digest = hashlib.sha256()
    with target.open("wb") as stream:
        for record in records(repo, revisions):
            sha = record["sha"]
            if sha in seen or sha not in expected:
                raise ValueError(f"Unexpected commit {sha}")
            seen.add(sha)
            line = (json.dumps(record, sort_keys=True, ensure_ascii=True) + "\n").encode()
            stream.write(line)
            digest.update(line)
            stats["merges"] += len(record["parents"]) > 1
            stats["roots"] += not record["parents"]
            stats["test_changes"] += any(p.startswith("tests/") for p in record["paths"])
            stats["release_history_changes"] += "HISTORY.md" in record["paths"]
            stats["reverts"] += record["subject"].lower().startswith("revert ")
            stats["pr_references"] += bool(record["pr_numbers"])
    if seen != expected:
        raise ValueError(f"{target.name}: {len(expected - seen)} commits missing")
    return {"commits": len(seen), **stats, "sha256": digest.hexdigest()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--git-repo", type=Path, required=True, help="Git object database with pinned commits")
    parser.add_argument("--output", type=Path, required=True, help="Directory for generated inventory")
    args = parser.parse_args()
    manifest = json.loads(Path(__file__).with_name("run.json").read_text())
    repo = args.git_repo
    if git(repo, "rev-parse", "--is-shallow-repository").strip() != b"false":
        parser.error("Use a full Git object database.")
    baseline = manifest["inherited_baseline"]
    ranges = {
        "inherited-upstream": [baseline],
        "fork": [*manifest["inventory_fork_tips"].values(), f"^{baseline}"],
        "post-baseline-upstream": [
            *manifest["inventory_upstream_tips"].values(), f"^{baseline}"
        ],
    }
    args.output.mkdir(parents=True, exist_ok=True)
    stats = {
        name: write_population(repo, args.output / f"{name}.jsonl", revisions)
        for name, revisions in ranges.items()
    }
    print(json.dumps(stats, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
