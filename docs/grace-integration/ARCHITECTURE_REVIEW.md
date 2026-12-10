# Architecture Review & Oracle Evidence Grounding (`ARCHITECTURE_REVIEW.md`)

- **Branch**: `feat/grace-context-provider`
- **CODE_COMPLETE_SHA**: `d154e08810cef8ec163b38e163a5b89fd4067aeb`
- **Oracle Catalog Grounding**:
  - `clean-architecture` (`Clean Coder Blog`, ids `a892b437bacbc32f4e64e3db`, `76c84fcb503f247ba9139a0e`, `621b19b079b610808235fed9`): Hexagonal / Ports-and-Adapters dependency rule — isolate application policy and domain logic from external CLI/transport details.
  - `cosmic-python` (`Repository Pattern`, ids `78142e17e61c03cbc9327d94`, `b49ccf962abe98bdd54642f9`, `632bd8de0be3f9227e55e3bf`): Inject a `FakeRepository`/`FakeTransport` port in tests instead of monkeypatching internal implementation details.

## Boundary Verification

1. **Module Independence**:
   - `aider/grace.py` has **zero imports** of `aider.oracle` or `memory_core`.
   - `aider/oracle.py` is **completely untouched** (`git diff 4e34b9c5..HEAD -- aider/oracle.py` is empty).
   - `aider/project_facts.py` is **completely untouched**; legacy `--facts` and governed `--grace` remain orthogonal flags.
2. **Disabled-Path Zero Overhead (`--no-grace`, default)**:
   - `aider/main.py` does not import `aider.grace` when `args.grace` is `False`.
   - `aider/coders/base_coder.py` skips all GRACE hooks, retrieval, and ledger code when `self.grace_provider is None`.
   - Verified byte-identical `format_messages()` output in `test_wp7_01_grace_disabled_message_and_execution_equivalence`.
3. **Upstream Contract Gaps & Fail-Closed Boundaries**:
   - Local installed `~/.gemini/config/skills/reasoning-bank/scripts/memory_core_cli.py` (pre-v0.2.0) supports only `--response-schema {1,2}`, whereas GRACE `v0.2.0` (`1e3dd9a6`) supports `--response-schema {1,2,3}` and `--include-retrieval-diagnostics`. `SubprocessGraceClient` fails closed with `GraceSchemaError` on unsupported schema versions or malformed output rather than silently degrading.
   - GRACE Stage 6 host-attested confirmation remains deferred upstream; `parse_grace_query_result` strictly preserves GRACE's `confirmation_basis` (`applies_when_verified` vs `caller_asserted`) and never manufactures witnesses or promotes `candidate_previews`.
4. **Hook Ordering & Composition**:
   - `response_hooks`: `[user_hooks..., OracleResponseHook, CallerContractHook]`
   - `edit_hooks`: `[user_edit_hooks..., GraceEditHook]`
   - `test_result_hooks`: `[user_test_hooks..., GraceTestHook]`
   - GRACE continuations cannot bypass `--oracle-require-search`, TDD gates, or strict caller audit.
5. **Research Transport Isolation**:
   - `FixedPacketReplayTransport` lives exclusively in `scripts/god_trials/replay_transport.py`, completely separate from production `aider/grace.py`.
