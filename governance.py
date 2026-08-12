"""Provider-neutral validation for AI Builder's Master Build Charter."""

from __future__ import annotations

from typing import Any, Iterable

MASTER_BUILD_CHARTER_VERSION = "1.2.0"
REQUIRED_PACKET_FIELDS = frozenset({
    "packet_id", "plan_id", "repo_id", "contract_version", "charter_version",
    "owner", "allowed_files", "forbidden_scope", "acceptance_criteria",
    "verification", "escalation_conditions", "workspace", "git_checkpoint",
})
PROTECTED_ACTIONS = frozenset({
    "delete", "remove", "move", "rename", "overwrite_user_data",
    "install_dependency", "change_credentials", "broad_refactor",
})


class GovernanceError(ValueError):
    """A task packet cannot be safely dispatched under the Master Build Charter."""


def validate_task_packet(
    packet: dict[str, Any], *, plan_id: str, repo_id: str, contract_version: str,
    workers: Iterable[str],
) -> None:
    """Reject a packet before any provider receives it when controls are incomplete."""
    missing = sorted(REQUIRED_PACKET_FIELDS.difference(packet))
    if missing:
        raise GovernanceError("missing packet fields: " + ", ".join(missing))
    if packet["plan_id"] != plan_id:
        raise GovernanceError("packet plan_id does not match the approved plan")
    if packet["repo_id"] != repo_id:
        raise GovernanceError("packet repo_id does not match the target repository")
    if packet["contract_version"] != contract_version:
        raise GovernanceError("packet contract_version does not match the frozen contract")
    if packet["charter_version"] != MASTER_BUILD_CHARTER_VERSION:
        raise GovernanceError("packet charter_version does not match the Master Build Charter")
    if packet["owner"] not in set(workers):
        raise GovernanceError("packet owner is not an approved worker")
    for name in ("allowed_files", "forbidden_scope", "acceptance_criteria", "escalation_conditions"):
        if not isinstance(packet[name], list) or not packet[name]:
            raise GovernanceError(f"packet {name} must be a non-empty list")
    verification = packet["verification"]
    if not isinstance(verification, dict) or not verification.get("required_commands"):
        raise GovernanceError("packet verification must name required commands")
    if not isinstance(packet["workspace"], dict) or not packet["workspace"].get("mode"):
        raise GovernanceError("packet workspace must identify an isolated work mode")
    if not isinstance(packet["git_checkpoint"], dict) or "required_after_verification" not in packet["git_checkpoint"]:
        raise GovernanceError("packet git_checkpoint must state its post-verification requirement")
    protected = set(packet.get("protected_actions", []))
    unsupported = protected.difference(PROTECTED_ACTIONS)
    if unsupported:
        raise GovernanceError("unknown protected actions: " + ", ".join(sorted(unsupported)))
    if protected and packet.get("approval_state") != "approved":
        raise GovernanceError("protected actions require explicit approval before dispatch")


def validate_packet_set(packets: Iterable[dict[str, Any]]) -> None:
    """Prevent two active packets from editing the same declared file."""
    owners: dict[str, str] = {}
    for packet in packets:
        packet_id = packet.get("packet_id", "<unnamed>")
        for path in packet.get("allowed_files", []):
            if path in owners:
                raise GovernanceError(
                    f"packet {packet_id} overlaps editable ownership with {owners[path]}: {path}"
                )
            owners[path] = packet_id
