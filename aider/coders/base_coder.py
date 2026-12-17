#!/usr/bin/env python

import base64
import difflib
import fnmatch
import hashlib
import json
import locale
import math
import mimetypes
import os
import platform
import re
import subprocess
import sys
import threading
import time
import traceback
from collections import defaultdict
from datetime import datetime

# Optional dependency: used to convert locale codes (eg ``en_US``)
# into human-readable language names (eg ``English``).
try:
    from babel import Locale  # type: ignore
except ImportError:  # Babel not installed – we will fall back to a small mapping
    Locale = None
from json.decoder import JSONDecodeError
from pathlib import Path
from typing import List

from rich.console import Console

from aider import __version__, models, prompts, urls, utils
from aider.analytics import Analytics
from aider.commands import Commands
from aider.exceptions import LiteLLMExceptions
from aider.history import ChatSummary
from aider.hooks import EditProposal, ResponseHookResult
from aider.io import ConfirmGroup, InputOutput
from aider.linter import Linter
from aider.llm import litellm
from aider.models import RETRY_TIMEOUT
from aider.reasoning_tags import (
    REASONING_TAG,
    format_reasoning_content,
    remove_reasoning_content,
    replace_reasoning_tags,
)
from aider.repo import ANY_GIT_ERROR, GitRepo
from aider.repomap import RepoMap
from aider.run_cmd import run_cmd
from aider.utils import format_content, format_messages, format_tokens, is_image_file
from aider.waiting import WaitingSpinner

from ..dump import dump  # noqa: F401
from .chat_chunks import ChatChunks


class UnknownEditFormat(ValueError):
    def __init__(self, edit_format, valid_formats):
        self.edit_format = edit_format
        self.valid_formats = valid_formats
        super().__init__(
            f"Unknown edit format {edit_format}. Valid formats are: {', '.join(valid_formats)}"
        )


class MissingAPIKeyError(ValueError):
    pass


class FinishReasonLength(Exception):
    pass


def wrap_fence(name):
    return f"<{name}>", f"</{name}>"


all_fences = [
    ("`" * 3, "`" * 3),
    ("`" * 4, "`" * 4),  # LLMs ignore and revert to triple-backtick, causing #2879
    wrap_fence("source"),
    wrap_fence("code"),
    wrap_fence("pre"),
    wrap_fence("codeblock"),
    wrap_fence("sourcecode"),
]


def _extract_range_rel_path(source):
    text = (source or "").strip()
    text = re.sub(r"\s+\[[^\]]+\]$", "", text)
    text = re.sub(r":\d+(?:-\d+)?$", "", text)
    return text


class Coder:
    abs_fnames = None
    abs_read_only_fnames = None
    repo = None
    last_aider_commit_hash = None
    aider_edited_files = None
    dry_run_edited = False
    last_asked_for_commit_time = 0
    repo_map = None
    functions = None
    num_exhausted_context_windows = 0
    num_malformed_responses = 0
    last_keyboard_interrupt = None
    num_reflections = 0
    max_reflections = 3
    edit_format = None
    allows_edits = True
    yield_stream = False
    temperature = None
    auto_lint = True
    auto_test = False
    test_cmd = None
    lint_outcome = None
    test_outcome = None
    multi_response_content = ""
    partial_response_content = ""
    commit_before_message = []
    message_cost = 0.0
    add_cache_headers = False
    cache_warming_thread = None
    num_cache_warming_pings = 0
    suggest_shell_commands = True
    detect_urls = True
    ignore_mentions = None
    chat_language = None
    commit_language = None
    file_watcher = None
    local_callers = False
    local_callers_mode = "passive"
    local_callers_hint = None
    _local_caller_excerpts = ()
    _local_caller_evidence_status = None
    _local_caller_task = ""
    _turn_supplementary_evidence = ()
    _turn_facts_context = ""
    _turn_auto_ranges = ()
    _last_caller_result = None
    _preserve_local_caller_state = False

    @classmethod
    def create(
        self,
        main_model=None,
        edit_format=None,
        io=None,
        from_coder=None,
        summarize_from_coder=True,
        **kwargs,
    ):
        import aider.coders as coders

        if not main_model:
            if from_coder:
                main_model = from_coder.main_model
            else:
                main_model = models.Model(models.DEFAULT_MODEL_NAME)

        if edit_format == "code":
            edit_format = None
        if edit_format is None:
            if from_coder:
                edit_format = from_coder.edit_format
            else:
                edit_format = main_model.edit_format

        if not io and from_coder:
            io = from_coder.io

        if from_coder:
            use_kwargs = dict(from_coder.original_kwargs)  # copy orig kwargs

            # If the edit format changes, we can't leave old ASSISTANT
            # messages in the chat history. The old edit format will
            # confused the new LLM. It may try and imitate it, disobeying
            # the system prompt.
            done_messages = from_coder.done_messages
            if edit_format != from_coder.edit_format and done_messages and summarize_from_coder:
                try:
                    done_messages = from_coder.summarizer.summarize_all(done_messages)
                except ValueError:
                    # If summarization fails, keep the original messages and warn the user
                    io.tool_warning(
                        "Chat history summarization failed, continuing with full history"
                    )

            # Bring along context from the old Coder
            update = dict(
                fnames=list(from_coder.abs_fnames),
                read_only_fnames=list(from_coder.abs_read_only_fnames),  # Copy read-only files
                done_messages=done_messages,
                cur_messages=from_coder.cur_messages,
                aider_commit_hashes=from_coder.aider_commit_hashes,
                commands=from_coder.commands.clone(),
                total_cost=from_coder.total_cost,
                ignore_mentions=from_coder.ignore_mentions,
                auto_add_file_mentions=from_coder.auto_add_file_mentions,
                total_tokens_sent=from_coder.total_tokens_sent,
                total_tokens_received=from_coder.total_tokens_received,
                file_watcher=from_coder.file_watcher,
                local_callers=from_coder.local_callers,
                local_callers_hint=from_coder.local_callers_hint,
                local_callers_mode=from_coder.local_callers_mode,
                local_callers_audit=from_coder.local_callers_audit,
                local_callers_policy="advisory" if from_coder.caller_advisory else "strict",
                local_callers_backend=from_coder.local_callers_backend,
                local_callers_read_range=from_coder.local_callers_read_range,
                local_caller_finder=from_coder.local_caller_finder,
                read_range_reader=from_coder.read_range_reader,
                facts=from_coder.facts_enabled,
                facts_db=from_coder.facts_db,
                facts_file=from_coder.facts_file,
                chat_history_file=from_coder.chat_history_file,
                facts_store=from_coder.facts_store,
                read_only_ranges=list(from_coder.read_only_ranges),
                grace_provider=from_coder.grace_provider,
            )
            use_kwargs.update(update)  # override to complete the switch
            use_kwargs.update(kwargs)  # override passed kwargs

            kwargs = use_kwargs
            from_coder.ok_to_warm_cache = False

        if "response_hooks" in kwargs:
            kwargs["response_hooks"] = tuple(kwargs["response_hooks"])
        if "test_result_hooks" in kwargs:
            kwargs["test_result_hooks"] = tuple(kwargs["test_result_hooks"])
        if "edit_hooks" in kwargs:
            kwargs["edit_hooks"] = tuple(kwargs["edit_hooks"])

        for coder in coders.__all__:
            if hasattr(coder, "edit_format") and coder.edit_format == edit_format:
                res = coder(main_model, io, **kwargs)
                res.original_kwargs = dict(kwargs)
                if from_coder:
                    res._pending_test_paths.update(from_coder._pending_test_paths)
                    if res.local_caller_auditor is not None:
                        res._unreviewed_paths.update(from_coder._unreviewed_paths)
                        res._unreviewed_paths.update(from_coder._audit_originals)
                return res

        valid_formats = [
            str(c.edit_format)
            for c in coders.__all__
            if hasattr(c, "edit_format") and c.edit_format is not None
        ]
        raise UnknownEditFormat(edit_format, valid_formats)

    def clone(self, **kwargs):
        new_coder = Coder.create(from_coder=self, **kwargs)
        return new_coder

    def get_announcements(self):
        lines = []
        lines.append(f"Aider v{__version__}")

        # Model
        main_model = self.main_model
        weak_model = main_model.weak_model

        if weak_model is not main_model:
            prefix = "Main model"
        else:
            prefix = "Model"

        output = f"{prefix}: {main_model.name} with {self.edit_format} edit format"

        # Check for thinking token budget
        thinking_tokens = main_model.get_thinking_tokens()
        if thinking_tokens:
            output += f", {thinking_tokens} think tokens"

        # Check for reasoning effort
        reasoning_effort = main_model.get_reasoning_effort()
        if reasoning_effort:
            output += f", reasoning {reasoning_effort}"

        if self.add_cache_headers or main_model.caches_by_default:
            output += ", prompt cache"
        if main_model.info.get("supports_assistant_prefill"):
            output += ", infinite output"

        lines.append(output)

        if self.edit_format == "architect":
            output = (
                f"Editor model: {main_model.editor_model.name} with"
                f" {main_model.editor_edit_format} edit format"
            )
            lines.append(output)

        if weak_model is not main_model:
            output = f"Weak model: {weak_model.name}"
            lines.append(output)

        # Repo
        if self.repo:
            rel_repo_dir = self.repo.get_rel_repo_dir()
            num_files = len(self.repo.get_tracked_files())

            lines.append(f"Git repo: {rel_repo_dir} with {num_files:,} files")
            if num_files > 1000:
                lines.append(
                    "Warning: For large repos, consider using --subtree-only and .aiderignore"
                )
                lines.append(f"See: {urls.large_repos}")
        else:
            lines.append("Git repo: none")

        # Repo-map
        if self.repo_map:
            map_tokens = self.repo_map.max_map_tokens
            if map_tokens > 0:
                refresh = self.repo_map.refresh
                lines.append(f"Repo-map: using {map_tokens} tokens, {refresh} refresh")
                max_map_tokens = self.main_model.get_repo_map_tokens() * 2
                if map_tokens > max_map_tokens:
                    lines.append(
                        f"Warning: map-tokens > {max_map_tokens} is not recommended. Too much"
                        " irrelevant code can confuse LLMs."
                    )
            else:
                lines.append("Repo-map: disabled because map_tokens == 0")
        else:
            lines.append("Repo-map: disabled")

        # Files
        for fname in self.get_inchat_relative_files():
            lines.append(f"Added {fname} to the chat.")

        for fname in self.abs_read_only_fnames:
            rel_fname = self.get_rel_fname(fname)
            lines.append(f"Added {rel_fname} to the chat (read-only).")

        if self.done_messages:
            lines.append("Restored previous conversation history.")

        if self.io.multiline_mode:
            lines.append("Multiline mode: Enabled. Enter inserts newline, Alt-Enter submits text")

        return lines

    ok_to_warm_cache = False

    def __init__(
        self,
        main_model,
        io,
        repo=None,
        fnames=None,
        add_gitignore_files=False,
        read_only_fnames=None,
        show_diffs=False,
        auto_commits=True,
        dirty_commits=True,
        dry_run=False,
        map_tokens=1024,
        verbose=False,
        stream=True,
        use_git=True,
        cur_messages=None,
        done_messages=None,
        restore_chat_history=False,
        auto_lint=True,
        auto_test=False,
        lint_cmds=None,
        test_cmd=None,
        aider_commit_hashes=None,
        map_mul_no_files=8,
        commands=None,
        summarizer=None,
        total_cost=0.0,
        analytics=None,
        map_refresh="auto",
        cache_prompts=False,
        num_cache_warming_pings=0,
        suggest_shell_commands=True,
        chat_language=None,
        commit_language=None,
        detect_urls=True,
        ignore_mentions=None,
        total_tokens_sent=0,
        total_tokens_received=0,
        file_watcher=None,
        auto_copy_context=False,
        auto_accept_architect=True,
        oracle_provider=None,
        grace_provider=None,
        response_hooks=(),
        test_result_hooks=(),
        edit_hooks=(),
        local_callers=False,
        local_callers_hint=None,
        local_callers_mode="passive",
        local_callers_audit=False,
        local_callers_policy="strict",
        local_callers_backend="builtin",
        local_callers_read_range=False,
        local_caller_finder=None,
        read_range_reader=None,
        facts=False,
        facts_db=None,
        facts_file=None,
        chat_history_file=None,
        facts_store=None,
        read_only_ranges=None,
        auto_add_file_mentions=True,
    ):
        if local_callers_mode not in ("passive", "contract"):
            raise ValueError(
                f"Invalid local_callers_mode {local_callers_mode!r};"
                " expected 'passive' or 'contract'."
            )
        if local_callers_backend not in ("auto", "builtin", "cymbal"):
            raise ValueError(
                f"Invalid local_callers_backend {local_callers_backend!r};"
                " expected 'auto', 'builtin', or 'cymbal'."
            )
        from aider.caller_audit import CallerContractHook, IsolatedCallerAuditor

        self.test_result_hooks = tuple(test_result_hooks)
        self.edit_hooks = tuple(edit_hooks)
        self.test_hook_continuation = None
        self.local_callers_hint = local_callers_hint
        self.local_callers = local_callers
        self.local_callers_mode = local_callers_mode
        if local_callers_policy not in ("strict", "advisory"):
            raise ValueError(f"Unknown caller policy: {local_callers_policy}")
        self.caller_advisory = local_callers_policy == "advisory"
        self.local_callers_backend = local_callers_backend
        self.local_callers_read_range = bool(local_callers_read_range)
        self.local_caller_finder = local_caller_finder
        self.read_range_reader = read_range_reader
        self.facts_enabled = bool(facts)
        self.facts_db = facts_db
        self.facts_file = facts_file
        self.chat_history_file = (
            chat_history_file
            if chat_history_file is not None
            else getattr(io, "chat_history_file", None)
        )
        self.facts_store = facts_store
        self.read_only_ranges = list(read_only_ranges or ())
        self._local_caller_excerpts = ()
        self._local_caller_search_error = False
        self._local_caller_evidence_status = None
        self._turn_supplementary_evidence = ()
        self._turn_facts_context = ""
        self._turn_auto_ranges = ()
        self._preserve_local_caller_state = False
        self._facts_diagnostic_shown = False
        self._last_caller_result = None
        self._local_caller_task = ""
        self._audit_originals = {}
        self._last_audited_diff = None
        self._unreviewed_paths = {}
        self._pending_test_paths = set()
        self._tested_ordinary_edits = None
        self._trial_editor_call_ordinal = 0
        self._trial_proposal_ordinal = 0
        self._trial_turn_audit_verdict = None
        self._trial_turn_audit_binding = None
        self._trial_turn_blocked = False
        self.local_callers_audit = local_callers_audit
        self.oracle_provider = oracle_provider
        self.grace_provider = grace_provider
        self._grace_task = ""
        self._grace_activation_adapter = None
        self.last_context_budget_ledger = None
        self.reflected_message = None
        self.partial_response_function_call = None
        self._invocation_counter = 0
        self._last_send_response_observed = False
        self._last_send_finish_reason = None
        self.response_hooks = tuple(response_hooks)
        if oracle_provider is not None:
            from aider.oracle import create_oracle_response_hook

            hook = create_oracle_response_hook(oracle_provider)
            if hook is not None:
                self.response_hooks += (hook,)
        if (
            grace_provider is not None
            and getattr(grace_provider, "config", None) is not None
            and grace_provider.config.enabled
            and grace_provider.config.mode == "event"
        ):
            from aider.grace import (
                GraceActivationAdapter,
                GraceEditHook,
                GraceTestHook,
                create_grace_edit_hook,
                create_grace_test_hook,
            )

            self._grace_activation_adapter = GraceActivationAdapter(grace_provider)
            grace_root = repo.root if repo is not None else getattr(self, "root", None)
            if not any(isinstance(h, GraceEditHook) for h in self.edit_hooks):
                edit_hook = create_grace_edit_hook(
                    grace_provider,
                    task_provider=lambda: self._grace_task,
                    repo_root=grace_root,
                    adapter=self._grace_activation_adapter,
                )
                if edit_hook is not None:
                    self.edit_hooks += (edit_hook,)
            if not any(isinstance(h, GraceTestHook) for h in self.test_result_hooks):
                test_hook = create_grace_test_hook(
                    grace_provider,
                    task_provider=lambda: self._grace_task,
                    repo_root=grace_root,
                    adapter=self._grace_activation_adapter,
                )
                if test_hook is not None:
                    self.test_result_hooks += (test_hook,)
        self.local_caller_contract_hook = CallerContractHook(
            enabled=bool(
                self.local_callers
                and self.local_callers_mode == "contract"
                and self.allows_edits
            ),
            advisory=self.caller_advisory,
            edit_format=self.edit_format,
        )
        if self.local_caller_contract_hook.enabled:
            self.response_hooks += (self.local_caller_contract_hook,)
        if self.local_callers and (
            self.local_callers_audit or self.local_callers_mode == "contract"
        ):
            self.max_reflections = max(self.max_reflections, 4)
        self.local_caller_auditor = (
            IsolatedCallerAuditor(
                self._complete_caller_audit,
                max_audits=1 + self.max_reflections,
            )
            if self.local_callers and self.local_callers_audit
            else None
        )
        # Fill in a dummy Analytics if needed, but it is never .enable()'d
        self.analytics = analytics if analytics is not None else Analytics()

        self.event = self.analytics.event
        self.chat_language = chat_language
        self.commit_language = commit_language
        self.commit_before_message = []
        self.aider_commit_hashes = set()
        self.rejected_urls = set()
        self.abs_root_path_cache = {}

        self.auto_copy_context = auto_copy_context
        self.auto_accept_architect = auto_accept_architect
        self.auto_add_file_mentions = auto_add_file_mentions

        self.ignore_mentions = ignore_mentions
        if not self.ignore_mentions:
            self.ignore_mentions = set()

        self.file_watcher = file_watcher
        if self.file_watcher:
            self.file_watcher.coder = self

        self.suggest_shell_commands = suggest_shell_commands
        self.detect_urls = detect_urls

        self.num_cache_warming_pings = num_cache_warming_pings

        if not fnames:
            fnames = []

        if io is None:
            io = InputOutput()

        if aider_commit_hashes:
            self.aider_commit_hashes = aider_commit_hashes
        else:
            self.aider_commit_hashes = set()

        self.chat_completion_call_hashes = []
        self.chat_completion_response_hashes = []
        self.need_commit_before_edits = set()

        self.total_cost = total_cost
        self.total_tokens_sent = total_tokens_sent
        self.total_tokens_received = total_tokens_received
        self.message_tokens_sent = 0
        self.message_tokens_received = 0

        self.verbose = verbose
        self.abs_fnames = set()
        self.abs_read_only_fnames = set()
        self.add_gitignore_files = add_gitignore_files

        if cur_messages:
            self.cur_messages = cur_messages
        else:
            self.cur_messages = []

        if done_messages:
            self.done_messages = done_messages
        else:
            self.done_messages = []

        self.io = io

        self.shell_commands = []

        if not auto_commits:
            dirty_commits = False

        self.auto_commits = auto_commits
        self.dirty_commits = dirty_commits

        self.dry_run = dry_run
        self.pretty = self.io.pretty

        self.main_model = main_model
        # Set the reasoning tag name based on model settings or default
        self.reasoning_tag_name = (
            self.main_model.reasoning_tag if self.main_model.reasoning_tag else REASONING_TAG
        )

        self.stream = stream and main_model.streaming

        if cache_prompts and self.main_model.cache_control:
            self.add_cache_headers = True

        self.show_diffs = show_diffs

        self.commands = commands or Commands(self.io, self)
        self.commands.coder = self

        self.repo = repo
        if use_git and self.repo is None:
            try:
                self.repo = GitRepo(
                    self.io,
                    fnames,
                    None,
                    models=main_model.commit_message_models(),
                )
            except FileNotFoundError:
                pass

        if self.repo:
            self.root = self.repo.root

        for fname in fnames:
            fname = Path(fname)
            if self.repo and self.repo.git_ignored_file(fname) and not self.add_gitignore_files:
                self.io.tool_warning(f"Skipping {fname} that matches gitignore spec.")
                continue

            if self.repo and self.repo.ignored_file(fname):
                self.io.tool_warning(f"Skipping {fname} that matches aiderignore spec.")
                continue

            if not fname.exists():
                if utils.touch_file(fname):
                    self.io.tool_output(f"Creating empty file {fname}")
                else:
                    self.io.tool_warning(f"Can not create {fname}, skipping.")
                    continue

            if not fname.is_file():
                self.io.tool_warning(f"Skipping {fname} that is not a normal file.")
                continue

            fname = str(fname.resolve())

            self.abs_fnames.add(fname)
            self.check_added_files()

        if not self.repo:
            self.root = utils.find_common_root(self.abs_fnames)

        if read_only_fnames:
            self.abs_read_only_fnames = set()
            for fname in read_only_fnames:
                abs_fname = self.abs_root_path(fname)
                if os.path.exists(abs_fname):
                    self.abs_read_only_fnames.add(abs_fname)
                else:
                    self.io.tool_warning(f"Error: Read-only file {fname} does not exist. Skipping.")

        if map_tokens is None:
            use_repo_map = main_model.use_repo_map
            map_tokens = 1024
        else:
            use_repo_map = map_tokens > 0

        max_inp_tokens = self.main_model.info.get("max_input_tokens") or 0

        has_map_prompt = hasattr(self, "gpt_prompts") and self.gpt_prompts.repo_content_prefix

        if use_repo_map and self.repo and has_map_prompt:
            self.repo_map = RepoMap(
                map_tokens,
                self.root,
                self.main_model,
                io,
                self.gpt_prompts.repo_content_prefix,
                self.verbose,
                max_inp_tokens,
                map_mul_no_files=map_mul_no_files,
                refresh=map_refresh,
            )

        self.summarizer = summarizer or ChatSummary(
            [self.main_model.weak_model, self.main_model],
            self.main_model.max_chat_history_tokens,
        )

        self.summarizer_thread = None
        self.summarized_done_messages = []
        self.summarizing_messages = None

        if not self.done_messages and restore_chat_history:
            history_md = self.io.read_text(self.io.chat_history_file)
            if history_md:
                self.done_messages = utils.split_chat_history_markdown(history_md)
                self.summarize_start()

        # Linting and testing
        self.linter = Linter(root=self.root, encoding=io.encoding)
        self.auto_lint = auto_lint
        self.setup_lint_cmds(lint_cmds)
        self.lint_cmds = lint_cmds
        self.auto_test = auto_test
        self.test_cmd = test_cmd

        # validate the functions jsonschema
        if self.functions:
            from jsonschema import Draft7Validator

            for function in self.functions:
                Draft7Validator.check_schema(function)

            if self.verbose:
                self.io.tool_output("JSON Schema:")
                self.io.tool_output(json.dumps(self.functions, indent=4))

    def setup_lint_cmds(self, lint_cmds):
        if not lint_cmds:
            return
        for lang, cmd in lint_cmds.items():
            self.linter.set_linter(lang, cmd)

    def show_announcements(self):
        bold = True
        for line in self.get_announcements():
            self.io.tool_output(line, bold=bold)
            bold = False

    def add_rel_fname(self, rel_fname):
        self.abs_fnames.add(self.abs_root_path(rel_fname))
        self.check_added_files()

    def drop_rel_fname(self, fname):
        abs_fname = self.abs_root_path(fname)
        if abs_fname in self.abs_fnames:
            self.abs_fnames.remove(abs_fname)
            return True

    def abs_root_path(self, path):
        key = path
        if key in self.abs_root_path_cache:
            return self.abs_root_path_cache[key]

        res = Path(self.root) / path
        res = utils.safe_abs_path(res)
        self.abs_root_path_cache[key] = res
        return res

    fences = all_fences
    fence = fences[0]

    def show_pretty(self):
        if not self.pretty:
            return False

        # only show pretty output if fences are the normal triple-backtick
        if self.fence[0][0] != "`":
            return False

        return True

    def _stop_waiting_spinner(self):
        """Stop and clear the waiting spinner if it is running."""
        spinner = getattr(self, "waiting_spinner", None)
        if spinner:
            try:
                spinner.stop()
            finally:
                self.waiting_spinner = None

    def get_abs_fnames_content(self):
        for fname in list(self.abs_fnames):
            content = self.io.read_text(fname)

            if content is None:
                relative_fname = self.get_rel_fname(fname)
                self.io.tool_warning(f"Dropping {relative_fname} from the chat.")
                self.abs_fnames.remove(fname)
            else:
                yield fname, content

    def choose_fence(self):
        all_content = ""
        for _fname, content in self.get_abs_fnames_content():
            all_content += content + "\n"
        for _fname in self.abs_read_only_fnames:
            content = self.io.read_text(_fname)
            if content is not None:
                all_content += content + "\n"

        lines = all_content.splitlines()
        good = False
        for fence_open, fence_close in self.fences:
            if any(line.startswith(fence_open) or line.startswith(fence_close) for line in lines):
                continue
            good = True
            break

        if good:
            self.fence = (fence_open, fence_close)
        else:
            self.fence = self.fences[0]
            self.io.tool_warning(
                "Unable to find a fencing strategy! Falling back to:"
                f" {self.fence[0]}...{self.fence[1]}"
            )

        return

    def get_files_content(self, fnames=None):
        if not fnames:
            fnames = self.abs_fnames

        prompt = ""
        for fname, content in self.get_abs_fnames_content():
            if not is_image_file(fname):
                relative_fname = self.get_rel_fname(fname)
                prompt += "\n"
                prompt += relative_fname
                prompt += f"\n{self.fence[0]}\n"

                prompt += content

                # lines = content.splitlines(keepends=True)
                # lines = [f"{i+1:03}:{line}" for i, line in enumerate(lines)]
                # prompt += "".join(lines)

                prompt += f"{self.fence[1]}\n"

        return prompt

    def get_read_only_files_content(self):
        prompt = ""
        for fname in self.abs_read_only_fnames:
            content = self.io.read_text(fname)
            if content is not None and not is_image_file(fname):
                relative_fname = self.get_rel_fname(fname)
                prompt += "\n"
                prompt += relative_fname
                prompt += f"\n{self.fence[0]}\n"
                prompt += content
                prompt += f"{self.fence[1]}\n"
        return prompt

    def get_cur_message_text(self):
        text = ""
        for msg in self.cur_messages:
            text += msg["content"] + "\n"
        return text

    def get_ident_mentions(self, text):
        # Split the string on any character that is not alphanumeric
        # \W+ matches one or more non-word characters (equivalent to [^a-zA-Z0-9_]+)
        words = set(re.split(r"\W+", text))
        return words

    def get_ident_filename_matches(self, idents):
        all_fnames = defaultdict(set)
        for fname in self.get_all_relative_files():
            # Skip empty paths or just '.'
            if not fname or fname == ".":
                continue

            try:
                # Handle dotfiles properly
                path = Path(fname)
                base = path.stem.lower()  # Use stem instead of with_suffix("").name
                if len(base) >= 5:
                    all_fnames[base].add(fname)
            except ValueError:
                # Skip paths that can't be processed
                continue

        matches = set()
        for ident in idents:
            if len(ident) < 5:
                continue
            matches.update(all_fnames[ident.lower()])

        return matches

    def get_repo_map(self, force_refresh=False):
        if not self.repo_map:
            return

        cur_msg_text = self.get_cur_message_text()
        mentioned_fnames = self.get_file_mentions(cur_msg_text)
        mentioned_idents = self.get_ident_mentions(cur_msg_text)

        mentioned_fnames.update(self.get_ident_filename_matches(mentioned_idents))

        all_abs_files = set(self.get_all_abs_files())
        repo_abs_read_only_fnames = set(self.abs_read_only_fnames) & all_abs_files
        chat_files = set(self.abs_fnames) | repo_abs_read_only_fnames
        other_files = all_abs_files - chat_files

        repo_content = self.repo_map.get_repo_map(
            chat_files,
            other_files,
            mentioned_fnames=mentioned_fnames,
            mentioned_idents=mentioned_idents,
            force_refresh=force_refresh,
        )

        # fall back to global repo map if files in chat are disjoint from rest of repo
        if not repo_content:
            repo_content = self.repo_map.get_repo_map(
                set(),
                all_abs_files,
                mentioned_fnames=mentioned_fnames,
                mentioned_idents=mentioned_idents,
            )

        # fall back to completely unhinted repo
        if not repo_content:
            repo_content = self.repo_map.get_repo_map(
                set(),
                all_abs_files,
            )

        return repo_content

    def get_repo_messages(self):
        repo_messages = []
        repo_content = self.get_repo_map()
        if repo_content:
            repo_messages += [
                dict(role="user", content=repo_content),
                dict(
                    role="assistant",
                    content="Ok, I won't try and edit those files without asking first.",
                ),
            ]
        return repo_messages

    def get_readonly_files_messages(self):
        readonly_messages = []

        # Handle non-image files
        read_only_content = self.get_read_only_files_content()
        if read_only_content:
            readonly_messages += [
                dict(
                    role="user", content=self.gpt_prompts.read_only_files_prefix + read_only_content
                ),
                dict(
                    role="assistant",
                    content="Ok, I will use these files as references.",
                ),
            ]

        # Handle image files
        images_message = self.get_images_message(self.abs_read_only_fnames)
        if images_message is not None:
            readonly_messages += [
                images_message,
                dict(role="assistant", content="Ok, I will use these images as references."),
            ]

        if self.read_only_ranges:
            range_blocks = "\n\n".join(item.format() for item in self.read_only_ranges)
            readonly_messages += [
                dict(
                    role="user",
                    content=(
                        "Read-only file range excerpts (reference only; do not edit these "
                        "files unless they are explicitly added to the chat):\n\n"
                        + range_blocks
                    ),
                ),
                dict(
                    role="assistant",
                    content="Ok, I will use these read-only file ranges as references.",
                ),
            ]

        return readonly_messages

    def get_chat_files_messages(self):
        chat_files_messages = []
        if self.abs_fnames:
            files_content = self.gpt_prompts.files_content_prefix
            files_content += self.get_files_content()
            files_reply = self.gpt_prompts.files_content_assistant_reply
        elif self.get_repo_map() and self.gpt_prompts.files_no_full_files_with_repo_map:
            files_content = self.gpt_prompts.files_no_full_files_with_repo_map
            files_reply = self.gpt_prompts.files_no_full_files_with_repo_map_reply
        else:
            files_content = self.gpt_prompts.files_no_full_files
            files_reply = "Ok."

        if files_content:
            chat_files_messages += [
                dict(role="user", content=files_content),
                dict(role="assistant", content=files_reply),
            ]

        images_message = self.get_images_message(self.abs_fnames)
        if images_message is not None:
            chat_files_messages += [
                images_message,
                dict(role="assistant", content="Ok."),
            ]

        return chat_files_messages

    def get_images_message(self, fnames):
        supports_images = self.main_model.info.get("supports_vision")
        supports_pdfs = self.main_model.info.get("supports_pdf_input") or self.main_model.info.get(
            "max_pdf_size_mb"
        )

        # https://github.com/BerriAI/litellm/pull/6928
        supports_pdfs = supports_pdfs or "claude-3-5-sonnet-20241022" in self.main_model.name

        if not (supports_images or supports_pdfs):
            return None

        image_messages = []
        for fname in fnames:
            if not is_image_file(fname):
                continue

            mime_type, _ = mimetypes.guess_type(fname)
            if not mime_type:
                continue

            with open(fname, "rb") as image_file:
                encoded_string = base64.b64encode(image_file.read()).decode("utf-8")
            image_url = f"data:{mime_type};base64,{encoded_string}"
            rel_fname = self.get_rel_fname(fname)

            if mime_type.startswith("image/") and supports_images:
                image_messages += [
                    {"type": "text", "text": f"Image file: {rel_fname}"},
                    {"type": "image_url", "image_url": {"url": image_url, "detail": "high"}},
                ]
            elif mime_type == "application/pdf" and supports_pdfs:
                image_messages += [
                    {"type": "text", "text": f"PDF file: {rel_fname}"},
                    {"type": "image_url", "image_url": image_url},
                ]

        if not image_messages:
            return None

        return {"role": "user", "content": image_messages}

    def run_stream(self, user_message):
        self.io.user_input(user_message)
        self.init_before_message()
        user_message = self.get_oracle_message(user_message)
        if self.oracle_provider is not None and not user_message:
            return
        while True:
            if self.response_hook_pending or self.local_caller_auditor is not None:
                self.reflected_message = None
            self.response_hook_pending = False
            yield from self.send_message(user_message)
            retry_audited_edit = self.local_caller_auditor is not None and self.reflected_message
            if not self.response_hook_pending and not retry_audited_edit:
                break
            if self.num_reflections >= self.max_reflections:
                self.io.tool_warning("Response hook reached the reflection limit, stopping.")
                return
            self.num_reflections += 1
            user_message = self.reflected_message

    def _get_local_caller_finder(self):
        if self.local_caller_finder is not None:
            return self.local_caller_finder
        if self.local_callers_backend == "builtin":
            return None
        from aider.main import create_local_caller_finder

        self.local_caller_finder = create_local_caller_finder(self.local_callers_backend)
        return self.local_caller_finder

    def _get_cymbal_client(self):
        finder = self.local_caller_finder
        if finder is None:
            return None
        cymbal_finder = getattr(finder, "cymbal_finder", None)
        if cymbal_finder is not None:
            return getattr(cymbal_finder, "client", None)
        return getattr(finder, "client", None)

    def _find_local_callers(self, task):
        from dataclasses import replace
        from aider.local_callers import CallerEvidenceReport, find_related_callers

        inchat = self.get_inchat_relative_files()
        addable = self.get_addable_relative_files()
        candidates = list(dict.fromkeys([*addable, *inchat]))
        finder = self._get_local_caller_finder()
        root_path = Path(self.root)

        if finder is None:
            report = CallerEvidenceReport()
            excerpts = tuple(
                find_related_callers(root_path, task, inchat, candidates, report=report)
            )
            result = report.result if report.result is not None else report.to_result(excerpts)
            description = report.describe(excerpts)
            diagnostics = ()
            used_cymbal = False
        else:
            from aider.cymbal_callers import (
                BACKEND_CYMBAL,
                CymbalCallerFinder,
                CymbalEvidenceReport,
                FallbackCallerFinder,
            )

            if isinstance(finder, FallbackCallerFinder):
                report = CymbalEvidenceReport(backend_requested=finder.backend)
                result = finder.lookup(root_path, task, inchat, candidates, report=report)
                excerpts = result.excerpts
                description = report.describe(excerpts)
                diagnostics = result.diagnostics
                used_cymbal = result.source == BACKEND_CYMBAL and not result.fallback_used
            elif isinstance(finder, CymbalCallerFinder):
                report = CymbalEvidenceReport(
                    backend_requested=self.local_callers_backend,
                    backend_used=BACKEND_CYMBAL,
                )
                excerpts = tuple(
                    finder.find_callers(root_path, task, inchat, candidates, report=report)
                )
                result = report.to_result(excerpts)
                description = report.describe(excerpts)
                diagnostics = result.diagnostics
                used_cymbal = True
            else:
                report = CallerEvidenceReport()
                excerpts = tuple(
                    finder.find_callers(root_path, task, inchat, candidates, report=report)
                )
                result = report.result if report.result is not None else report.to_result(excerpts)
                description = report.describe(excerpts)
                diagnostics = ()
                used_cymbal = False

        if (
            excerpts
            and result.status == "INCOMPLETE"
            and not any(getattr(e, "incomplete", False) for e in excerpts)
        ):
            reasons = tuple(
                dict.fromkeys(
                    (*getattr(result, "ambiguity", ()), *getattr(result, "truncation", ()))
                )
            ) or ("incomplete caller evidence",)
            last = excerpts[-1]
            if hasattr(last, "limitations"):
                updated_last = replace(
                    last,
                    limitations=tuple(dict.fromkeys((*last.limitations, *reasons))),
                )
            elif hasattr(last, "incomplete"):
                updated_last = replace(last, incomplete=True)
            else:
                updated_last = last
            excerpts = (*excerpts[:-1], updated_last)

        self._last_caller_result = result
        return excerpts, description, diagnostics, used_cymbal

    def _get_read_range_reader(self):
        if self.read_range_reader is not None:
            return self.read_range_reader
        from aider.main import create_read_range_reader

        self.read_range_reader = create_read_range_reader(
            self.root,
            backend=self.local_callers_backend,
            cymbal_client=self._get_cymbal_client(),
        )
        return self.read_range_reader

    def read_file_range(
        self, path, start_line, end_line, *, max_lines=120, max_bytes=16384, symbol=""
    ):
        reader = self._get_read_range_reader()
        return reader.read_range(
            path,
            start_line,
            end_line,
            max_lines=max_lines,
            max_bytes=max_bytes,
            symbol=symbol,
        )

    def _range_excerpt_to_evidence(self, result):
        from aider.caller_audit import ProvenanceEvidence, normalize_supplementary_evidence
        from aider.read_range import LineRangeExcerpt

        if isinstance(result, LineRangeExcerpt):
            if result.is_empty:
                return None
            src = f"{result.path}:{result.start_line}-{result.end_line}"
            if result.source and result.source != "native":
                src = f"{src} [{result.source}]"
            return ProvenanceEvidence(
                kind="read-range",
                source=src,
                content=result.format(numbered=True),
                truncated=result.truncated,
            )
        items = normalize_supplementary_evidence((result,), default_kind="read-range", max_items=1)
        return items[0] if items else None

    def add_read_only_range(self, result):
        evidence = self._range_excerpt_to_evidence(result)
        if evidence is None:
            return None
        self.read_only_ranges = [
            existing for existing in self.read_only_ranges if existing.source != evidence.source
        ]
        self.read_only_ranges.append(evidence)
        if len(self.read_only_ranges) > 8:
            self.read_only_ranges = self.read_only_ranges[-8:]
        self._sync_local_caller_supplementary_evidence()
        return evidence

    def drop_read_only_ranges(self, pattern):
        if not pattern or not self.read_only_ranges:
            return []

        expanded = os.path.expanduser(pattern)
        norm_pattern = expanded.replace("\\", "/")
        has_glob = any(ch in expanded for ch in "*?[]")

        kept = []
        removed = []
        for item in self.read_only_ranges:
            source = getattr(item, "source", "") or ""
            source_no_tag = re.sub(r"\s+\[[^\]]+\]$", "", source)
            rel_path = _extract_range_rel_path(source)
            norm_rel = rel_path.replace("\\", "/")
            abs_path = self.abs_root_path(rel_path) if rel_path else ""
            norm_abs = abs_path.replace("\\", "/") if abs_path else ""

            matched = False
            if (
                expanded == source
                or norm_pattern == source.replace("\\", "/")
                or expanded == source_no_tag
                or norm_pattern == source_no_tag.replace("\\", "/")
            ):
                matched = True
            elif has_glob and (
                fnmatch.fnmatch(norm_rel, norm_pattern)
                or fnmatch.fnmatch(source.replace("\\", "/"), norm_pattern)
            ):
                matched = True
            elif (
                expanded in rel_path
                or norm_pattern in norm_rel
                or (abs_path and (expanded in abs_path or norm_pattern in norm_abs))
            ):
                matched = True
            elif abs_path:
                for candidate in (os.path.abspath(expanded), self.abs_root_path(expanded)):
                    try:
                        if os.path.samefile(candidate, abs_path):
                            matched = True
                            break
                    except (FileNotFoundError, OSError):
                        continue

            if matched:
                removed.append(item)
            else:
                kept.append(item)

        if removed:
            self.read_only_ranges = kept
            removed_sources = {getattr(item, "source", "") for item in removed}
            if self._turn_supplementary_evidence:
                self._turn_supplementary_evidence = tuple(
                    ev
                    for ev in self._turn_supplementary_evidence
                    if not (
                        getattr(ev, "kind", "") == "read-range"
                        and getattr(ev, "source", "") in removed_sources
                    )
                )
            self._sync_local_caller_supplementary_evidence()
        return removed

    def _collect_auto_call_site_ranges(self, excerpts, *, used_cymbal=False):
        if not self.local_callers_read_range or not excerpts:
            return ()
        from aider.caller_audit import normalize_supplementary_evidence

        reader = self._get_read_range_reader()
        collected = []
        seen = set()
        for excerpt in excerpts[:3]:
            path = getattr(excerpt, "path", "")
            line = getattr(excerpt, "line", 0) or getattr(excerpt, "start_line", 0)
            symbol = getattr(excerpt, "symbol", "")
            if not path or line < 1 or (path, line) in seen:
                continue
            seen.add((path, line))
            try:
                if hasattr(reader, "read_call_site"):
                    rr = reader.read_call_site(
                        path,
                        line,
                        context_lines=5,
                        max_lines=20,
                        max_bytes=4096,
                        symbol=symbol,
                        use_cymbal=used_cymbal,
                    )
                else:
                    rr = reader.read_range(
                        path,
                        max(1, line - 5),
                        line + 5,
                        max_lines=20,
                        max_bytes=4096,
                    )
            except Exception as err:
                self.io.tool_warning(f"Read-range unavailable for {path}:{line}: {err}")
                continue
            ev = self._range_excerpt_to_evidence(rr)
            if ev is not None:
                collected.append(ev)
        if not collected:
            return ()
        return normalize_supplementary_evidence(
            collected,
            default_kind="read-range",
            max_items=3,
            max_item_chars=900,
            max_total_chars=1600,
        )

    def _get_facts_store(self):
        if self.facts_store is not None:
            return self.facts_store
        if not self.facts_enabled:
            return None
        from aider.main import create_project_facts_store

        chat_history_file = (
            self.chat_history_file
            if self.chat_history_file is not None
            else getattr(self.io, "chat_history_file", None)
        )
        store = create_project_facts_store(
            self.facts_db,
            root=self.root,
            enabled=True,
            facts_file=self.facts_file,
            chat_history_file=chat_history_file,
            io=self.io,
        )
        if store.storage_path is not None:
            if store.backend == "sqlite":
                self.facts_db = str(store.storage_path)
            elif store.backend == "jsonl":
                self.facts_file = str(store.storage_path)
        self.facts_store = store
        if not store.active and store.diagnostic:
            self._facts_diagnostic_shown = True
        return self.facts_store

    def _fact_to_evidence(self, fact):
        from aider.caller_audit import ProvenanceEvidence, normalize_supplementary_evidence
        from aider.project_facts import ProjectFact, format_facts_context

        if isinstance(fact, ProjectFact):
            formatted = format_facts_context((fact,), max_chars=600)
            lines = formatted.splitlines()
            body = lines[1][2:] if len(lines) > 1 and lines[1].startswith("- ") else fact.statement
            return ProvenanceEvidence(
                kind="project-fact",
                source=fact.fact_id,
                content=body,
            )
        items = normalize_supplementary_evidence((fact,), default_kind="project-fact", max_items=1)
        return items[0] if items else None

    def record_project_fact(self, raw_args):
        from aider.project_facts import FactCommandResult

        store = self._get_facts_store()
        if store is None:
            return FactCommandResult(
                ok=False,
                message="Project facts are disabled. Start aider with --facts to enable.",
                fact=None,
            )
        root_path = Path(self.root).resolve()
        default_paths = tuple(
            rel for rel in self.get_inchat_relative_files() if (root_path / rel).is_file()
        )
        commit_sha = ""
        if self.repo:
            try:
                commit_sha = self.repo.get_head_commit_sha() or ""
            except Exception:
                commit_sha = ""
        return store.handle_fact_command(
            raw_args,
            default_source_paths=default_paths,
            commit_sha=commit_sha,
        )

    def list_project_facts(self, *, limit=20, include_unverified=False, include_stale=False):
        store = self._get_facts_store()
        if store is None or not store.active or store.repository is None:
            return ()
        store.revalidate(persist=not store.read_only)
        facts = store.repository.list_all(
            worktree_id=store.worktree_id,
            include_unverified=include_unverified,
            include_stale=include_stale,
        )[:limit]
        return tuple(ev for f in facts if (ev := self._fact_to_evidence(f)) is not None)

    def search_project_facts(self, query, *, limit=10):
        store = self._get_facts_store()
        if store is None or not store.active:
            return ()
        facts = store.search(query, top_k=limit)
        return tuple(ev for f in facts if (ev := self._fact_to_evidence(f)) is not None)

    def get_project_fact(self, fact_id):
        store = self._get_facts_store()
        if store is None or not store.active:
            return None
        fact = store.get(fact_id)
        if fact is None:
            return None
        return self._fact_to_evidence(fact)

    def _collect_project_facts_context(self, task):
        if not self.facts_enabled:
            return "", ()
        store = self._get_facts_store()
        if store is None:
            return "", ()
        if not store.active:
            if store.diagnostic and not self._facts_diagnostic_shown:
                self.io.tool_warning(store.diagnostic)
                self._facts_diagnostic_shown = True
            return "", ()
        try:
            context = store.format_prompt_context(
                query=task,
                paths=tuple(self.get_inchat_relative_files()),
                top_k=5,
                max_chars=1600,
            )
        except Exception as err:
            self.io.tool_warning(f"Project facts unavailable: {err}")
            return "", ()
        if not context:
            return "", ()
        from aider.caller_audit import ProvenanceEvidence, normalize_supplementary_evidence

        bullet_lines = [line[2:].strip() for line in context.splitlines() if line.startswith("- ")]
        source_label = f"worktree:{store.worktree_id}"
        raw_items = [
            ProvenanceEvidence(kind="project-fact", source=source_label, content=entry)
            for entry in (bullet_lines or [context])
        ]
        evidence = normalize_supplementary_evidence(
            raw_items,
            default_kind="project-fact",
            max_items=5,
            max_total_chars=1600,
        )
        return context, evidence

    def _collect_read_range_evidence(self):
        if not self.read_only_ranges:
            return ()
        from aider.caller_audit import normalize_supplementary_evidence

        return normalize_supplementary_evidence(
            self.read_only_ranges,
            default_kind="read-range",
            max_items=4,
            max_total_chars=1600,
        )

    def _sync_local_caller_supplementary_evidence(self):
        combined = tuple(self._turn_supplementary_evidence) + self._collect_read_range_evidence()
        if getattr(self, "local_caller_contract_hook", None) is not None:
            self.local_caller_contract_hook.set_supplementary_evidence(combined)
        if getattr(self, "local_caller_auditor", None) is not None:
            self.local_caller_auditor.set_supplementary_evidence(combined)
        return combined

    def _reset_local_caller_state(
        self,
        excerpts,
        task="",
        supplementary_evidence=(),
        *,
        search_error=False,
        caller_evidence_status=None,
    ):
        from aider.caller_audit import normalize_supplementary_evidence

        self._local_caller_excerpts = tuple(excerpts or ())
        self._local_caller_search_error = search_error
        self._local_caller_evidence_status = caller_evidence_status
        self._local_caller_task = task or ""
        self._turn_supplementary_evidence = normalize_supplementary_evidence(
            supplementary_evidence
        )
        self.local_caller_contract_hook.begin_turn(
            self._local_caller_excerpts,
            supplementary_evidence=self._turn_supplementary_evidence,
            search_error=search_error,
            caller_evidence_status=caller_evidence_status,
        )
        if self.local_caller_auditor is not None:
            self.local_caller_auditor.begin_turn(
                self._local_caller_excerpts,
                supplementary_evidence=self._turn_supplementary_evidence,
                search_error=search_error,
                caller_evidence_status=caller_evidence_status,
            )

    def handoff_local_caller_turn_state(self, target_coder) -> str:
        if not isinstance(target_coder, Coder):
            return ""

        excerpts = tuple(self._local_caller_excerpts or ())
        task = self._local_caller_task or ""
        supplementary = tuple(self._turn_supplementary_evidence or ())
        facts_context = self._turn_facts_context or ""
        auto_ranges = tuple(self._turn_auto_ranges or ())

        target_coder._last_caller_result = self._last_caller_result
        target_coder._turn_facts_context = facts_context
        target_coder._turn_auto_ranges = auto_ranges
        target_coder._reset_local_caller_state(
            excerpts,
            task=task,
            supplementary_evidence=supplementary,
            search_error=self._local_caller_search_error,
            caller_evidence_status=self._local_caller_evidence_status,
        )
        target_coder._preserve_local_caller_state = True

        appendix = ""
        if facts_context:
            appendix += (
                "\n\n"
                f"{facts_context}\n"
                "(Supplementary read-only context; "
                "does not replace source code or caller verification.)"
            )
        if target_coder.local_callers and excerpts:
            from aider.local_callers import format_caller_context

            caller_mode = (
                target_coder.local_callers_mode if target_coder.allows_edits else "passive"
            )
            formatted = format_caller_context(
                excerpts,
                hint=target_coder.local_callers_hint,
                mode=caller_mode,
            )
            if formatted:
                appendix += f"\n\n{formatted}"
        if auto_ranges:
            range_blocks = "\n\n".join(item.format() for item in auto_ranges)
            appendix += (
                "\n\nRead-only call-site range excerpts "
                "(supplementary context; do not edit unless added to chat):\n"
                f"{range_blocks}"
            )
        return appendix

    def _complete_caller_audit(self, messages):
        litellm_ex = LiteLLMExceptions()
        response = None
        max_attempts = 3
        retry_delay = 0.5
        try:
            for attempt in range(max_attempts):
                try:
                    _, response = self.main_model.send_completion(
                        messages=messages, functions=None, stream=False
                    )
                    break
                except litellm_ex.exceptions_tuple() as err:
                    ex_info = litellm_ex.get_ex_info(err)
                    if not ex_info.retry or attempt + 1 >= max_attempts:
                        raise
                    self.io.tool_warning(
                        f"Local caller audit transient error ({err}); "
                        f"retrying in {retry_delay:.1f}s..."
                    )
                    time.sleep(retry_delay)
                    retry_delay = min(retry_delay * 2, 20.0)
        finally:
            if os.getenv("AIDER_TRIAL_USAGE"):
                usage = getattr(response, "usage", None)
                total = getattr(usage, "total_tokens", None)
                self.io.tool_output(
                    f"Trial usage: audit prompt={getattr(usage, 'prompt_tokens', None)}"
                    f" completion={getattr(usage, 'completion_tokens', None)} total={total}"
                )
        if not response or not response.choices:
            return None
        raw = response.choices[0].message.content
        return remove_reasoning_content(raw or "", self.main_model.reasoning_tag)

    def _caller_audit_paths(self, edits):
        return {
            self.get_rel_fname(self.abs_root_path(edit[0])) for edit in edits if edit[0] is not None
        }

    def _audit_file_text(self, path):
        file = Path(self.abs_root_path(path)).resolve()
        if not file.is_relative_to(Path(self.root).resolve()):
            raise OSError(f"Caller audit path outside repository: {path}")
        if not file.exists():
            return ""
        with file.open(encoding=self.io.encoding, newline="") as source:
            return source.read()

    def _get_local_caller_audit_diff(self):
        chunks = []
        for path, original in sorted(self._audit_originals.items()):
            updated = self._audit_file_text(path)
            lines = difflib.unified_diff(
                original.splitlines(keepends=True),
                updated.splitlines(keepends=True),
                fromfile=f"a/{path}",
                tofile=f"b/{path}",
            )
            for line in lines:
                chunks.append(
                    line if line.endswith("\n") else line + "\n\\ No newline at end of file\n"
                )
        return "".join(chunks)

    def get_oracle_message(self, message):
        self._turn_facts_context = ""
        self._turn_auto_ranges = ()
        if not message:
            if self.local_callers:
                self._reset_local_caller_state(())
            return message
        task = message
        self._grace_task = task
        if self._grace_activation_adapter is not None:
            self._grace_activation_adapter.reset_turn()
        if (
            self.grace_provider is not None
            and getattr(self.grace_provider, "config", None) is not None
            and self.grace_provider.config.enabled
            and callable(getattr(type(self.grace_provider), "begin_turn", None))
        ):
            self.grace_provider.begin_turn()
        elif (
            self.grace_provider is not None
            and getattr(self.grace_provider, "config", None) is not None
            and self.grace_provider.config.enabled
            and self.grace_provider.config.mode == "event"
            and callable(getattr(type(self.grace_provider), "clear_turn_context", None))
        ):
            self.grace_provider.clear_turn_context()
        if self.oracle_provider is not None:
            from aider.oracle import add_oracle_context

            message = add_oracle_context(
                message, self.oracle_provider, self.main_model.token_count, self.io
            )
            if message is None:
                if self.local_callers:
                    self._reset_local_caller_state(())
                self.partial_response_content = None
                return None
        if (
            self.grace_provider is not None
            and getattr(self.grace_provider, "config", None) is not None
            and self.grace_provider.config.enabled
            and self.grace_provider.config.mode == "early"
        ):
            from aider.grace import GraceError

            grace_root = self.repo.root if self.repo is not None else self.root
            rel_paths = tuple(self.get_rel_fname(f) for f in sorted(self.abs_fnames))
            try:
                receipt = self.grace_provider.prepare_turn(
                    task,
                    repo_root=grace_root,
                    paths=rel_paths,
                    event_type="initial_turn",
                    delivery_position="readonly_files",
                )
            except GraceError as err:
                if self.grace_provider.config.fail_open:
                    self.io.tool_warning(f"{err} Continuing without GRACE memory.")
                else:
                    self.io.tool_error(str(err))
                    if self.local_callers:
                        self._reset_local_caller_state(())
                    self.partial_response_content = None
                    return None
            else:
                if receipt.delivered:
                    self.io.tool_output(
                        f"GRACE: attached {len(receipt.admitted_ids)} governed memory record(s) "
                        f"({receipt.governed_chars} chars)."
                    )
                elif receipt.error:
                    self.io.tool_warning(
                        f"GRACE: {receipt.error}; continuing without GRACE memory."
                    )
        facts_context, fact_evidence = self._collect_project_facts_context(task)
        self._turn_facts_context = facts_context
        if facts_context:
            message += (
                "\n\n"
                f"{facts_context}\n"
                "(Supplementary read-only context; "
                "does not replace source code or caller verification.)"
            )
            self.io.tool_output(
                f"Project facts: attached {len(fact_evidence)} read-only fact(s)"
            )
        manual_ranges = self._collect_read_range_evidence()
        supplementary = fact_evidence + manual_ranges

        if self.local_callers and self.repo:
            from aider.local_callers import format_caller_context

            excerpts = ()
            used_cymbal = False
            search_error = False
            try:
                excerpts, description, diagnostics, used_cymbal = self._find_local_callers(task)
            except Exception as err:
                from aider.cymbal_callers import CymbalError

                if not isinstance(err, CymbalError):
                    raise
                self.io.tool_error(f"Local callers ({self.local_callers_backend}) failed: {err}")
                self._last_caller_result = None
                description = f"SEARCH_ERROR ({err})"
                diagnostics = ()
                search_error = True

            for diag in diagnostics:
                self.io.tool_warning(f"Local callers diagnostic: {diag}")

            auto_ranges = self._collect_auto_call_site_ranges(
                excerpts, used_cymbal=used_cymbal
            )
            self._turn_auto_ranges = tuple(auto_ranges)
            supplementary = supplementary + auto_ranges
            evidence_status = (
                getattr(self._last_caller_result, "status", None) if not search_error else None
            )
            self._reset_local_caller_state(
                excerpts,
                task=task,
                supplementary_evidence=supplementary,
                search_error=search_error,
                caller_evidence_status=evidence_status,
            )
            self.io.tool_output("Local caller evidence: " + description)
            if excerpts:
                caller_mode = self.local_callers_mode if self.allows_edits else "passive"
                formatted = format_caller_context(
                    excerpts,
                    hint=self.local_callers_hint,
                    mode=caller_mode,
                )
                if formatted:
                    message += f"\n\n{formatted}"
            if auto_ranges:
                range_blocks = "\n\n".join(item.format() for item in auto_ranges)
                message += (
                    "\n\nRead-only call-site range excerpts "
                    "(supplementary context; do not edit unless added to chat):\n"
                    f"{range_blocks}"
                )
                self.io.tool_output(
                    f"Read-range: attached {len(auto_ranges)} call-site range(s)"
                )
        elif self.local_callers:
            self.io.tool_output("Local caller evidence: NO_EVIDENCE (no repository)")
            self._reset_local_caller_state(
                (),
                task=task,
                supplementary_evidence=supplementary,
            )
        return message

    def init_before_message(self):
        self.response_hook_pending = False
        self.aider_edited_files = set()
        self.dry_run_edited = False
        self._unreviewed_paths.update(self._audit_originals)
        self._audit_originals.clear()
        self._last_audited_diff = None
        self.reflected_message = None
        self.num_reflections = 0
        self.lint_outcome = None
        self.test_outcome = None
        self._tested_ordinary_edits = None
        self.shell_commands = []
        self.message_cost = 0
        if self._preserve_local_caller_state:
            self._preserve_local_caller_state = False
        elif self.local_callers:
            self._reset_local_caller_state(())

        if self.repo:
            self.commit_before_message.append(self.repo.get_head_commit_sha())

    def handle_response_hooks(self, content):
        for hook in self.response_hooks:
            result = hook(content, token_count=self.main_model.token_count, io=self.io)
            if result is None:
                continue
            if not isinstance(result, ResponseHookResult):
                raise TypeError("Response hooks must return None or ResponseHookResult.")
            self.partial_response_content = None
            self.partial_response_function_call = None
            self.reflected_message = result.continuation
            self.response_hook_pending = result.continuation is not None
            return True
        return False

    def handle_edit_hooks(self, edits, shell_commands_before):
        """Offer the parsed edits to hooks before anything is written or committed.

        Returns True if a hook vetoed them. Vetoed edits and the shell commands from the
        same response are dropped and nothing has been written, committed or run.
        """
        paths = []
        for edit in edits:
            if edit[0] is None:
                continue
            path = os.path.normpath(str(edit[0]))
            if os.path.isabs(path):
                try:
                    path = os.path.relpath(path, self.root)
                except ValueError:
                    pass
            path = path.replace(os.sep, "/")
            if path not in paths:
                paths.append(path)
        shell_commands = tuple(self.shell_commands[len(shell_commands_before) :])
        if not paths and not shell_commands:
            hooks = [
                h
                for h in self.edit_hooks
                if getattr(h, "call_on_empty", False) is True
                or getattr(getattr(h, "__self__", None), "call_on_empty", False) is True
            ]
            if not hooks:
                return False
        else:
            hooks = self.edit_hooks

        proposal = EditProposal(tuple(paths), shell_commands)
        for hook in hooks:
            result = hook(proposal, io=self.io)
            if result is None:
                continue
            if not isinstance(result, ResponseHookResult):
                raise TypeError("Edit hooks must return None or ResponseHookResult.")
            self.shell_commands = list(shell_commands_before)
            self.reflected_message = result.continuation
            self.io.tool_warning("Edits rejected by a workflow hook; nothing was applied.")
            return True
        return False

    def handle_test_result_hooks(self, observation):
        """Notify hooks of a test run; the first continuation is kept for the caller."""
        self.test_hook_continuation = None
        for hook in self.test_result_hooks:
            result = hook(observation, io=self.io)
            if result is None:
                continue
            if not isinstance(result, ResponseHookResult):
                raise TypeError("Test result hooks must return None or ResponseHookResult.")
            if result.continuation is not None:
                self.test_hook_continuation = result.continuation
                break

    def run(self, with_message=None, preproc=True):
        try:
            if with_message:
                self.io.user_input(with_message)
                self.run_one(with_message, preproc)
                return self.partial_response_content
            while True:
                try:
                    if not self.io.placeholder:
                        self.copy_context()
                    user_message = self.get_input()
                    self.run_one(user_message, preproc)
                    self.show_undo_hint()
                except KeyboardInterrupt:
                    self.keyboard_interrupt()
        except EOFError:
            return

    def copy_context(self):
        if self.auto_copy_context:
            self.commands.cmd_copy_context()

    def get_input(self):
        inchat_files = self.get_inchat_relative_files()
        read_only_files = [self.get_rel_fname(fname) for fname in self.abs_read_only_fnames]
        all_files = sorted(set(inchat_files + read_only_files))
        edit_format = "" if self.edit_format == self.main_model.edit_format else self.edit_format
        return self.io.get_input(
            self.root,
            all_files,
            self.get_addable_relative_files(),
            self.commands,
            self.abs_read_only_fnames,
            edit_format=edit_format,
        )

    def preproc_user_input(self, inp):
        if not inp:
            return

        if self.commands.is_command(inp):
            return self.commands.run(inp)

        self.check_for_file_mentions(inp)
        inp = self.check_for_urls(inp)

        return inp

    def run_one(self, user_message, preproc):
        self.init_before_message()

        if preproc:
            message = self.preproc_user_input(user_message)
        else:
            message = user_message

        # Enrich only after command/URL/file preprocessing. Retrieved data must
        # never enter command dispatch, and reflections reuse the existing evidence.
        if preproc:
            message = self.get_oracle_message(message)

        while message:
            self.reflected_message = None
            list(self.send_message(message))

            if not self.reflected_message:
                break

            if self.num_reflections >= self.max_reflections:
                self.io.tool_warning(f"Only {self.max_reflections} reflections allowed, stopping.")
                return

            self.num_reflections += 1
            message = self.reflected_message

    def check_and_open_urls(self, exc, friendly_msg=None):
        """Check exception for URLs, offer to open in a browser, with user-friendly error msgs."""
        text = str(exc)

        if friendly_msg:
            self.io.tool_warning(text)
            self.io.tool_error(f"{friendly_msg}")
        else:
            self.io.tool_error(text)

        # Exclude double quotes from the matched URL characters
        url_pattern = re.compile(r'(https?://[^\s/$.?#].[^\s"]*)')
        urls = list(set(url_pattern.findall(text)))  # Use set to remove duplicates
        for url in urls:
            url = url.rstrip(".',\"}")  # Added } to the characters to strip
            self.io.offer_url(url)
        return urls

    def check_for_urls(self, inp: str) -> List[str]:
        """Check input for URLs and offer to add them to the chat."""
        if not self.detect_urls:
            return inp

        # Exclude double quotes from the matched URL characters
        url_pattern = re.compile(r'(https?://[^\s/$.?#].[^\s"]*[^\s,.])')
        urls = list(set(url_pattern.findall(inp)))  # Use set to remove duplicates
        group = ConfirmGroup(urls)
        for url in urls:
            if url not in self.rejected_urls:
                url = url.rstrip(".',\"")
                if self.io.confirm_ask(
                    "Add URL to the chat?", subject=url, group=group, allow_never=True
                ):
                    inp += "\n\n"
                    inp += self.commands.cmd_web(url, return_content=True)
                else:
                    self.rejected_urls.add(url)

        return inp

    def keyboard_interrupt(self):
        # Ensure cursor is visible on exit
        Console().show_cursor(True)

        now = time.time()

        thresh = 2  # seconds
        if self.last_keyboard_interrupt and now - self.last_keyboard_interrupt < thresh:
            self.io.tool_warning("\n\n^C KeyboardInterrupt")
            self.event("exit", reason="Control-C")
            sys.exit()

        self.io.tool_warning("\n\n^C again to exit")

        self.last_keyboard_interrupt = now

    def summarize_start(self):
        if not self.summarizer.too_big(self.done_messages):
            return

        self.summarize_end()

        if self.verbose:
            self.io.tool_output("Starting to summarize chat history.")

        self.summarizer_thread = threading.Thread(target=self.summarize_worker)
        self.summarizer_thread.start()

    def summarize_worker(self):
        self.summarizing_messages = list(self.done_messages)
        try:
            self.summarized_done_messages = self.summarizer.summarize(self.summarizing_messages)
        except ValueError as err:
            self.io.tool_warning(err.args[0])

        if self.verbose:
            self.io.tool_output("Finished summarizing chat history.")

    def summarize_end(self):
        if self.summarizer_thread is None:
            return

        self.summarizer_thread.join()
        self.summarizer_thread = None

        if self.summarizing_messages == self.done_messages:
            self.done_messages = self.summarized_done_messages
        self.summarizing_messages = None
        self.summarized_done_messages = []

    def move_back_cur_messages(self, message):
        self.done_messages += self.cur_messages
        self.summarize_start()

        # TODO check for impact on image messages
        if message:
            self.done_messages += [
                dict(role="user", content=message),
                dict(role="assistant", content="Ok."),
            ]
        self.cur_messages = []

    def normalize_language(self, lang_code):
        """
        Convert a locale code such as ``en_US`` or ``fr`` into a readable
        language name (e.g. ``English`` or ``French``).  If Babel is
        available it is used for reliable conversion; otherwise a small
        built-in fallback map handles common languages.
        """
        if not lang_code:
            return None

        if lang_code.upper() in ("C", "POSIX"):
            return None

        # Probably already a language name
        if (
            len(lang_code) > 3
            and "_" not in lang_code
            and "-" not in lang_code
            and lang_code[0].isupper()
        ):
            return lang_code

        # Preferred: Babel
        if Locale is not None:
            try:
                loc = Locale.parse(lang_code.replace("-", "_"))
                return loc.get_display_name("en").capitalize()
            except Exception:
                pass  # Fall back to manual mapping

        # Simple fallback for common languages
        fallback = {
            "en": "English",
            "fr": "French",
            "es": "Spanish",
            "de": "German",
            "it": "Italian",
            "pt": "Portuguese",
            "zh": "Chinese",
            "ja": "Japanese",
            "ko": "Korean",
            "ru": "Russian",
        }
        primary_lang_code = lang_code.replace("-", "_").split("_")[0].lower()
        return fallback.get(primary_lang_code, lang_code)

    def get_user_language(self):
        """
        Detect the user's language preference and return a human-readable
        language name such as ``English``. Detection order:

        1. ``self.chat_language`` if explicitly set
        2. ``locale.getlocale()``
        3. ``LANG`` / ``LANGUAGE`` / ``LC_ALL`` / ``LC_MESSAGES`` environment variables
        """

        # Explicit override
        if self.chat_language:
            return self.normalize_language(self.chat_language)

        # System locale
        try:
            lang = locale.getlocale()[0]
            if lang:
                lang = self.normalize_language(lang)
            if lang:
                return lang
        except Exception:
            pass

        # Environment variables
        for env_var in ("LANG", "LANGUAGE", "LC_ALL", "LC_MESSAGES"):
            lang = os.environ.get(env_var)
            if lang:
                lang = lang.split(".")[0]  # Strip encoding if present
                return self.normalize_language(lang)

        return None

    def get_platform_info(self):
        platform_text = ""
        try:
            platform_text = f"- Platform: {platform.platform()}\n"
        except KeyError:
            # Skip platform info if it can't be retrieved
            platform_text = "- Platform information unavailable\n"

        shell_var = "COMSPEC" if os.name == "nt" else "SHELL"
        shell_val = os.getenv(shell_var)
        platform_text += f"- Shell: {shell_var}={shell_val}\n"

        user_lang = self.get_user_language()
        if user_lang:
            platform_text += f"- Language: {user_lang}\n"

        dt = datetime.now().astimezone().strftime("%Y-%m-%d")
        platform_text += f"- Current date: {dt}\n"

        if self.repo:
            platform_text += "- The user is operating inside a git repository\n"

        if self.lint_cmds:
            if self.auto_lint:
                platform_text += (
                    "- The user's pre-commit runs these lint commands, don't suggest running"
                    " them:\n"
                )
            else:
                platform_text += "- The user prefers these lint commands:\n"
            for lang, cmd in self.lint_cmds.items():
                if lang is None:
                    platform_text += f"  - {cmd}\n"
                else:
                    platform_text += f"  - {lang}: {cmd}\n"

        if self.test_cmd:
            if self.auto_test:
                platform_text += (
                    "- The user's pre-commit runs this test command, don't suggest running them: "
                )
            else:
                platform_text += "- The user prefers this test command: "
            platform_text += self.test_cmd + "\n"

        return platform_text

    def fmt_system_prompt(self, prompt):
        final_reminders = []
        if self.main_model.lazy:
            final_reminders.append(self.gpt_prompts.lazy_prompt)
        if self.main_model.overeager:
            final_reminders.append(self.gpt_prompts.overeager_prompt)

        user_lang = self.get_user_language()
        if user_lang:
            final_reminders.append(f"Reply in {user_lang}.\n")

        platform_text = self.get_platform_info()

        if self.suggest_shell_commands:
            shell_cmd_prompt = self.gpt_prompts.shell_cmd_prompt.format(platform=platform_text)
            shell_cmd_reminder = self.gpt_prompts.shell_cmd_reminder.format(platform=platform_text)
            rename_with_shell = self.gpt_prompts.rename_with_shell
        else:
            shell_cmd_prompt = self.gpt_prompts.no_shell_cmd_prompt.format(platform=platform_text)
            shell_cmd_reminder = self.gpt_prompts.no_shell_cmd_reminder.format(
                platform=platform_text
            )
            rename_with_shell = ""

        if user_lang:  # user_lang is the result of self.get_user_language()
            language = user_lang
        else:
            language = "the same language they are using"  # Default if no specific lang detected

        if self.fence[0] == "`" * 4:
            quad_backtick_reminder = (
                "\nIMPORTANT: Use *quadruple* backticks ```` as fences, not triple backticks!\n"
            )
        else:
            quad_backtick_reminder = ""

        final_reminders = "\n\n".join(final_reminders)

        prompt = prompt.format(
            fence=self.fence,
            quad_backtick_reminder=quad_backtick_reminder,
            final_reminders=final_reminders,
            platform=platform_text,
            shell_cmd_prompt=shell_cmd_prompt,
            rename_with_shell=rename_with_shell,
            shell_cmd_reminder=shell_cmd_reminder,
            go_ahead_tip=self.gpt_prompts.go_ahead_tip,
            language=language,
        )

        return prompt

    def format_chat_chunks(self):
        self.choose_fence()
        main_sys = self.fmt_system_prompt(self.gpt_prompts.main_system)
        if self.main_model.system_prompt_prefix:
            main_sys = self.main_model.system_prompt_prefix + "\n" + main_sys

        system_reminder = (
            self.fmt_system_prompt(self.gpt_prompts.system_reminder)
            if self.gpt_prompts.system_reminder
            else ""
        )
        for hook in self.response_hooks:
            if not callable(getattr(type(hook), "prompt_reminder", None)):
                continue
            override = hook.prompt_reminder()
            if override is None:
                continue
            if not isinstance(override, str) or not override.strip():
                raise TypeError("Hook prompt reminders must be nonempty text or None.")
            system_reminder = override
            break

        example_messages = []
        if self.main_model.examples_as_sys_msg:
            if self.gpt_prompts.example_messages:
                main_sys += "\n# Example conversations:\n\n"
            for msg in self.gpt_prompts.example_messages:
                role = msg["role"]
                content = self.fmt_system_prompt(msg["content"])
                main_sys += f"## {role.upper()}: {content}\n\n"
            main_sys = main_sys.strip()
        else:
            for msg in self.gpt_prompts.example_messages:
                example_messages.append(
                    dict(
                        role=msg["role"],
                        content=self.fmt_system_prompt(msg["content"]),
                    )
                )
            if self.gpt_prompts.example_messages:
                example_messages += [
                    dict(
                        role="user",
                        content=(
                            "I switched to a new code base. Please don't consider the above files"
                            " or try to edit them any longer."
                        ),
                    ),
                    dict(role="assistant", content="Ok."),
                ]

        if system_reminder:
            main_sys += "\n" + system_reminder

        provider = self.oracle_provider
        if provider is not None and callable(getattr(type(provider), "system_prompt", None)):
            oracle_system = provider.system_prompt()
            if oracle_system:
                main_sys += "\n\n" + oracle_system

        chunks = ChatChunks()

        if self.main_model.use_system_prompt:
            chunks.system = [
                dict(role="system", content=main_sys),
            ]
        else:
            chunks.system = [
                dict(role="user", content=main_sys),
                dict(role="assistant", content="Ok."),
            ]

        chunks.examples = example_messages

        self.summarize_end()
        chunks.done = self.done_messages

        chunks.repo = self.get_repo_messages()
        base_readonly_files = self.get_readonly_files_messages()
        chunks.readonly_files = list(base_readonly_files)
        oracle_msgs = []
        provider = self.oracle_provider
        if provider is not None and callable(getattr(type(provider), "context_messages", None)):
            oracle_msgs = list(provider.context_messages())
        grace_msgs = []
        grace_provider = self.grace_provider
        if grace_provider is not None and callable(
            getattr(type(grace_provider), "context_messages", None)
        ):
            grace_msgs = list(grace_provider.context_messages())
        if oracle_msgs or grace_msgs:
            chunks.readonly_files = oracle_msgs + grace_msgs + base_readonly_files
        chunks.chat_files = self.get_chat_files_messages()
        chunks.cur = list(self.cur_messages)

        if (
            grace_provider is not None
            and getattr(grace_provider, "config", None) is not None
            and grace_provider.config.enabled
        ):
            import math
            from aider.grace import (
                ContextBudgetLedger,
                GRACE_ACKNOWLEDGEMENT,
                apply_combined_context_budget,
            )

            token_count_mode = "runtime_counter"

            def _measure_tokens(obj):
                nonlocal token_count_mode
                if not obj:
                    return 0
                try:
                    val = self.main_model.token_count(obj)
                except Exception:
                    val = None
                if isinstance(val, int) and val > 0:
                    return val
                token_count_mode = "char_estimate"
                if isinstance(obj, str):
                    chars = len(obj)
                elif isinstance(obj, list):
                    chars = sum(len(str(m.get("content", ""))) for m in obj if isinstance(m, dict))
                else:
                    chars = len(str(obj))
                # Conservative upper-bound estimate when runtime token counter is unavailable.
                return math.ceil(chars / 3) if chars > 0 else 0

            def _is_test_output_msg(msg):
                if not isinstance(msg, dict):
                    return False
                text = str(msg.get("content", ""))
                return (
                    "I ran this command:" in text
                    or "characters omitted; full output was shown in the terminal" in text
                )

            def _measure_sections(cur_oracle_msgs, cur_grace_msgs, cur_grace_records, cur_repo, cur_done, cur_cur):
                g_facts_text = "".join(
                    r.content for r in cur_grace_records if r.record_type == "fact"
                )
                g_ep_text = "".join(
                    r.content for r in cur_grace_records if r.record_type == "episode"
                )
                g_total_tok = _measure_tokens(cur_grace_msgs)
                g_facts_tok = _measure_tokens(g_facts_text) if g_facts_text else 0
                g_ep_tok = _measure_tokens(g_ep_text) if g_ep_text else 0
                g_wrapper_tok = max(0, g_total_tok - g_facts_tok - g_ep_tok) if cur_grace_msgs else 0

                callers_text = "\n".join(
                    getattr(ex, "text", str(ex)) for ex in (self._local_caller_excerpts or ())
                )
                local_callers_tok = _measure_tokens(callers_text) if callers_text else 0
                legacy_facts_tok = (
                    _measure_tokens(self._turn_facts_context) if self._turn_facts_context else 0
                )

                test_msgs = [m for m in cur_done + cur_cur if _is_test_output_msg(m)]
                non_test_done = [m for m in cur_done if not _is_test_output_msg(m)]
                non_test_cur = [m for m in cur_cur if not _is_test_output_msg(m)]
                test_output_tok = _measure_tokens(test_msgs)
                history_tok = _measure_tokens(non_test_done) + _measure_tokens(non_test_cur)
                # Avoid double-counting embedded caller/facts snippets that live inside cur_cur.
                history_tok = max(0, history_tok - local_callers_tok - legacy_facts_tok)

                return {
                    "system_prompts": _measure_tokens(chunks.system),
                    "repo_map": _measure_tokens(cur_repo),
                    "chat_files": _measure_tokens(chunks.chat_files),
                    "readonly_files": _measure_tokens(base_readonly_files),
                    "examples": _measure_tokens(chunks.examples),
                    "reminder": 0,
                    "local_callers": local_callers_tok,
                    "legacy_facts": legacy_facts_tok,
                    "oracle_context": _measure_tokens(cur_oracle_msgs),
                    "grace_facts": g_facts_tok,
                    "grace_episodes": g_ep_tok,
                    "grace_wrapper": g_wrapper_tok,
                    "test_output": test_output_tok,
                    "conversation_history": history_tok,
                }

            oracle_cfg = getattr(provider, "config", None) if provider is not None else None
            oracle_mandatory = bool(
                oracle_msgs
                and oracle_cfg is not None
                and getattr(oracle_cfg, "enabled", False)
                and (
                    getattr(oracle_cfg, "require_search", False)
                    or not getattr(oracle_cfg, "fail_open", False)
                )
            )

            max_input = int(self.main_model.info.get("max_input_tokens") or 0)
            grace_records = tuple(getattr(grace_provider, "active_records", ()))
            active_oracle_msgs = list(oracle_msgs)
            active_grace_msgs = list(grace_msgs)
            active_repo = list(chunks.repo)
            active_done = list(chunks.done)
            active_cur = list(chunks.cur)

            ledger_sections = _measure_sections(
                active_oracle_msgs,
                active_grace_msgs,
                grace_records,
                active_repo,
                active_done,
                active_cur,
            )
            shed_blocks: list[str] = []
            removed_grace_ids: tuple[str, ...] = ()

            if max_input > 0 and sum(ledger_sections.values()) > max_input:
                kept_records, planned_shed = apply_combined_context_budget(
                    ledger_sections,
                    budget_limit_tokens=max_input,
                    grace_records=grace_records,
                    oracle_present=bool(active_oracle_msgs),
                    oracle_mandatory=oracle_mandatory,
                )
                if kept_records != grace_records:
                    kept_id_set = {r.id for r in kept_records}
                    removed_grace_ids = tuple(
                        r.id for r in grace_records if r.id not in kept_id_set
                    )
                    if callable(getattr(type(grace_provider), "apply_budget_shedding", None)):
                        grace_provider.apply_budget_shedding(kept_records)
                    active_grace_msgs = (
                        [
                            {"role": "user", "content": grace_provider.active_context},
                            {"role": "assistant", "content": GRACE_ACKNOWLEDGEMENT},
                        ]
                        if getattr(grace_provider, "active_context", "")
                        else []
                    )
                    grace_records = kept_records
                    for tag in planned_shed:
                        if tag.startswith("grace"):
                            shed_blocks.append(tag)

                # Recompute after GRACE shedding and apply remaining shedding to actual outgoing chunks.
                ledger_sections = _measure_sections(
                    active_oracle_msgs,
                    active_grace_msgs,
                    grace_records,
                    active_repo,
                    active_done,
                    active_cur,
                )
                if sum(ledger_sections.values()) > max_input and active_oracle_msgs and not oracle_mandatory:
                    active_oracle_msgs = []
                    shed_blocks.append("oracle_context")
                    if provider is not None and callable(
                        getattr(type(provider), "apply_budget_shedding", None)
                    ):
                        provider.apply_budget_shedding()
                    ledger_sections = _measure_sections(
                        active_oracle_msgs,
                        active_grace_msgs,
                        grace_records,
                        active_repo,
                        active_done,
                        active_cur,
                    )
                if sum(ledger_sections.values()) > max_input and active_repo:
                    active_repo = []
                    shed_blocks.append("repo_map")
                    ledger_sections = _measure_sections(
                        active_oracle_msgs,
                        active_grace_msgs,
                        grace_records,
                        active_repo,
                        active_done,
                        active_cur,
                    )
                if sum(ledger_sections.values()) > max_input and active_done:
                    # Trim oldest non-test history turns first; preserve current task and decisive failure evidence.
                    trimmed_done = []
                    dropped_any = False
                    for msg in active_done:
                        if not _is_test_output_msg(msg):
                            dropped_any = True
                            continue
                        trimmed_done.append(msg)
                    if dropped_any:
                        active_done = trimmed_done
                        shed_blocks.append("conversation_history")
                        ledger_sections = _measure_sections(
                            active_oracle_msgs,
                            active_grace_msgs,
                            grace_records,
                            active_repo,
                            active_done,
                            active_cur,
                        )

                chunks.readonly_files = active_oracle_msgs + active_grace_msgs + base_readonly_files
                chunks.repo = active_repo
                chunks.done = active_done
                chunks.cur = active_cur

            post_shed_total = sum(ledger_sections.values())
            budget_exceeded_by_mandatory = bool(max_input > 0 and post_shed_total > max_input)
            self.last_context_budget_ledger = ContextBudgetLedger(
                system_prompts=ledger_sections["system_prompts"],
                repo_map=ledger_sections["repo_map"],
                chat_files=ledger_sections["chat_files"],
                readonly_files=ledger_sections["readonly_files"],
                examples=ledger_sections["examples"],
                reminder=ledger_sections["reminder"],
                local_callers=ledger_sections["local_callers"],
                legacy_facts=ledger_sections["legacy_facts"],
                oracle_context=ledger_sections["oracle_context"],
                grace_facts=ledger_sections["grace_facts"],
                grace_episodes=ledger_sections["grace_episodes"],
                grace_wrapper=ledger_sections["grace_wrapper"],
                test_output=ledger_sections["test_output"],
                conversation_history=ledger_sections["conversation_history"],
                total_tokens=post_shed_total,
                final_outbound_tokens=post_shed_total,
                budget_limit_tokens=max_input,
                shed_blocks=tuple(shed_blocks),
                removed_grace_ids=removed_grace_ids,
                token_count_mode=token_count_mode,
                budget_exceeded_by_mandatory=budget_exceeded_by_mandatory,
            )

        if system_reminder:
            reminder_message = [dict(role="system", content=system_reminder)]
        else:
            reminder_message = []

        chunks.reminder = []

        # TODO review impact of token count on image messages
        messages_tokens = self.main_model.token_count(chunks.all_messages())
        reminder_tokens = self.main_model.token_count(reminder_message)
        cur_tokens = self.main_model.token_count(chunks.cur)

        if None not in (messages_tokens, reminder_tokens, cur_tokens):
            total_tokens = messages_tokens + reminder_tokens + cur_tokens
        else:
            # add the reminder anyway
            total_tokens = 0

        if chunks.cur:
            final = chunks.cur[-1]
        else:
            final = None

        max_input_tokens = self.main_model.info.get("max_input_tokens") or 0
        # Add the reminder prompt if we still have room to include it.
        if not max_input_tokens or total_tokens < max_input_tokens and system_reminder:
            if self.main_model.reminder == "sys":
                chunks.reminder = reminder_message
            elif self.main_model.reminder == "user" and final and final["role"] == "user":
                # stuff it into the user message
                new_content = final["content"] + "\n\n" + system_reminder
                chunks.cur[-1] = dict(role=final["role"], content=new_content)

        return chunks

    def format_messages(self):
        chunks = self.format_chat_chunks()
        if self.add_cache_headers:
            chunks.add_cache_control_headers()

        if (
            self.grace_provider is not None
            and getattr(self.grace_provider, "config", None) is not None
            and self.grace_provider.config.enabled
            and self.last_context_budget_ledger is not None
        ):
            import math
            from dataclasses import replace

            def _measure_final(msgs):
                if not msgs:
                    return 0, "runtime_counter"
                try:
                    val = self.main_model.token_count(msgs)
                except Exception:
                    val = None
                if isinstance(val, int) and val > 0:
                    return val, "runtime_counter"
                chars = sum(len(str(m.get("content", ""))) for m in msgs if isinstance(m, dict))
                if chars > 0:
                    return math.ceil(chars / 3), "char_estimate"
                return 0, "unavailable"

            final_messages = chunks.all_messages()
            final_tokens, final_mode = _measure_final(final_messages)
            reminder_tokens, _ = _measure_final(chunks.reminder)
            max_input = int(self.main_model.info.get("max_input_tokens") or 0)
            shed_blocks = list(self.last_context_budget_ledger.shed_blocks)

            # If a trailing system reminder pushed the final outbound payload over budget, drop it.
            if max_input > 0 and final_tokens > max_input and chunks.reminder:
                chunks.reminder = []
                shed_blocks.append("reminder")
                final_messages = chunks.all_messages()
                final_tokens, final_mode = _measure_final(final_messages)
                reminder_tokens = 0

            effective_mode = (
                final_mode
                if final_mode != "runtime_counter"
                else self.last_context_budget_ledger.token_count_mode
            )
            exceeded = bool(
                max_input > 0 and (final_tokens > max_input or effective_mode == "unavailable")
            )
            self.last_context_budget_ledger = replace(
                self.last_context_budget_ledger,
                reminder=reminder_tokens,
                total_tokens=final_tokens,
                final_outbound_tokens=final_tokens,
                shed_blocks=tuple(shed_blocks),
                token_count_mode=effective_mode,
                budget_exceeded_by_mandatory=exceeded,
            )

        return chunks

    def warm_cache(self, chunks):
        if not self.add_cache_headers:
            return
        if not self.num_cache_warming_pings:
            return
        if not self.ok_to_warm_cache:
            return

        delay = 5 * 60 - 5
        delay = float(os.environ.get("AIDER_CACHE_KEEPALIVE_DELAY", delay))
        self.next_cache_warm = time.time() + delay
        self.warming_pings_left = self.num_cache_warming_pings
        self.cache_warming_chunks = chunks

        if self.cache_warming_thread:
            return

        def warm_cache_worker():
            while self.ok_to_warm_cache:
                time.sleep(1)
                if self.warming_pings_left <= 0:
                    continue
                now = time.time()
                if now < self.next_cache_warm:
                    continue

                self.warming_pings_left -= 1
                self.next_cache_warm = time.time() + delay

                kwargs = dict(self.main_model.extra_params) or dict()
                kwargs["max_tokens"] = 1

                try:
                    completion = litellm.completion(
                        model=self.main_model.name,
                        messages=self.cache_warming_chunks.cacheable_messages(),
                        stream=False,
                        **kwargs,
                    )
                except Exception as err:
                    self.io.tool_warning(f"Cache warming error: {str(err)}")
                    continue

                cache_hit_tokens = getattr(
                    completion.usage, "prompt_cache_hit_tokens", 0
                ) or getattr(completion.usage, "cache_read_input_tokens", 0)

                if self.verbose:
                    self.io.tool_output(f"Warmed {format_tokens(cache_hit_tokens)} cached tokens.")

        self.cache_warming_thread = threading.Timer(0, warm_cache_worker)
        self.cache_warming_thread.daemon = True
        self.cache_warming_thread.start()

        return chunks

    def check_tokens(self, messages):
        """Check if the messages will fit within the model's token limits."""
        input_tokens = self.main_model.token_count(messages)
        max_input_tokens = self.main_model.info.get("max_input_tokens") or 0

        if max_input_tokens and input_tokens >= max_input_tokens:
            self.io.tool_error(
                f"Your estimated chat context of {input_tokens:,} tokens exceeds the"
                f" {max_input_tokens:,} token limit for {self.main_model.name}!"
            )
            self.io.tool_output("To reduce the chat context:")
            self.io.tool_output("- Use /drop to remove unneeded files from the chat")
            self.io.tool_output("- Use /clear to clear the chat history")
            self.io.tool_output("- Break your code into smaller files")
            self.io.tool_output(
                "It's probably safe to try and send the request, most providers won't charge if"
                " the context limit is exceeded."
            )

            if not self.io.confirm_ask("Try to proceed anyway?"):
                return False
        return True

    def send_message(self, inp):
        self.event("message_send_starting")

        # Notify IO that LLM processing is starting
        self.io.llm_started()

        self.cur_messages += [
            dict(role="user", content=inp),
        ]

        chunks = self.format_messages()
        messages = chunks.all_messages()
        for _prov in (self.oracle_provider, self.grace_provider):
            if _prov is not None and callable(
                getattr(type(_prov), "record_outbound_messages", None)
            ):
                _prov.record_outbound_messages(messages)
        if (
            self.last_context_budget_ledger is not None
            and self.last_context_budget_ledger.budget_exceeded_by_mandatory
        ):
            self.io.tool_error(
                "Combined context budget exceeded by mandatory content "
                f"({self.last_context_budget_ledger.total_tokens:,} > "
                f"{self.last_context_budget_ledger.budget_limit_tokens:,} tokens, "
                f"mode={self.last_context_budget_ledger.token_count_mode}); "
                "aborting before provider dispatch."
            )
            self.partial_response_content = None
            return
        if not self.check_tokens(messages):
            return
        self.warm_cache(chunks)

        if self.verbose:
            utils.show_messages(messages, functions=self.functions)

        self.multi_response_content = ""
        if self.show_pretty():
            self.waiting_spinner = WaitingSpinner("Waiting for " + self.main_model.name)
            self.waiting_spinner.start()
            if self.stream:
                self.mdstream = self.io.get_assistant_mdstream()
            else:
                self.mdstream = None
        else:
            self.mdstream = None

        retry_delay = 0.125

        litellm_ex = LiteLLMExceptions()

        self.usage_report = None
        exhausted = False
        interrupted = False
        self._invocation_counter += 1
        invocation_id = self._invocation_counter
        attempt_index = 0
        is_continuation = False
        try:
            while True:
                attempt_index += 1
                is_retry = attempt_index > 1 and not is_continuation
                try:
                    for _prov in (self.oracle_provider, self.grace_provider):
                        if _prov is not None and callable(
                            getattr(type(_prov), "record_invocation_attempt", None)
                        ):
                            _prov.record_invocation_attempt(
                                messages,
                                invocation_id=invocation_id,
                                attempt_index=attempt_index,
                                is_retry=is_retry,
                                is_continuation=is_continuation,
                            )
                        elif _prov is not None and callable(
                            getattr(type(_prov), "record_dispatch_attempt", None)
                        ):
                            _prov.record_dispatch_attempt()
                    self._last_send_response_observed = False
                    self._last_send_finish_reason = None
                    yield from self.send(messages, functions=self.functions)
                    observed = bool(
                        self._last_send_response_observed
                        or self.partial_response_content
                        or self.partial_response_function_call
                    )
                    actual_finish_reason = self._last_send_finish_reason
                    if observed and actual_finish_reason is None:
                        actual_finish_reason = "unknown"
                    response_complete = bool(
                        observed and actual_finish_reason in ("stop", "tool_calls")
                    )
                    for _prov in (self.oracle_provider, self.grace_provider):
                        if _prov is not None and callable(
                            getattr(type(_prov), "record_invocation_outcome", None)
                        ):
                            _prov.record_invocation_outcome(
                                response_observed=observed,
                                response_complete=response_complete,
                                finish_reason=actual_finish_reason,
                                local_outcome="ok",
                            )
                        elif _prov is not None and callable(
                            getattr(type(_prov), "record_response_received", None)
                        ):
                            if observed:
                                _prov.record_response_received()
                    break
                except litellm_ex.exceptions_tuple() as err:
                    http_status = getattr(err, "status_code", None)
                    if not isinstance(http_status, int):
                        http_status = None
                    observed = bool(
                        self._last_send_response_observed
                        or http_status is not None
                        or self.partial_response_content
                        or self.partial_response_function_call
                    )
                    for _prov in (self.oracle_provider, self.grace_provider):
                        if _prov is not None and callable(
                            getattr(type(_prov), "record_invocation_outcome", None)
                        ):
                            _prov.record_invocation_outcome(
                                response_observed=observed,
                                response_complete=False,
                                finish_reason=self._last_send_finish_reason or "error",
                                local_outcome="transport_error",
                                error_type=type(err).__name__,
                                http_status=http_status,
                            )
                    ex_info = litellm_ex.get_ex_info(err)

                    if ex_info.name == "ContextWindowExceededError":
                        exhausted = True
                        break

                    should_retry = ex_info.retry
                    if should_retry:
                        retry_delay *= 2
                        if retry_delay > RETRY_TIMEOUT:
                            should_retry = False

                    if not should_retry:
                        self.mdstream = None
                        self.check_and_open_urls(err, ex_info.description)
                        break

                    err_msg = str(err)
                    if ex_info.description:
                        self.io.tool_warning(err_msg)
                        self.io.tool_error(ex_info.description)
                    else:
                        self.io.tool_error(err_msg)

                    self.io.tool_output(f"Retrying in {retry_delay:.1f} seconds...")
                    time.sleep(retry_delay)
                    is_continuation = False
                    continue
                except KeyboardInterrupt:
                    observed = bool(
                        self._last_send_response_observed
                        or self.partial_response_content
                        or self.partial_response_function_call
                    )
                    for _prov in (self.oracle_provider, self.grace_provider):
                        if _prov is not None and callable(
                            getattr(type(_prov), "record_invocation_outcome", None)
                        ):
                            _prov.record_invocation_outcome(
                                response_observed=observed,
                                response_complete=False,
                                finish_reason=self._last_send_finish_reason or "interrupted",
                                local_outcome="interrupted",
                                error_type="KeyboardInterrupt",
                            )
                    interrupted = True
                    break
                except FinishReasonLength:
                    for _prov in (self.oracle_provider, self.grace_provider):
                        if _prov is not None and callable(
                            getattr(type(_prov), "record_invocation_outcome", None)
                        ):
                            _prov.record_invocation_outcome(
                                response_observed=True,
                                response_complete=False,
                                finish_reason="length",
                                local_outcome="length_truncated",
                            )
                    # We hit the output limit!
                    if not self.main_model.info.get("supports_assistant_prefill"):
                        exhausted = True
                        break

                    self.multi_response_content = self.get_multi_response_content_in_progress()

                    if messages[-1]["role"] == "assistant":
                        messages[-1]["content"] = self.multi_response_content
                    else:
                        messages.append(
                            dict(role="assistant", content=self.multi_response_content, prefix=True)
                        )
                    is_continuation = True
                except Exception as err:
                    observed = bool(
                        self._last_send_response_observed
                        or self.partial_response_content
                        or self.partial_response_function_call
                    )
                    for _prov in (self.oracle_provider, self.grace_provider):
                        if _prov is not None and callable(
                            getattr(type(_prov), "record_invocation_outcome", None)
                        ):
                            _prov.record_invocation_outcome(
                                response_observed=observed,
                                response_complete=False,
                                finish_reason=self._last_send_finish_reason or "local_error",
                                local_outcome="local_error",
                                error_type=type(err).__name__,
                            )
                    self.mdstream = None
                    lines = traceback.format_exception(type(err), err, err.__traceback__)
                    self.io.tool_warning("".join(lines))
                    self.io.tool_error(str(err))
                    self.event("message_send_exception", exception=str(err))
                    return
        finally:
            if self.mdstream:
                self.live_incremental_response(True)
                self.mdstream = None

            # Ensure any waiting spinner is stopped
            self._stop_waiting_spinner()

            self.partial_response_content = self.get_multi_response_content_in_progress(True)
            self.remove_reasoning_content()
            self.multi_response_content = ""

        ###
        # print()
        # print("=" * 20)
        # dump(self.partial_response_content)

        self.io.tool_output()

        self.show_usage_report()

        self.add_assistant_reply_to_cur_messages()

        if not interrupted:
            self._trial_editor_call_ordinal += 1
        editor_call_ordinal = self._trial_editor_call_ordinal
        turn_base_rev = os.getenv("AIDER_TRIAL_BASE_REV") or (
            self.repo.get_head_commit_sha() if self.repo is not None else None
        )

        if exhausted:
            if self.cur_messages and self.cur_messages[-1]["role"] == "user":
                self.cur_messages += [
                    dict(
                        role="assistant",
                        content="FinishReasonLength exception: you sent too many tokens",
                    ),
                ]

            self.show_exhausted_error()
            self.num_exhausted_context_windows += 1
            return

        if self.partial_response_function_call:
            args = self.parse_partial_args()
            if args:
                content = args.get("explanation") or ""
            else:
                content = ""
        elif self.partial_response_content:
            content = self.partial_response_content
        else:
            content = ""

        if not interrupted:
            # Resolve model requests before file mentions, edit parsing or shell suggestions.
            if getattr(self, "local_caller_contract_hook", None) is not None:
                self.local_caller_contract_hook.blocked = False
            if self.handle_response_hooks(content):
                if getattr(getattr(self, "local_caller_contract_hook", None), "blocked", False):
                    self._record_trial_proposal(
                        outcome="blocked",
                        editor_call_ordinal=editor_call_ordinal,
                        base_rev=turn_base_rev,
                    )
                return
            if not self.allows_edits and self._reflect_on_file_mentions(content):
                return

            try:
                if self.reply_completed():
                    return
            except KeyboardInterrupt:
                interrupted = True

        if interrupted:
            if self.cur_messages and self.cur_messages[-1]["role"] == "user":
                self.cur_messages[-1]["content"] += "\n^C KeyboardInterrupt"
            else:
                self.cur_messages += [dict(role="user", content="^C KeyboardInterrupt")]
            self.cur_messages += [
                dict(role="assistant", content="I see that you interrupted my previous reply.")
            ]
            return

        auditing = self.local_caller_auditor is not None
        defer_commit = (
            not auditing
            and self.repo is not None
            and self.auto_commits
            and self.auto_test
            and bool(self.test_cmd)
            and not self.dry_run
        )
        if auditing:
            self.shell_commands = []
        shell_command_count = len(self.shell_commands)
        self._trial_turn_blocked = False
        self._trial_turn_audit_verdict = None
        self._trial_turn_audit_binding = None
        edited = self._apply_updates()
        if edited is None:
            if self._trial_turn_blocked:
                self._record_trial_proposal(
                    outcome="blocked",
                    editor_call_ordinal=editor_call_ordinal,
                    base_rev=turn_base_rev,
                )
            return

        turn_edited = set(edited) if (edited and not self.dry_run) else set()
        snapshot_base_rev = self._resolve_trial_base_rev(turn_base_rev)
        pre_check_snapshot = None
        if turn_edited:
            post_edit_base_rev = os.getenv("AIDER_TRIAL_BASE_REV") or (
                self.repo.get_head_commit_sha() if self.repo is not None else turn_base_rev
            )
            snapshot_base_rev = self._resolve_trial_base_rev(post_edit_base_rev)
            if self._trial_proposal_tracing_enabled():
                pre_check_snapshot = self._capture_trial_proposal_snapshot(
                    edited_paths=turn_edited,
                    base_rev=snapshot_base_rev,
                )
                snapshot_base_rev = pre_check_snapshot["base_rev"]
        try:
            if edited:
                self.aider_edited_files.update(edited)
                if defer_commit:
                    self._tested_ordinary_edits = None
                    self._pending_test_paths.update(
                        self.abs_root_path(path) for path in edited if path
                    )
            if auditing and edited:
                edited = set(self._audit_originals)
            if edited and not auditing and not defer_commit:
                self._finish_ordinary_edits(edited)

            if self.reflected_message:
                return

            if self.allows_edits and not edited and self._reflect_on_file_mentions(content):
                # A new response will follow. Drop commands from the superseded reply.
                del self.shell_commands[shell_command_count:]
                return

            if defer_commit and not edited and self._tested_ordinary_edits is not None:
                paths, tested_head, tested_diff = self._tested_ordinary_edits
                self._tested_ordinary_edits = None
                if (
                    self.repo.get_head_commit_sha() == tested_head
                    and self.repo.get_diffs(paths) == tested_diff
                ):
                    self._finish_ordinary_edits(paths)
                else:
                    self.io.tool_warning(
                        "Files changed after testing. Edits remain uncommitted."
                    )

            if edited and self.auto_lint:
                lint_errors = self.lint_edited(edited)
                if not auditing and not defer_commit:
                    self.auto_commit(edited, context="Ran the linter")
                self.lint_outcome = not lint_errors
                if lint_errors:
                    ok = self.io.confirm_ask("Attempt to fix lint errors?")
                    if ok:
                        self.reflected_message = lint_errors
                        return
                    if auditing:
                        self.io.tool_warning("Lint failed. Edits remain uncommitted.")
                        return

            if not auditing or not self._audit_originals:
                self._share_shell_output()

            test_errors = None
            if edited and self.auto_test:
                self.test_hook_continuation = None
                verified_paths = []
                guard_paths = []
                pre_test_head = None
                pre_test_diff = None
                if defer_commit:
                    verified_paths = sorted(
                        path
                        for path in self.aider_edited_files
                        if path and self.abs_root_path(path) in self._pending_test_paths
                    )
                    guard_paths = verified_paths
                elif auditing and self.repo is not None and not self.dry_run:
                    guard_paths = sorted(self._audit_originals)
                if guard_paths and self.repo is not None:
                    pre_test_head = self.repo.get_head_commit_sha()
                    pre_test_diff = self.repo.get_diffs(guard_paths)
                test_errors = self.commands.cmd_test(self.test_cmd, inject=False)
                self.test_outcome = not test_errors
                continuation, self.test_hook_continuation = self.test_hook_continuation, None
                test_mutated = False
                if (
                    (defer_commit or auditing)
                    and not test_errors
                    and guard_paths
                    and self.repo is not None
                ):
                    if (
                        self.repo.get_head_commit_sha() != pre_test_head
                        or self.repo.get_diffs(guard_paths) != pre_test_diff
                    ):
                        test_mutated = True
                        verified_paths = []
                        self.io.tool_warning(
                            "Files changed during testing. Edits remain uncommitted."
                        )
                elif not defer_commit or test_errors:
                    verified_paths = []
                if continuation:
                    if verified_paths and pre_test_diff is not None:
                        self._tested_ordinary_edits = (
                            verified_paths,
                            pre_test_head,
                            pre_test_diff,
                        )
                    self.reflected_message = continuation
                    if defer_commit:
                        self.response_hook_pending = True
                    return
                if verified_paths:
                    self._finish_ordinary_edits(verified_paths)
                if test_mutated:
                    return
                if test_errors:
                    ok = self.io.confirm_ask("Attempt to fix test errors?")
                    if ok:
                        self.reflected_message = test_errors
                        return
                    if auditing or defer_commit:
                        self.io.tool_warning("Tests failed. Edits remain uncommitted.")
                    if defer_commit:
                        return

            if (
                auditing
                and (edited or self._audit_originals)
                and not test_errors
                and self.test_outcome is not False
                and not self.dry_run
            ):
                self._finish_local_caller_audit(base_rev=snapshot_base_rev)

            # A completed edit does not need a second model call just to add context.
            if (
                self.allows_edits
                and edited
                and not self.reflected_message
                and not self._audit_originals
            ):
                self.check_for_file_mentions(content)
        finally:
            if turn_edited:
                self._record_trial_proposal(
                    outcome="applied",
                    editor_call_ordinal=editor_call_ordinal,
                    edited_paths=turn_edited,
                    audit_verdict=self._trial_turn_audit_verdict,
                    audit_binding=self._trial_turn_audit_binding,
                    base_rev=snapshot_base_rev,
                    snapshot=pre_check_snapshot,
                )

    def _finish_ordinary_edits(self, edited):
        saved_message = self.auto_commit(edited)
        if saved_message:
            self._pending_test_paths.difference_update(
                self.abs_root_path(path) for path in edited if path
            )
        else:
            saved_message = getattr(self.gpt_prompts, "files_content_gpt_edits_no_repo", None)
        self.move_back_cur_messages(saved_message)

    def _share_shell_output(self):
        shared_output = self.run_shell_commands()
        if shared_output:
            self.cur_messages += [
                dict(role="user", content=shared_output),
                dict(role="assistant", content="Ok"),
            ]

    def _finish_local_caller_audit(self, *, base_rev=None):
        audit_input_sha256 = None
        audited_candidate_sha256 = None
        effective_base = self._resolve_trial_base_rev(base_rev)
        try:
            supplementary = self._sync_local_caller_supplementary_evidence()
            patch = self._get_local_caller_audit_diff()
            audit_head = self.repo.get_head_commit_sha() if self.repo else None
            audit_key = (
                audit_head,
                patch,
                self._local_caller_task,
                supplementary,
                self._local_caller_excerpts,
                self._local_caller_search_error,
                self._local_caller_evidence_status,
                self.caller_advisory,
            )
            if self._last_audited_diff is not None and audit_key == self._last_audited_diff:
                return
            audit_input_sha256 = self._sha256_text(patch)
            audited_candidate_sha256 = self._sha256_nonempty(
                self._capture_trial_candidate_diff(base_rev=effective_base)
            )
            verdict = self.local_caller_auditor.audit(
                patch, task=self._local_caller_task, io=self.io
            )
            current_head = self.repo.get_head_commit_sha() if self.repo else None
            post_patch = self._get_local_caller_audit_diff()
            post_audit_candidate_sha256 = self._sha256_nonempty(
                self._capture_trial_candidate_diff(base_rev=effective_base)
            )
            audit_candidate_stable = (
                current_head == audit_head
                and patch == post_patch
                and audited_candidate_sha256 == post_audit_candidate_sha256
            )
            verdict_upper = str(verdict.status).strip().upper() if verdict.status else None
            audit_authorized = bool(verdict_upper == "PASS" and audit_candidate_stable)
            self._trial_turn_audit_verdict = verdict.status
            self._trial_turn_audit_binding = {
                "audit_input_sha256": audit_input_sha256,
                "audited_candidate_sha256": audited_candidate_sha256,
                "post_audit_candidate_sha256": post_audit_candidate_sha256,
                "audit_candidate_stable": audit_candidate_stable,
                "audit_authorized": audit_authorized,
            }
            if audit_candidate_stable:
                self._last_audited_diff = audit_key
            tail = getattr(self.local_caller_auditor, "last_response_tail", "")
            if verdict.status in ("PASS", "FAIL", "UNKNOWN") and tail:
                if self.verbose or os.getenv("AIDER_TRIAL_USAGE"):
                    self.io.tool_output(f"Audit response tail: {tail}")
            if not verdict.passed and not self.caller_advisory:
                self.io.tool_warning(
                    "Edits remain uncommitted. Review the working tree with "
                    "git status and git diff."
                )
                if verdict.status == "FAIL":
                    self.reflected_message = self.local_caller_auditor.build_continuation(verdict)
                    self.response_hook_pending = True
                return
            if not audit_candidate_stable:
                self.io.tool_warning("Files changed during verification. Edits remain uncommitted.")
                return
        except (OSError, UnicodeError) as err:
            self._trial_turn_audit_verdict = "ERROR"
            self._trial_turn_audit_binding = {
                "audit_input_sha256": audit_input_sha256,
                "audited_candidate_sha256": audited_candidate_sha256,
                "post_audit_candidate_sha256": None,
                "audit_candidate_stable": False,
                "audit_authorized": False,
            }
            self.io.tool_warning(f"Local caller audit: ERROR - {err}. Edits remain uncommitted.")
            return
        saved_message = self.auto_commit(set(self._audit_originals))
        self._audit_originals.clear()
        self._last_audited_diff = None
        if not saved_message:
            saved_message = getattr(self.gpt_prompts, "files_content_gpt_edits_no_repo", None)
        self.move_back_cur_messages(saved_message)
        self._share_shell_output()

    @staticmethod
    def _trial_proposal_tracing_enabled():
        return bool(os.getenv("AIDER_TRIAL_PROPOSAL_TRACE") or os.getenv("AIDER_TRIAL_USAGE"))

    @staticmethod
    def _sha256_text(text):
        if text is None:
            return None
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    @staticmethod
    def _sha256_nonempty(text):
        if not text or not text.strip():
            return None
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    def _resolve_trial_base_rev(self, base_rev=None):
        env_base_rev = os.getenv("AIDER_TRIAL_BASE_REV")
        if env_base_rev:
            return env_base_rev
        if base_rev:
            return base_rev
        if self.repo is not None:
            try:
                return self.repo.get_head_commit_sha()
            except Exception:
                return None
        return None

    def _capture_trial_candidate_diff(self, *, base_rev=None):
        repo_root = getattr(self.repo, "root", None) if self.repo is not None else None
        if not repo_root or not isinstance(repo_root, (str, os.PathLike)):
            return ""
        effective_base = self._resolve_trial_base_rev(base_rev) or "HEAD"
        try:
            return subprocess.check_output(
                ["git", "diff", effective_base],
                cwd=repo_root,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
        except (OSError, subprocess.SubprocessError):
            return ""

    @staticmethod
    def _classify_trial_audit_decision(verdict):
        if not verdict:
            return "not_run"
        upper = str(verdict).strip().upper()
        if upper == "PASS":
            return "pass"
        if upper == "FAIL":
            return "fail"
        if upper == "UNKNOWN":
            return "abstain"
        if upper == "ERROR":
            return "error"
        return upper.lower()

    @staticmethod
    def _normalize_trial_rel_path(path, repo_root):
        raw = str(path or "").strip()
        if not raw:
            return ""
        if os.path.isabs(raw) and repo_root:
            try:
                raw = os.path.relpath(raw, repo_root)
            except ValueError:
                pass
        raw = os.path.normpath(raw).replace(os.sep, "/")
        if raw.startswith("./"):
            raw = raw[2:]
        return "" if raw == "." else raw

    def _capture_trial_proposal_snapshot(self, edited_paths=(), *, base_rev=None):
        repo_root = getattr(self.repo, "root", None) if self.repo is not None else self.root
        effective_base_rev = self._resolve_trial_base_rev(base_rev)
        effective_base = effective_base_rev or "HEAD"

        candidate_diff = ""
        git_paths = []
        changed_status_lines = []
        if self.repo is not None and repo_root and isinstance(repo_root, (str, os.PathLike)):
            candidate_diff = self._capture_trial_candidate_diff(base_rev=effective_base)
            try:
                raw_paths = subprocess.check_output(
                    ["git", "diff", "--name-only", "--no-renames", "-z", effective_base],
                    cwd=repo_root,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                )
                git_paths = [p for p in raw_paths.split("\0")[:-1] if p]
            except (OSError, subprocess.SubprocessError):
                git_paths = []
            try:
                raw_status = subprocess.check_output(
                    [
                        "git",
                        "status",
                        "--porcelain",
                        "--no-renames",
                        "-z",
                        "--untracked-files=all",
                    ],
                    cwd=repo_root,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                )
                changed_status_lines = [line for line in raw_status.split("\0")[:-1] if line]
            except (OSError, subprocess.SubprocessError):
                changed_status_lines = []

        changed_paths = []
        seen = set()
        for path in git_paths:
            norm = self._normalize_trial_rel_path(path, repo_root)
            if norm and norm not in seen:
                seen.add(norm)
                changed_paths.append(norm)
        for path in sorted(str(p) for p in (edited_paths or ()) if p):
            norm = self._normalize_trial_rel_path(path, repo_root)
            if norm and norm not in seen:
                seen.add(norm)
                changed_paths.append(norm)

        return {
            "base_rev": effective_base_rev,
            "candidate_diff": candidate_diff,
            "candidate_sha256": self._sha256_nonempty(candidate_diff),
            "changed_paths": changed_paths,
            "changed_status_lines": changed_status_lines,
        }

    def _record_trial_proposal(
        self,
        *,
        outcome,
        editor_call_ordinal,
        edited_paths=(),
        audit_verdict=None,
        audit_binding=None,
        base_rev=None,
        snapshot=None,
    ):
        self._trial_proposal_ordinal += 1
        if not self._trial_proposal_tracing_enabled():
            return None

        if outcome == "blocked":
            effective_base_rev = self._resolve_trial_base_rev(base_rev)
            candidate_diff = ""
            candidate_sha256 = None
            changed_paths = []
            changed_status_lines = []
        else:
            if snapshot is None:
                snapshot = self._capture_trial_proposal_snapshot(
                    edited_paths=edited_paths,
                    base_rev=base_rev,
                )
            effective_base_rev = snapshot.get("base_rev") or self._resolve_trial_base_rev(base_rev)
            candidate_diff = snapshot["candidate_diff"]
            candidate_sha256 = snapshot["candidate_sha256"]
            changed_paths = list(snapshot["changed_paths"])
            changed_status_lines = list(snapshot["changed_status_lines"])

        verdict_str = str(audit_verdict).strip().upper() if audit_verdict else None
        audit_decision = self._classify_trial_audit_decision(verdict_str)
        binding = audit_binding or {}
        audit_input_sha256 = binding.get("audit_input_sha256")
        audited_candidate_sha256 = binding.get("audited_candidate_sha256")
        post_audit_candidate_sha256 = binding.get("post_audit_candidate_sha256")
        audit_candidate_stable = binding.get("audit_candidate_stable")
        audit_authorized = bool(binding.get("audit_authorized", False))
        if (
            audit_authorized
            and candidate_sha256 is not None
            and audited_candidate_sha256 is not None
            and audited_candidate_sha256 != candidate_sha256
        ):
            audit_authorized = False

        record = {
            "schema_version": 1,
            "is_proposal": True,
            "proposal_ordinal": self._trial_proposal_ordinal,
            "editor_call_ordinal": int(editor_call_ordinal),
            "outcome": str(outcome),
            "base_rev": effective_base_rev,
            "candidate_diff": candidate_diff,
            "candidate_sha256": candidate_sha256,
            "changed_paths": changed_paths,
            "changed_status_lines": changed_status_lines,
            "audit_verdict": verdict_str,
            "audit_decision": audit_decision,
            "audit_input_sha256": audit_input_sha256,
            "audited_candidate_sha256": audited_candidate_sha256,
            "post_audit_candidate_sha256": post_audit_candidate_sha256,
            "audit_candidate_stable": audit_candidate_stable,
            "audit_authorized": audit_authorized,
        }

        trace_path = os.getenv("AIDER_TRIAL_PROPOSAL_TRACE")
        if trace_path:
            try:
                trace_file = Path(trace_path)
                trace_file.parent.mkdir(parents=True, exist_ok=True)
                with trace_file.open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps(record, sort_keys=True) + "\n")
            except OSError as err:
                self.io.tool_warning(f"Failed to record trial proposal trace: {err}")

        if os.getenv("AIDER_TRIAL_USAGE"):
            compact = {
                "schema_version": 1,
                "is_proposal": True,
                "proposal_ordinal": record["proposal_ordinal"],
                "editor_call_ordinal": record["editor_call_ordinal"],
                "outcome": record["outcome"],
                "base_rev": record["base_rev"],
                "candidate_sha256": record["candidate_sha256"],
                "changed_paths": record["changed_paths"],
                "audit_verdict": record["audit_verdict"],
                "audit_decision": record["audit_decision"],
                "audit_input_sha256": record["audit_input_sha256"],
                "audited_candidate_sha256": record["audited_candidate_sha256"],
                "post_audit_candidate_sha256": record["post_audit_candidate_sha256"],
                "audit_candidate_stable": record["audit_candidate_stable"],
                "audit_authorized": record["audit_authorized"],
            }
            self.io.tool_output(f"Trial proposal: {json.dumps(compact, sort_keys=True)}")

        return record

    def reply_completed(self):
        pass

    def show_exhausted_error(self):
        output_tokens = 0
        if self.partial_response_content:
            output_tokens = self.main_model.token_count(self.partial_response_content)
        max_output_tokens = self.main_model.info.get("max_output_tokens") or 0

        input_tokens = self.main_model.token_count(self.format_messages().all_messages())
        max_input_tokens = self.main_model.info.get("max_input_tokens") or 0

        total_tokens = input_tokens + output_tokens

        fudge = 0.7

        out_err = ""
        if output_tokens >= max_output_tokens * fudge:
            out_err = " -- possibly exceeded output limit!"

        inp_err = ""
        if input_tokens >= max_input_tokens * fudge:
            inp_err = " -- possibly exhausted context window!"

        tot_err = ""
        if total_tokens >= max_input_tokens * fudge:
            tot_err = " -- possibly exhausted context window!"

        res = ["", ""]
        res.append(f"Model {self.main_model.name} has hit a token limit!")
        res.append("Token counts below are approximate.")
        res.append("")
        res.append(f"Input tokens: ~{input_tokens:,} of {max_input_tokens:,}{inp_err}")
        res.append(f"Output tokens: ~{output_tokens:,} of {max_output_tokens:,}{out_err}")
        res.append(f"Total tokens: ~{total_tokens:,} of {max_input_tokens:,}{tot_err}")

        if output_tokens >= max_output_tokens:
            res.append("")
            res.append("To reduce output tokens:")
            res.append("- Ask for smaller changes in each request.")
            res.append("- Break your code into smaller source files.")
            if "diff" not in self.main_model.edit_format:
                res.append("- Use a stronger model that can return diffs.")

        if input_tokens >= max_input_tokens or total_tokens >= max_input_tokens:
            res.append("")
            res.append("To reduce input tokens:")
            res.append("- Use /tokens to see token usage.")
            res.append("- Use /drop to remove unneeded files from the chat session.")
            res.append("- Use /clear to clear the chat history.")
            res.append("- Break your code into smaller source files.")

        res = "".join([line + "\n" for line in res])
        self.io.tool_error(res)
        self.io.offer_url(urls.token_limits)

    def lint_edited(self, fnames):
        res = ""
        for fname in fnames:
            if not fname:
                continue
            errors = self.linter.lint(self.abs_root_path(fname))

            if errors:
                res += "\n"
                res += errors
                res += "\n"

        if res:
            self.io.tool_warning(res)

        return res

    def __del__(self):
        """Cleanup when the Coder object is destroyed."""
        self.ok_to_warm_cache = False

    def add_assistant_reply_to_cur_messages(self):
        if self.partial_response_content:
            self.cur_messages += [dict(role="assistant", content=self.partial_response_content)]
        if self.partial_response_function_call:
            self.cur_messages += [
                dict(
                    role="assistant",
                    content=None,
                    function_call=self.partial_response_function_call,
                )
            ]

    def get_file_mentions(self, content, ignore_current=False):
        words = set(word for word in content.split())

        # drop sentence punctuation from the end
        words = set(word.rstrip(",.!;:?") for word in words)

        # strip away all kinds of quotes
        quotes = "\"'`*_"
        words = set(word.strip(quotes) for word in words)

        if ignore_current:
            addable_rel_fnames = self.get_all_relative_files()
            existing_basenames = {}
        else:
            addable_rel_fnames = self.get_addable_relative_files()

            # Get basenames of files already in chat or read-only
            existing_basenames = {os.path.basename(f) for f in self.get_inchat_relative_files()} | {
                os.path.basename(self.get_rel_fname(f)) for f in self.abs_read_only_fnames
            }

        mentioned_rel_fnames = set()
        fname_to_rel_fnames = {}
        for rel_fname in addable_rel_fnames:
            normalized_rel_fname = rel_fname.replace("\\", "/")
            normalized_words = set(word.replace("\\", "/") for word in words)
            if normalized_rel_fname in normalized_words:
                mentioned_rel_fnames.add(rel_fname)

            fname = os.path.basename(rel_fname)

            # Don't add basenames that could be plain words like "run" or "make"
            if "/" in fname or "\\" in fname or "." in fname or "_" in fname or "-" in fname:
                if fname not in fname_to_rel_fnames:
                    fname_to_rel_fnames[fname] = []
                fname_to_rel_fnames[fname].append(rel_fname)

        for fname, rel_fnames in fname_to_rel_fnames.items():
            # If the basename is already in chat, don't add based on a basename mention
            if fname in existing_basenames:
                continue
            # If the basename mention is unique among addable files and present in the text
            if len(rel_fnames) == 1 and fname in words:
                mentioned_rel_fnames.add(rel_fnames[0])

        return mentioned_rel_fnames

    def _reflect_on_file_mentions(self, content):
        message = self.check_for_file_mentions(content)
        if not message:
            return False
        if self.reflected_message:
            self.reflected_message += "\n\n" + message
        else:
            self.reflected_message = message
        return True

    def check_for_file_mentions(self, content):
        if not self.auto_add_file_mentions:
            return

        has_edit_block = "<<<<<<< SEARCH" in content or bool(
            re.search(
                r"^\*\*\* (?:Begin Patch|Update File:|Add File:|Delete File:)",
                content,
                re.M,
            )
        )
        has_contract_marker = "CALLER_CONTRACT:" in content.upper()
        scan_content = content
        if "<<<<<<< SEARCH" in scan_content:
            scan_content = re.sub(
                r"<<<<<<< SEARCH.*?>>>>>>> REPLACE",
                "",
                scan_content,
                flags=re.DOTALL,
            )
        mentioned_rel_fnames = self.get_file_mentions(scan_content)

        new_mentions = mentioned_rel_fnames - self.ignore_mentions
        if has_edit_block or has_contract_marker:
            attached_paths = set()
            if getattr(self, "local_callers", False) is True:
                hook = getattr(self, "local_caller_contract_hook", None)
                for path in getattr(hook, "attached_paths", None) or ():
                    if isinstance(path, str) and path:
                        attached_paths.add(path.replace("\\", "/"))
            for ranges_attr in ("read_only_ranges", "_turn_auto_ranges"):
                for item in getattr(self, ranges_attr, None) or ():
                    source = getattr(item, "source", None)
                    if isinstance(source, str) and source:
                        rel_path = _extract_range_rel_path(source).replace("\\", "/")
                        if rel_path:
                            attached_paths.add(rel_path)
            if attached_paths:
                new_mentions = {
                    path
                    for path in new_mentions
                    if path.replace("\\", "/") not in attached_paths
                }

        if not new_mentions:
            return

        added_fnames = []
        group = ConfirmGroup(new_mentions)
        for rel_fname in sorted(new_mentions):
            if self.io.confirm_ask(
                "Add file to the chat?", subject=rel_fname, group=group, allow_never=True
            ):
                self.add_rel_fname(rel_fname)
                added_fnames.append(rel_fname)
            else:
                self.ignore_mentions.add(rel_fname)

        if added_fnames:
            return prompts.added_files.format(fnames=", ".join(added_fnames))

    def send(self, messages, model=None, functions=None):
        self.got_reasoning_content = False
        self.ended_reasoning_content = False

        if not model:
            model = self.main_model

        self.partial_response_content = ""
        self.partial_response_function_call = dict()

        self.io.log_llm_history("TO LLM", format_messages(messages))

        completion = None
        try:
            hash_object, completion = model.send_completion(
                messages,
                functions,
                self.stream,
                self.temperature,
            )
            self.chat_completion_call_hashes.append(hash_object.hexdigest())

            if self.stream:
                yield from self.show_send_output_stream(completion)
            else:
                self.show_send_output(completion)

            # Calculate costs for successful responses
            self.calculate_and_show_tokens_and_cost(messages, completion)

        except LiteLLMExceptions().exceptions_tuple() as err:
            ex_info = LiteLLMExceptions().get_ex_info(err)
            if ex_info.name == "ContextWindowExceededError":
                # Still calculate costs for context window errors
                self.calculate_and_show_tokens_and_cost(messages, completion)
            raise
        except KeyboardInterrupt as kbi:
            self.keyboard_interrupt()
            raise kbi
        finally:
            self.io.log_llm_history(
                "LLM RESPONSE",
                format_content("ASSISTANT", self.partial_response_content),
            )

            if self.partial_response_content:
                self.io.ai_output(self.partial_response_content)
            elif self.partial_response_function_call:
                # TODO: push this into subclasses
                args = self.parse_partial_args()
                if args:
                    self.io.ai_output(json.dumps(args, indent=4))

    def show_send_output(self, completion):
        # Stop spinner once we have a response
        self._stop_waiting_spinner()

        if self.verbose:
            print(completion)

        if not completion.choices:
            self.io.tool_error(str(completion))
            return

        self._last_send_response_observed = True
        _fr = getattr(completion.choices[0], "finish_reason", None)
        if isinstance(_fr, str) and _fr.strip():
            self._last_send_finish_reason = _fr.strip()

        show_func_err = None
        show_content_err = None
        try:
            if completion.choices[0].message.tool_calls:
                self.partial_response_function_call = (
                    completion.choices[0].message.tool_calls[0].function
                )
        except AttributeError as func_err:
            show_func_err = func_err

        try:
            reasoning_content = completion.choices[0].message.reasoning_content
        except AttributeError:
            try:
                reasoning_content = completion.choices[0].message.reasoning
            except AttributeError:
                reasoning_content = None

        try:
            self.partial_response_content = completion.choices[0].message.content or ""
        except AttributeError as content_err:
            show_content_err = content_err

        resp_hash = dict(
            function_call=str(self.partial_response_function_call),
            content=self.partial_response_content,
        )
        resp_hash = hashlib.sha1(json.dumps(resp_hash, sort_keys=True).encode())
        self.chat_completion_response_hashes.append(resp_hash.hexdigest())

        if show_func_err and show_content_err:
            self.io.tool_error(show_func_err)
            self.io.tool_error(show_content_err)
            raise Exception("No data found in LLM response!")

        show_resp = self.render_incremental_response(True)

        if reasoning_content:
            formatted_reasoning = format_reasoning_content(
                reasoning_content, self.reasoning_tag_name
            )
            show_resp = formatted_reasoning + show_resp

        show_resp = replace_reasoning_tags(show_resp, self.reasoning_tag_name)

        self.io.assistant_output(show_resp, pretty=self.show_pretty())

        if (
            hasattr(completion.choices[0], "finish_reason")
            and completion.choices[0].finish_reason == "length"
        ):
            raise FinishReasonLength()

    def show_send_output_stream(self, completion):
        received_content = False

        for chunk in completion:
            self._last_send_response_observed = True
            if len(chunk.choices) == 0:
                continue

            _fr = getattr(chunk.choices[0], "finish_reason", None)
            if isinstance(_fr, str) and _fr.strip():
                self._last_send_finish_reason = _fr.strip()

            if (
                hasattr(chunk.choices[0], "finish_reason")
                and chunk.choices[0].finish_reason == "length"
            ):
                raise FinishReasonLength()

            try:
                func = chunk.choices[0].delta.function_call
                # dump(func)
                for k, v in func.items():
                    if k in self.partial_response_function_call:
                        self.partial_response_function_call[k] += v
                    else:
                        self.partial_response_function_call[k] = v
                received_content = True
            except AttributeError:
                pass

            text = ""

            try:
                reasoning_content = chunk.choices[0].delta.reasoning_content
            except AttributeError:
                try:
                    reasoning_content = chunk.choices[0].delta.reasoning
                except AttributeError:
                    reasoning_content = None

            if reasoning_content:
                if not self.got_reasoning_content:
                    text += f"<{REASONING_TAG}>\n\n"
                text += reasoning_content
                self.got_reasoning_content = True
                received_content = True

            try:
                content = chunk.choices[0].delta.content
                if content:
                    if self.got_reasoning_content and not self.ended_reasoning_content:
                        text += f"\n\n</{self.reasoning_tag_name}>\n\n"
                        self.ended_reasoning_content = True

                    text += content
                    received_content = True
            except AttributeError:
                pass

            if received_content:
                self._stop_waiting_spinner()
            self.partial_response_content += text

            if self.show_pretty():
                self.live_incremental_response(False)
            elif text:
                # Apply reasoning tag formatting
                text = replace_reasoning_tags(text, self.reasoning_tag_name)
                try:
                    sys.stdout.write(text)
                except UnicodeEncodeError:
                    # Safely encode and decode the text
                    safe_text = text.encode(sys.stdout.encoding, errors="backslashreplace").decode(
                        sys.stdout.encoding
                    )
                    sys.stdout.write(safe_text)
                sys.stdout.flush()
                yield text

        if not received_content:
            self.io.tool_warning("Empty response received from LLM. Check your provider account?")

    def live_incremental_response(self, final):
        show_resp = self.render_incremental_response(final)
        # Apply any reasoning tag formatting
        show_resp = replace_reasoning_tags(show_resp, self.reasoning_tag_name)
        self.mdstream.update(show_resp, final=final)

    def render_incremental_response(self, final):
        return self.get_multi_response_content_in_progress()

    def remove_reasoning_content(self):
        """Remove reasoning content from the model's response."""

        self.partial_response_content = remove_reasoning_content(
            self.partial_response_content,
            self.reasoning_tag_name,
        )

    def calculate_and_show_tokens_and_cost(self, messages, completion=None):
        prompt_tokens = 0
        completion_tokens = 0
        cache_hit_tokens = 0
        cache_write_tokens = 0

        if completion and hasattr(completion, "usage") and completion.usage is not None:
            prompt_tokens = completion.usage.prompt_tokens
            completion_tokens = completion.usage.completion_tokens
            cache_hit_tokens = getattr(completion.usage, "prompt_cache_hit_tokens", 0) or getattr(
                completion.usage, "cache_read_input_tokens", 0
            )
            cache_write_tokens = getattr(completion.usage, "cache_creation_input_tokens", 0)

            if hasattr(completion.usage, "cache_read_input_tokens") or hasattr(
                completion.usage, "cache_creation_input_tokens"
            ):
                self.message_tokens_sent += prompt_tokens
                self.message_tokens_sent += cache_write_tokens
            else:
                self.message_tokens_sent += prompt_tokens

        else:
            prompt_tokens = self.main_model.token_count(messages)
            completion_tokens = self.main_model.token_count(self.partial_response_content)
            self.message_tokens_sent += prompt_tokens

        self.message_tokens_received += completion_tokens

        tokens_report = f"Tokens: {format_tokens(self.message_tokens_sent)} sent"

        if cache_write_tokens:
            tokens_report += f", {format_tokens(cache_write_tokens)} cache write"
        if cache_hit_tokens:
            tokens_report += f", {format_tokens(cache_hit_tokens)} cache hit"
        tokens_report += f", {format_tokens(self.message_tokens_received)} received."

        if not self.main_model.info.get("input_cost_per_token"):
            self.usage_report = tokens_report
            return

        try:
            # Try and use litellm's built in cost calculator. Seems to work for non-streaming only?
            cost = litellm.completion_cost(completion_response=completion)
        except Exception:
            cost = 0

        if not cost:
            cost = self.compute_costs_from_tokens(
                prompt_tokens, completion_tokens, cache_write_tokens, cache_hit_tokens
            )

        self.total_cost += cost
        self.message_cost += cost

        def format_cost(value):
            if value == 0:
                return "0.00"
            magnitude = abs(value)
            if magnitude >= 0.01:
                return f"{value:.2f}"
            else:
                return f"{value:.{max(2, 2 - int(math.log10(magnitude)))}f}"

        cost_report = (
            f"Cost: ${format_cost(self.message_cost)} message,"
            f" ${format_cost(self.total_cost)} session."
        )

        if cache_hit_tokens and cache_write_tokens:
            sep = "\n"
        else:
            sep = " "

        self.usage_report = tokens_report + sep + cost_report

    def compute_costs_from_tokens(
        self, prompt_tokens, completion_tokens, cache_write_tokens, cache_hit_tokens
    ):
        cost = 0

        input_cost_per_token = self.main_model.info.get("input_cost_per_token") or 0
        output_cost_per_token = self.main_model.info.get("output_cost_per_token") or 0
        input_cost_per_token_cache_hit = (
            self.main_model.info.get("input_cost_per_token_cache_hit") or 0
        )

        # deepseek
        # prompt_cache_hit_tokens + prompt_cache_miss_tokens
        #    == prompt_tokens == total tokens that were sent
        #
        # Anthropic
        # cache_creation_input_tokens + cache_read_input_tokens + prompt
        #    == total tokens that were

        if input_cost_per_token_cache_hit:
            # must be deepseek
            cost += input_cost_per_token_cache_hit * cache_hit_tokens
            cost += (prompt_tokens - input_cost_per_token_cache_hit) * input_cost_per_token
        else:
            # hard code the anthropic adjustments, no-ops for other models since cache_x_tokens==0
            cost += cache_write_tokens * input_cost_per_token * 1.25
            cost += cache_hit_tokens * input_cost_per_token * 0.10
            cost += prompt_tokens * input_cost_per_token

        cost += completion_tokens * output_cost_per_token
        return cost

    def show_usage_report(self):
        if not self.usage_report:
            return

        self.total_tokens_sent += self.message_tokens_sent
        self.total_tokens_received += self.message_tokens_received

        self.io.tool_output(self.usage_report)
        if os.getenv("AIDER_TRIAL_USAGE"):
            total = self.message_tokens_sent + self.message_tokens_received
            self.io.tool_output(
                f"Trial usage: editor prompt={self.message_tokens_sent}"
                f" completion={self.message_tokens_received} total={total}"
            )

        prompt_tokens = self.message_tokens_sent
        completion_tokens = self.message_tokens_received
        self.event(
            "message_send",
            main_model=self.main_model,
            edit_format=self.edit_format,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=prompt_tokens + completion_tokens,
            cost=self.message_cost,
            total_cost=self.total_cost,
        )

        self.message_cost = 0.0
        self.message_tokens_sent = 0
        self.message_tokens_received = 0

    def get_multi_response_content_in_progress(self, final=False):
        cur = self.multi_response_content or ""
        new = self.partial_response_content or ""

        if new.rstrip() != new and not final:
            new = new.rstrip()

        return cur + new

    def get_rel_fname(self, fname):
        try:
            return os.path.relpath(fname, self.root)
        except ValueError:
            return fname

    def get_inchat_relative_files(self):
        files = [self.get_rel_fname(fname) for fname in self.abs_fnames]
        return sorted(set(files))

    def is_file_safe(self, fname):
        try:
            return Path(self.abs_root_path(fname)).is_file()
        except OSError:
            return

    def get_all_relative_files(self):
        if self.repo:
            files = self.repo.get_tracked_files()
        else:
            files = self.get_inchat_relative_files()

        # This is quite slow in large repos
        # files = [fname for fname in files if self.is_file_safe(fname)]

        return sorted(set(files))

    def get_all_abs_files(self):
        files = self.get_all_relative_files()
        files = [self.abs_root_path(path) for path in files]
        return files

    def get_addable_relative_files(self):
        all_files = set(self.get_all_relative_files())
        inchat_files = set(self.get_inchat_relative_files())
        read_only_files = set(self.get_rel_fname(fname) for fname in self.abs_read_only_fnames)
        return all_files - inchat_files - read_only_files

    def check_for_dirty_commit(self, path):
        if not self.repo:
            return
        if not self.dirty_commits:
            return
        absolute_path = self.abs_root_path(path)
        if (
            self._audit_originals
            and self.get_rel_fname(absolute_path) in self._audit_originals
        ):
            return
        if not self.repo.is_dirty(path):
            self._pending_test_paths.discard(absolute_path)
            return
        if absolute_path in self._pending_test_paths:
            return

        # We need a committed copy of the file in order to /undo, so skip this
        # fullp = Path(self.abs_root_path(path))
        # if not fullp.stat().st_size:
        #     return

        self.io.tool_output(f"Committing {path} before applying edits.")
        self.need_commit_before_edits.add(path)

    def allowed_to_edit(self, path):
        full_path = self.abs_root_path(path)
        if self.repo:
            need_to_add = not self.repo.path_in_repo(path)
        else:
            need_to_add = False

        if full_path in self.abs_fnames:
            self.check_for_dirty_commit(path)
            return True

        if self.repo and self.repo.git_ignored_file(path):
            self.io.tool_warning(f"Skipping edits to {path} that matches gitignore spec.")
            return

        if not Path(full_path).exists():
            if not self.io.confirm_ask("Create new file?", subject=path):
                self.io.tool_output(f"Skipping edits to {path}")
                return

            if not self.dry_run:
                if not utils.touch_file(full_path):
                    self.io.tool_error(f"Unable to create {path}, skipping edits.")
                    return

                # Seems unlikely that we needed to create the file, but it was
                # actually already part of the repo.
                # But let's only add if we need to, just to be safe.
                if need_to_add and self.auto_commits and self.local_caller_auditor is None:
                    self.repo.repo.git.add(full_path)

            self.abs_fnames.add(full_path)
            self.check_added_files()
            return True

        if not self.io.confirm_ask(
            "Allow edits to file that has not been added to the chat?",
            subject=path,
        ):
            self.io.tool_output(f"Skipping edits to {path}")
            return

        if need_to_add and self.auto_commits and self.local_caller_auditor is None:
            self.repo.repo.git.add(full_path)

        self.abs_fnames.add(full_path)
        self.check_added_files()
        self.check_for_dirty_commit(path)

        return True

    warning_given = False

    def check_added_files(self):
        if self.warning_given:
            return

        warn_number_of_files = 4
        warn_number_of_tokens = 20 * 1024

        num_files = len(self.abs_fnames)
        if num_files < warn_number_of_files:
            return

        tokens = 0
        for fname in self.abs_fnames:
            if is_image_file(fname):
                continue
            content = self.io.read_text(fname)
            tokens += self.main_model.token_count(content)

        if tokens < warn_number_of_tokens:
            return

        self.io.tool_warning("Warning: it's best to only add files that need changes to the chat.")
        self.io.tool_warning(urls.edit_errors)
        self.warning_given = True

    def prepare_to_edit(self, edits):
        res = []
        seen = dict()

        self.need_commit_before_edits = set()

        for edit in edits:
            path = edit[0]
            if path is None:
                res.append(edit)
                continue
            if path == "python":
                dump(edits)
            if path in seen:
                allowed = seen[path]
            else:
                allowed = self.allowed_to_edit(path)
                seen[path] = allowed

            if allowed:
                res.append(edit)

        self.dirty_commit()
        self.need_commit_before_edits = set()

        return res

    def apply_updates(self):
        return self._apply_updates() or set()

    def _apply_updates(self):
        """Apply a response's edits, or return None when a policy blocks the response."""
        edited = set()
        shell_commands_before = list(self.shell_commands)
        try:
            edits = self.get_edits()
            edits = self.apply_edits_dry_run(edits)
            if self.edit_hooks and self.handle_edit_hooks(edits, shell_commands_before):
                if edits:
                    self._trial_turn_blocked = True
                return None
            contract = self.local_caller_contract_hook
            if (
                edits
                and contract.enabled
                and contract.has_evidence
                and not contract.format_present
                and not contract.advisory
            ):
                contract.blocked = True
                self._trial_turn_blocked = True
                self.shell_commands = shell_commands_before
                self.io.tool_warning(
                    "Local caller contract check: BLOCKED (unverified edit format)"
                )
                return None
            if self.local_caller_auditor is not None:
                paths = self._caller_audit_paths(edits)
                for path in paths & self._unreviewed_paths.keys():
                    if (
                        self.auto_commits
                        and self.repo
                        and self.repo.is_dirty(path)
                        and self._audit_file_text(path) != self._unreviewed_paths[path]
                    ):
                        self._trial_turn_blocked = True
                        self.shell_commands = shell_commands_before
                        self.io.tool_warning(
                            f"Review and commit or discard the previous unverified edit to {path}"
                            " first."
                        )
                        return None
                    del self._unreviewed_paths[path]
            edits = self.prepare_to_edit(edits)
            edited = set(edit[0] for edit in edits)

            if self.local_caller_auditor is not None:
                for path in self._caller_audit_paths(edits) - self._audit_originals.keys():
                    self._audit_originals[path] = self._audit_file_text(path)
            self.apply_edits(edits)
        except ValueError as err:
            self.num_malformed_responses += 1

            err = err.args[0]

            self.io.tool_error("The LLM did not conform to the edit format.")
            self.io.tool_output(urls.edit_errors)
            self.io.tool_output()
            self.io.tool_output(str(err))

            self.reflected_message = str(err)
            return edited

        except ANY_GIT_ERROR as err:
            self.io.tool_error(str(err))
            if self.local_caller_auditor is not None:
                return set()
            return edited
        except Exception as err:
            self.io.tool_error("Exception while updating files:")
            self.io.tool_error(str(err), strip=False)

            traceback.print_exc()

            self.reflected_message = str(err)
            return edited

        if self.dry_run and edited:
            self.dry_run_edited = True

        for path in edited:
            if self.dry_run:
                self.io.tool_output(f"Did not apply edit to {path} (--dry-run)")
            else:
                self.io.tool_output(f"Applied edit to {path}")

        return edited

    def parse_partial_args(self):
        # dump(self.partial_response_function_call)

        data = self.partial_response_function_call.get("arguments")
        if not data:
            return

        try:
            return json.loads(data)
        except JSONDecodeError:
            pass

        try:
            return json.loads(data + "]}")
        except JSONDecodeError:
            pass

        try:
            return json.loads(data + "}]}")
        except JSONDecodeError:
            pass

        try:
            return json.loads(data + '"}]}')
        except JSONDecodeError:
            pass

    # commits...

    def get_context_from_history(self, history):
        context = ""
        if history:
            for msg in history:
                context += "\n" + msg["role"].upper() + ": " + msg["content"] + "\n"

        return context

    def auto_commit(self, edited, context=None):
        if not self.repo or not self.auto_commits or self.dry_run:
            return

        if not context:
            context = self.get_context_from_history(self.cur_messages)

        try:
            res = self.repo.commit(fnames=edited, context=context, aider_edits=True, coder=self)
            if res:
                self.show_auto_commit_outcome(res)
                commit_hash, commit_message = res
                return self.gpt_prompts.files_content_gpt_edits.format(
                    hash=commit_hash,
                    message=commit_message,
                )

            return self.gpt_prompts.files_content_gpt_no_edits
        except ANY_GIT_ERROR as err:
            self.io.tool_error(f"Unable to commit: {str(err)}")
            return

    def show_auto_commit_outcome(self, res):
        commit_hash, commit_message = res
        self.last_aider_commit_hash = commit_hash
        self.aider_commit_hashes.add(commit_hash)
        self.last_aider_commit_message = commit_message
        if self.show_diffs:
            self.commands.cmd_diff()

    def show_undo_hint(self):
        if not self.commit_before_message:
            return
        if self.commit_before_message[-1] != self.repo.get_head_commit_sha():
            self.io.tool_output("You can use /undo to undo and discard each aider commit.")

    def dirty_commit(self):
        if not self.need_commit_before_edits:
            return
        if not self.dirty_commits:
            return
        if not self.repo:
            return

        self.repo.commit(fnames=self.need_commit_before_edits, coder=self)

        # files changed, move cur messages back behind the files messages
        # self.move_back_cur_messages(self.gpt_prompts.files_content_local_edits)
        return True

    def get_edits(self, mode="update"):
        return []

    def apply_edits(self, edits):
        return

    def apply_edits_dry_run(self, edits):
        return edits

    def run_shell_commands(self):
        if not self.suggest_shell_commands:
            return ""

        done = set()
        group = ConfirmGroup(set(self.shell_commands))
        accumulated_output = ""
        for command in self.shell_commands:
            if command in done:
                continue
            done.add(command)
            output = self.handle_shell_commands(command, group)
            if output:
                accumulated_output += output + "\n\n"
        return accumulated_output

    def handle_shell_commands(self, commands_str, group):
        commands = commands_str.strip().splitlines()
        command_count = sum(
            1 for cmd in commands if cmd.strip() and not cmd.strip().startswith("#")
        )
        prompt = "Run shell command?" if command_count == 1 else "Run shell commands?"
        if not self.io.confirm_ask(
            prompt,
            subject="\n".join(commands),
            explicit_yes_required=True,
            group=group,
            allow_never=True,
        ):
            return

        accumulated_output = ""
        for command in commands:
            command = command.strip()
            if not command or command.startswith("#"):
                continue

            self.io.tool_output()
            self.io.tool_output(f"Running {command}")
            # Add the command to input history
            self.io.add_to_input_history(f"/run {command.strip()}")
            exit_status, output = run_cmd(command, error_print=self.io.tool_error, cwd=self.root)
            if output:
                accumulated_output += f"Output from {command}\n{output}\n"

        if accumulated_output.strip() and self.io.confirm_ask(
            "Add command output to the chat?", allow_never=True
        ):
            num_lines = len(accumulated_output.strip().splitlines())
            line_plural = "line" if num_lines == 1 else "lines"
            self.io.tool_output(f"Added {num_lines} {line_plural} of output to the chat.")
            return accumulated_output
