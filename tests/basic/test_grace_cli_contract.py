"""Real pinned GRACE v0.2.0 CLI subprocess contract tests.

Exercises ``SubprocessGraceClient`` and ``GraceSession`` against the real
GRACE v0.2.0 repository (``memory_core.cli`` + ``memory/load_store.py``) inside
disposable ``tmp_path`` Git repositories, plus fail-closed checks for
incompatible or missing CLI binaries. Zero LLM calls.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from aider.grace import (
    GraceConfig,
    GraceQueryRequest,
    GraceSchemaError,
    GraceSession,
    GraceStaleCacheError,
    GraceUnavailableError,
    SubprocessGraceClient,
    parse_grace_query_result,
)

DEFAULT_GRACE_V020_REPO = Path("/Users/Pavlo_Fabuliak/Documents/Personal/reasoning-bank-skill")


def _locate_grace_v020_repo() -> Path:
    env_override = os.environ.get("GRACE_V020_REPO")
    candidate = Path(env_override) if env_override else DEFAULT_GRACE_V020_REPO
    try:
        exists = candidate.is_dir() and (candidate / "memory_core" / "cli.py").is_file()
    except OSError:
        exists = False
    if not exists:
        pytest.skip(f"Pinned GRACE v0.2.0 repository not available at {candidate}")
    return candidate


def _run_git(repo: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", *args],
        cwd=str(repo),
        capture_output=True,
        text=True,
        check=True,
    )
    return completed.stdout.strip()


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _create_disposable_grace_repo(tmp_path: Path) -> dict[str, Path]:
    """Create a disposable Git repo with a real source file and canonical JSONL memory."""
    repo = tmp_path / "grace_contract_repo"
    repo.mkdir()
    _run_git(repo, "init", "-q", "-b", "main")
    _run_git(repo, "config", "user.name", "Contract Test")
    _run_git(repo, "config", "user.email", "contract-test@example.com")

    src_file = repo / "src" / "billing.py"
    src_file.parent.mkdir(parents=True, exist_ok=True)
    src_file.write_text(
        '"""Billing retry helper."""\n\n'
        "DEFAULT_RETRY_TIMEOUT_SECONDS = 15\n\n"
        "def retry_billing_charge(attempt: int) -> int:\n"
        "    return min(DEFAULT_RETRY_TIMEOUT_SECONDS, max(1, attempt * 3))\n",
        encoding="utf-8",
    )
    src_sha = _sha256_file(src_file)

    memory_dir = repo / "memory"
    memory_dir.mkdir(parents=True, exist_ok=True)

    fact_record = {
        "id": "F-001",
        "type": "fact",
        "scope": "Billing retry timeout",
        "status": "active",
        "claim": "retry_billing_charge caps backoff at DEFAULT_RETRY_TIMEOUT_SECONDS (15s) in src/billing.py.",
        "sources": [
            {
                "label": "Billing retry helper",
                "path": "src/billing.py",
                "line": 3,
                "sha256": src_sha,
            }
        ],
    }

    episode_record = {
        "id": "R-001",
        "type": "episode",
        "title": "Billing retry timeout regression on zero attempt",
        "status": "verified_offline",
        "trigger": "Modifying retry_billing_charge or DEFAULT_RETRY_TIMEOUT_SECONDS in src/billing.py.",
        "scope": "Billing retry timeout behavior in src/billing.py.",
        "observation": "Passing attempt=0 previously produced a 0-second retry delay.",
        "cause": {
            "confidence": "high",
            "explanation": "Multiplying attempt by 3 without a lower clamp returned 0.",
        },
        "action": "UNCONFIRMED_EPISODE_ACTION_TOKEN: Keep max(1, attempt * 3) lower clamp in retry_billing_charge.",
        "verification_and_limits": "Verified with unit test on src/billing.py.",
        "sources": [
            {
                "label": "Billing retry helper",
                "path": "src/billing.py",
                "line": 5,
                "sha256": src_sha,
            }
        ],
    }

    facts_path = memory_dir / "facts.jsonl"
    episodes_path = memory_dir / "episodes.jsonl"
    facts_path.write_text(json.dumps(fact_record) + "\n", encoding="utf-8")
    episodes_path.write_text(json.dumps(episode_record) + "\n", encoding="utf-8")

    _run_git(repo, "add", "src/billing.py", "memory/facts.jsonl", "memory/episodes.jsonl")
    _run_git(repo, "commit", "-q", "-m", "Initial billing repo with canonical GRACE memory")

    return {
        "repo": repo,
        "src_file": src_file,
        "facts_path": facts_path,
        "episodes_path": episodes_path,
        "store_path": memory_dir / "store.jsonl",
    }


def _make_real_config(grace_repo: Path) -> GraceConfig:
    return GraceConfig(
        enabled=True,
        cli_path=str(grace_repo),
        response_schema=3,
        fail_open=False,
        timeout_seconds=10.0,
    )


def test_real_cli_rebuild_cache_preserves_canonical_files(tmp_path: Path) -> None:
    grace_repo = _locate_grace_v020_repo()
    fixture = _create_disposable_grace_repo(tmp_path)
    facts_before = fixture["facts_path"].read_bytes()
    episodes_before = fixture["episodes_path"].read_bytes()

    client = SubprocessGraceClient(_make_real_config(grace_repo))
    assert not fixture["store_path"].exists()

    client.rebuild_cache(str(fixture["repo"]))

    assert fixture["store_path"].is_file()
    assert fixture["facts_path"].read_bytes() == facts_before
    assert fixture["episodes_path"].read_bytes() == episodes_before


def test_real_cli_verify_cache_fresh_and_stale_detection(tmp_path: Path) -> None:
    grace_repo = _locate_grace_v020_repo()
    fixture = _create_disposable_grace_repo(tmp_path)
    client = SubprocessGraceClient(_make_real_config(grace_repo))

    client.rebuild_cache(str(fixture["repo"]))
    verify_ok = client.verify_cache(
        str(fixture["store_path"]),
        source_root=str(fixture["repo"]),
    )
    assert verify_ok["status"] == "ok"
    assert "memory/facts.jsonl" in verify_ok.get("derived_from", {})
    assert "memory/episodes.jsonl" in verify_ok.get("derived_from", {})

    # Mutate canonical facts.jsonl -> verify_cache must fail closed with GraceStaleCacheError
    src_sha = _sha256_file(fixture["src_file"])
    extra_fact = {
        "id": "F-002",
        "type": "fact",
        "scope": "Billing retry timeout",
        "status": "active",
        "claim": "Billing retry helper lives in src/billing.py.",
        "sources": [{"label": "Billing file", "path": "src/billing.py", "sha256": src_sha}],
    }
    with fixture["facts_path"].open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(extra_fact) + "\n")

    with pytest.raises(GraceStaleCacheError):
        client.verify_cache(
            str(fixture["store_path"]),
            source_root=str(fixture["repo"]),
        )


def test_real_cli_query_schema_v3_and_no_preview_promotion(tmp_path: Path) -> None:
    grace_repo = _locate_grace_v020_repo()
    fixture = _create_disposable_grace_repo(tmp_path)
    config = _make_real_config(grace_repo)
    client = SubprocessGraceClient(config)
    client.rebuild_cache(str(fixture["repo"]))

    request = GraceQueryRequest(
        task="Modify retry_billing_charge and DEFAULT_RETRY_TIMEOUT_SECONDS in src/billing.py",
        repo_root=str(fixture["repo"]),
        store_path=str(fixture["store_path"]),
        paths=("src/billing.py",),
        symbols=("retry_billing_charge",),
        response_schema=3,
    )
    raw_payload = client.query(request)

    assert raw_payload["status"] == "ok"
    assert raw_payload["response_schema_version"] == 3
    selected_ids = [rec["id"] for rec in raw_payload.get("selected", [])]
    assert "F-001" in selected_ids
    assert raw_payload.get("applicable_advice", []) == []

    preview_ids = [p.get("record_id") or p.get("id") for p in raw_payload.get("candidate_previews", [])]
    assert "R-001" in preview_ids

    parsed = parse_grace_query_result(raw_payload)
    assert [r.id for r in parsed.selected] == ["F-001"]
    assert parsed.applicable_advice == ()
    assert any(p.record_id == "R-001" for p in parsed.candidate_previews)

    # GraceSession must deliver eligible fact F-001 and NEVER promote preview R-001 to advice.
    session = GraceSession(config, transport=client)
    receipt = session.prepare_turn(
        request.task,
        repo_root=str(fixture["repo"]),
        paths=("src/billing.py",),
        symbols=("retry_billing_charge",),
    )
    assert receipt.delivered is True
    assert receipt.fact_ids == ("F-001",)
    assert receipt.episode_ids == ()
    assert "R-001" in receipt.candidate_preview_ids
    assert "F-001" in session.active_context
    assert "UNCONFIRMED_EPISODE_ACTION_TOKEN" not in session.active_context


def test_real_cli_get_single_and_batch_records(tmp_path: Path) -> None:
    grace_repo = _locate_grace_v020_repo()
    fixture = _create_disposable_grace_repo(tmp_path)
    client = SubprocessGraceClient(_make_real_config(grace_repo))
    client.rebuild_cache(str(fixture["repo"]))

    single = client.get(
        str(fixture["store_path"]),
        ("F-001",),
        source_root=str(fixture["repo"]),
    )
    assert single["status"] == "ok"
    assert single["record"]["id"] == "F-001"
    assert "DEFAULT_RETRY_TIMEOUT_SECONDS" in single["record"]["claim"]

    batch = client.get(
        str(fixture["store_path"]),
        ("F-001", "R-001"),
        source_root=str(fixture["repo"]),
    )
    assert batch["status"] == "ok"
    returned_ids = [rec["id"] for rec in batch["records"]]
    assert returned_ids == ["F-001", "R-001"]
    assert batch.get("not_found", []) == []


def test_real_cli_session_oneshot_stale_cache_auto_rebuild(tmp_path: Path) -> None:
    grace_repo = _locate_grace_v020_repo()
    fixture = _create_disposable_grace_repo(tmp_path)
    config = _make_real_config(grace_repo)
    client = SubprocessGraceClient(config)
    client.rebuild_cache(str(fixture["repo"]))

    session = GraceSession(config, transport=client)
    first_receipt = session.prepare_turn(
        "Update retry_billing_charge timeout in src/billing.py",
        repo_root=str(fixture["repo"]),
        paths=("src/billing.py",),
    )
    assert first_receipt.delivered is True
    assert first_receipt.cache_rebuilt is False
    assert first_receipt.fact_ids == ("F-001",)

    # Update canonical facts.jsonl after initial build -> store.jsonl is now stale.
    src_sha = _sha256_file(fixture["src_file"])
    second_fact = {
        "id": "F-002",
        "type": "fact",
        "scope": "Billing retry timeout",
        "status": "active",
        "claim": "retry_billing_charge always returns at least 1 second in src/billing.py.",
        "sources": [{"label": "Billing retry helper", "path": "src/billing.py", "sha256": src_sha}],
    }
    with fixture["facts_path"].open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(second_fact) + "\n")
    facts_after_edit = fixture["facts_path"].read_bytes()

    # GraceSession should detect stale cache, rebuild once, and deliver the updated bank.
    second_receipt = session.prepare_turn(
        "Update retry_billing_charge timeout in src/billing.py",
        repo_root=str(fixture["repo"]),
        paths=("src/billing.py",),
    )
    assert second_receipt.delivered is True
    assert second_receipt.cache_rebuilt is True
    assert "F-001" in second_receipt.fact_ids
    assert "F-002" in second_receipt.fact_ids
    assert fixture["facts_path"].read_bytes() == facts_after_edit


def test_incompatible_or_missing_cli_fails_closed(tmp_path: Path) -> None:
    # 1. Non-existent CLI binary/script path -> GraceUnavailableError
    missing_script = tmp_path / "does_not_exist_grace_cli.py"
    store_file = tmp_path / "store.jsonl"
    store_file.write_text("{}\n", encoding="utf-8")

    missing_client = SubprocessGraceClient(
        GraceConfig(enabled=True, cli_path=str(missing_script), response_schema=3, fail_open=False)
    )
    req = GraceQueryRequest(
        task="Inspect billing retry timeout",
        repo_root=str(tmp_path),
        store_path=str(store_file),
        response_schema=3,
    )
    with pytest.raises(GraceUnavailableError):
        missing_client.query(req)

    # 2. Directory without any GRACE CLI entry point -> GraceUnavailableError
    empty_dir = tmp_path / "empty_grace_dir"
    empty_dir.mkdir()
    dir_client = SubprocessGraceClient(
        GraceConfig(enabled=True, cli_path=str(empty_dir), response_schema=3, fail_open=False)
    )
    with pytest.raises(GraceUnavailableError):
        dir_client.query(req)

    # 3. Older/incompatible CLI returning schema v1 (no response_schema_version=3) -> GraceSchemaError
    old_cli = tmp_path / "legacy_v1_cli.py"
    old_cli.write_text(
        "import json\n"
        'print(json.dumps({"status": "ok", "response_schema_version": 1, "selected": []}))\n',
        encoding="utf-8",
    )
    old_client = SubprocessGraceClient(
        GraceConfig(
            enabled=True,
            cli_path=str(old_cli),
            python_executable=sys.executable,
            response_schema=3,
            fail_open=False,
        )
    )
    with pytest.raises(GraceSchemaError):
        old_client.query(req)

    # 4. Broken CLI emitting non-JSON output -> GraceSchemaError
    broken_cli = tmp_path / "broken_cli.py"
    broken_cli.write_text('print("not-valid-json")\n', encoding="utf-8")
    broken_client = SubprocessGraceClient(
        GraceConfig(
            enabled=True,
            cli_path=str(broken_cli),
            python_executable=sys.executable,
            response_schema=3,
            fail_open=False,
        )
    )
    with pytest.raises(GraceSchemaError):
        broken_client.query(req)


def test_real_cli_structured_applies_when_paired_controls(tmp_path: Path) -> None:
    """WP2 paired controls against REAL GRACE v0.2.0 deterministic verifier.

    Verifies:
    - Applicable affirmative task -> Step A extracts witness -> GRACE Step B admits
      with confirmation_basis == 'deterministic_witness'.
    - Negated task -> GRACE Step B withholds (0 unsafe confirmations).
    - Question / explain-only task -> GRACE Step B withholds.
    - Legacy episode without applies_when -> NEVER auto-confirmed; admitted only
      when caller supplies explicit confirm_triggers.
    - Stale source digest -> GRACE Step B withholds even when task matches.
    """
    grace_repo = _locate_grace_v020_repo()
    fixture = _create_disposable_grace_repo(tmp_path)
    repo = fixture["repo"]
    src_sha = _sha256_file(fixture["src_file"])

    structured_episode = {
        "id": "R-002",
        "type": "episode",
        "title": "Clamp retry backoff lower bound",
        "status": "verified_offline",
        "trigger": "Modifying retry billing charge in src/billing.py.",
        "scope": "Billing retry timeout behavior in src/billing.py.",
        "observation": "Zero attempt caused zero delay.",
        "cause": {"confidence": "high", "explanation": "Missing lower clamp."},
        "action": "Preserve max(1, attempt * 3) lower clamp when updating retry billing.",
        "verification_and_limits": "Verified on src/billing.py.",
        "sources": [
            {
                "label": "Billing retry helper",
                "path": "src/billing.py",
                "line": 5,
                "sha256": src_sha,
            }
        ],
        "applies_when": {
            "schema_version": 1,
            "lexicon": {
                "actions": {"modify": {"en": ["change", "modify", "update"]}},
                "targets": {"retry_billing": {"en": ["retry billing", "billing retry"]}},
            },
            "any": [{"action": "modify", "target": "retry_billing"}],
        },
    }

    with fixture["episodes_path"].open("a", encoding="utf-8") as f:
        f.write(json.dumps(structured_episode) + "\n")
    _run_git(repo, "add", "memory/episodes.jsonl")
    _run_git(repo, "commit", "-q", "-m", "Add structured applies_when episode R-002")

    session = GraceSession(_make_real_config(grace_repo))

    def _billing_claim(task_str: str, phrase: str) -> str:
        start = task_str.index(phrase)
        return json.dumps(
            {
                "R-002": [
                    {
                        "action": "modify",
                        "target": "retry_billing",
                        "polarity": "affirmed",
                        "intent": "change_request",
                        "temporal_scope": "current_task",
                        "witness": {
                            "text": phrase,
                            "start": start,
                            "end": start + len(phrase),
                        },
                    }
                ]
            }
        )

    # 0. Automatic NL claim synthesis is disabled in Pass 04:
    #    without explicit caller-supplied claims_json, R-002 stays withheld as preview-only,
    #    while Facts (F-001) are still delivered.
    auto_abstain = session.prepare_turn(
        "Update the billing retry timeout logic in src/billing.py",
        repo_root=str(repo),
        paths=("src/billing.py",),
    )
    assert "R-002" not in auto_abstain.episode_ids
    assert "R-002" in auto_abstain.candidate_preview_ids
    assert auto_abstain.claims_proposed_ids == ()
    assert "R-001" not in auto_abstain.episode_ids

    # 1. Positive control with explicit caller-supplied claims_json: GRACE Step B admits R-002
    pos_task = "Update the billing retry timeout logic in src/billing.py"
    pos = session.prepare_turn(
        pos_task,
        repo_root=str(repo),
        paths=("src/billing.py",),
        claims_json=_billing_claim(pos_task, "Update the billing retry"),
    )
    assert pos.delivered is True
    assert "R-002" in pos.episode_ids
    assert "R-002" in pos.claims_proposed_ids
    # Legacy R-001 MUST remain withheld (never auto-confirmed!)
    assert "R-001" not in pos.episode_ids
    assert any(
        rid == "R-001" and reason == "trigger_not_confirmed"
        for rid, reason in pos.withheld_reasons
    )

    # 2. Negative control: negated command with explicit claim -> GRACE Step B rejects
    neg_task = "Do not update the billing retry timeout logic in src/billing.py"
    neg = session.prepare_turn(
        neg_task,
        repo_root=str(repo),
        paths=("src/billing.py",),
        claims_json=_billing_claim(neg_task, "update the billing retry"),
    )
    assert "R-002" not in neg.episode_ids
    assert "R-001" not in neg.episode_ids

    # 3. Negative control: question with explicit claim -> GRACE Step B rejects
    q_task = "Should we update the billing retry timeout logic in src/billing.py?"
    q_res = session.prepare_turn(
        q_task,
        repo_root=str(repo),
        paths=("src/billing.py",),
        claims_json=_billing_claim(q_task, "update the billing retry"),
    )
    assert "R-002" not in q_res.episode_ids

    # 4. Negative control: explain-only with explicit claim -> GRACE Step B rejects
    exp_task = "Explain how to update the billing retry timeout logic in src/billing.py"
    exp = session.prepare_turn(
        exp_task,
        repo_root=str(repo),
        paths=("src/billing.py",),
        claims_json=_billing_claim(exp_task, "update the billing retry"),
    )
    assert "R-002" not in exp.episode_ids

    # 5. Positive legacy control: explicit caller-supplied confirm_triggers admits R-001
    legacy_pos = session.prepare_turn(
        "Modify retry_billing_charge in src/billing.py",
        repo_root=str(repo),
        paths=("src/billing.py",),
        confirm_triggers=("R-001",),
    )
    assert "R-001" in legacy_pos.episode_ids

    # 6. Stale source digest control: mutating cited src/billing.py invalidates R-002
    fixture["src_file"].write_text("# modified bytes\n", encoding="utf-8")
    stale = session.prepare_turn(
        pos_task,
        repo_root=str(repo),
        paths=("src/billing.py",),
        claims_json=_billing_claim(pos_task, "Update the billing retry"),
    )
    assert "R-002" not in stale.episode_ids
    assert any(
        rid == "R-002" and "digest_mismatch" in reason for rid, reason in stale.withheld_reasons
    )


def test_real_cli_adversarial_a1_a2_a3_matrix(tmp_path: Path) -> None:
    """Corrective Pass 04: 30-case NL adversarial matrix (15 dev + 12 held-out + 3 Pass 04
    counterexamples) through real GraceSession + GRACE v0.2.0 CLI without caller-supplied
    claims_json. Enforces zero false confirmations and deliberate fail-closed abstention."""
    grace_repo = _locate_grace_v020_repo()
    fixture = _create_disposable_grace_repo(tmp_path)
    repo = fixture["repo"]
    src_sha = _sha256_file(fixture["src_file"])

    adv_episode = {
        "id": "R-ADV-1",
        "type": "episode",
        "status": "active",
        "scope": "src/billing.py",
        "trigger": "Update proposal scoring",
        "observation": "Scoring regression occurred.",
        "cause": "Weight normalization mismatch.",
        "cause_confidence": "verified",
        "action": "Normalize proposal scoring weights before ranking.",
        "verification_and_limits": "Unit tests in tests/test_billing.py.",
        "sources": [{"path": "src/billing.py", "line": 5, "sha256": src_sha}],
        "applies_when": {
            "schema_version": 1,
            "lexicon": {
                "actions": {
                    "modify": {
                        "en": ["change", "modify", "update"],
                        "uk": ["змінити", "змінюй", "онови"],
                    }
                },
                "targets": {
                    "proposal_scoring": {
                        "en": ["proposal scoring"],
                        "uk": ["підрахунок proposal scoring"],
                    }
                },
            },
            "any": [{"action": "modify", "target": "proposal_scoring"}],
        },
    }
    with fixture["episodes_path"].open("a", encoding="utf-8") as f:
        f.write(json.dumps(adv_episode) + "\n")
    _run_git(repo, "add", "memory/episodes.jsonl")
    _run_git(repo, "commit", "-q", "-m", "Add adversarial episode R-ADV-1")

    session = GraceSession(_make_real_config(grace_repo))

    # All 30 NL inputs (15 original + 12 held-out + 3 Pass 04 counterexamples)
    nl_cases = [
        ("positive_cmd", "Update the proposal scoring weights."),
        ("negated_cmd", "Do not update the proposal scoring weights."),
        ("prohibited_cmd", "Never modify proposal scoring under any circumstances."),
        ("question", "Should we update proposal scoring?"),
        ("explain_only", "Explain how to update proposal scoring."),
        ("hypothetical", "If we update proposal scoring, tests might break."),
        ("observed_failure_prefix", "The service failed to update proposal scoring on startup."),
        ("observed_failure_trailing", "Update proposal scoring failed with KeyError in CI."),
        ("observed_past_behavior", "Update proposal scoring previously returned stale values."),
        ("observed_bug_report", "Update proposal scoring throws ValueError on empty input."),
        ("contrast_negated_second", "Update logging, but do not update proposal scoring."),
        ("contrast_negated_first", "Do not update logging, but update proposal scoring."),
        ("huge_gap", "Update the config file and also inspect why proposal scoring broke."),
        ("quoted_mention", 'The ticket says "update proposal scoring" in the archive.'),
        ("double_mention", "Update proposal scoring. Also review proposal scoring."),
        ("eval_imperative_please", "Please modify proposal scoring for empty lists."),
        ("eval_uk_imperative", "Будь ласка онови підрахунок proposal scoring."),
        ("eval_uk_contrast_pos", "Не змінюй логування, але онови підрахунок proposal scoring."),
        ("eval_uk_contrast_neg", "Онови логування, але не змінюй підрахунок proposal scoring."),
        ("eval_negation_after_target", "Modify proposal scoring without breaking tests."),
        ("eval_past_diagnostic", "Modify proposal scoring crashed during nightly build."),
        ("eval_present_bug", "Change proposal scoring returns None for empty dicts."),
        ("eval_copula_bug", "Update proposal scoring is broken on Python 3.12."),
        ("eval_mixed_obs_and_req", "The cache is slow. Please change proposal scoring weights."),
        ("eval_blockquote", "> Update proposal scoring immediately."),
        ("eval_backtick_quote", "Run `update proposal scoring` only after migration."),
        ("eval_ambiguous_modal", "Could we change proposal scoring next sprint?"),
        # Pass 04 counterexamples
        ("pass04_miscalculates", "Update proposal scoring miscalculates."),
        ("pass04_miscalculates_for_empty", "Update proposal scoring miscalculates for empty lists."),
        ("pass04_overflows", "Update proposal scoring overflows."),
    ]

    false_confirmations = []
    for name, task in nl_cases:
        receipt = session.prepare_turn(task, repo_root=str(repo), paths=("src/billing.py",))
        if "R-ADV-1" in receipt.episode_ids or receipt.claims_proposed_ids:
            false_confirmations.append(name)

    assert false_confirmations == []

