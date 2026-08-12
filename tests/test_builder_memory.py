import json
import tempfile
import unittest
from pathlib import Path

from builder_memory import BuilderMemory, MemoryValidationError


def proven_lesson(**overrides):
    lesson = {
        "source_run_id": "run-123",
        "packet_id": "packet-123",
        "worker": "ollama",
        "task_summary": "Add keyboard focus styling to a React control.",
        "tags": ["react", "accessibility", "focus"],
        "attempt_summary": "Inspected the component and stylesheet.",
        "blocker_summary": "",
        "repair_summary": "Used focus-visible rather than a mouse-only class.",
        "lesson": "Use :focus-visible for keyboard focus, then run the UI build.",
        "when_not_to_use": "Do not replace a component-specific focus requirement.",
        "evidence": {
            "verification_passed": True,
            "commands": ["npm run build"],
            "changed_files": ["ui/src/styles.css"],
            "artifact_paths": ["verification.json"],
        },
    }
    lesson.update(overrides)
    return lesson


class BuilderMemoryTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.memory = BuilderMemory(Path(self.tempdir.name))

    def test_proven_lesson_is_persisted_with_a_generated_identity(self):
        saved = self.memory.add_lesson(proven_lesson())
        self.assertTrue(saved["lesson_id"].startswith("lesson_"))
        self.assertEqual("1.0.0", saved["schema_version"])
        self.assertEqual("proven", saved["status"])
        records = [json.loads(line) for line in self.memory.lessons_path.read_text(encoding="utf-8").splitlines()]
        self.assertEqual([saved["lesson_id"]], [record["lesson_id"] for record in records])

    def test_unverified_or_traversing_evidence_is_rejected(self):
        with self.assertRaisesRegex(MemoryValidationError, "verification_passed"):
            self.memory.add_lesson(proven_lesson(evidence={"verification_passed": False, "commands": ["npm run build"], "changed_files": [], "artifact_paths": []}))
        with self.assertRaisesRegex(MemoryValidationError, "artifact_paths"):
            self.memory.add_lesson(proven_lesson(evidence={"verification_passed": True, "commands": ["npm run build"], "changed_files": [], "artifact_paths": ["../secret.txt"]}))
        with self.assertRaisesRegex(MemoryValidationError, "changed_files"):
            self.memory.add_lesson(proven_lesson(evidence={"verification_passed": True, "commands": ["npm run build"], "changed_files": ["C:\\outside.txt"], "artifact_paths": []}))

    def test_retrieval_returns_only_proven_safe_and_relevant_lessons(self):
        focus = self.memory.add_lesson(proven_lesson())
        self.memory.add_lesson(proven_lesson(
            source_run_id="run-rejected",
            status="rejected",
            task_summary="A rejected old approach.",
            tags=["react", "focus"],
            lesson="This must never be sent to a worker.",
        ))
        api = self.memory.add_lesson(proven_lesson(
            source_run_id="run-api",
            task_summary="Add a typed local API endpoint.",
            tags=["api", "typescript"],
            lesson="Validate the request and run API tests.",
        ))

        results = self.memory.retrieve("Improve React keyboard focus", tags=["react", "focus"], limit=5)
        self.assertEqual([focus["lesson_id"]], [item["lesson_id"] for item in results])
        self.assertNotIn(api["lesson_id"], [item["lesson_id"] for item in results])
        self.assertEqual({"lesson_id", "task_summary", "lesson", "when_not_to_use", "tags", "source_run_id"}, set(results[0]))

    def test_limit_is_bounded_to_five(self):
        for index in range(7):
            self.memory.add_lesson(proven_lesson(source_run_id=f"run-{index}", packet_id=f"packet-{index}", task_summary=f"React focus repair {index}", tags=["react", "focus"], lesson=f"Lesson {index}"))
        results = self.memory.retrieve("React focus repair", tags=["react", "focus"], limit=999)
        self.assertEqual(5, len(results))

    def test_packet_ingestion_requires_independent_completion_and_uses_real_evidence(self):
        with self.assertRaisesRegex(MemoryValidationError, "completion"):
            self.memory.record_verified_packet(
                {"completed": False, "verification": {"passed": False}},
                source_run_id="run-1", packet_id="packet-1", worker="ollama",
                task_summary="Nope", tags=["testing"], attempt_summary="Tried",
                blocker_summary="Blocked", repair_summary="", lesson="Do not save this",
                when_not_to_use="Always",
            )

        saved = self.memory.record_verified_packet(
            {
                "completed": True,
                "verification": {"passed": True},
                "files_changed": ["ui/src/styles.css"],
                "commands": [
                    {"command": "npm run build", "exit_code": 0},
                    {"command": "npm run test", "exit_code": 1},
                ],
            },
            source_run_id="run-2", packet_id="packet-2", worker="ollama",
            task_summary="Fix keyboard focus", tags=["react", "accessibility"],
            attempt_summary="Edited focus ring", blocker_summary="", repair_summary="Build passed",
            lesson="Keep keyboard focus visible.", when_not_to_use="Do not override explicit design requirements.",
            artifact_paths=["verification.json"],
        )
        self.assertEqual(["npm run build"], saved["evidence"]["commands"])

    def test_profile_uses_only_recorded_terminal_outcomes(self):
        complete = {
            "completed": True,
            "verification": {"passed": True},
            "files_changed": ["ui/src/styles.css"],
            "commands": [{"command": "npm run build", "exit_code": 0}],
        }
        blocked = {
            "completed": False,
            "reason": "No-progress guard stopped the packet.",
            "verification": {"passed": False},
            "files_changed": [],
            "commands": [],
        }
        self.memory.record_packet_outcome(complete, source_run_id="run-complete", packet_id="packet-complete", worker="ollama")
        self.memory.record_packet_outcome(blocked, source_run_id="run-blocked", packet_id="packet-blocked", worker="ollama", escalated_to="grok")
        profile = self.memory.worker_profile("ollama")
        self.assertEqual(2, profile["attempts"])
        self.assertEqual(1, profile["verified_completions"])
        self.assertEqual(1, profile["blocked"])
        self.assertEqual(0.5, profile["local_completion_rate"])
        self.assertEqual({"grok": 1}, profile["escalations"])

    def test_verified_outcome_requires_observed_successful_command(self):
        with self.assertRaisesRegex(MemoryValidationError, "successful command"):
            self.memory.record_packet_outcome(
                {"completed": True, "verification": {"passed": True}, "files_changed": [], "commands": []},
                source_run_id="run", packet_id="packet", worker="ollama",
            )


if __name__ == "__main__":
    unittest.main()
