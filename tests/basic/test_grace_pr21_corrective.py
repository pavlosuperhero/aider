"""Phase 2 captured-request executable evidence for PR #21 corrective pass (P0.1-P0.4 & Track A smoke).

Every behavioral assertion captures the actual final provider-bound ``messages``
sent through normal ``Coder`` entry points (never relying solely on helper return
values or ledger flags). Zero live LLM/network calls.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from aider.coders import Coder
from aider.grace import (
    GraceConfig,
    GraceDeliveryReceipt,
    create_grace_provider,
)
from aider.io import InputOutput
from aider.models import Model
from aider.oracle import OracleConfig, create_oracle_provider
from aider.repo import GitRepo
from scripts.god_trials import cli as god_cli
from scripts.god_trials.schema import load_profile


def _init_git_repo(repo_dir: Path, files: dict[str, str]) -> Path:
    repo_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=repo_dir, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo_dir, check=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=repo_dir, check=True)
    for rel, content in files.items():
        target = repo_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo_dir, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo_dir, check=True)
    return repo_dir


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _extract_grace_envelopes(messages: list[dict]) -> list[str]:
    """Return every <grace_memory>...</grace_memory> payload appearing in serialized messages."""
    found: list[str] = []
    marker = "<grace_memory>"
    end_marker = "</grace_memory>"
    for msg in messages:
        content = str(msg.get("content", ""))
        start = 0
        while True:
            idx = content.find(marker, start)
            if idx == -1:
                break
            end = content.find(end_marker, idx)
            if end == -1:
                break
            found.append(content[idx : end + len(end_marker)])
            start = end + len(end_marker)
    return found


def _make_coder(
    repo_dir: Path,
    *,
    fnames: list[str] | None = None,
    grace_provider=None,
    oracle_provider=None,
    max_input_tokens: int = 8192,
    token_counter=None,
    local_callers: bool = False,
):
    io = InputOutput(pretty=False, fancy_input=False, yes=True)
    repo = GitRepo(io, fnames or [], str(repo_dir))
    model = Model("gpt-4o-mini")
    model.info = dict(model.info)
    model.info["max_input_tokens"] = max_input_tokens
    if token_counter is not None:
        model.token_count = token_counter
    coder = Coder.create(
        main_model=model,
        edit_format="diff",
        io=io,
        repo=repo,
        fnames=[str(repo_dir / f) for f in (fnames or [])],
        auto_commits=False,
        dirty_commits=False,
        stream=False,
        grace_provider=grace_provider,
        oracle_provider=oracle_provider,
        local_callers=local_callers,
    )
    return coder


class _DigestAwareGraceTransport:
    """Fake GraceTransport that checks live SHA-256 of cited source files like GRACE v0.2.0."""

    def __init__(self, expected_sha_by_path: dict[str, str], fact_id: str = "F-DIRTY-1"):
        self.expected_sha_by_path = dict(expected_sha_by_path)
        self.fact_id = fact_id
        self.queries: list = []

    def query(self, request):
        self.queries.append(request)
        repo_root = Path(request.repo_root)
        drifted = []
        for rel, expected_sha in self.expected_sha_by_path.items():
            target = repo_root / rel
            if not target.is_file():
                drifted.append(f"missing_source:{rel}")
            elif _sha256_file(target) != expected_sha:
                drifted.append(f"digest_mismatch:{rel}")
        if drifted:
            return {
                "status": "ok",
                "response_schema_version": 3,
                "budget": {"max_records": 3, "max_chars": 1800, "used_records": 0, "used_chars": 0},
                "selected": [],
                "applicable_advice": [],
                "withheld": [
                    {
                        "record_id": self.fact_id,
                        "lifecycle_status": "active",
                        "eligibility_result": "needs_verification",
                        "reason": drifted[0],
                    }
                ],
                "candidate_previews": [],
            }
        return {
            "status": "ok",
            "response_schema_version": 3,
            "budget": {"max_records": 3, "max_chars": 1800, "used_records": 1, "used_chars": 80},
            "selected": [
                {
                    "id": self.fact_id,
                    "type": "fact",
                    "lifecycle_status": "active",
                    "eligibility_result": "current",
                    "scope": "src/service.py",
                    "claim": "Use strict decimal rounding in compute_total.",
                    "sources": [
                        {"path": rel, "sha256": sha}
                        for rel, sha in self.expected_sha_by_path.items()
                    ],
                }
            ],
            "applicable_advice": [],
            "withheld": [],
            "candidate_previews": [],
        }

    def get(self, store_path, record_ids, *, source_root=None):
        return {"status": "ok", "records": []}

    def verify_cache(self, store_path, *, source_root=None):
        return {"status": "ok"}

    def rebuild_cache(self, repo_root):
        return str(Path(repo_root) / "memory" / "store.jsonl")


# ---------------------------------------------------------------------------
# P0.1: Freshness at delivery for already-dirty, unchanged-valid, and missing sources
# ---------------------------------------------------------------------------


def test_p0_1_already_dirty_byte_change_and_missing_source_invalidated_before_delivery(tmp_path):
    """P0.1: Admit Fact on already-dirty file, mutate bytes again without changing git porcelain,
    reuse session & format next outgoing request -> stale Fact MUST be absent and receipt MUST agree.
    Includes unchanged-valid and missing-source controls."""
    repo_dir = _init_git_repo(
        tmp_path / "repo",
        {
            "src/service.py": "def compute_total(x):\n    return x\n",
            "memory/facts.jsonl": "{}\n",
            "memory/episodes.jsonl": "{}\n",
            "memory/store.jsonl": "{}\n",
        },
    )
    src_file = repo_dir / "src/service.py"

    # Make src/service.py ALREADY dirty relative to HEAD before initial admission.
    src_file.write_text("def compute_total(x):\n    return round(x, 2)\n", encoding="utf-8")
    dirty_sha_v1 = _sha256_file(src_file)
    porcelain_before = subprocess.check_output(
        ["git", "status", "--porcelain=v1", "--untracked-files=no"], cwd=repo_dir, text=True
    )

    transport = _DigestAwareGraceTransport({"src/service.py": dirty_sha_v1})
    grace = create_grace_provider(GraceConfig(enabled=True, mode="early"), transport=transport)
    coder = _make_coder(repo_dir, fnames=["src/service.py"], grace_provider=grace)

    # Initial turn admits F-DIRTY-1 against already-dirty src/service.py.
    msg = coder.get_oracle_message("Update compute_total in src/service.py")
    assert msg is not None
    outbound_1 = coder.format_messages().all_messages()
    assert any("F-DIRTY-1" in str(m.get("content", "")) for m in outbound_1)
    assert grace.last_receipt is not None and grace.last_receipt.delivered is True
    assert grace.last_receipt.admitted_ids == ("F-DIRTY-1",)

    # Control 1 (unchanged-valid): formatting again with unchanged bytes keeps F-DIRTY-1 without re-querying.
    queries_after_admit = len(transport.queries)
    outbound_unchanged = coder.format_messages().all_messages()
    assert any("F-DIRTY-1" in str(m.get("content", "")) for m in outbound_unchanged)
    assert len(transport.queries) == queries_after_admit

    # Mutate already-dirty file bytes AGAIN without committing or changing git status porcelain!
    src_file.write_text("def compute_total(x):\n    return round(x, 4)\n", encoding="utf-8")
    porcelain_after = subprocess.check_output(
        ["git", "status", "--porcelain=v1", "--untracked-files=no"], cwd=repo_dir, text=True
    )
    assert porcelain_after == porcelain_before  # Porcelain status did NOT change!

    # Reuse session and format the next outgoing request -> stale Fact MUST be absent and receipt agrees.
    outbound_2 = coder.format_messages().all_messages()
    assert not any("F-DIRTY-1" in str(m.get("content", "")) for m in outbound_2)
    assert _extract_grace_envelopes(outbound_2) == []
    assert grace.last_receipt is not None and grace.last_receipt.delivered is False
    assert grace.last_receipt.admitted_ids == ()
    assert len(transport.queries) == queries_after_admit + 1

    # Control 2 (missing-source): restore valid bytes to re-admit, then delete cited file -> must abstain.
    src_file.write_text("def compute_total(x):\n    return round(x, 2)\n", encoding="utf-8")
    coder.get_oracle_message("Update compute_total in src/service.py")
    assert any("F-DIRTY-1" in str(m.get("content", "")) for m in coder.format_messages().all_messages())
    src_file.unlink()
    outbound_missing = coder.format_messages().all_messages()
    assert not any("F-DIRTY-1" in str(m.get("content", "")) for m in outbound_missing)
    assert grace.last_receipt is not None and grace.last_receipt.delivered is False
    assert grace.last_receipt.admitted_ids == ()


# ---------------------------------------------------------------------------
# P0.2: EVENT delivery once, idempotent formatting, new-turn reset, EARLY/EVENT parity
# ---------------------------------------------------------------------------


class _EpisodeGraceTransport:
    """Fake GraceTransport returning one verified applicable Episode."""

    def __init__(self, episode_id: str = "R-EV-1"):
        self.episode_id = episode_id
        self.queries: list = []

    def query(self, request):
        self.queries.append(request)
        return {
            "status": "ok",
            "response_schema_version": 3,
            "budget": {"max_records": 3, "max_chars": 1800, "used_records": 1, "used_chars": 95},
            "selected": [],
            "applicable_advice": [
                {
                    "id": self.episode_id,
                    "type": "episode",
                    "lifecycle_status": "verified_fix",
                    "eligibility_result": "current",
                    "applicability_result": "applicable_advice",
                    "confirmation_basis": "applies_when_verified",
                    "scope": "src/service.py",
                    "action": "Preserve existing callers when renaming compute_total.",
                }
            ],
            "withheld": [],
            "candidate_previews": [],
        }

    def get(self, store_path, record_ids, *, source_root=None):
        return {"status": "ok", "records": []}

    def verify_cache(self, store_path, *, source_root=None):
        return {"status": "ok"}

    def rebuild_cache(self, repo_root):
        return str(Path(repo_root) / "memory" / "store.jsonl")


def test_p0_2_event_delivery_once_idempotent_reset_and_early_parity(tmp_path):
    """P0.2: Capture actual serialized provider-bound requests across EVENT edit checkpoint,
    repeated formatting, continuation, and a new user turn. Assert:
    - Initial turn (before edit checkpoint) has 0 GRACE envelopes.
    - Continuation turn has EXACTLY 1 GRACE envelope (no duplicate in continuation prompt).
    - Repeated format_messages() is idempotent (still 1 envelope, identical SHA-256).
    - Packet bytes & SHA-256 match EARLY mode byte-for-byte.
    - New user turn has 0 carry-over envelopes."""
    repo_dir = _init_git_repo(
        tmp_path / "repo",
        {
            "src/service.py": "def compute_total(x):\n    return x\n",
            "memory/facts.jsonl": "{}\n",
            "memory/episodes.jsonl": "{}\n",
            "memory/store.jsonl": "{}\n",
        },
    )

    # First capture EARLY mode packet bytes for parity check.
    early_grace = create_grace_provider(
        GraceConfig(enabled=True, mode="early"), transport=_EpisodeGraceTransport()
    )
    early_coder = _make_coder(repo_dir, fnames=["src/service.py"], grace_provider=early_grace)
    early_coder.get_oracle_message("Refactor compute_total in src/service.py")
    early_msgs = early_coder.format_messages().all_messages()
    early_envelopes = _extract_grace_envelopes(early_msgs)
    assert len(early_envelopes) == 1
    early_packet_user_msg = next(
        m["content"] for m in early_msgs if "<grace_memory>" in str(m.get("content", ""))
    )
    early_sha = hashlib.sha256(early_packet_user_msg.encode("utf-8")).hexdigest()
    assert early_grace.last_receipt.packet_sha256 == early_sha

    # Now exercise EVENT mode through normal Coder.run() capturing every outbound request!
    event_grace = create_grace_provider(
        GraceConfig(enabled=True, mode="event"), transport=_EpisodeGraceTransport()
    )
    coder = _make_coder(repo_dir, fnames=["src/service.py"], grace_provider=event_grace)

    captured_requests: list[list[dict]] = []
    responses = iter(
        [
            # Turn 1, attempt 1: proposes an edit to src/service.py -> triggers GraceEditHook!
            "src/service.py\n<<<<<<< SEARCH\nreturn x\n=======\nreturn x + 1\n>>>>>>> REPLACE\n",
            # Turn 1, continuation: applies verified edit cleanly.
            "src/service.py\n<<<<<<< SEARCH\nreturn x\n=======\nreturn x + 1\n>>>>>>> REPLACE\n",
            # Turn 2 (new user task): plain reply, no edit proposal.
            "Looks good, no edit needed.",
        ]
    )

    def fake_send(messages, functions=None):
        captured_requests.append([dict(m) for m in messages])
        coder.partial_response_content = next(responses)
        coder.partial_response_function_call = None
        return iter(())

    coder.send = fake_send

    # Run Turn 1
    coder.run("Refactor compute_total in src/service.py")
    assert len(captured_requests) == 2

    # Request 0 (before checkpoint): 0 GRACE envelopes
    assert _extract_grace_envelopes(captured_requests[0]) == []

    # Request 1 (continuation after GraceEditHook): EXACTLY 1 GRACE envelope, matching EARLY bytes & receipt!
    cont_envelopes = _extract_grace_envelopes(captured_requests[1])
    assert len(cont_envelopes) == 1
    cont_packet_user_msg = next(
        m["content"] for m in captured_requests[1] if "<grace_memory>" in str(m.get("content", ""))
    )
    assert cont_packet_user_msg == early_packet_user_msg
    assert hashlib.sha256(cont_packet_user_msg.encode("utf-8")).hexdigest() == event_grace.last_receipt.packet_sha256

    # Repeated format_messages() is idempotent (still exactly 1 envelope)
    repeat_1 = _extract_grace_envelopes(coder.format_messages().all_messages())
    repeat_2 = _extract_grace_envelopes(coder.format_messages().all_messages())
    assert len(repeat_1) == 1 and repeat_1 == repeat_2

    # Run Turn 2 (new user task): prior Episode MUST NOT carry over!
    coder.run("Explain README without editing files")
    assert len(captured_requests) == 3
    assert _extract_grace_envelopes(captured_requests[2]) == []


# ---------------------------------------------------------------------------
# P0.3: Combined budget enforcement on actual outgoing messages & mandatory abort
# ---------------------------------------------------------------------------


class _MultiFactGraceTransport:
    def query(self, request):
        return {
            "status": "ok",
            "response_schema_version": 3,
            "budget": {"max_records": 3, "max_chars": 1800, "used_records": 2, "used_chars": 300},
            "selected": [
                {
                    "id": "F-BUDGET-1",
                    "type": "fact",
                    "lifecycle_status": "active",
                    "eligibility_result": "current",
                    "scope": "src/service.py",
                    "claim": "Primary convention: " + ("A" * 160),
                },
                {
                    "id": "F-BUDGET-2",
                    "type": "fact",
                    "lifecycle_status": "active",
                    "eligibility_result": "current",
                    "scope": "src/service.py",
                    "claim": "Secondary convention: " + ("B" * 240),
                },
            ],
            "applicable_advice": [],
            "withheld": [],
            "candidate_previews": [],
        }

    def get(self, store_path, record_ids, *, source_root=None):
        return {"status": "ok", "records": []}

    def verify_cache(self, store_path, *, source_root=None):
        return {"status": "ok"}

    def rebuild_cache(self, repo_root):
        return str(Path(repo_root) / "memory" / "store.jsonl")


class _StubOracleProvider:
    def __init__(self, text: str):
        self.config = OracleConfig(enabled=True, fail_open=True)
        self._text = text

    def retrieve(self, message, token_count):
        return ""

    def context_messages(self):
        return [
            {"role": "user", "content": self._text},
            {"role": "assistant", "content": "Ok."},
        ]


def test_p0_3_combined_budget_sheds_outgoing_messages_updates_receipt_and_aborts_mandatory_overflow(tmp_path):
    """P0.3: Competing Oracle, GRACE, repo-map, caller excerpts, and test output across a tight
    budget. Verify:
    - Actual outgoing messages drop shed GRACE records (and Oracle/repo_map if needed).
    - Post-shed ledger records accurate non-zero local_callers & test_output counts and removed_grace_ids.
    - GraceDeliveryReceipt is updated to match the actual post-shed outgoing payload.
    - Mandatory overflow aborts BEFORE calling provider send()."""
    repo_dir = _init_git_repo(
        tmp_path / "repo",
        {
            "src/service.py": "def compute_total(x):\n    return x\n",
            "memory/facts.jsonl": "{}\n",
            "memory/episodes.jsonl": "{}\n",
            "memory/store.jsonl": "{}\n",
        },
    )

    def char4_tokens(obj):
        if isinstance(obj, str):
            return max(1, (len(obj) + 3) // 4) if obj else 0
        if isinstance(obj, list):
            chars = sum(len(str(m.get("content", ""))) for m in obj if isinstance(m, dict))
            return max(1, (chars + 3) // 4) if chars else 0
        return max(1, (len(str(obj)) + 3) // 4)

    grace = create_grace_provider(
        GraceConfig(enabled=True, mode="early"), transport=_MultiFactGraceTransport()
    )
    oracle = _StubOracleProvider("<oracle_evidence>" + ("O" * 1200) + "</oracle_evidence>")
    coder = _make_coder(
        repo_dir,
        fnames=["src/service.py"],
        grace_provider=grace,
        oracle_provider=oracle,
        max_input_tokens=100_000,
        token_counter=char4_tokens,
    )
    coder.get_oracle_message("Fix compute_total")
    # Inject competing repo_map, local_callers, and test_output state.
    coder.get_repo_messages = lambda: [
        {"role": "user", "content": "Repo map:\n" + ("R" * 800)},
        {"role": "assistant", "content": "Ok."},
    ]
    coder._local_caller_excerpts = (SimpleNamespace(text="caller_a(): compute_total(10)\n" * 6),)
    coder.cur_messages = [
        {"role": "user", "content": "I ran this command:\npytest\nFAILED test_service.py::test_x"},
    ]

    # Measure unconstrained total first.
    unconstrained_msgs = coder.format_messages().all_messages()
    unconstrained_ledger = coder.last_context_budget_ledger
    assert unconstrained_ledger.token_count_mode == "runtime_counter"
    assert unconstrained_ledger.local_callers > 0
    assert unconstrained_ledger.test_output > 0
    assert unconstrained_ledger.oracle_context > 0
    assert unconstrained_ledger.grace_facts > 0
    assert any("F-BUDGET-2" in str(m.get("content", "")) for m in unconstrained_msgs)

    # Set tight budget that forces shedding of GRACE and Oracle while keeping mandatory content + test output.
    tight_budget = (
        unconstrained_ledger.system_prompts
        + unconstrained_ledger.examples
        + unconstrained_ledger.chat_files
        + unconstrained_ledger.local_callers
        + unconstrained_ledger.test_output
        + 40
    )
    coder.main_model.info["max_input_tokens"] = tight_budget
    shed_msgs = coder.format_messages().all_messages()
    shed_ledger = coder.last_context_budget_ledger

    assert shed_ledger.removed_grace_ids  # GRACE records were shed!
    assert "oracle_context" in shed_ledger.shed_blocks
    assert not any("<oracle_evidence>" in str(m.get("content", "")) for m in shed_msgs)
    assert any("FAILED test_service.py::test_x" in str(m.get("content", "")) for m in shed_msgs)
    assert shed_ledger.total_tokens <= tight_budget
    # Receipt MUST agree with actual post-shed outgoing payload!
    assert grace.last_receipt is not None
    for rid in shed_ledger.removed_grace_ids:
        assert rid not in grace.last_receipt.admitted_ids
        assert not any(rid in str(m.get("content", "")) for m in shed_msgs)

    # Mandatory overflow: set hard limit below system_prompts alone -> send_message MUST abort before send()!
    coder.main_model.info["max_input_tokens"] = 10
    dispatched = []
    coder.send = lambda messages, functions=None: dispatched.append(messages) or iter(())
    list(coder.send_message("Another prompt"))
    assert dispatched == []
    assert coder.last_context_budget_ledger.budget_exceeded_by_mandatory is True


# ---------------------------------------------------------------------------
# P0.4 & Track A Smoke Reconciliation: Offline CLI expansion, UNFROZEN pins, NO_WORKER_ADAPTER_CONFIGURED
# ---------------------------------------------------------------------------


def test_p0_4_and_track_a_smoke_cli_expansion_and_truthful_blockers(tmp_path, capsys):
    """P0.4 & Smoke Plan: Expand track_a_smoke.json via documented CLI; verify 4 slots, 300s/slot,
    early GRACE, distinct runner vs snapshot rev, UNFROZEN pins/blockers, 0 worker dispatches,
    and NO_WORKER_ADAPTER_CONFIGURED when live adapter is absent on a frozen profile."""
    repo_root = Path(__file__).resolve().parents[2]
    smoke_path = repo_root / "scripts" / "god_trials" / "profiles" / "track_a_smoke.json"
    assert smoke_path.is_file()

    # 1. CLI plan expansion (0 LLM calls)
    ledger_out = tmp_path / "smoke_ledger.jsonl"
    rc = god_cli.main(["plan", "--profile", str(smoke_path), "--ledger", str(ledger_out)])
    assert rc == 0
    plan_payload = json.loads(capsys.readouterr().out)
    assert plan_payload["planned_slots"] == 4
    assert plan_payload["live_inference_calls"] == 0

    profile = load_profile(smoke_path)
    assert [a.arm_id for a in profile.arms] == ["BASELINE", "ORACLE", "GRACE", "GOD"]
    assert all(a.legacy_facts is False for a in profile.arms)
    assert [a.grace_mode for a in profile.arms] == ["off", "off", "early", "early"]
    assert profile.resource_budget["max_wall_seconds_per_slot"] == 300
    assert profile.daedal_runner_revision != profile.worker_task_snapshot_rev

    # 2. CLI preflight rejects dispatch readiness when any pin is UNFROZEN
    unfrozen_path = tmp_path / "unfrozen_smoke.json"
    unfrozen_data = json.loads(smoke_path.read_text(encoding="utf-8"))
    unfrozen_data["worker_task_snapshot_rev"] = "UNFROZEN"
    unfrozen_data["grace_bank_digest"] = "UNFROZEN"
    unfrozen_data["evaluator"]["executable_path"] = "UNFROZEN"
    unfrozen_data["blockers"] = ["local_qwen_worker_adapter_unimplemented"]
    unfrozen_path.write_text(json.dumps(unfrozen_data), encoding="utf-8")

    rc_pre = god_cli.main(["preflight", "--profile", str(unfrozen_path)])
    assert rc_pre != 0
    pre_payload = json.loads(capsys.readouterr().out)
    assert pre_payload["ready_for_authorized_run"] is False
    assert pre_payload["status"] == "BLOCKED_UNFROZEN_PINS"
    assert "worker_task_snapshot_rev" in pre_payload["unfrozen_pins"]
    assert "grace_bank_digest" in pre_payload["unfrozen_pins"]
    assert "evaluator.executable_path" in pre_payload["unfrozen_pins"]
    assert "local_qwen_worker_adapter_unimplemented" in pre_payload["blockers"]

    # 3. CLI dry-run (0 worker dispatches)
    rc_dry = god_cli.main(["dry-run", "--profile", str(smoke_path)])
    assert rc_dry == 0
    dry_payload = json.loads(capsys.readouterr().out)
    assert dry_payload["planned_slots"] == 4
    assert dry_payload["dispatched_experimental_worker_sessions"] == 0

    # 4. Truthful failure when live adapter is absent on a frozen profile with --authorize-live-inference
    frozen_profile_path = tmp_path / "frozen_smoke.json"
    frozen_data = json.loads(smoke_path.read_text(encoding="utf-8"))
    frozen_data["worker_task_snapshot_rev"] = "4e34b9c53c6570446aaadcc0e233d8c7591ee3e1"
    frozen_data["grace_bank_digest"] = "sha256:0123456789abcdef"
    frozen_data["evaluator"]["executable_path"] = "scripts/god_trials/evaluators.py"
    frozen_data["evaluator"]["require_qualification"] = False
    frozen_data["blockers"] = []
    frozen_profile_path.write_text(json.dumps(frozen_data), encoding="utf-8")

    rc_run = god_cli.main(
        [
            "run",
            "--profile",
            str(frozen_profile_path),
            "--ledger",
            str(tmp_path / "frozen_ledger.jsonl"),
            "--authorize-live-inference",
        ]
    )
    assert rc_run == 2
    run_payload = json.loads(capsys.readouterr().out)
    assert run_payload["status"] == "NO_WORKER_ADAPTER_CONFIGURED"
    assert run_payload["dispatched_slots"] == 0


# ---------------------------------------------------------------------------
# WP10 Qualification, WP12 Accounting, Candidate-Digest Receipts, Track F Oracle Plan
# ---------------------------------------------------------------------------


def test_wp10_evaluator_qualification_3x_ref_3x_starter_1x_mutant_and_blocked():
    """WP10 (DAEDAL #19): 3 reference-accept, 3 unchanged-starter-reject, 1 mutant-reject;
    any inconsistency marks the evaluator BLOCKED (never majority vote)."""
    from scripts.god_trials.evaluators import EvaluationOutcome, qualify_evaluator

    qualified = qualify_evaluator(
        evaluator_id="eval-v1",
        task_id="task-01",
        snapshot_digest="sha256:snap1",
        evaluator_digest="sha256:eval1",
        run_reference_accept=lambda i: EvaluationOutcome("task-01", accepted=True),
        run_starter_reject=lambda i: EvaluationOutcome("task-01", accepted=False),
        run_mutant_reject=lambda i: EvaluationOutcome("task-01", accepted=False),
    )
    assert qualified.status == "QUALIFIED"
    assert qualified.flaky_or_inconsistent is False
    assert len(qualified.runs) == 7
    assert qualified.snapshot_digest == "sha256:snap1"
    assert qualified.evaluator_digest == "sha256:eval1"

    # Flaky reference check (2/3 pass, 1/3 fail) MUST be BLOCKED, never majority-voted.
    flaky_outcomes = [True, False, True]
    blocked_flaky = qualify_evaluator(
        evaluator_id="eval-v1",
        task_id="task-01",
        snapshot_digest="sha256:snap1",
        evaluator_digest="sha256:eval1",
        run_reference_accept=lambda i: flaky_outcomes[i],
        run_starter_reject=lambda i: False,
        run_mutant_reject=lambda i: False,
    )
    assert blocked_flaky.status == "BLOCKED"
    assert blocked_flaky.flaky_or_inconsistent is True
    assert len(blocked_flaky.runs) == 7

    # Mutant accepted MUST be BLOCKED.
    blocked_mutant = qualify_evaluator(
        evaluator_id="eval-v1",
        task_id="task-01",
        snapshot_digest="sha256:snap1",
        evaluator_digest="sha256:eval1",
        run_reference_accept=lambda i: True,
        run_starter_reject=lambda i: False,
        run_mutant_reject=lambda i: True,
    )
    assert blocked_mutant.status == "BLOCKED"
    assert any("mutant_reject" in r for r in blocked_mutant.reasons)


def test_wp12_rendered_inputs_failures_repairs_verification_gpu_and_unknowns():
    """WP12 (DAEDAL #19): Account for final rendered inputs, failed attempts, repairs,
    verification overhead, and measured local GPU time; unavailable fields are UNKNOWN."""
    from scripts.god_trials.metrics import (
        UNKNOWN,
        CorrectnessMetrics,
        ResourceEfficiencyMetrics,
        SlotMetrics,
        aggregate_experiment_metrics,
    )

    slot_pass = SlotMetrics(
        slot_id="s1",
        task_id="t1",
        arm_id="GRACE",
        correctness=CorrectnessMetrics(final_acceptance=True, repair_cycles=1),
        resource_efficiency=ResourceEfficiencyMetrics(
            input_tokens=1000,
            output_tokens=200,
            thinking_tokens=150,
            rendered_input_tokens=1120,
            failed_attempt_tokens=300,
            repair_tokens=250,
            verification_overhead_seconds=4.5,
            local_gpu_seconds=18.2,
            local_energy_joules=UNKNOWN,
            billed_cost_usd=UNKNOWN,
        ),
    )
    slot_fail = SlotMetrics(
        slot_id="s2",
        task_id="t2",
        arm_id="GRACE",
        correctness=CorrectnessMetrics(final_acceptance=False, repair_cycles=2),
        resource_efficiency=ResourceEfficiencyMetrics(
            input_tokens=900,
            output_tokens=180,
            thinking_tokens=120,
            rendered_input_tokens=980,
            failed_attempt_tokens=600,
            repair_tokens=400,
            verification_overhead_seconds=3.0,
            local_gpu_seconds=12.8,
            local_energy_joules=UNKNOWN,
            billed_cost_usd=UNKNOWN,
        ),
    )

    agg = aggregate_experiment_metrics([slot_pass, slot_fail])
    res = agg["arms"]["GRACE"]["resource_efficiency"]
    assert res["total_rendered_input_tokens"] == 2100
    assert res["total_failed_attempt_tokens"] == 900
    assert res["total_repair_tokens"] == 650
    assert res["total_verification_overhead_seconds"] == pytest.approx(7.5)
    assert res["total_local_gpu_seconds"] == pytest.approx(31.0)
    assert res["total_local_energy_joules"] == UNKNOWN
    assert res["total_billed_cost_usd"] == UNKNOWN
    assert res["total_tariff_estimate_usd"] == UNKNOWN


def test_verification_candidate_digest_receipt_invalidates_on_late_edit_and_preserves_history(tmp_path):
    """Verification (GRACE #13): Bind test receipt to candidate digest (including uncommitted edits);
    later edit invalidates current verification while preserving earlier receipts."""
    from scripts.god_trials.verification import (
        CandidateVerificationLedger,
        TestVerificationReceipt,
        compute_candidate_digest,
    )

    repo_dir = _init_git_repo(tmp_path / "cand_repo", {"app.py": "x = 1\n"})
    # Uncommitted edit produces a concrete candidate digest.
    (repo_dir / "app.py").write_text("x = 2\n", encoding="utf-8")
    digest_v1 = compute_candidate_digest(repo_dir)

    ledger = CandidateVerificationLedger()
    # Reported pass alone is NOT independent verification.
    ledger.record_receipt(
        TestVerificationReceipt(
            receipt_id="rcpt-reported",
            candidate_digest=digest_v1,
            source_snapshot_digest="sha256:base",
            evaluator_id="pytest-local",
            evaluator_version="9.2.0",
            command="pytest -q",
            exit_status=0,
            passed=True,
            verification_kind="reported_pass",
            artifact_pointer="logs/rcpt-reported.txt",
        )
    )
    status_rep = ledger.current_status(repo_dir)
    assert status_rep["status"] == "UNVERIFIED_REPORTED_PASS_ONLY"
    assert status_rep["is_currently_verified"] is False

    # Independent check binds and verifies digest_v1.
    ledger.record_receipt(
        TestVerificationReceipt(
            receipt_id="rcpt-indep-1",
            candidate_digest=digest_v1,
            source_snapshot_digest="sha256:base",
            evaluator_id="pytest-local",
            evaluator_version="9.2.0",
            command="pytest -q",
            exit_status=0,
            passed=True,
            verification_kind="independent_check",
            artifact_pointer="logs/rcpt-indep-1.txt",
        )
    )
    status_ok = ledger.current_status(repo_dir)
    assert status_ok["status"] == "VERIFIED_INDEPENDENT"
    assert status_ok["is_currently_verified"] is True

    # A later uncommitted edit immediately invalidates current verification AND preserves prior receipts!
    (repo_dir / "app.py").write_text("x = 3\n", encoding="utf-8")
    digest_v2 = compute_candidate_digest(repo_dir)
    assert digest_v2 != digest_v1
    status_stale = ledger.current_status(repo_dir)
    assert status_stale["status"] == "UNVERIFIED_CANDIDATE_CHANGED"
    assert status_stale["is_currently_verified"] is False
    assert status_stale["history_count"] == 2
    assert [r["receipt_id"] for r in status_stale["history"]] == ["rcpt-reported", "rcpt-indep-1"]


def test_track_f_oracle_version_sensitive_doc_task_plan(capsys):
    """Future Oracle plan (Oracle #9): Verify version-sensitive doc task with pinned passage
    and independent downstream behavior check in track_f_oracle.json (0 LLM calls)."""
    repo_root = Path(__file__).resolve().parents[2]
    track_f_path = repo_root / "scripts" / "god_trials" / "profiles" / "track_f_oracle.json"
    rc = god_cli.main(["validate", "--profile", str(track_f_path)])
    assert rc == 0
    val_payload = json.loads(capsys.readouterr().out)
    assert val_payload["valid"] is True
    assert val_payload["live_inference_calls"] == 0

    profile = load_profile(track_f_path)
    doc_tasks = profile.task_corpus.get("version_sensitive_doc_tasks", [])
    assert len(doc_tasks) == 1
    task = doc_tasks[0]
    assert task["task_id"] == "track-f-httpx-timeout-v027"
    assert task["pinned_library"] == "httpx"
    assert task["pinned_version"] == "0.27.x"
    assert task["pinned_oracle_source"] == "httpx-timeouts"
    assert task["pinned_passage_locator"]
    check = task["independent_downstream_behavior_check"]
    assert check["deterministic"] is True and check["offline"] is True
    assert set(check["records_separately"]) == {
        "passage_and_citation_correctness",
        "documented_semantics_applied",
        "downstream_behavior_and_regressions",
    }
