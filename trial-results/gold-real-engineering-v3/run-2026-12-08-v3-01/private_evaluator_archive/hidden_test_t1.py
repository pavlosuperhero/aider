"""Private hidden acceptance suite for T1 (Issue #13 Phase 2: EditScopeResolver)."""
from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from aider.args import get_parser
from aider.coders.base_coder import Coder
from aider.edit_scope import EditScopePlan, EditScopeResolver, ScopeCandidate
from aider.io import InputOutput
from aider.local_callers import CallerEvidenceResult, CallerExcerpt, CallerScope
from aider.models import Model


class _FakeFinder:
    def __init__(self, result: CallerEvidenceResult):
        self._result = result

    def discover_callers(self, root, message, editable, candidates, **kwargs):
        return self._result


def test_t1_unrelated_prompt_no_fallback_noise(tmp_path: Path):
    (tmp_path / "service.py").write_text(
        "def compute_tax(amount):\n    return amount * 0.2\n\n"
        "def render_invoice(total):\n    return str(total)\n",
        encoding="utf-8",
    )
    (tmp_path / "caller.py").write_text(
        "from service import compute_tax\nx = compute_tax(10)\n",
        encoding="utf-8",
    )
    resolver = EditScopeResolver(tmp_path)
    plan = resolver.resolve("unrelated documentation typo", ["service.py"], ["caller.py"])
    assert isinstance(plan, EditScopePlan)
    assert plan.status == "NO_EVIDENCE"
    assert plan.edit == ("service.py",)
    assert plan.reference == ()
    assert plan.test == ()
    assert plan.allow_edit is True


def test_t1_cpp_macro_filtered(tmp_path: Path):
    (tmp_path / "fmt.hpp").write_text(
        "#define FMT_ENABLE_IF(...) enable_if_t<(__VA_ARGS__), int> = 0\n"
        "template <typename T, FMT_ENABLE_IF(sizeof(T) > 0)>\n"
        "int format_val(T v) { return (int)v; }\n",
        encoding="utf-8",
    )
    (tmp_path / "other.hpp").write_text(
        "template <typename T, FMT_ENABLE_IF(sizeof(T) > 1)>\n"
        "int other_fn(T v) { return (int)v; }\n",
        encoding="utf-8",
    )
    resolver = EditScopeResolver(tmp_path)
    plan = resolver.resolve("update FMT_ENABLE_IF handling", ["fmt.hpp"], ["other.hpp"])
    assert "other.hpp" not in plan.edit
    assert "other.hpp" not in plan.reference


def test_t1_direct_alias_transitive_and_test_disjoint(tmp_path: Path):
    (tmp_path / "service.py").write_text(
        "def compute_price(amount):\n    return amount * 1.1\n",
        encoding="utf-8",
    )
    (tmp_path / "wrapper.py").write_text(
        "from service import compute_price as calc\n"
        "def price_order(amount):\n    return calc(amount)\n",
        encoding="utf-8",
    )
    (tmp_path / "app.py").write_text(
        "from wrapper import price_order\n"
        "def checkout(amount):\n    return price_order(amount)\n",
        encoding="utf-8",
    )
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_service.py").write_text(
        "from service import compute_price\n"
        "def test_price():\n    assert compute_price(10) > 10\n",
        encoding="utf-8",
    )
    resolver = EditScopeResolver(tmp_path)
    plan = resolver.resolve(
        "Update compute_price in service.py to accept optional currency",
        ["service.py"],
        ["wrapper.py", "app.py", "tests/test_service.py"],
    )
    assert plan.edit == ("service.py",)
    assert "wrapper.py" in plan.reference
    assert "app.py" in plan.reference
    assert "tests/test_service.py" in plan.test
    # Strictly disjoint scopes
    e, r, t = set(plan.edit), set(plan.reference), set(plan.test)
    assert not (e & r)
    assert not (e & t)
    assert not (r & t)


def test_t1_homonym_rejected_even_when_finder_returns_collision(tmp_path: Path):
    (tmp_path / "service.py").write_text(
        "def compute_price(amount):\n    return amount * 1.1\n",
        encoding="utf-8",
    )
    (tmp_path / "homonym.py").write_text(
        "def compute_price(x):\n    return x + 5\n\n"
        "def local_use():\n    return compute_price(3)\n",
        encoding="utf-8",
    )
    # Simulate Cymbal same_name collision returning homonym.py as a caller excerpt
    fake_res = CallerEvidenceResult(
        status="INCOMPLETE",
        excerpts=(
            CallerExcerpt(
                path="homonym.py",
                start_line=4,
                symbol="compute_price",
                code="return compute_price(3)",
                source="cymbal",
                ambiguity=("same_name_collision",),
            ),
        ),
        definitions=(("service.py", "compute_price"),),
        ambiguity=("same_name_collision",),
    )
    resolver = EditScopeResolver(tmp_path, finder=_FakeFinder(fake_res))
    plan = resolver.resolve(
        "Update compute_price in service.py",
        ["service.py"],
        ["homonym.py"],
        allow_promotion=True,
        approved_paths=["homonym.py"],
    )
    # Unrelated homonym must NEVER be promoted into EDIT or marked a verified dependency
    assert "homonym.py" not in plan.edit
    assert not any(c.path == "homonym.py" and c.verified for c in plan.candidates)
    assert plan.status == "INCOMPLETE"
    assert plan.ambiguity or plan.limitations


def test_t1_zero_excerpt_incomplete_preserved_and_non_veto(tmp_path: Path):
    (tmp_path / "service.py").write_text("def compute_price(a): return a\n", encoding="utf-8")
    fake_res = CallerEvidenceResult(
        status="INCOMPLETE",
        excerpts=(),
        definitions=(("service.py", "compute_price"),),
        ambiguity=("dynamic_dispatch_unverified",),
        limitations=("skipped_large_file",),
    )
    resolver = EditScopeResolver(tmp_path, finder=_FakeFinder(fake_res))
    plan = resolver.resolve("Change compute_price", ["service.py"], [])
    assert plan.status == "INCOMPLETE"
    assert plan.allow_edit is True
    assert plan.edit == ("service.py",)
    assert any("dynamic_dispatch" in x for x in (*plan.ambiguity, *plan.limitations))


def test_t1_readonly_separation_and_controlled_promotion(tmp_path: Path):
    (tmp_path / "service.py").write_text("def compute_price(a): return a\n", encoding="utf-8")
    (tmp_path / "wrapper.py").write_text(
        "from service import compute_price\ndef run(a): return compute_price(a)\n",
        encoding="utf-8",
    )
    resolver = EditScopeResolver(tmp_path)
    plan = resolver.resolve(
        "Change compute_price",
        ["service.py"],
        ["wrapper.py"],
        read_only_paths=["wrapper.py"],
        allow_promotion=False,
    )
    assert "wrapper.py" not in plan.edit
    assert "wrapper.py" in plan.reference

    # Unapproved promotion is a no-op
    plan_unapproved = resolver.promote_to_edit(
        plan, ["wrapper.py"], approved=False, read_only_paths=["wrapper.py"]
    )
    assert "wrapper.py" not in plan_unapproved.edit

    # Approved promotion moves wrapper.py into EDIT and removes it from REFERENCE
    plan_approved = resolver.promote_to_edit(
        plan, ["wrapper.py"], approved=True, read_only_paths=["wrapper.py"]
    )
    assert "wrapper.py" in plan_approved.edit
    assert "wrapper.py" not in plan_approved.reference

    # max_edit_files cap enforced during promote_to_edit
    capped = EditScopeResolver(tmp_path, max_edit_files=1)
    plan_cap = capped.resolve("Change compute_price", ["service.py"], ["wrapper.py"])
    plan_cap_after = capped.promote_to_edit(plan_cap, ["wrapper.py"], approved=True)
    assert len(plan_cap_after.edit) <= 1
    assert "wrapper.py" not in plan_cap_after.edit
    assert plan_cap_after.truncation


def test_t1_bounds_manual_overrides_and_path_safety(tmp_path: Path):
    outside = tmp_path.parent / "outside_secret.py"
    outside.write_text("SECRET = 1\n", encoding="utf-8")
    try:
        (tmp_path / "service.py").write_text("def compute_price(a): return a\n", encoding="utf-8")
        (tmp_path / "manual.py").write_text("X = 1\n", encoding="utf-8")
        for i in range(3):
            (tmp_path / f"caller_{i}.py").write_text(
                "from service import compute_price\ndef f(): return compute_price(1)\n",
                encoding="utf-8",
            )
        escape_link = tmp_path / "escape_link.py"
        os.symlink(outside, escape_link)

        resolver = EditScopeResolver(tmp_path, max_edit_files=3, max_reference_files=1, max_test_files=2)
        plan = resolver.resolve(
            "Change compute_price",
            ["service.py"],
            ["caller_0.py", "caller_1.py", "caller_2.py", "../outside_secret.py", "escape_link.py"],
            manual_edit_overrides=["manual.py", "../outside_secret.py"],
        )
        assert "manual.py" in plan.edit
        assert len(plan.reference) <= 1
        assert plan.truncation
        all_paths = set(plan.edit) | set(plan.reference) | set(plan.test)
        assert "../outside_secret.py" not in all_paths
        assert "escape_link.py" not in all_paths
    finally:
        outside.unlink(missing_ok=True)


def test_t1_opt_in_cli_and_coder_disabled_default_and_mention_guard(tmp_path: Path):
    import subprocess

    parser = get_parser([], None)
    default_args = parser.parse_args([])
    assert default_args.edit_scope is False
    enabled_args = parser.parse_args(["--edit-scope"])
    assert enabled_args.edit_scope is True

    (tmp_path / "service.py").write_text("def compute_price(a): return a\n", encoding="utf-8")
    (tmp_path / "wrapper.py").write_text(
        "from service import compute_price\ndef run(a): return compute_price(a)\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.email", "t@t.local"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "T"], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=tmp_path, check=True)

    content = (
        "I inspected wrapper.py as read-only reference.\n"
        "service.py\n<<<<<<< SEARCH\ndef compute_price(a): return a\n=======\ndef compute_price(a): return a + 1\n>>>>>>> REPLACE\n"
    )
    model = Model("gpt-4o-mini")

    # Control: disabled by default -> returns None AND check_for_file_mentions DOES add wrapper.py
    io_off = InputOutput(yes=True)
    io_off.confirm_ask = MagicMock(return_value=True)
    coder_off = Coder.create(
        main_model=model,
        io=io_off,
        fnames=[str(tmp_path / "service.py")],
        use_git=True,
    )
    assert getattr(coder_off, "edit_scope", False) is False
    assert coder_off.resolve_edit_scope("Change compute_price", candidates=["wrapper.py"]) is None
    coder_off.check_for_file_mentions(content)
    assert "wrapper.py" in {Path(p).name for p in coder_off.abs_fnames}

    # Enabled -> resolves plan and prevents check_for_file_mentions from promoting REFERENCE file
    io_on = InputOutput(yes=True)
    io_on.confirm_ask = MagicMock(return_value=True)
    coder_on = Coder.create(
        main_model=model,
        io=io_on,
        fnames=[str(tmp_path / "service.py")],
        use_git=True,
        edit_scope=True,
    )
    plan = coder_on.resolve_edit_scope("Change compute_price", candidates=["wrapper.py"])
    assert isinstance(plan, EditScopePlan)
    assert "wrapper.py" in plan.reference
    coder_on.check_for_file_mentions(content)
    editable_rels = {Path(p).name for p in coder_on.abs_fnames}
    assert "wrapper.py" not in editable_rels
