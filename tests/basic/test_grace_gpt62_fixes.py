"""Focused captured-request regressions for the two GPT-6.2 review P1 findings on PR #21.

Finding 1: Final outbound context budget must measure the complete final message sequence
(including ordinary read-only files, example messages, reminders, and cache formatting)
and abort mandatory overflow before provider dispatch even under affirmative confirmation.

Finding 2: Combined shedding must preserve required Oracle context (require_search=True or
fail_open=False) while shedding optional blocks, or abort before dispatch if mandatory
context cannot fit, while preserving optional fail-open Oracle shedding.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from aider.coders import Coder
from aider.grace import GraceConfig, create_grace_provider
from aider.io import InputOutput
from aider.models import Model
from aider.oracle import OracleConfig
from aider.repo import GitRepo


def _init_repo(repo_dir: Path, files: dict[str, str]) -> Path:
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


def _char4_tokens(obj):
    if isinstance(obj, str):
        return max(1, (len(obj) + 3) // 4) if obj else 0
    if isinstance(obj, list):
        chars = sum(len(str(m.get("content", ""))) for m in obj if isinstance(m, dict))
        return max(1, (chars + 3) // 4) if chars else 0
    return max(1, (len(str(obj)) + 3) // 4)


class _SimpleGraceTransport:
    def query(self, request):
        return {
            "status": "ok",
            "response_schema_version": 3,
            "budget": {"max_records": 3, "max_chars": 1800, "used_records": 1, "used_chars": 120},
            "selected": [
                {
                    "id": "F-GPT62-1",
                    "type": "fact",
                    "lifecycle_status": "active",
                    "eligibility_result": "current",
                    "scope": "src/app.py",
                    "claim": "Keep handlers pure and bounded: " + ("G" * 160),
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


class _OracleStub:
    def __init__(self, *, text: str, require_search: bool, fail_open: bool):
        self.config = OracleConfig(
            enabled=True,
            mode="adaptive",
            require_search=require_search,
            fail_open=fail_open,
        )
        self._text = text

    def retrieve(self, message, token_count):
        return ""

    def context_messages(self):
        return [
            {"role": "user", "content": self._text},
            {"role": "assistant", "content": "Ok."},
        ]


def _make_coder(
    repo_dir: Path,
    *,
    fnames: list[str],
    read_only_fnames: list[str] | None = None,
    grace_provider=None,
    oracle_provider=None,
    max_input_tokens: int = 100_000,
    token_counter=_char4_tokens,
    yes: bool = True,
    map_tokens: int = 1024,
):
    io = InputOutput(pretty=False, fancy_input=False, yes=yes)
    repo = GitRepo(io, fnames, str(repo_dir))
    model = Model("gpt-4o-mini")
    model.info = dict(model.info)
    model.info["max_input_tokens"] = max_input_tokens
    if token_counter is not None:
        model.token_count = token_counter
    return Coder.create(
        main_model=model,
        edit_format="diff",
        io=io,
        repo=repo,
        fnames=[str(repo_dir / f) for f in fnames],
        read_only_fnames=[str(repo_dir / f) for f in (read_only_fnames or [])],
        auto_commits=False,
        dirty_commits=False,
        stream=False,
        map_tokens=map_tokens,
        grace_provider=grace_provider,
        oracle_provider=oracle_provider,
    )


# ---------------------------------------------------------------------------
# Finding 1: Final outbound budget accounts for read-only files, examples, reminders
# ---------------------------------------------------------------------------


def test_gpt62_p1_final_outbound_budget_includes_readonly_examples_and_reminder_and_blocks_overflow(
    tmp_path,
):
    """Ordinary read-only files, examples, and reminders are counted in the final outbound
    budget; a fitting payload dispatches cleanly, whereas mandatory overflow aborts before
    provider dispatch EVEN with affirmative user confirmation (yes=True)."""
    repo_dir = _init_repo(
        tmp_path / "repo",
        {
            "src/app.py": "def run():\n    return 1\n",
            "docs/spec.txt": "SPEC_DATA " + ("X" * 4000) + "\n",
            "memory/facts.jsonl": "{}\n",
            "memory/episodes.jsonl": "{}\n",
            "memory/store.jsonl": "{}\n",
        },
    )

    grace = create_grace_provider(
        GraceConfig(enabled=True, mode="early"), transport=_SimpleGraceTransport()
    )
    coder = _make_coder(
        repo_dir,
        fnames=["src/app.py"],
        read_only_fnames=["docs/spec.txt"],
        grace_provider=grace,
        max_input_tokens=100_000,
        yes=True,  # Affirmative interactive confirmation must NOT bypass mandatory overflow!
    )

    # 1. Fitting final payload via normal coder.run(): dispatches normally, counts read-only files + examples.
    dispatched_fit: list[list[dict]] = []

    def fake_send_fit(messages, functions=None):
        dispatched_fit.append([dict(m) for m in messages])
        coder.partial_response_content = "Done."
        coder.partial_response_function_call = None
        return iter(())

    coder.send = fake_send_fit
    coder.run("Update run()")
    assert len(dispatched_fit) == 1
    fit_ledger = coder.last_context_budget_ledger
    assert fit_ledger is not None
    assert fit_ledger.token_count_mode == "runtime_counter"
    assert fit_ledger.readonly_files > 500  # Large ordinary read-only file is counted!
    assert fit_ledger.examples > 0  # Example messages are counted!
    assert fit_ledger.final_outbound_tokens == _char4_tokens(dispatched_fit[0])
    assert fit_ledger.budget_exceeded_by_mandatory is False

    # 2. Mandatory overflow caused by ordinary read-only file + examples + reminder:
    # Budget is larger than (system + chat + grace) alone, but SMALLER than
    # (system + chat + readonly_files + examples) so an incomplete ledger misses it!
    without_readonly_and_examples = (
        fit_ledger.system_prompts + fit_ledger.chat_files + fit_ledger.grace_facts + 100
    )
    assert without_readonly_and_examples < fit_ledger.final_outbound_tokens
    coder.main_model.info["max_input_tokens"] = without_readonly_and_examples
    coder.io.confirm_ask = lambda *a, **kw: True  # Explicit affirmative confirmation

    dispatched_overflow: list[list[dict]] = []

    def fake_send_overflow(messages, functions=None):
        dispatched_overflow.append([dict(m) for m in messages])
        coder.partial_response_content = "Should not run."
        coder.partial_response_function_call = None
        return iter(())

    coder.send = fake_send_overflow
    coder.run("Another turn")

    assert dispatched_overflow == []  # Zero provider calls despite affirmative confirmation!
    overflow_ledger = coder.last_context_budget_ledger
    assert overflow_ledger is not None
    assert overflow_ledger.budget_exceeded_by_mandatory is True
    assert overflow_ledger.final_outbound_tokens > without_readonly_and_examples


def test_gpt62_p1_estimate_mode_and_disabled_path_compatibility(tmp_path):
    """When token_count returns None, token_count_mode is labeled 'char_estimate';
    when GRACE is disabled (--no-grace), existing Aider behavior is unchanged."""
    repo_dir = _init_repo(
        tmp_path / "repo",
        {
            "src/app.py": "def run():\n    return 1\n",
            "docs/spec.txt": "SPEC " + ("Y" * 2000) + "\n",
            "memory/facts.jsonl": "{}\n",
            "memory/episodes.jsonl": "{}\n",
            "memory/store.jsonl": "{}\n",
        },
    )

    # 1. Estimate labeling when runtime token_count returns None
    grace = create_grace_provider(
        GraceConfig(enabled=True, mode="early"), transport=_SimpleGraceTransport()
    )
    coder_est = _make_coder(
        repo_dir,
        fnames=["src/app.py"],
        read_only_fnames=["docs/spec.txt"],
        grace_provider=grace,
        max_input_tokens=50_000,
        token_counter=lambda _obj: None,
        map_tokens=0,
    )
    coder_est.get_oracle_message("Update run()")
    coder_est.format_messages()
    assert coder_est.last_context_budget_ledger is not None
    assert coder_est.last_context_budget_ledger.token_count_mode == "char_estimate"
    assert coder_est.last_context_budget_ledger.final_outbound_tokens > 0

    # 2. Disabled path (--no-grace): zero ledger enforcement, preserves normal yes=True dispatch
    coder_off = _make_coder(
        repo_dir,
        fnames=["src/app.py"],
        read_only_fnames=["docs/spec.txt"],
        grace_provider=None,
        max_input_tokens=50,  # Below prompt size, but yes=True allows normal Aider dispatch
        yes=True,
    )
    dispatched_off: list[list[dict]] = []

    def fake_send_off(messages, functions=None):
        dispatched_off.append([dict(m) for m in messages])
        coder_off.partial_response_content = "Ok."
        coder_off.partial_response_function_call = None
        return iter(())

    coder_off.send = fake_send_off
    coder_off.run("Update run()")
    assert len(dispatched_off) == 1
    assert coder_off.last_context_budget_ledger is None


# ---------------------------------------------------------------------------
# Finding 2: Required Oracle context preserved; optional Oracle remains sheddable
# ---------------------------------------------------------------------------


def test_gpt62_p1_required_oracle_preserved_or_aborts_while_optional_oracle_sheds(tmp_path):
    """Strict Oracle (require_search=True / fail_open=False) is NEVER silently shed:
    optional GRACE/repo_map shed first, and if mandatory Oracle still overflows,
    send_message aborts before dispatch. Optional fail-open Oracle still sheds cleanly."""
    repo_dir = _init_repo(
        tmp_path / "repo",
        {
            "src/app.py": "def run():\n    return 1\n",
            "memory/facts.jsonl": "{}\n",
            "memory/episodes.jsonl": "{}\n",
            "memory/store.jsonl": "{}\n",
        },
    )
    oracle_payload = "<oracle_evidence>" + ("O" * 1600) + "</oracle_evidence>"

    # --- Case A: Strict Oracle (require_search=True, fail_open=False) ---
    grace_strict = create_grace_provider(
        GraceConfig(enabled=True, mode="early"), transport=_SimpleGraceTransport()
    )
    oracle_strict = _OracleStub(text=oracle_payload, require_search=True, fail_open=False)
    coder_strict = _make_coder(
        repo_dir,
        fnames=["src/app.py"],
        grace_provider=grace_strict,
        oracle_provider=oracle_strict,
        max_input_tokens=100_000,
        yes=True,
    )
    coder_strict.get_oracle_message("Update run()")
    coder_strict.get_repo_messages = lambda: [
        {"role": "user", "content": "Repo map:\n" + ("R" * 1200)},
        {"role": "assistant", "content": "Ok."},
    ]
    coder_strict.format_messages()
    base_ledger = coder_strict.last_context_budget_ledger
    assert base_ledger is not None and base_ledger.oracle_context > 0

    # A1: Budget that forces shedding optional GRACE + repo_map while mandatory Oracle STILL overflows!
    mandatory_only = (
        base_ledger.system_prompts
        + base_ledger.examples
        + base_ledger.chat_files
        + base_ledger.oracle_context
    )
    tight_mandatory_overflow = mandatory_only - 50
    coder_strict.main_model.info["max_input_tokens"] = max(50, tight_mandatory_overflow)

    strict_dispatched: list[list[dict]] = []

    def fake_send_strict(messages, functions=None):
        strict_dispatched.append([dict(m) for m in messages])
        coder_strict.partial_response_content = "Should not run."
        coder_strict.partial_response_function_call = None
        return iter(())

    coder_strict.send = fake_send_strict
    coder_strict.run("Update run()")

    # Required Oracle context was NOT shed; optional blocks shed; mandatory overflow aborted dispatch!
    assert strict_dispatched == []
    strict_ledger = coder_strict.last_context_budget_ledger
    assert strict_ledger is not None
    assert "oracle_context" not in strict_ledger.shed_blocks
    assert strict_ledger.oracle_context > 0
    assert strict_ledger.budget_exceeded_by_mandatory is True
    # Receipt matches actual shed GRACE state (F-GPT62-1 shed).
    assert grace_strict.last_receipt is not None
    assert grace_strict.last_receipt.admitted_ids == ()

    # --- Case B: Optional fail-open Oracle (require_search=False, fail_open=True) ---
    grace_opt = create_grace_provider(
        GraceConfig(enabled=True, mode="early"), transport=_SimpleGraceTransport()
    )
    oracle_opt = _OracleStub(text=oracle_payload, require_search=False, fail_open=True)
    coder_opt = _make_coder(
        repo_dir,
        fnames=["src/app.py"],
        grace_provider=grace_opt,
        oracle_provider=oracle_opt,
        max_input_tokens=100_000,
        yes=True,
    )
    coder_opt.get_oracle_message("Update run()")
    coder_opt.format_messages()
    opt_base = coder_opt.last_context_budget_ledger
    # Set budget strictly below (mandatory + optional Oracle) so optional GRACE + optional Oracle MUST shed.
    opt_tight = opt_base.system_prompts + opt_base.examples + opt_base.chat_files + 40
    coder_opt.main_model.info["max_input_tokens"] = opt_tight

    opt_dispatched: list[list[dict]] = []

    def fake_send_opt(messages, functions=None):
        opt_dispatched.append([dict(m) for m in messages])
        coder_opt.partial_response_content = "Ok."
        coder_opt.partial_response_function_call = None
        return iter(())

    coder_opt.send = fake_send_opt
    coder_opt.run("Update run()")

    assert len(opt_dispatched) == 1
    assert not any("<oracle_evidence>" in str(m.get("content", "")) for m in opt_dispatched[0])
    opt_ledger = coder_opt.last_context_budget_ledger
    assert opt_ledger is not None
    assert "oracle_context" in opt_ledger.shed_blocks
    assert opt_ledger.budget_exceeded_by_mandatory is False
