# Memory migration: YAML/Markdown to JSONL

Migrated 3 December 2026 on `feat/issue-5-b1-d1` from checkout `538cff4`.

- Canonical memory: `memory/facts.jsonl` (31 facts) and `memory/episodes.jsonl` (23 episodes), tracked.
- Derived cache: `memory/store.jsonl` and its lock, ignored. Rebuild with the reasoning-bank skill's `scripts/memory/load_store.py --repo <git-root>`.
- Prior formats are preserved unchanged in `archive/` (`FACTS.md`, `FACTS.yaml`, `REASONING_BANK.md`, `REASONING_BANK.yaml`). Their SHA-256 digests are recorded in `run.json` under `archive_sha256`.
- Bootstrap proposals (`proposal-*.md`), `coverage.json`, `events.jsonl`, `inventory*` and `upstream-tags.tsv` are the sanitized evidence cited by records.
- No `applies_when` rules were added. Episodes R-001 and R-011 cite pre-change artifact digests that no longer match the working tree; they are withheld by retrieval as historical until re-verified. R-020 remains `verified_offline` with working-byte provenance, pending committed provenance and fresh live calibration.
- Known history gap: the initial checkout was shallow (boundary `853f64b`); see `run.json`.
