# ADR 0001: Subprocess Ports-and-Adapters integration for GRACE v0.2.0

- **Status**: Accepted
- **Date**: 2026-12-09
- **Branch**: `feat/grace-context-provider`
- **Pinned Baselines**:
  - DAEDAL `STARTING_MAIN_SHA`: `4e34b9c53c6570446aaadcc0e233d8c7591ee3e1`
  - DAEDAL `BASELINE_SHA`: `12b2218e8f1c4f0ecb5448a503416135a64dbc61` (includes `#10` bounded/deduplicated test output)
  - GRACE runtime: `v0.2.0` (`1e3dd9a63a8f5e45c056219710f1855f447afbd9`), research docs `d767a084e30d3ac536d3ba9aeb541be28ac0655a`
  - Oracle: `pavlosuperhero/oracle-rag` `main` (`832d503e5e59eb0d325eaf06ac3c37fe65b703d5`)

## Context

DAEDAL needs an optional, governed repository-memory provider so developers and
controlled GOD experiments can supply verified repository Facts and applicable
Episodes alongside or independently of Oracle external documentation.

Key constraints:

1. **Ownership of governance**: GRACE `v0.2.0` already defines and tests
   applicability verification (`applies_when`), freshness, conflict/supersession
   filtering, `must_link` closures, and schema v2/v3 contracts. Duplicating that
   logic inside DAEDAL would create drift and split-brain governance.
2. **Strict independence from Oracle**: Oracle (external technical references
   over HTTP) and GRACE (repository-scoped governed experience over local CLI)
   serve different roles and must be independently testable in 2×2 factorials
   with zero cross-imports or cross-contamination.
3. **Zero-overhead default**: Users who do not opt in (`--no-grace`, default)
   must experience zero subprocess calls, zero filesystem probes, and
   byte-identical outbound model messages.
4. **Modest hardware & local-model North Star**: The integration must not
   require a background daemon, vector database, embedding service, or extra
   runtime LLM.
5. **Preservation of legacy Project Facts**: Existing `--facts` / `/fact`
   (`aider/project_facts.py`) must remain intact without forced migration.

## Decision

Integrate GRACE into DAEDAL via a **Subprocess Ports-and-Adapters** module
(`aider/grace.py`) over the pinned GRACE `v0.2.0` Memory Core CLI:

1. **Narrow structural port (`GraceTransport` Protocol)**: Decouples the
   functional core (`GraceSession`, `GraceContextProvider`,
   `GraceActivationAdapter`, `ContextBudgetLedger`) from process execution. All
   boundaries pass immutable `@dataclass(frozen=True)` DTOs.
2. **Bounded subprocess shell (`SubprocessGraceClient`)**: Executes the pinned
   GRACE `v0.2.0` CLI (`query --response-schema 3`, `get`, `verify-cache`, and
   at-most-one `load_store.py` derived-cache rebuild per stale detection) with
   `shell=False`, worktree-pinned `cwd`/`--repo`, finite positive timeout
   (`--grace-timeout-seconds`, default `5.0`), stdout/stderr byte caps, strict
   JSON & schema version validation, and a typed `GraceError` hierarchy.
3. **Strict delivery ceiling and framing**: DAEDAL admits only `selected` and
   `applicable_advice` records (`<= 3` records, `<= 1,800` governed chars),
   preserves atomic `must_link` closures, frames output as untrusted read-only
   reference data, and emits a `GraceDeliveryReceipt` for every outbound
   delivery.
4. **Explicit CLI/YAML opt-in**: Exposed via `--grace` (default `False`),
   `--grace-cli`, `--grace-store`, `--grace-mode early|event` (default `early`),
   `--grace-timeout-seconds`, `--grace-max-context-chars` (default `1800`), and
   `--grace-fail-open` (default `True`).
5. **Isolated research replay**: Fixed-packet timing replay
   (`FixedPacketReplayTransport`) is isolated in `scripts/god_trials/` and
   never bundled into production retrieval.

## Alternatives considered

### 1. Re-implement GRACE governance inside DAEDAL
Rejected. Copying `applies_when`, freshness, and supersession logic into DAEDAL
violates the upstream boundary rule, duplicates maintenance, and risks silent
divergence from GRACE `v0.2.0` contracts.

### 2. Route GRACE through Oracle's HTTP service / vector index
Rejected. Couples two independent projects with different trust boundaries,
licenses, and data lifecycles; risks contaminating external documentation with
private repository memory; and breaks the 2×2 GOD factorial independence
requirement.

### 3. Auto-migrate legacy `--facts` into GRACE
Rejected. Breaks backwards compatibility for existing `--facts` users and
confounds experimental profiles that isolate legacy Facts vs governed GRACE
memory.

## Consequences

### Positive
- **100% governance ownership stays in GRACE `v0.2.0`**.
- **Deterministic in-memory unit tests**: `FakeGraceTransport` tests all
  session, budgeting, `must_link` shedding, deduplication, and activation logic
  without spawning subprocesses, complemented by real pinned CLI contract tests
  in temporary Git repositories.
- **Zero-overhead disabled path**: `--no-grace` adds zero runtime dependencies
  or message changes.
- **Clean composition**: Independent of `--oracle`, `--tdd`, `--local-callers`,
  and `--facts`, with unified per-turn `ContextBudgetLedger` accounting.

### Trade-offs and limitations
- **Subprocess latency**: Each live GRACE query incurs local Python subprocess
  startup overhead (mitigated by session caching across reflections and coder
  clones, and bounded by `--grace-timeout-seconds`).
- **Read-only integration**: DAEDAL does not write new Facts or Episodes into
  GRACE's canonical bank; memory authoring remains outside DAEDAL's runtime
  loop.
- **Empirical neutrality**: This architecture makes GRACE memory delivery
  observable and testable; it does not establish that GRACE improves coding
  outcomes on local models.

## Rollback plan

1. **Immediate operator rollback**: Pass `--no-grace` (CLI), set `grace: false`
   in `.aider.conf.yml`, or export `AIDER_GRACE=false`.
2. **Repository rollback**: Revert the `feat/grace-context-provider` commits to
   return to `BASELINE_SHA` (`12b2218e8f1c4f0ecb5448a503416135a64dbc61`).
3. **Zero data cleanup required**: Because DAEDAL never creates or modifies
   canonical `memory/facts.jsonl`, `memory/episodes.jsonl`, or legacy
   `.aider.facts.*` files, rollback leaves all repository memory stores intact.
