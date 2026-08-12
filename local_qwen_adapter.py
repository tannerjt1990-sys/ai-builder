#!/usr/bin/env python3
"""Strict local tool adapter for Qwen models that emit JSON tool requests as text.

The adapter is deliberately small and local-only.  It translates one JSON action
at a time into a bounded operation inside a caller-supplied repository, records
every request/result to JSONL, and feeds the result back to the model.  It does
not expose arbitrary shell access or any cloud provider.
"""

from __future__ import annotations

import argparse
import datetime as dt
import fnmatch
import hashlib
import json
import re
import shlex
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any


DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434/api/chat"
DEFAULT_STATE_DIR = Path(r"C:\Users\tanne\AppData\Local\AIBuilder\pi-state\adapter-sessions")
MAX_READ_BYTES = 64 * 1024
MAX_COMMAND_OUTPUT = 12 * 1024
MAX_EDIT_BYTES = 128 * 1024
MAX_SEARCH_RESULTS = 80
MAX_IDENTICAL_ACTIONS = 2
MAX_MALFORMED_ACTIONS = 4
MAX_NO_PROGRESS_ACTIONS = 10
PREFERRED_PATCH_BYTES = 512
SECRET_FILE_PATTERNS = (".env", ".env.*", "*.pem", "*.key", "id_rsa", "credentials*", "secrets*")


class AdapterError(RuntimeError):
    """An action was invalid or outside the adapter's explicit policy."""


class ApprovalRequired(AdapterError):
    """The worker requested a destructive action that needs human approval."""


@dataclass(frozen=True)
class TaskPacket:
    """One ownership-bounded unit of local worker work."""

    packet_id: str
    task: str
    allowed_read_paths: tuple[str, ...]
    allowed_edit_paths: tuple[str, ...]
    allowed_commands: tuple[str, ...]
    required_successful_commands: tuple[str, ...]
    allowed_create_paths: tuple[str, ...] = ()
    allowed_list_paths: tuple[str, ...] = (".",)
    allowed_search_paths: tuple[str, ...] = (".",)
    allowed_secret_paths: tuple[str, ...] = ()
    required_read_paths: tuple[str, ...] = ()
    required_observed_failures: tuple[str, ...] = ()
    required_pre_edit_commands: tuple[str, ...] = ()
    required_pre_edit_failure_commands: tuple[str, ...] = ()
    required_inspected_commands: tuple[str, ...] = ()
    required_initial_read_paths: tuple[str, ...] = ()
    required_changed_paths: tuple[str, ...] = ()
    required_retest_after_edit_commands: tuple[str, ...] = ()
    require_change: bool = True
    approved_content_removals: tuple[tuple[str, str], ...] = ()
    plan_id: str = ""
    repo_id: str = ""
    contract_version: str = ""
    charter_version: str = ""
    owner: str = "ollama"
    forbidden_scope: tuple[str, ...] = ()
    acceptance_criteria: tuple[str, ...] = ()
    escalation_conditions: tuple[str, ...] = ()
    workspace: dict[str, str] | None = None
    git_checkpoint: dict[str, bool] | None = None
    allow_report_blocked: bool = False
    memory_tags: tuple[str, ...] = ()


@dataclass(frozen=True)
class AdapterConfig:
    repo: Path
    model: str = "qwen2.5-coder:3b"
    ollama_url: str = DEFAULT_OLLAMA_URL
    max_steps: int = 24
    command_timeout_seconds: int = 30
    max_repeated_actions: int = MAX_IDENTICAL_ACTIONS
    max_malformed_actions: int = MAX_MALFORMED_ACTIONS
    max_no_progress_actions: int = MAX_NO_PROGRESS_ACTIONS
    event_path: Path | None = None
    packet: TaskPacket | None = None


class LocalQwenAdapter:
    """Run a text-JSON local worker with a deliberately narrow tool surface."""

    def __init__(self, config: AdapterConfig):
        repo = config.repo.resolve()
        if not repo.is_dir():
            raise AdapterError(f"Repository does not exist: {repo}")
        self.config = AdapterConfig(
            repo=repo,
            model=config.model,
            ollama_url=config.ollama_url,
            max_steps=config.max_steps,
            command_timeout_seconds=config.command_timeout_seconds,
            max_repeated_actions=config.max_repeated_actions,
            max_malformed_actions=config.max_malformed_actions,
            max_no_progress_actions=config.max_no_progress_actions,
            event_path=config.event_path,
            packet=config.packet,
        )
        self.events: list[dict[str, Any]] = []
        self.files_read: set[str] = set()
        self.files_changed: set[str] = set()
        self.commands: list[dict[str, Any]] = []
        self.inspected_commands: set[str] = set()
        self.final_test_passed = False
        self._last_action_fingerprint: str | None = None
        self._consecutive_action_count = 0
        self._reread_before_edit_path: str | None = None
        self._pending_retest_commands: set[str] = set()
        self._file_snapshots: dict[str, str] = {}
        self._malformed_actions = 0
        self._no_progress_actions = 0
        self._event_path = config.event_path or (
            DEFAULT_STATE_DIR
            / f"qwen_adapter_{dt.datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:8]}.jsonl"
        )

    @property
    def event_path(self) -> Path:
        return self._event_path

    def emit(self, event_type: str, **payload: Any) -> dict[str, Any]:
        event = {
            "time": dt.datetime.now().isoformat(timespec="seconds"),
            "type": event_type,
            "worker": "ollama",
            "model": self.config.model,
            **payload,
        }
        self.events.append(event)
        path = self.event_path
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(event, ensure_ascii=False) + "\n")
        return event

    def repo_path(self, raw_path: Any) -> Path:
        if not isinstance(raw_path, str) or not raw_path.strip():
            raise AdapterError("A non-empty relative path is required.")
        if Path(raw_path).is_absolute():
            raise AdapterError("Absolute paths are blocked; use a repository-relative path.")
        candidate = (self.config.repo / raw_path).resolve()
        try:
            candidate.relative_to(self.config.repo)
        except ValueError as exc:
            raise AdapterError("Path escapes the disposable repository.") from exc
        return candidate

    def assert_not_secret(self, path: Path) -> None:
        """Block common secret filenames unless this exact packet explicitly grants access."""
        relative = self.relative_path(path)
        packet = self.config.packet
        if packet and relative in packet.allowed_secret_paths:
            return
        name = path.name.lower()
        if any(fnmatch.fnmatch(name, pattern) for pattern in SECRET_FILE_PATTERNS):
            raise AdapterError("Secret or environment-file access is blocked by the repository sandbox.")

    def assert_packet_directory_allowed(self, path: Path, allowed: tuple[str, ...], action: str) -> None:
        packet = self.config.packet
        if not packet:
            return
        relative = self.relative_path(path) or "."
        if relative not in allowed:
            raise AdapterError(f"Packet {packet.packet_id} does not permit {action} in '{relative}'.")

    def assert_packet_create_allowed(self, path: Path) -> None:
        packet = self.config.packet
        if not packet:
            raise AdapterError("Creating files requires a governed task packet.")
        relative = self.relative_path(path)
        if relative not in packet.allowed_create_paths:
            raise AdapterError(f"Packet {packet.packet_id} does not permit create on '{relative}'.")

    def assert_packet_path_allowed(self, path: Path, action: str) -> None:
        packet = self.config.packet
        if not packet:
            return
        relative = self.relative_path(path)
        allowed = packet.allowed_edit_paths if action in {"edit", "patch"} else packet.allowed_read_paths
        if relative not in allowed:
            raise AdapterError(
                f"Packet {packet.packet_id} does not permit {action} on '{relative}'."
            )

    def relative_path(self, path: Path) -> str:
        return str(path.relative_to(self.config.repo)).replace("\\", "/")

    @staticmethod
    def _clean_json(text: str) -> str:
        value = text.strip()
        # Qwen 3B sometimes emits an entire proposed tool sequence in fenced
        # JSON blocks. Only the first block is actionable; later blocks are
        # speculation until the first real tool result comes back.
        fenced = re.search(r"```(?:json)?\s*\n?(.*?)```", value, flags=re.IGNORECASE | re.DOTALL)
        if fenced:
            value = fenced.group(1).strip()
        start, end = value.find("{"), value.rfind("}")
        if start == -1 or end < start:
            raise AdapterError("Model response did not contain a JSON action.")
        decoder = json.JSONDecoder()
        try:
            _parsed, consumed = decoder.raw_decode(value[start:])
        except json.JSONDecodeError as exc:
            raise AdapterError(f"Model emitted invalid JSON: {exc.msg}") from exc
        return value[start : start + consumed]

    @classmethod
    def parse_action(cls, text: str) -> tuple[str, dict[str, Any]]:
        raw = json.loads(cls._clean_json(text))
        if not isinstance(raw, dict):
            raise AdapterError("Model action must be a JSON object.")
        action = raw.get("action") or raw.get("name")
        params = raw.get("arguments", raw)
        if not isinstance(action, str) or not isinstance(params, dict):
            raise AdapterError("Model action must include a name/action and object arguments.")
        return cls.canonical_action(action.strip().lower()), params

    @staticmethod
    def canonical_action(action: str) -> str:
        return {
            "read_file": "read", "list_files": "list", "search_files": "search",
            "create_file": "create", "write_file": "create", "replace_text": "edit",
            "edit_file": "edit", "patch_file": "patch", "apply_patch": "patch",
            "run_command": "command", "run_tests": "command",
            "report_completion": "finish", "report_blocked": "blocked",
        }.get(action, action)

    def model_reply(self, messages: list[dict[str, str]]) -> str:
        body = json.dumps(
            {
                "model": self.config.model,
                "stream": False,
                # Qwen 3B can describe a valid tool action yet leave an
                # unclosed JSON string when it tries to copy a long file into
                # the response. Ollama's local JSON mode closes one object
                # before the adapter evaluates it; packet checks still govern
                # every action.
                "format": "json",
                "messages": messages,
                # One action must be small. This prevents a local model from
                # spending minutes producing prose instead of an adapter action.
                "options": {"temperature": 0, "num_predict": 1200, "num_ctx": 8192},
            }
        ).encode("utf-8")
        request = urllib.request.Request(
            self.config.ollama_url,
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                data = json.loads(response.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise AdapterError(f"Local Ollama request failed: {exc}") from exc
        message = data.get("message", {})
        content = message.get("content")
        if not isinstance(content, str):
            raise AdapterError("Local Ollama response did not contain text content.")
        return content

    def action_read(self, params: dict[str, Any]) -> dict[str, Any]:
        path = self.repo_path(params.get("path"))
        if not path.is_file():
            raise AdapterError("Read target is not a file inside the repository.")
        self.assert_packet_path_allowed(path, "read")
        self.assert_not_secret(path)
        if path.stat().st_size > MAX_READ_BYTES:
            raise AdapterError("Read target exceeds the 64 KiB adapter limit.")
        content = path.read_text(encoding="utf-8")
        relative = self.relative_path(path)
        self.files_read.add(relative)
        self._file_snapshots[relative] = content[:4096]
        return {"path": relative, "content": content}

    def action_list(self, params: dict[str, Any]) -> dict[str, Any]:
        path = self.repo_path(params.get("path", "."))
        if not path.is_dir():
            raise AdapterError("List target is not a directory inside the repository.")
        self.assert_packet_directory_allowed(path, self.config.packet.allowed_list_paths if self.config.packet else (".",), "list")
        entries = []
        for child in sorted(path.iterdir(), key=lambda item: (not item.is_dir(), item.name.lower())):
            if child.name == ".git" or child.is_symlink() or any(fnmatch.fnmatch(child.name.lower(), pattern) for pattern in SECRET_FILE_PATTERNS):
                continue
            entries.append(
                {
                    "path": self.relative_path(child),
                    "kind": "directory" if child.is_dir() else "file",
                }
            )
            if len(entries) >= 80:
                break
        return {"path": self.relative_path(path) or ".", "entries": entries}

    def action_search(self, params: dict[str, Any]) -> dict[str, Any]:
        query = params.get("query")
        raw_path = params.get("path", ".")
        if not isinstance(query, str) or not query.strip() or len(query) > 200:
            raise AdapterError("Search requires a non-empty query of at most 200 characters.")
        path = self.repo_path(raw_path)
        if not path.is_dir():
            raise AdapterError("Search target is not a directory inside the repository.")
        self.assert_packet_directory_allowed(path, self.config.packet.allowed_search_paths if self.config.packet else (".",), "search")
        matches = []
        for candidate in sorted(path.rglob("*")):
            if candidate.is_symlink() or not candidate.is_file() or ".git" in candidate.parts:
                continue
            try:
                candidate.relative_to(self.config.repo)
                self.assert_not_secret(candidate)
                if candidate.stat().st_size > MAX_READ_BYTES:
                    continue
                for line_number, line in enumerate(candidate.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                    if query.lower() in line.lower():
                        matches.append({"path": self.relative_path(candidate), "line": line_number, "text": line[:500]})
                        if len(matches) >= MAX_SEARCH_RESULTS:
                            return {"query": query, "matches": matches, "truncated": True}
            except (AdapterError, OSError, UnicodeError):
                continue
        return {"query": query, "matches": matches, "truncated": False}

    def action_create(self, params: dict[str, Any]) -> dict[str, Any]:
        path = self.repo_path(params.get("path"))
        content = params.get("content")
        if path.exists():
            raise AdapterError("Create target already exists; use an exact replacement instead.")
        if not isinstance(content, str) or len(content.encode("utf-8")) > MAX_EDIT_BYTES:
            raise AdapterError("Create requires text content within the adapter size limit.")
        self.assert_packet_create_allowed(path)
        self.assert_pre_edit_requirements()
        self.assert_not_secret(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8", newline="\n")
        relative = self.relative_path(path)
        self.files_changed.add(relative)
        self._require_retest_after_mutation()
        return {"path": relative, "created": True, "bytes": len(content.encode("utf-8"))}

    def action_edit(self, params: dict[str, Any]) -> dict[str, Any]:
        path = self.repo_path(params.get("path"))
        old_text, new_text = params.get("old_text"), params.get("new_text")
        reason, change_summary = params.get("reason"), params.get("change_summary")
        if not path.is_file():
            raise AdapterError("Edit target is not an existing file inside the repository.")
        self.assert_packet_path_allowed(path, "edit")
        self.assert_not_secret(path)
        self.assert_pre_edit_requirements()
        if not isinstance(old_text, str) or not isinstance(new_text, str):
            raise AdapterError("Edit requires string old_text and new_text fields.")
        if self.config.packet and self.config.packet.required_changed_paths and (
            not isinstance(reason, str) or not reason.strip() or not isinstance(change_summary, str) or not change_summary.strip()
        ):
            raise AdapterError("Edit intent requires non-empty reason and change_summary fields.")
        relative = self.relative_path(path)
        approved_removal = (
            bool(self.config.packet)
            and (relative, old_text) in self.config.packet.approved_content_removals
        )
        if old_text and not new_text and not approved_removal:
            raise ApprovalRequired("Deleting existing file content requires user approval.")
        current = path.read_text(encoding="utf-8")
        if len(current.encode("utf-8")) > MAX_EDIT_BYTES:
            raise AdapterError("Edit target exceeds the 128 KiB adapter limit.")
        matches = current.count(old_text)
        if matches != 1:
            raise AdapterError(f"Edit old_text must match exactly once; found {matches} matches.")
        changed = current.replace(old_text, new_text, 1)
        if changed == current:
            raise AdapterError("Edit would not change file content; inspect the current file and make an evidence-backed change.")
        if not changed.strip():
            raise ApprovalRequired("Emptying a file requires user approval.")
        path.write_text(changed, encoding="utf-8", newline="\n")
        self.files_changed.add(relative)
        self._file_snapshots[relative] = changed[:4096]
        self._require_retest_after_mutation()
        result = {"path": relative, "replaced": 1, "approved_removal": approved_removal}
        if self.config.packet and self.config.packet.required_changed_paths:
            result.update({"reason": reason, "change_summary": change_summary})
        return result

    def action_patch(self, params: dict[str, Any]) -> dict[str, Any]:
        """Apply one small, anchored change without requiring a full-file payload.

        This is deliberately narrower than a general diff tool: the anchor must
        occur exactly once in a file the packet owns, and any content removal
        still requires explicit packet approval.
        """
        path = self.repo_path(params.get("path"))
        anchor, content = params.get("anchor"), params.get("content")
        mode = params.get("mode", "replace")
        reason, change_summary = params.get("reason"), params.get("change_summary")
        if not path.is_file():
            raise AdapterError("Patch target is not an existing file inside the repository.")
        self.assert_packet_path_allowed(path, "patch")
        self.assert_not_secret(path)
        self.assert_pre_edit_requirements()
        if not isinstance(anchor, str) or not anchor or len(anchor.encode("utf-8")) > 4096:
            raise AdapterError("Patch requires a non-empty anchor of at most 4096 bytes.")
        if not isinstance(content, str) or len(content.encode("utf-8")) > 4096:
            raise AdapterError("Patch requires content of at most 4096 bytes.")
        if mode not in {"replace", "insert_before", "insert_after"}:
            raise AdapterError("Patch mode must be replace, insert_before, or insert_after.")
        if self.config.packet and self.config.packet.required_changed_paths and (
            not isinstance(reason, str) or not reason.strip() or not isinstance(change_summary, str) or not change_summary.strip()
        ):
            raise AdapterError("Patch intent requires non-empty reason and change_summary fields.")
        current = path.read_text(encoding="utf-8")
        if len(current.encode("utf-8")) > MAX_EDIT_BYTES:
            raise AdapterError("Patch target exceeds the 128 KiB adapter limit.")
        matches = current.count(anchor)
        if matches != 1:
            raise AdapterError(f"Patch anchor must match exactly once; found {matches} matches.")
        relative = self.relative_path(path)
        approved_removal = (
            bool(self.config.packet)
            and (relative, anchor) in self.config.packet.approved_content_removals
        )
        if mode == "replace" and len(content) < len(anchor) and not approved_removal:
            raise ApprovalRequired("Replacing content with fewer bytes requires explicit user approval.")
        replacement = {
            "replace": content,
            "insert_before": content + anchor,
            "insert_after": anchor + content,
        }[mode]
        changed = current.replace(anchor, replacement, 1)
        if changed == current:
            raise AdapterError("Patch would not change file content; inspect the current file and make an evidence-backed change.")
        if not changed.strip():
            raise ApprovalRequired("Emptying a file requires user approval.")
        path.write_text(changed, encoding="utf-8", newline="\n")
        self.files_changed.add(relative)
        self._file_snapshots[relative] = changed[:4096]
        self._require_retest_after_mutation()
        result = {"path": relative, "mode": mode, "approved_removal": approved_removal}
        if self.config.packet and self.config.packet.required_changed_paths:
            result.update({"reason": reason, "change_summary": change_summary})
        return result

    def _require_retest_after_mutation(self) -> None:
        if self.config.packet:
            self._pending_retest_commands.update(self.config.packet.required_retest_after_edit_commands)

    def auto_verify_after_mutation(self) -> list[dict[str, Any]]:
        """Run only exact packet-approved checks immediately after a mutation.

        Qwen 3B can complete a bounded edit yet repeat that edit instead of
        advancing to its required check.  The adapter owns this safety gate, so
        a changed file is never left unverified while the model loops.
        """
        results: list[dict[str, Any]] = []
        for command in sorted(self._pending_retest_commands):
            result = self.action_command({"command": command})
            results.append(result)
        return results

    def action_command(self, params: dict[str, Any]) -> dict[str, Any]:
        command = params.get("command")
        if not isinstance(command, str) or not command.strip():
            raise AdapterError("Command must be a non-empty string.")
        if any(char in command for char in "\r\n;&|><`") or "$(`" in command:
            raise AdapterError("Command contains a shell operator and is blocked.")
        try:
            argv = shlex.split(command, posix=False)
        except ValueError as exc:
            raise AdapterError(f"Command parsing failed: {exc}") from exc
        safe_npm = (
            tuple(argv) == ("npm", "test")
            or (
                len(argv) == 3
                and argv[0] == "npm"
                and argv[1] == "run"
                and re.fullmatch(r"[A-Za-z0-9:_-]+", argv[2]) is not None
            )
        )
        safe_git = tuple(argv) in {
            ("git", "status", "--short"),
            ("git", "diff"),
            ("git", "diff", "--stat"),
        }
        safe_python_unittest = (
            len(argv) >= 4
            and argv[0].lower() in {"python", "python.exe"}
            and argv[1:3] == ["-m", "unittest"]
            and all(re.fullmatch(r"[A-Za-z0-9_:.\\/-]+", part) is not None for part in argv[3:])
        )
        allowed_text = set(self.config.packet.allowed_commands) if self.config.packet else {
            "npm test", "npm run test:edge", "npm run test:all", "git status --short", "git diff", "git diff --stat",
        }
        if command not in allowed_text or not (safe_npm or safe_git or safe_python_unittest):
            raise AdapterError(
                "Command is outside the local proof allowlist. Exact approved commands: "
                + ", ".join(sorted(allowed_text))
            )
        executable = self.resolve_command_executable(argv[0])
        if executable is None:
            result = {
                "command": command,
                "exit_code": 127,
                "timed_out": False,
                "output": f"COMMAND_NOT_FOUND: {argv[0]}",
            }
            self.commands.append(result)
            return result
        argv[0] = executable
        try:
            proc = subprocess.run(
                argv,
                cwd=self.config.repo,
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                timeout=self.config.command_timeout_seconds,
                encoding="utf-8",
                errors="replace",
            )
            output = proc.stdout
            timed_out = False
        except subprocess.TimeoutExpired as exc:
            output = (exc.stdout or "") + "\nCOMMAND TIMED OUT"
            proc = None
            timed_out = True
        if len(output) > MAX_COMMAND_OUTPUT:
            output = output[:MAX_COMMAND_OUTPUT] + "\n...[truncated by adapter]"
        result = {
            "command": command,
            "exit_code": None if timed_out else proc.returncode,
            "timed_out": timed_out,
            "output": output,
        }
        self.commands.append(result)
        self._pending_retest_commands.discard(command)
        if command == "npm run test:all" and result["exit_code"] == 0:
            self.final_test_passed = True
        return result

    def action_inspect_test_output(self, params: dict[str, Any]) -> dict[str, Any]:
        command = params.get("command")
        if command is not None and not isinstance(command, str):
            raise AdapterError("inspect_test_output command must be a string when provided.")
        for result in reversed(self.commands):
            if command is None or result["command"] == command:
                self.inspected_commands.add(result["command"])
                return {"command": result["command"], "exit_code": result["exit_code"], "timed_out": result["timed_out"], "output": result["output"]}
        raise AdapterError("No matching command result exists to inspect.")

    @staticmethod
    def action_fingerprint(action: str, params: dict[str, Any]) -> str:
        return hashlib.sha256(
            json.dumps({"action": action, "params": params}, sort_keys=True, ensure_ascii=True).encode("utf-8")
        ).hexdigest()

    def record_action_attempt(self, action: str, params: dict[str, Any]) -> None:
        fingerprint = self.action_fingerprint(action, params)
        if fingerprint == self._last_action_fingerprint:
            self._consecutive_action_count += 1
        else:
            self._last_action_fingerprint = fingerprint
            self._consecutive_action_count = 1
        if self._consecutive_action_count > self.config.max_repeated_actions:
            raise AdapterError("Repeated identical action limit reached; inspect the last real result and choose a different action.")

    def assert_pre_edit_requirements(self) -> None:
        packet = self.config.packet
        if not packet:
            return
        unread = sorted(set(packet.required_read_paths).difference(self.files_read))
        if unread:
            raise AdapterError("Read required evidence before changing files: " + ", ".join(unread))
        successful = {item["command"] for item in self.commands if item["exit_code"] == 0}
        missing = sorted(set(packet.required_pre_edit_commands).difference(successful))
        if missing:
            raise AdapterError("Run required baseline commands before changing files: " + ", ".join(missing))
        failed = {item["command"] for item in self.commands if item["exit_code"] not in (0, None)}
        missing_failures = sorted(set(packet.required_pre_edit_failure_commands).difference(failed))
        if missing_failures:
            raise AdapterError("Observe required failing tests before repair: " + ", ".join(missing_failures))
        observed_required_failures = {
            item["command"] for item in self.commands
            if item["command"] in packet.required_inspected_commands and item["exit_code"] not in (0, None)
        }
        uninspected = sorted(observed_required_failures.difference(self.inspected_commands))
        if uninspected:
            command = uninspected[0]
            raise AdapterError(
                "Inspection is required before repair. REQUIRED NEXT ACTION: "
                + json.dumps({"action": "inspect_test_output", "command": command}, ensure_ascii=True)
            )

    def assert_initial_read_sequence(self, action: str, params: dict[str, Any]) -> None:
        packet = self.config.packet
        if not packet or not packet.required_initial_read_paths:
            return
        for path in packet.required_initial_read_paths:
            if path not in self.files_read:
                if action != "read" or params.get("path") != path:
                    raise AdapterError(f"Before any other action, read required evidence in order: {path}")
                return

    def assert_baseline_command_sequence(self, action: str, params: dict[str, Any]) -> None:
        packet = self.config.packet
        if not packet or action != "command":
            return
        successful = {item["command"] for item in self.commands if item["exit_code"] == 0}
        for command in packet.required_pre_edit_commands:
            if command not in successful and params.get("command") != command:
                raise AdapterError(f"Run required baseline command before other commands: {command}")

    def assert_required_inspection_sequence(self, action: str, params: dict[str, Any]) -> None:
        """Make a required failed-test inspection the next actionable step.

        A small local model often recognizes a failure, then drifts into another
        test command or claims completion.  The packet therefore treats the
        real test output as a hard handoff: after an observed required failure,
        it must be inspected before any other action can mutate or advance work.
        """
        packet = self.config.packet
        if not packet:
            return
        failed_commands = {
            item["command"]
            for item in self.commands
            if item["exit_code"] not in (0, None)
        }
        pending = [
            command
            for command in packet.required_inspected_commands
            if command in failed_commands and command not in self.inspected_commands
        ]
        if not pending:
            return
        required_command = pending[0]
        if action == "inspect_test_output" and params.get("command") == required_command:
            return
        raise AdapterError(
            "A required test failure was observed. Inspect its actual output before any other action. "
            "REQUIRED NEXT ACTION: "
            + json.dumps(
                {"action": "inspect_test_output", "command": required_command},
                ensure_ascii=True,
            )
        )

    def assert_required_repair_sequence(self, action: str) -> None:
        """Require the evidence-backed owned edit before retesting or finishing."""
        packet = self.config.packet
        if not packet or not packet.require_change or self.files_changed:
            return
        required_failures = set(packet.required_pre_edit_failure_commands)
        if not required_failures:
            return
        observed = {
            item["command"]
            for item in self.commands
            if item["command"] in required_failures and item["exit_code"] not in (0, None)
        }
        if not observed or not observed.issubset(self.inspected_commands):
            return
        if action not in {"edit", "patch"}:
            raise AdapterError(
                "The required failing output was inspected. Apply one evidence-backed repair (patch or edit) to an owned source file "
                "before any more commands or finish. REQUIRED NEXT ACTION: "
                + json.dumps(
                    {"action": "patch", "path": packet.allowed_edit_paths[0]},
                    ensure_ascii=True,
                )
            )

    def assert_reread_after_edit_rejection(self, action: str, params: dict[str, Any]) -> bool:
        """Prevent repeated edits against stale or imagined file contents."""
        path = self._reread_before_edit_path
        if not path:
            return False
        if action == "read" and params.get("path") == path:
            self._reread_before_edit_path = None
            return True
        raise AdapterError(
            f"The previous edit did not match the real file. Read {path} again before another action."
        )

    def assert_retest_after_mutation(self, action: str, params: dict[str, Any]) -> None:
        if not self._pending_retest_commands:
            return
        command = sorted(self._pending_retest_commands)[0]
        if action == "command" and params.get("command") == command:
            return
        raise AdapterError(
            "An owned file changed. Run its required verification command before any other action. "
            "REQUIRED NEXT ACTION: "
            + json.dumps({"action": "command", "command": command}, ensure_ascii=True)
        )

    @staticmethod
    def resolve_command_executable(name: str) -> str | None:
        """Resolve Windows .cmd/.exe launchers before passing argv to Python."""
        candidates: list[str] = []
        if name == "npm":
            candidates = ["npm.cmd", "npm", r"C:\Program Files\nodejs\npm.cmd"]
        elif name == "git":
            candidates = ["git.exe", "git", r"C:\Program Files\Git\cmd\git.exe"]
        elif name.lower() in {"python", "python.exe"}:
            candidates = [sys.executable, "python.exe", "python"]
        else:
            candidates = [name]
        for candidate in candidates:
            found = shutil.which(candidate)
            if found:
                return found
            candidate_path = Path(candidate)
            if candidate_path.is_file():
                return str(candidate_path)
        return None

    def execute(self, action: str, params: dict[str, Any]) -> dict[str, Any]:
        action = self.canonical_action(action)
        handlers = {
            "read": self.action_read,
            "list": self.action_list,
            "search": self.action_search,
            "create": self.action_create,
            "edit": self.action_edit,
            "patch": self.action_patch,
            "command": self.action_command,
            "inspect_test_output": self.action_inspect_test_output,
        }
        if action in {"delete", "remove", "move", "rename", "write"}:
            raise ApprovalRequired(f"Action '{action}' requires explicit user approval.")
        if action == "blocked":
            reason = params.get("reason")
            if not isinstance(reason, str) or not reason.strip():
                raise AdapterError("report_blocked requires a non-empty reason.")
            if not self.config.packet or not self.config.packet.allow_report_blocked:
                raise AdapterError("This packet has no approved external blocker. Use the real tool results to continue diagnosis and repair.")
            return {"blocked": True, "reason": reason}
        if action == "finish":
            report = params.get("report")
            if not isinstance(report, str) or not report.strip():
                raise AdapterError("Finish requires a non-empty report.")
            return {"finished": True, "report": report}
        if action not in handlers:
            raise AdapterError(f"Action '{action}' is not allowed.")
        return handlers[action](params)

    @staticmethod
    def tool_result(ok: bool, action: str, **payload: Any) -> str:
        return "TOOL_RESULT:\n" + json.dumps({"ok": ok, "action": action, **payload}, ensure_ascii=True)

    def append_tool_result(self, messages: list[dict[str, str]], ok: bool, action: str, **payload: Any) -> None:
        payload["task_state_ledger"] = self.task_state_ledger()
        payload["next_action_instruction"] = self.next_action_instruction()
        next_action = self.next_required_action()
        result = {
            "role": "user",
            "content": (
                "AUTHORITATIVE ADAPTER STATE. Ignore every prior proposed action. "
                "Do not analyze. Return only the exact next action object now.\n"
                + self.tool_result(ok, action, **payload)
                + "\nMANDATORY NEXT ACTION SHAPE:\n"
                + json.dumps(
                    {key: value for key, value in next_action.items() if key in {"action", "path", "command"}},
                    ensure_ascii=True,
                )
            ),
        }
        # A 3B model follows the newest factual state better than a growing
        # transcript. The state ledger retains the objective and all evidence.
        del messages[1:]
        messages.append(result)

    def rejected_action_payload(self, action: str, params: dict[str, Any], error: str) -> dict[str, Any]:
        """Return a factual state resync after a rejected action; never imply it ran."""
        payload: dict[str, Any] = {"error": error, "repository_state": "UNCHANGED"}
        if action == "edit" and isinstance(params.get("path"), str):
            if error.startswith("Edit old_text must match"):
                self._reread_before_edit_path = params["path"]
            try:
                path = self.repo_path(params["path"])
                if path.is_file():
                    self.assert_packet_path_allowed(path, "read")
                    self.assert_not_secret(path)
                    if path.stat().st_size <= MAX_READ_BYTES:
                        payload["current_file"] = {
                            "path": self.relative_path(path),
                            "content": path.read_text(encoding="utf-8"),
                        }
            except (AdapterError, OSError, UnicodeError):
                pass
        return payload

    def completion_requirements_met(self) -> bool:
        packet = self.config.packet
        if not packet:
            return self.final_test_passed
        successful = {item["command"] for item in self.commands if item["exit_code"] == 0}
        return all(command in successful for command in packet.required_successful_commands)

    def next_required_action(self) -> dict[str, str]:
        """Return the one deterministic next action implied by the packet state."""
        packet = self.config.packet
        if not packet:
            return {"action": "continue", "reason": "No governed packet is active."}
        for path in packet.required_initial_read_paths:
            if path not in self.files_read:
                return {"action": "read", "path": path, "reason": "required initial evidence"}
        successful = {item["command"] for item in self.commands if item["exit_code"] == 0}
        for command in packet.required_pre_edit_commands:
            if command not in successful:
                return {"action": "command", "command": command, "reason": "required baseline"}
        failed = {item["command"] for item in self.commands if item["exit_code"] not in (0, None)}
        for command in packet.required_pre_edit_failure_commands:
            if command not in failed:
                return {"action": "command", "command": command, "reason": "required failure evidence"}
        for command in packet.required_inspected_commands:
            if command not in self.inspected_commands:
                return {"action": "inspect_test_output", "command": command, "reason": "required failure inspection"}
        if self._reread_before_edit_path:
            return {"action": "read", "path": self._reread_before_edit_path, "reason": "previous edit did not match"}
        if self._pending_retest_commands:
            command = sorted(self._pending_retest_commands)[0]
            return {"action": "command", "command": command, "reason": "retest after owned change"}
        missing_changes = [path for path in packet.required_changed_paths if path not in self.files_changed]
        if missing_changes:
            path = missing_changes[0]
            target = self.config.repo / path
            if not target.exists() and path in packet.allowed_create_paths:
                return {"action": "create", "path": path, "reason": "required owned file creation"}
            return {"action": "patch", "path": path, "reason": "required owned repair"}
        for command in packet.required_successful_commands:
            if command not in successful:
                return {"action": "command", "command": command, "reason": "required passing verification"}
        return {"action": "finish", "reason": "all packet requirements are independently observable"}

    def task_state_ledger(self) -> dict[str, Any]:
        """Compact factual context that replaces a long conversational transcript."""
        packet = self.config.packet
        failed = [item["command"] for item in self.commands if item["exit_code"] not in (0, None)]
        successful = [item["command"] for item in self.commands if item["exit_code"] == 0]
        return {
            "objective": packet.task if packet else "Complete the local task.",
            "packet_id": packet.packet_id if packet else None,
            "owned_files": list(packet.allowed_edit_paths) if packet else [],
            "files_read": sorted(self.files_read),
            "files_changed": sorted(self.files_changed),
            "successful_commands": successful[-4:],
            "observed_failures": failed[-4:],
            "inspected_commands": sorted(self.inspected_commands),
            "remaining_next_action": self.next_required_action(),
            "file_snapshots": self._file_snapshots,
        }

    def next_action_instruction(self) -> str:
        """Return bounded recovery guidance for the next one-action response."""
        next_action = self.next_required_action()
        action = next_action["action"]
        if action == "patch":
            path = next_action.get("path", "owned file")
            return (
                f"NEXT ACTION ONLY: patch {path}. Use one unique anchor and a small replacement. "
                f"Keep anchor and content at or below {PREFERRED_PATCH_BYTES} bytes; never copy a whole file. "
                "Include path, mode, anchor, content, reason, and change_summary."
            )
        if action == "create":
            return (
                f"NEXT ACTION ONLY: create {next_action['path']}. Include a complete small content string; "
                "do not use edit because the owned file does not exist yet."
            )
        if action == "edit":
            return (
                f"NEXT ACTION ONLY: edit {next_action.get('path', 'the owned file')}. "
                "Use one small exact replacement, never a whole-file payload."
            )
        return "NEXT ACTION ONLY: " + json.dumps(next_action, ensure_ascii=True)

    def verify_packet(self) -> dict[str, Any]:
        """Independently verify ownership and required checks before advancing work."""
        packet = self.config.packet
        if not packet:
            return {"passed": True, "checks": ["No packet guard configured."]}
        failures: list[str] = []
        changed = set(self.files_changed)
        allowed_edits = set(packet.allowed_edit_paths)
        if changed - allowed_edits:
            failures.append(f"Changed files outside packet ownership: {sorted(changed - allowed_edits)}")
        if packet.require_change and not changed:
            failures.append("Packet required a change, but no files changed.")
        missing_changed = sorted(set(packet.required_changed_paths).difference(changed))
        if missing_changed:
            failures.append(f"Required owned files were not changed: {missing_changed}")
        for path in packet.required_read_paths:
            if path not in self.files_read:
                failures.append(f"Required file was not read: {path}")
        successful = {item["command"] for item in self.commands if item["exit_code"] == 0}
        failed = {item["command"] for item in self.commands if item["exit_code"] not in (0, None)}
        for command in packet.required_successful_commands:
            if command not in successful:
                failures.append(f"Required command did not succeed: {command}")
        for command in packet.required_observed_failures:
            if command not in failed:
                failures.append(f"Required failing command was not observed: {command}")
        for command in packet.required_inspected_commands:
            if command not in self.inspected_commands:
                failures.append(f"Required command output was not inspected: {command}")
        verification = {
            "packet_id": packet.packet_id,
            "changed_files": sorted(changed),
            "required_successful_commands": list(packet.required_successful_commands),
            "required_read_paths": list(packet.required_read_paths),
            "required_changed_paths": list(packet.required_changed_paths),
            "required_observed_failures": list(packet.required_observed_failures),
            "required_pre_edit_commands": list(packet.required_pre_edit_commands),
            "required_inspected_commands": list(packet.required_inspected_commands),
            "passed": not failures,
            "failures": failures,
        }
        self.emit("verification", status="PASSED" if not failures else "FAILED", **verification)
        return verification

    def run(self, task: str) -> dict[str, Any]:
        protocol = """You are a local coding worker inside one disposable repository.
You may only act by returning exactly one JSON object, with no markdown or prose.
Allowed actions are:
{"action":"list","path":"."}
{"action":"read","path":"relative/file"}
{"action":"search","path":".","query":"text to find"}
{"action":"create","path":"relative/new-file","content":"new file text"}
{"action":"edit","path":"relative/file","old_text":"exact existing text","new_text":"replacement","reason":"evidence-based diagnosis","change_summary":"what this edit fixes"}
{"action":"patch","path":"relative/file","mode":"replace|insert_before|insert_after","anchor":"small exact text occurring once","content":"replacement or inserted text","reason":"evidence-based diagnosis","change_summary":"what this patch fixes"}
{"action":"command","command":"npm test"}
{"action":"inspect_test_output","command":"npm test"}
{"action":"finish","report":"A factual evidence-backed completion report."}
{"action":"blocked","reason":"A factual local blocker."}
You will receive a TOOL_RESULT after every action. Its task_state_ledger is authoritative and names exactly one remaining_next_action. Return that action next; do not repeat analysis or claim completion early. The next_action_instruction is mandatory recovery guidance. Prefer patch for an existing file: use one small unique anchor and never copy a whole file. Do not access files outside the repository, do not use cloud providers, and do not invent command results. If PACKET ENFORCEMENT names initial reads, your next action must read the first unread path exactly. You must satisfy the required verification commands in your task packet before finish."""
        packet_requirements = ""
        if self.config.packet:
            packet_requirements = "\n\nPACKET ENFORCEMENT:\n" + json.dumps({
                "required_reads_before_change": self.config.packet.required_read_paths,
                "required_baseline_commands_before_change": self.config.packet.required_pre_edit_commands,
                "required_failed_commands_before_change": self.config.packet.required_pre_edit_failure_commands,
                "required_failed_commands": self.config.packet.required_observed_failures,
            "required_inspections": self.config.packet.required_inspected_commands,
                "required_initial_reads_in_order": self.config.packet.required_initial_read_paths,
                "required_successful_commands": self.config.packet.required_successful_commands,
                "blocked_is_allowed": self.config.packet.allow_report_blocked,
            }, ensure_ascii=True)
        initial_action = self.next_required_action()
        initial_shape = {key: value for key, value in initial_action.items() if key in {"action", "path", "command"}}
        messages = [{
            "role": "system", "content": protocol
        }, {
            "role": "user",
            "content": (
                task + packet_requirements
                + "\n\nMANDATORY FIRST ACTION SHAPE:\n"
                + json.dumps(initial_shape, ensure_ascii=True)
                + "\nDo not analyze. Return only that one JSON action object."
            ),
        }]
        self.emit("started", status="STARTING", message="Local Qwen adapter started.")
        for step in range(1, self.config.max_steps + 1):
            self.emit("heartbeat", step=step, status="WORKING", message="Requesting the next local Qwen action.")
            try:
                response = self.model_reply(messages)
            except AdapterError as exc:
                self.emit("failed", step=step, status="FAILED", message=str(exc))
                return self.summary(completed=False, reason=str(exc))
            self.emit("model_response", step=step, response=response)
            action = "invalid"
            params: dict[str, Any] = {}
            try:
                action, params = self.parse_action(response)
                self.record_action_attempt(action, params)
                self.assert_initial_read_sequence(action, params)
                reread_completed = self.assert_reread_after_edit_rejection(action, params)
                self.assert_baseline_command_sequence(action, params)
                self.assert_required_inspection_sequence(action, params)
                if not reread_completed:
                    self.assert_required_repair_sequence(action)
                self.assert_retest_after_mutation(action, params)
                result = self.execute(action, params)
                self.emit("action", step=step, action=action, params=params, result=result)
            except ApprovalRequired as exc:
                self.emit("waiting_for_approval", step=step, status="WAITING_FOR_INPUT", message=str(exc))
                return self.summary(completed=False, reason=str(exc), requires_user_approval=True)
            except AdapterError as exc:
                # A small local model can hallucinate a path or action. Return
                # the actual policy error so it can recover from the repository
                # state rather than terminating a useful proof on one mistake.
                reason = str(exc)
                self._malformed_actions += 1
                self.emit("rejected", step=step, status="WORKING", message=reason)
                messages.append(
                    {
                        "role": "assistant",
                        "content": response,
                    }
                )
                self.append_tool_result(messages, False, action, **self.rejected_action_payload(action, params, reason))
                if self._malformed_actions >= self.config.max_malformed_actions:
                    reason = f"Malformed or unsafe action limit reached: {reason}"
                    self.emit("blocked", step=step, status="BLOCKED", message=reason)
                    return self.summary(completed=False, reason=reason)
                continue
            self._malformed_actions = 0
            # Do not replay Qwen's speculative extra fenced blocks into context.
            # The next turn sees only the one action the adapter actually ran.
            messages.append(
                {
                    "role": "assistant",
                    "content": json.dumps({"action": action, "arguments": params}),
                }
            )
            if action == "blocked":
                self.emit("blocked", step=step, status="BLOCKED", message=result["reason"])
                return self.summary(completed=False, reason=result["reason"], worker_reported_blocked=True)
            if action == "finish":
                if not self.completion_requirements_met():
                    reason = "Finish rejected: required verification commands have not passed yet. Continue with the required repository work."
                    self.emit("rejected", step=step, status="WORKING", message=reason)
                    self.append_tool_result(messages, False, "finish", error=reason)
                    continue
                verification = self.verify_packet()
                if not verification["passed"]:
                    reason = "Packet verification failed: " + "; ".join(verification["failures"])
                    self.emit("rejected", step=step, status="WORKING", message=reason)
                    self.append_tool_result(messages, False, "finish", error=reason)
                    continue
                self.emit("completed", step=step, status="COMPLETE", message="Local Qwen adapter completed.")
                return self.summary(completed=True, report=result["report"], verification=verification)
            self.append_tool_result(messages, True, action, result=result)
            if action in {"list", "read", "search", "inspect_test_output"}:
                self._no_progress_actions += 1
                if self._no_progress_actions > self.config.max_no_progress_actions:
                    reason = "No-progress action limit reached; Qwen inspected repeatedly without editing or executing verification."
                    self.emit("blocked", step=step, status="BLOCKED", message=reason)
                    return self.summary(completed=False, reason=reason)
            else:
                self._no_progress_actions = 0
            if action in {"create", "edit", "patch"}:
                auto_results = self.auto_verify_after_mutation()
                if auto_results:
                    self.emit(
                        "auto_verification",
                        step=step,
                        status="WORKING",
                        message="Ran exact packet-approved verification immediately after mutation.",
                        results=auto_results,
                    )
        reason = f"Worker exceeded the {self.config.max_steps}-step limit."
        self.emit("blocked", status="STALLED", message=reason)
        return self.summary(completed=False, reason=reason)

    def summary(self, completed: bool, **extra: Any) -> dict[str, Any]:
        return {
            "completed": completed,
            "repo": str(self.config.repo),
            "events": str(self.event_path),
            "files_read": sorted(self.files_read),
            "files_changed": sorted(self.files_changed),
            "commands": self.commands,
            "inspected_commands": sorted(self.inspected_commands),
            "final_test_passed": self.final_test_passed,
            **extra,
        }


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the strict local Qwen JSON tool adapter.")
    parser.add_argument("--repo", required=True, type=Path)
    parser.add_argument("--task", required=True)
    parser.add_argument("--model", default="qwen2.5-coder:3b")
    parser.add_argument("--max-steps", type=int, default=24)
    parser.add_argument("--events", type=Path)
    args = parser.parse_args()
    adapter = LocalQwenAdapter(
        AdapterConfig(repo=args.repo, model=args.model, max_steps=args.max_steps, event_path=args.events)
    )
    summary = adapter.run(args.task)
    print(json.dumps(summary, indent=2, ensure_ascii=True))
    return 0 if summary["completed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
