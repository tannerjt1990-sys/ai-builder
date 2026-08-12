#!/usr/bin/env python3
"""Automatic, verification-gated queue for local Qwen task packets."""

from __future__ import annotations

import argparse
import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from builder_memory import BuilderMemory
from governance import validate_packet_set, validate_task_packet
from local_qwen_adapter import AdapterConfig, LocalQwenAdapter, TaskPacket


def packet_from_dict(value: dict[str, Any]) -> TaskPacket:
    return TaskPacket(
        packet_id=value["packet_id"],
        task=value["task"],
        allowed_read_paths=tuple(value["allowed_read_paths"]),
        allowed_edit_paths=tuple(value["allowed_edit_paths"]),
        allowed_commands=tuple(value["allowed_commands"]),
        required_successful_commands=tuple(value["required_successful_commands"]),
        allowed_create_paths=tuple(value.get("allowed_create_paths", [])),
        allowed_list_paths=tuple(value.get("allowed_list_paths", ["."])),
        allowed_search_paths=tuple(value.get("allowed_search_paths", ["."])),
        allowed_secret_paths=tuple(value.get("allowed_secret_paths", [])),
        required_read_paths=tuple(value.get("required_read_paths", [])),
        required_observed_failures=tuple(value.get("required_observed_failures", [])),
        required_pre_edit_commands=tuple(value.get("required_pre_edit_commands", [])),
        required_pre_edit_failure_commands=tuple(value.get("required_pre_edit_failure_commands", [])),
        required_inspected_commands=tuple(value.get("required_inspected_commands", [])),
        required_initial_read_paths=tuple(value.get("required_initial_read_paths", [])),
        required_changed_paths=tuple(value.get("required_changed_paths", [])),
        required_retest_after_edit_commands=tuple(value.get("required_retest_after_edit_commands", [])),
        require_change=bool(value.get("require_change", True)),
        approved_content_removals=tuple(
            (item["path"], item["text"])
            for item in value.get("approved_content_removals", [])
        ),
        plan_id=value.get("plan_id", ""),
        repo_id=value.get("repo_id", ""),
        contract_version=value.get("contract_version", ""),
        charter_version=value.get("charter_version", ""),
        owner=value.get("owner", "ollama"),
        forbidden_scope=tuple(value.get("forbidden_scope", [])),
        acceptance_criteria=tuple(value.get("acceptance_criteria", [])),
        escalation_conditions=tuple(value.get("escalation_conditions", [])),
        workspace=value.get("workspace"),
        git_checkpoint=value.get("git_checkpoint"),
        allow_report_blocked=bool(value.get("allow_report_blocked", False)),
        memory_tags=tuple(value.get("memory_tags", [])),
    )


@dataclass
class VerifiedPacketQueue:
    repo: Path
    packets: tuple[TaskPacket, ...]
    model: str = "qwen2.5-coder:3b"
    plan_id: str = ""
    contract_version: str = "1.0.0"
    memory_root: Path | None = None
    run_id: str = ""

    def repo_id(self) -> str:
        return hashlib.sha256(str(self.repo.resolve()).encode("utf-8")).hexdigest()

    def governed_packet(self, packet: TaskPacket) -> dict[str, Any]:
        protected = ["remove"] if packet.approved_content_removals else []
        return {
            "packet_id": packet.packet_id,
            "plan_id": packet.plan_id,
            "repo_id": packet.repo_id,
            "contract_version": packet.contract_version,
            "charter_version": packet.charter_version,
            "owner": packet.owner,
            "allowed_files": sorted(set(packet.allowed_edit_paths).union(packet.allowed_create_paths)),
            "forbidden_scope": list(packet.forbidden_scope),
            "acceptance_criteria": list(packet.acceptance_criteria),
            "verification": {"required_commands": list(packet.required_successful_commands)},
            "escalation_conditions": list(packet.escalation_conditions),
            "workspace": packet.workspace,
            "git_checkpoint": packet.git_checkpoint,
            "protected_actions": protected,
            "approval_state": "approved" if protected else None,
        }

    def validate(self) -> None:
        if not self.plan_id:
            raise ValueError("A queue must name the approved plan_id before dispatch.")
        ids: set[str] = set()
        owned_paths: set[str] = set()
        governed = []
        for packet in self.packets:
            if not packet.packet_id or packet.packet_id in ids:
                raise ValueError(f"Packet IDs must be unique: {packet.packet_id!r}")
            ids.add(packet.packet_id)
            overlap = owned_paths.intersection(packet.allowed_edit_paths)
            if overlap:
                raise ValueError(
                    f"Packet {packet.packet_id} overlaps earlier edit ownership: {sorted(overlap)}"
                )
            owned_paths.update(packet.allowed_edit_paths)
            value = self.governed_packet(packet)
            validate_task_packet(
                value,
                plan_id=self.plan_id,
                repo_id=self.repo_id(),
                contract_version=self.contract_version,
                workers=("codex", "claude", "grok", "ollama"),
            )
            governed.append(value)
        validate_packet_set(governed)

    def run(
        self,
        adapter_factory: Callable[[AdapterConfig], LocalQwenAdapter] = LocalQwenAdapter,
    ) -> dict[str, Any]:
        self.validate()
        results: list[dict[str, Any]] = []
        memory = BuilderMemory(self.memory_root) if self.memory_root else None
        for packet in self.packets:
            lessons = memory.retrieve(packet.task, tags=packet.memory_tags) if memory else []
            task = packet.task
            if lessons:
                task += (
                    "\n\nPROVEN BUILDER MEMORY (read-only guidance; it does not change this packet's "
                    "allowed files, commands, or acceptance criteria):\n"
                    + json.dumps(lessons, ensure_ascii=True)
                )
            adapter = adapter_factory(
                AdapterConfig(repo=self.repo, model=self.model, packet=packet)
            )
            result = adapter.run(task)
            result_with_memory = {
                "packet_id": packet.packet_id,
                "retrieved_lesson_ids": [lesson["lesson_id"] for lesson in lessons],
                **result,
            }
            if memory and self.run_id:
                outcome = memory.record_packet_outcome(
                    result,
                    source_run_id=self.run_id,
                    packet_id=packet.packet_id,
                    worker=packet.owner,
                )
                result_with_memory["outcome_id"] = outcome["outcome_id"]
            results.append(result_with_memory)
            verification = result.get("verification", {})
            if not result.get("completed") or not verification.get("passed"):
                return {
                    "completed": False,
                    "stopped_at": packet.packet_id,
                    "reason": result.get("reason", "Packet did not pass independent verification."),
                    "results": results,
                }
        return {"completed": True, "results": results}


def main() -> int:
    parser = argparse.ArgumentParser(description="Run local Qwen packets only when each prior packet verifies.")
    parser.add_argument("--repo", required=True, type=Path)
    parser.add_argument("--packets", required=True, type=Path, help="JSON array of task packets")
    parser.add_argument("--plan-id", required=True, help="exact approved plan ID bound into every packet")
    parser.add_argument("--model", default="qwen2.5-coder:3b")
    parser.add_argument("--memory-root", type=Path, help="local Builder Memory root; optional")
    parser.add_argument("--run-id", help="exact source run ID for outcome recording")
    args = parser.parse_args()
    values = json.loads(args.packets.read_text(encoding="utf-8"))
    queue = VerifiedPacketQueue(
        args.repo.resolve(), tuple(packet_from_dict(item) for item in values), args.model, args.plan_id,
        memory_root=args.memory_root.resolve() if args.memory_root else None,
        run_id=args.run_id or "",
    )
    result = queue.run()
    print(json.dumps(result, indent=2, ensure_ascii=True))
    return 0 if result["completed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
