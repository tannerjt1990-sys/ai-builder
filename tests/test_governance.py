import unittest

from governance import GovernanceError, MASTER_BUILD_CHARTER_VERSION, validate_packet_set, validate_task_packet


def packet(**overrides):
    value = {
        "packet_id": "packet-1",
        "plan_id": "plan-1",
        "repo_id": "repo-1",
        "contract_version": "1.0.0",
        "charter_version": MASTER_BUILD_CHARTER_VERSION,
        "owner": "ollama",
        "allowed_files": ["src/task.py"],
        "forbidden_scope": ["all other files"],
        "acceptance_criteria": ["unit test passes"],
        "verification": {"required_commands": ["python -m unittest"]},
        "escalation_conditions": ["test remains failing"],
        "workspace": {"mode": "isolated-worktree"},
        "git_checkpoint": {"required_after_verification": True},
    }
    value.update(overrides)
    return value


class GovernanceTests(unittest.TestCase):
    def validate(self, value):
        validate_task_packet(value, plan_id="plan-1", repo_id="repo-1", contract_version="1.0.0", workers=("codex", "claude", "grok", "ollama"))

    def test_valid_packet_is_provider_neutral(self):
        self.validate(packet(owner="grok"))

    def test_packet_cannot_cross_plan_or_repo(self):
        with self.assertRaisesRegex(GovernanceError, "plan_id"):
            self.validate(packet(plan_id="other-plan"))
        with self.assertRaisesRegex(GovernanceError, "repo_id"):
            self.validate(packet(repo_id="other-repo"))

    def test_protected_actions_require_explicit_approval(self):
        with self.assertRaisesRegex(GovernanceError, "explicit approval"):
            self.validate(packet(protected_actions=["delete"]))
        self.validate(packet(protected_actions=["delete"], approval_state="approved"))

    def test_overlapping_edit_ownership_is_rejected(self):
        second = packet(packet_id="packet-2")
        with self.assertRaisesRegex(GovernanceError, "overlaps"):
            validate_packet_set([packet(), second])


if __name__ == "__main__":
    unittest.main()
