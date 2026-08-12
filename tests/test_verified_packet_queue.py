import hashlib
import tempfile
import unittest
from pathlib import Path

from builder_memory import BuilderMemory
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

    def test_queue_injects_only_safe_proven_memory_as_read_only_context(self):
        memory_root = Path(self.tempdir.name) / "memory"
        memory = BuilderMemory(memory_root)
        proven = memory.add_lesson({
            "source_run_id": "source-run",
            "packet_id": "source-packet",
            "worker": "ollama",
            "task_summary": "Repair a React button focus state.",
            "tags": ["react", "focus"],
            "attempt_summary": "Read source and test.",
            "blocker_summary": "",
            "repair_summary": "Used focus-visible.",
            "lesson": "Use focus-visible and rerun the targeted test.",
            "when_not_to_use": "Do not override explicit component requirements.",
            "evidence": {"verification_passed": True, "commands": ["npm test"], "changed_files": ["button.tsx"], "artifact_paths": ["verification.json"]},
        })
        memory.add_lesson({
            "source_run_id": "rejected-run",
            "packet_id": "rejected-packet",
            "worker": "ollama",
            "status": "rejected",
            "task_summary": "Old React focus approach.",
            "tags": ["react", "focus"],
            "attempt_summary": "Tried it.",
            "blocker_summary": "Failed.",
            "repair_summary": "",
            "lesson": "REJECTED LESSON MUST NOT APPEAR.",
            "when_not_to_use": "Always.",
            "evidence": {"verification_passed": False, "commands": ["npm test"], "changed_files": [], "artifact_paths": []},
        })
        seen_tasks = []

        class FakeAdapter:
            def __init__(self, config):
                self.config = config

            def run(self, task):
                seen_tasks.append(task)
                return {"completed": True, "verification": {"passed": True}}

        queued = packet("one", "one.js", self.repo)
        queued = TaskPacket(**{**queued.__dict__, "task": "Repair React focus behavior.", "memory_tags": ("react", "focus")})
        result = VerifiedPacketQueue(self.repo, (queued,), plan_id="test-plan", memory_root=memory_root).run(FakeAdapter)
        self.assertTrue(result["completed"])
        self.assertIn(proven["lesson_id"], seen_tasks[0])
        self.assertIn("read-only guidance", seen_tasks[0])
        self.assertNotIn("REJECTED LESSON", seen_tasks[0])
        self.assertEqual([proven["lesson_id"]], result["results"][0]["retrieved_lesson_ids"])

    def test_queue_records_a_profile_outcome_only_when_given_an_exact_run_id(self):
        memory_root = Path(self.tempdir.name) / "memory"

        class FakeAdapter:
            def __init__(self, config):
                self.config = config

            def run(self, _task):
                return {
                    "completed": True,
                    "verification": {"passed": True},
                    "files_changed": ["one.js"],
                    "commands": [{"command": "npm run test:all", "exit_code": 0}],
                }

        result = VerifiedPacketQueue(
            self.repo, (packet("one", "one.js", self.repo),), plan_id="test-plan",
            memory_root=memory_root, run_id="run-verified-001",
        ).run(FakeAdapter)
        self.assertTrue(result["results"][0]["outcome_id"].startswith("outcome_"))
        profile = BuilderMemory(memory_root).worker_profile("ollama")
        self.assertEqual(1, profile["attempts"])
        self.assertEqual(1, profile["verified_completions"])
