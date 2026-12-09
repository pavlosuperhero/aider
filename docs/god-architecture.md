# GOD ecosystem architecture in DAEDAL

**GOD** consists of three independent open-source engineering components with
strict responsibility boundaries:

| Component | Repository & Pinned Baseline | Primary Responsibility |
| --- | --- | --- |
| **Oracle** | `pavlosuperhero/oracle-rag` (`main` `832d503e5e59eb0d325eaf06ac3c37fe65b703d5`) | Source-grounded external technical knowledge (books, PEPs, official API docs) served over HTTP. |
| **GRACE** | `pavlosuperhero/reasoning-bank-skill` (`v0.2.0` `1e3dd9a63a8f5e45c056219710f1855f447afbd9`; research docs `d767a084e30d3ac536d3ba9aeb541be28ac0655a`) | Repository Facts, historical engineering Episodes, applicability evaluation, freshness, and governance via CLI. |
| **DAEDAL** | `pavlosuperhero/aider` (`BASELINE_SHA` `12b2218e8f1c4f0ecb5448a503416135a64dbc61`, branched from `main` `4e34b9c53c6570446aaadcc0e233d8c7591ee3e1`) | Dependency discovery, context management, code editing, verification hooks, testing, and controlled offline evaluation. |

These components are complementary and independently opt-in. DAEDAL runs with
neither provider (`--no-oracle --no-grace`), with either provider alone
(`--oracle --no-grace`, `--no-oracle --grace`), or with both composed
(`--oracle --grace`).

## Strict separation invariants

1. **Zero cross-imports**: `aider/oracle.py` and `aider/grace.py` do not import
   each other and share no runtime state or dependencies.
2. **Zero cross-contamination**:
   - DAEDAL never ingests Oracle passages into GRACE's memory bank.
   - DAEDAL never sends GRACE records, private repository files, or evaluator
     fixtures in Oracle HTTP queries.
3. **Upstream boundary rule**: Integration lives strictly inside DAEDAL.
   Upstream Oracle and GRACE repositories remain unmodified, and DAEDAL never
   re-implements GRACE governance or Oracle retrieval internally.
4. **No hidden runtime infrastructure**: GRACE requires no background daemon,
   embedding model, vector database, or extra runtime LLM. When `--no-grace` is
   active, DAEDAL behaves identically to pre-integration DAEDAL even if GRACE
   is not installed.

## Ports & Adapters architecture (`aider/grace.py`)

Mirroring `aider/oracle.py`, `aider/grace.py` follows a **Functional Core,
Imperative Shell** (Ports and Adapters) design. All boundaries cross through
immutable `@dataclass(frozen=True)` value DTOs and a narrow `typing.Protocol`
transport port, allowing full unit testing in memory via `FakeGraceTransport`
without spawning subprocesses.

```text
+-------------------------------------------------------------------+
| DAEDAL CLI & Coder Wiring (aider/args.py, main.py, base_coder.py) |
+---------------------------------+---------------------------------+
                                  | immutable DTOs & hook results
                                  v
+-------------------------------------------------------------------+
| Functional Core (aider/grace.py)                                  |
|  - GraceConfig          (explicit opt-in & __post_init__ checks)  |
|  - GraceSession         (freshness, 1-shot rebuild, dedup)        |
|  - GraceContextProvider (<=3 records, <=1800 chars, data framing) |
|  - GraceActivationAdapter (OFF / EARLY / EVENT checkpoints)       |
|  - ContextBudgetLedger  (per-turn accounting & atomic shedding)   |
+---------------------------------+---------------------------------+
                                  | GraceTransport (Protocol)
                +-----------------+------------------+
                |                                    |
                v                                    v
+-------------------------------+   +-------------------------------+
| Imperative Shell (Production) |   | Test / Research Transports    |
| SubprocessGraceClient         |   | - FakeGraceTransport (tests)  |
|  - shell=False arg array      |   | - FixedPacketReplayTransport  |
|  - GRACE v0.2.0 CLI contract  |   |   (isolated in                |
|  - timeout, byte caps, JSON   |   |    scripts/god_trials/)       |
+-------------------------------+   +-------------------------------+
```

### Component responsibilities

| Component | Layer | Responsibility |
| --- | --- | --- |
| `GraceConfig` | Value DTO | Explicit opt-in (`enabled=False` default) and strict `__post_init__` validation (timeout, hard `<= 1800` char ceiling, mode, fail-open). |
| `GraceTransport` | Port (`Protocol`) | Narrow structural interface for `query`, `get`, `verify_cache`, and one-shot `rebuild_cache`. |
| `SubprocessGraceClient` | Imperative Shell | Executes pinned GRACE `v0.2.0` CLI via `shell=False` argument list, worktree-pinned `cwd`/`--repo`, bounded stdout/stderr, strict JSON & schema whitelist. |
| `GraceQueryRequest` / `GraceQueryResult` / `GraceDeliveryReceipt` | Value DTOs | Typed representations of schema v2/v3 `selected`, `applicable_advice`, `withheld`, `candidate_previews`, retrieval diagnostics, and actual outbound delivery provenance. |
| `GraceSession` | Functional Core | Worktree-scoped freshness revalidation (branch/`HEAD`/tracked files), at-most-one derived-cache rebuild via `load_store.py`, and deduplication across reflections and `Coder.create` clones. |
| `GraceContextProvider` | Functional Core | Enforces GRACE ceilings (`<= 3` admitted records, `<= 1,800` governed chars), preserves atomic `must_link` closures, and renders untrusted read-only reference blocks. |
| `GraceActivationAdapter` | Functional Core | Optional host-side decision checkpoints (`OFF`, `EARLY`, `EVENT`) with per-`(task, evidence_digest)` deduplication, `<= 1` continuation cap, and `decision_preceded_delivery` tracking. |
| `FixedPacketReplayTransport` | Research Adapter (`scripts/god_trials/`) | Isolated trial-only transport guaranteeing byte-identical UTF-8, SHA-256, role, and delimiters across `EARLY` and `EVENT` timing arms. Never used in production sessions. |

## Hook execution order and composition

DAEDAL composes Oracle, GRACE, TDD (`--tdd`), and caller audit
(`--local-callers-audit`) through its existing generic hook points in
`aider/hooks.py` and `aider/coders/base_coder.py`:

1. **Pre-turn context assembly**:
   - Preprocess user message (commands, URLs, file mentions).
   - Assemble read-only reference chunks in deterministic order:
     1. Base system prompts
     2. RepoMap and editable chat files
     3. Local callers (`--local-callers`) and ReadRange slices (`--local-callers-read-range`, `/read-range`)
     4. Legacy Project Facts (`--facts`, if explicitly enabled)
     5. Oracle foundation and focused evidence (`--oracle`)
     6. GRACE admitted Facts and Episodes (`--grace`, in `early` mode)
     7. Bounded test output and conversation history
   - Record all bucket counts in `ContextBudgetLedger` and apply deterministic
     shedding if combined context approaches the configured budget.
2. **Model response hooks (`response_hooks`)**:
   - Oracle response hook runs first when `--oracle` is enabled: validates
     `<oracle_search>` envelopes, enforces `--oracle-require-search` when
     active, and checks 24-hex passage citation identity.
   - TDD response hook (`--tdd`) enforces phase-appropriate completion and
     citation requirements.
   - Held responses never reach edit parsing or shell command execution.
3. **Edit hooks (`edit_hooks`)**:
   - Run before file creation, dirty commits, file writes, auto-commits, or
     shell commands.
   - TDD edit hook enforces phase file-scope boundaries (`test_only_edit` vs
     `implement`).
   - When `--grace-mode event` is explicitly enabled, the pre-edit activation
     checkpoint can inspect the proposed edit boundary (capped at `<= 1`
     continuation per checkpoint, deduplicated by `(task, evidence_digest)`).
     It never bypasses TDD vetoes or `--oracle-require-search`.
4. **Test-result hooks (`test_result_hooks`) & post-edit verification**:
   - `--auto-test` captures bounded, deduplicated command output (`#10` on
     `BASELINE_SHA` `12b2218e`) for model reflections while passing the full
     `TestRunObservation` to hooks.
   - TDD test-result hook verifies genuine red-then-green pytest transitions.
   - Strict caller audit (`--local-callers-audit --local-callers-policy strict`)
     audits proposed diffs against caller contracts before auto-commit.
   - In `--grace-mode event`, post-test-failure and pre-retry reflection
     checkpoints can deliver newly applicable governed memory within the same
     `<= 1` continuation cap and without bypassing TDD or caller-audit gates.

## Unified per-turn `ContextBudgetLedger` and shedding policy

Every turn tracks character and token usage across seven separate buckets so
combined `--oracle --grace` runs remain transparent and bounded:

| Priority (Retained Longest) | Bucket | Notes |
| --- | --- | --- |
| 1 (Required) | Base system prompts | Core coding instructions and active policy headers. |
| 2 (Required) | RepoMap & editable chat files | Active workspace files under edit. |
| 3 (Required/Bounded) | Bounded test output & conversation history | Bounded via `#10` (`MAX_COMMAND_OUTPUT_CHARS=8000`) and Aider's existing history summarizer. |
| 4 (Optional, shed last) | Local callers & ReadRange excerpts | Bounded call-site excerpts and `/read-range` slices. |
| 5 (Optional) | Oracle foundation & focused evidence | Governed by `--oracle-max-context-tokens`; whole passages only. |
| 6 (Optional) | GRACE Facts & Episodes + wrapper overhead | Governed by `--grace-max-context-chars` (`<= 1800` payload chars); atomic `must_link` closures only. |
| 7 (Optional, shed first) | Legacy Project Facts (`--facts`) | Rendered in its own labeled block if explicitly enabled alongside `--grace`. |

### Deterministic atomic `must_link` shedding rules

When combined context approaches the configured model context budget:

- **Whole-block or atomic-closure shedding only**: Optional blocks are dropped
  in reverse priority order (highest bucket number first). Within GRACE,
  records belonging to a transitive `must_link` closure are treated as an
  indivisible unit—either the entire closure fits and is delivered, or the
  entire closure is shed cleanly.
- **No mid-closure slicing**: DAEDAL never truncates a `must_link` closure or
  cuts a GRACE record mid-citation to squeeze into a tight window.
- **No silent window expansion**: DAEDAL never silently increases the model's
  configured context window to accommodate extra providers.
- **Explicit abstention accounting**: Every shed block or closure is recorded
  in `ContextBudgetLedger` and `GraceDeliveryReceipt` so trials can distinguish
  budget-induced abstention from retrieval miss or governance rejection.

## Explicit non-goals

The following are deliberately out of scope for DAEDAL's GRACE integration:

- **No PRODIGY graphs or Experience Evolution inside DAEDAL**: Longitudinal
  memory synthesis, promotion, and evolution belong strictly in GRACE.
- **No contextual bandits or runtime LLM observers/routers**: Activation and
  budgeting are deterministic host-side logic, not extra model calls.
- **No background daemons, vector DBs, or embedding services for GRACE**:
  GRACE runs strictly as a bounded local CLI subprocess.
- **No model training or fine-tuning**: GOD evaluates inference-time context
  and verification with unmodified local models.
- **No assumed synergy**: Architecture ensures clean composition and
  observability; whether Oracle, GRACE, or GOD improves local-model coding
  performance is an empirical question left to controlled trials.
