"""Local, verification-gated Builder Memory.

This module deliberately stores compact lessons, not raw conversations.  It is
safe to use before a local worker packet because retrieval never changes packet
permissions and proven lessons are accepted only with recorded test evidence.
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, Iterable


SCHEMA_VERSION = "1.0.0"
MAX_RETRIEVAL = 5
VALID_WORKERS = frozenset({"ollama", "grok", "codex", "claude"})
PUBLIC_FIELDS = ("lesson_id", "task_summary", "lesson", "when_not_to_use", "tags", "source_run_id")
REQUIRED_TEXT_FIELDS = (
    "source_run_id", "packet_id", "worker", "task_summary", "attempt_summary",
    "blocker_summary", "repair_summary", "lesson", "when_not_to_use",
)
WORD_PATTERN = re.compile(r"[a-z0-9][a-z0-9_-]*", re.IGNORECASE)


class MemoryValidationError(ValueError):
    """A proposed lesson lacks the evidence required by the frozen contract."""


def _words(value: str) -> set[str]:
    return set(WORD_PATTERN.findall(value.lower()))


def _normal_tags(values: Iterable[Any]) -> list[str]:
    if not isinstance(values, (list, tuple)):
        raise MemoryValidationError("tags must be a list")
    tags: list[str] = []
    for value in values:
        if not isinstance(value, str):
            raise MemoryValidationError("tags must contain strings")
        tag = value.strip().lower()
        if not tag or not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", tag):
            raise MemoryValidationError("tags must be stable lowercase tokens")
        if tag not in tags:
            tags.append(tag)
    return tags


def _safe_relative(path: Any, field: str) -> str:
    if not isinstance(path, str) or not path.strip():
        raise MemoryValidationError(f"{field} must contain non-empty relative paths")
    normalized = path.replace("\\", "/")
    candidate = PurePosixPath(normalized)
    windows_candidate = PureWindowsPath(path)
    if candidate.is_absolute() or windows_candidate.is_absolute() or windows_candidate.drive or ".." in candidate.parts or normalized.startswith("/"):
        raise MemoryValidationError(f"{field} must not contain traversal or absolute paths")
    return candidate.as_posix()


class BuilderMemory:
    """Append-only lesson store with deterministic, compact retrieval."""

    def __init__(self, root: Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.lessons_path = self.root / "lessons.jsonl"
        self.outcomes_path = self.root / "outcomes.jsonl"

    def _validate(self, raw: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(raw, dict):
            raise MemoryValidationError("lesson must be an object")
        lesson = dict(raw)
        status = lesson.get("status", "proven")
        if status not in {"proven", "rejected"}:
            raise MemoryValidationError("status must be proven or rejected")
        for field in REQUIRED_TEXT_FIELDS:
            if not isinstance(lesson.get(field), str):
                raise MemoryValidationError(f"{field} must be text")
            lesson[field] = lesson[field].strip()
        if lesson["worker"] not in VALID_WORKERS:
            raise MemoryValidationError("worker is not approved")
        lesson["tags"] = _normal_tags(lesson.get("tags", []))

        evidence = lesson.get("evidence")
        if not isinstance(evidence, dict):
            raise MemoryValidationError("evidence must be an object")
        passed = evidence.get("verification_passed")
        if status == "proven" and passed is not True:
            raise MemoryValidationError("proven lessons require evidence.verification_passed true")
        if not isinstance(passed, bool):
            raise MemoryValidationError("evidence.verification_passed must be boolean")
        commands = evidence.get("commands")
        if not isinstance(commands, list) or not commands or not all(isinstance(item, str) and item.strip() for item in commands):
            raise MemoryValidationError("evidence.commands must contain successful command text")
        normalized_evidence: dict[str, Any] = {"verification_passed": passed, "commands": [item.strip() for item in commands]}
        for field in ("changed_files", "artifact_paths"):
            values = evidence.get(field)
            if not isinstance(values, list):
                raise MemoryValidationError(f"evidence.{field} must be a list")
            normalized_evidence[field] = [_safe_relative(item, f"evidence.{field}") for item in values]

        lesson["status"] = status
        lesson["evidence"] = normalized_evidence
        lesson["lesson_id"] = lesson.get("lesson_id") or f"lesson_{uuid.uuid4()}"
        lesson["schema_version"] = SCHEMA_VERSION
        lesson["created_at"] = lesson.get("created_at") or datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        return lesson

    def add_lesson(self, raw: dict[str, Any]) -> dict[str, Any]:
        lesson = self._validate(raw)
        with self.lessons_path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(lesson, ensure_ascii=True, sort_keys=True) + "\n")
        return lesson

    def record_verified_packet(
        self,
        result: dict[str, Any],
        *,
        source_run_id: str,
        packet_id: str,
        worker: str,
        task_summary: str,
        tags: Iterable[str],
        attempt_summary: str,
        blocker_summary: str,
        repair_summary: str,
        lesson: str,
        when_not_to_use: str,
        artifact_paths: Iterable[str] = (),
    ) -> dict[str, Any]:
        """Persist a lesson only after the adapter reports independent success.

        This is the bridge the foreman uses after a packet or escalation. It
        intentionally derives command and changed-file evidence from the adapter
        result instead of trusting a worker-written summary.
        """
        verification = result.get("verification") if isinstance(result, dict) else None
        if not result.get("completed") or not isinstance(verification, dict) or verification.get("passed") is not True:
            raise MemoryValidationError("verified packet completion is required before recording a proven lesson")
        commands = result.get("commands", [])
        if not isinstance(commands, list):
            raise MemoryValidationError("verified packet command evidence is missing")
        successful = [
            item["command"].strip()
            for item in commands
            if isinstance(item, dict) and item.get("exit_code") == 0
            and isinstance(item.get("command"), str) and item["command"].strip()
        ]
        if not successful:
            raise MemoryValidationError("verified packet has no successful command evidence")
        changed_files = result.get("files_changed", [])
        if not isinstance(changed_files, list):
            raise MemoryValidationError("verified packet changed-file evidence is missing")
        return self.add_lesson({
            "source_run_id": source_run_id,
            "packet_id": packet_id,
            "worker": worker,
            "task_summary": task_summary,
            "tags": list(tags),
            "attempt_summary": attempt_summary,
            "blocker_summary": blocker_summary,
            "repair_summary": repair_summary,
            "lesson": lesson,
            "when_not_to_use": when_not_to_use,
            "evidence": {
                "verification_passed": True,
                "commands": successful,
                "changed_files": changed_files,
                "artifact_paths": list(artifact_paths),
            },
        })

    def record_packet_outcome(
        self,
        result: dict[str, Any],
        *,
        source_run_id: str,
        packet_id: str,
        worker: str,
        escalated_to: str | None = None,
    ) -> dict[str, Any]:
        """Append a factual terminal packet outcome for later profile calculation."""
        if not isinstance(source_run_id, str) or not source_run_id.strip():
            raise MemoryValidationError("outcome source_run_id is required")
        if not isinstance(packet_id, str) or not packet_id.strip():
            raise MemoryValidationError("outcome packet_id is required")
        if worker not in VALID_WORKERS:
            raise MemoryValidationError("outcome worker is not approved")
        if escalated_to is not None and escalated_to not in VALID_WORKERS:
            raise MemoryValidationError("outcome escalated_to is not approved")
        verification = result.get("verification") if isinstance(result, dict) else None
        passed = bool(isinstance(verification, dict) and verification.get("passed") is True)
        completed = bool(isinstance(result, dict) and result.get("completed") is True)
        status = "verified_complete" if completed and passed else "blocked"
        raw_commands = result.get("commands", []) if isinstance(result, dict) else []
        commands = [
            {"command": item["command"], "exit_code": item.get("exit_code")}
            for item in raw_commands
            if isinstance(item, dict) and isinstance(item.get("command"), str)
            and isinstance(item.get("exit_code"), int)
        ]
        if status == "verified_complete" and not any(item["exit_code"] == 0 for item in commands):
            raise MemoryValidationError("verified outcome needs an observed successful command")
        changed_files = result.get("files_changed", []) if isinstance(result, dict) else []
        if not isinstance(changed_files, list):
            raise MemoryValidationError("outcome changed files must be a list")
        record = {
            "outcome_id": f"outcome_{uuid.uuid4()}",
            "schema_version": "1.1.0",
            "created_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
            "source_run_id": source_run_id.strip(),
            "packet_id": packet_id.strip(),
            "worker": worker,
            "status": status,
            "verification_passed": passed,
            "commands": commands,
            "changed_files": [_safe_relative(path, "outcome.changed_files") for path in changed_files],
            "reason": "" if status == "verified_complete" else str(result.get("reason", "Packet did not independently verify.")),
            "escalated_to": escalated_to,
        }
        with self.outcomes_path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(record, ensure_ascii=True, sort_keys=True) + "\n")
        return record

    def worker_profile(self, worker: str) -> dict[str, Any]:
        """Derive a conservative report card from valid persisted outcomes only."""
        if worker not in VALID_WORKERS:
            raise MemoryValidationError("profile worker is not approved")
        attempts = completed = blocked = 0
        escalations: dict[str, int] = {}
        if self.outcomes_path.exists():
            for line in self.outcomes_path.read_text(encoding="utf-8").splitlines():
                try:
                    outcome = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(outcome, dict) or outcome.get("worker") != worker:
                    continue
                if outcome.get("status") not in {"verified_complete", "blocked"}:
                    continue
                if not isinstance(outcome.get("verification_passed"), bool):
                    continue
                attempts += 1
                if outcome["status"] == "verified_complete":
                    completed += 1
                else:
                    blocked += 1
                target = outcome.get("escalated_to")
                if isinstance(target, str) and target in VALID_WORKERS:
                    escalations[target] = escalations.get(target, 0) + 1
        return {
            "worker": worker,
            "attempts": attempts,
            "verified_completions": completed,
            "blocked": blocked,
            "local_completion_rate": (completed / attempts) if attempts else None,
            "escalations": dict(sorted(escalations.items())),
        }

    def _records(self) -> list[dict[str, Any]]:
        if not self.lessons_path.exists():
            return []
        records: list[dict[str, Any]] = []
        for line in self.lessons_path.read_text(encoding="utf-8").splitlines():
            try:
                value = json.loads(line)
                if isinstance(value, dict):
                    records.append(value)
            except json.JSONDecodeError:
                continue
        return records

    def retrieve(self, task: str, *, tags: Iterable[str] = (), limit: int = MAX_RETRIEVAL) -> list[dict[str, Any]]:
        requested_tags = set(_normal_tags(list(tags)))
        task_words = _words(task) if isinstance(task, str) else set()
        safe_limit = min(max(int(limit), 0), MAX_RETRIEVAL)
        candidates: list[tuple[tuple[int, int, str], dict[str, Any]]] = []
        seen: set[str] = set()
        for lesson in self._records():
            try:
                valid = self._validate(lesson)
            except MemoryValidationError:
                continue
            if valid["status"] != "proven" or valid["lesson_id"] in seen:
                continue
            lesson_tags = set(valid["tags"])
            tag_score = len(requested_tags.intersection(lesson_tags))
            word_score = len(task_words.intersection(_words(valid["task_summary"] + " " + valid["lesson"])))
            if requested_tags and tag_score == 0:
                continue
            if not requested_tags and word_score == 0:
                continue
            seen.add(valid["lesson_id"])
            public = {field: valid[field] for field in PUBLIC_FIELDS}
            candidates.append(((tag_score, word_score, valid["created_at"]), public))
        candidates.sort(key=lambda item: item[0], reverse=True)
        return [item[1] for item in candidates[:safe_limit]]
