import hashlib
import tempfile
import unittest
from pathlib import Path

from local_qwen_adapter import TaskPacket
from verified_packet_queue import VerifiedPacketQueue
from governance import MASTER_BUILD_CHARTER_VERSION


def packet(packet_id, file_name, repo, plan_id="test-plan"):
    return TaskPacket(
        packet_id=packet_id,
        task=f"Work only on {file_name}.",
        allowed_read_paths=(file_name,),
        allowed_edit_paths=(file_name,),
        allowed_commands=("npm test", "npm run test:all"),
        required_successful_commands=("npm run test:all",),
        plan_id=plan_id,
        repo_id=hashlib.sha256(str(repo.resolve()).encode("utf-8")).hexdigest(),
        contract_version="1.0.0",
        charter_version=MASTER_BUILD_CHARTER_VERSION,
        forbidden_scope=("all other files",),
        acceptance_criteria=("required test passes",),
        escalation_conditions=("test remains failing",),
        workspace={"mode": "disposable-proof"},
        git_checkpoint={"required_after_verification": True},
    )


class VerifiedPacketQueueTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.repo = Path(self.tempdir.name) / "repo"
        self.repo.mkdir()

    def test_rejects_overlapping_edit_ownership_before_dispatch(self):
        queue = VerifiedPacketQueue(self.repo, (packet("one", "src.js", self.repo), packet("two", "src.js", self.repo)), plan_id="test-plan")
        with self.assertRaisesRegex(ValueError, "overlaps"):
            queue.validate()

    def test_advances_automatically_only_after_verified_packet(self):
        dispatched = []

        class FakeAdapter:
            def __init__(self, config):
                self.config = config

            def run(self, _task):
                dispatched.append(self.config.packet.packet_id)
                return {
                    "completed": True,
                    "verification": {"passed": True},
                    "events": "fake.jsonl",
                }

        queue = VerifiedPacketQueue(self.repo, (packet("one", "one.js", self.repo), packet("two", "two.js", self.repo)), plan_id="test-plan")
        result = queue.run(FakeAdapter)
        self.assertTrue(result["completed"])
        self.assertEqual(["one", "two"], dispatched)

    def test_stops_before_next_packet_when_verification_fails(self):
        dispatched = []

        class FakeAdapter:
            def __init__(self, config):
                self.config = config

            def run(self, _task):
                dispatched.append(self.config.packet.packet_id)
                return {
                    "completed": False,
                    "reason": "Required command did not succeed.",
                    "verification": {"passed": False},
                }

        queue = VerifiedPacketQueue(self.repo, (packet("one", "one.js", self.repo), packet("two", "two.js", self.repo)), plan_id="test-plan")
        result = queue.run(FakeAdapter)
        self.assertFalse(result["completed"])
        self.assertEqual("one", result["stopped_at"])
        self.assertEqual(["one"], dispatched)
