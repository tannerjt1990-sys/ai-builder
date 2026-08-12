import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from local_qwen_adapter import (
    AdapterConfig,
    AdapterError,
    ApprovalRequired,
    LocalQwenAdapter,
    TaskPacket,
)


class LocalQwenAdapterTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.repo = Path(self.tempdir.name) / "repo"
        self.repo.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True)
        (self.repo / "src.js").write_text("export const value = 'old';\n", encoding="utf-8")
        self.events = Path(self.tempdir.name) / "events.jsonl"
        self.adapter = LocalQwenAdapter(AdapterConfig(repo=self.repo, event_path=self.events))

    def test_parses_qwen_name_arguments_json_fence(self):
        action, params = self.adapter.parse_action(
            '```json\n{"name":"read","arguments":{"path":"src.js"}}\n```'
        )
        self.assertEqual("read", action)
        self.assertEqual({"path": "src.js"}, params)

    def test_normalizes_full_builder_action_aliases(self):
        action, params = self.adapter.parse_action('{"action":"read_file","path":"src.js"}')
        self.assertEqual("read", action)
        self.assertEqual("src.js", params["path"])
        action, _ = self.adapter.parse_action('{"action":"report_blocked","reason":"need input"}')
        self.assertEqual("blocked", action)

    def test_uses_only_first_action_when_qwen_bundles_fenced_actions(self):
        action, params = self.adapter.parse_action(
            '```json\n{"action":"list","path":"."}\n```\n'
            '```json\n{"action":"read","path":"outside.txt"}\n```'
        )
        self.assertEqual("list", action)
        self.assertEqual({"action": "list", "path": "."}, params)

    def test_blocks_paths_outside_repo(self):
        with self.assertRaises(AdapterError):
            self.adapter.action_read({"path": "../outside.txt"})
        with self.assertRaises(AdapterError):
            self.adapter.action_read({"path": str((self.repo / "src.js").resolve())})

    def test_lists_and_searches_only_inside_approved_directory(self):
        (self.repo / "nested").mkdir()
        (self.repo / "nested" / "find.js").write_text("export const needle = true;\n", encoding="utf-8")
        listed = self.adapter.action_list({"path": "."})
        self.assertIn({"path": "nested", "kind": "directory"}, listed["entries"])
        found = self.adapter.action_search({"path": ".", "query": "needle"})
        self.assertEqual("nested/find.js", found["matches"][0]["path"])

    def test_blocks_secret_reads_and_symlink_escape(self):
        (self.repo / ".env").write_text("TOKEN=secret\n", encoding="utf-8")
        with self.assertRaisesRegex(AdapterError, "Secret"):
            self.adapter.action_read({"path": ".env"})
        outside = Path(self.tempdir.name) / "outside.txt"
        outside.write_text("nope\n", encoding="utf-8")
        link = self.repo / "escape.txt"
        try:
            link.symlink_to(outside)
        except OSError:
            self.skipTest("Symlink creation is unavailable in this Windows test environment.")
        with self.assertRaises(AdapterError):
            self.adapter.action_read({"path": "escape.txt"})

    def test_edit_requires_one_exact_match_and_audits_change(self):
        result = self.adapter.action_edit(
            {"path": "src.js", "old_text": "'old'", "new_text": "'new'"}
        )
        self.assertEqual({"path": "src.js", "replaced": 1, "approved_removal": False}, result)
        self.assertEqual("export const value = 'new';\n", (self.repo / "src.js").read_text())
        self.assertEqual({"src.js"}, self.adapter.files_changed)

    def test_patch_applies_a_small_exact_anchor_without_full_file_replacement(self):
        result = self.adapter.action_patch(
            {"path": "src.js", "mode": "insert_after", "anchor": "'old'", "content": " as const"}
        )
        self.assertEqual({"path": "src.js", "mode": "insert_after", "approved_removal": False}, result)
        self.assertEqual("export const value = 'old' as const;\n", (self.repo / "src.js").read_text())
        self.assertEqual({"src.js"}, self.adapter.files_changed)

    def test_patch_refuses_implicit_content_removal(self):
        with self.assertRaises(ApprovalRequired):
            self.adapter.action_patch(
                {"path": "src.js", "mode": "replace", "anchor": "'old'", "content": "x"}
            )

    def test_packet_runs_its_exact_retest_immediately_after_a_patch(self):
        packet = TaskPacket(
            packet_id="patch-retest", task="patch then check", allowed_read_paths=("src.js",),
            allowed_edit_paths=("src.js",), allowed_commands=("git status --short",),
            required_successful_commands=("git status --short",),
            required_retest_after_edit_commands=("git status --short",),
        )
        adapter = LocalQwenAdapter(AdapterConfig(repo=self.repo, event_path=self.events, packet=packet))
        adapter.action_patch({"path": "src.js", "mode": "insert_after", "anchor": "'old'", "content": " as const"})
        results = adapter.auto_verify_after_mutation()
        self.assertEqual("git status --short", results[0]["command"])
        self.assertEqual(0, results[0]["exit_code"])
        self.assertFalse(adapter._pending_retest_commands)

    def test_create_requires_packet_ownership_and_creates_only_new_file(self):
        with self.assertRaises(AdapterError):
            self.adapter.action_create({"path": "new.js", "content": "export {};\n"})
        packet = TaskPacket(
            packet_id="create", task="create one file", allowed_read_paths=("src.js",),
            allowed_edit_paths=("src.js",), allowed_commands=("git status --short",),
            required_successful_commands=("git status --short",), allowed_create_paths=("new.js",),
        )
        adapter = LocalQwenAdapter(AdapterConfig(repo=self.repo, event_path=self.events, packet=packet))
        result = adapter.action_create({"path": "new.js", "content": "export const created = true;\n"})
        self.assertTrue(result["created"])
        self.assertIn("new.js", adapter.files_changed)
        with self.assertRaises(AdapterError):
            adapter.action_create({"path": "new.js", "content": "again"})

    def test_blocks_shell_operators_and_non_allowlisted_commands(self):
        with self.assertRaises(AdapterError):
            self.adapter.action_command({"command": "npm test; whoami"})
        with self.assertRaises(AdapterError):
            self.adapter.action_command({"command": "git reset --hard"})

    def test_packet_can_allow_an_exact_python_unittest_command(self):
        packet = TaskPacket(
            packet_id="python-test", task="run one test", allowed_read_paths=("src.js",),
            allowed_edit_paths=("src.js",),
            allowed_commands=("python -m unittest tests.test_panel -v",),
            required_successful_commands=("python -m unittest tests.test_panel -v",),
        )
        adapter = LocalQwenAdapter(AdapterConfig(repo=self.repo, event_path=self.events, packet=packet))
        result = adapter.action_command({"command": "python -m unittest tests.test_panel -v"})
        self.assertIn("exit_code", result)
        with self.assertRaises(AdapterError):
            adapter.action_command({"command": "python -c print(1)"})

    def test_rejects_malformed_unknown_and_wrongly_typed_actions(self):
        with self.assertRaises(AdapterError):
            self.adapter.parse_action('{"action":')
        with self.assertRaisesRegex(AdapterError, "not allowed"):
            self.adapter.execute("unknown_tool", {})
        with self.assertRaisesRegex(AdapterError, "string old_text"):
            self.adapter.action_edit({"path": "src.js", "old_text": 4, "new_text": "new"})

    def test_repair_sequence_accepts_a_small_anchored_patch(self):
        packet = TaskPacket(
            packet_id="patch-repair", task="repair", allowed_read_paths=("src.js",),
            allowed_edit_paths=("src.js",), allowed_commands=("npm test",),
            required_successful_commands=(), required_pre_edit_failure_commands=("npm test",),
            require_change=True,
        )
        adapter = LocalQwenAdapter(AdapterConfig(repo=self.repo, event_path=self.events, packet=packet))
        adapter.commands.append({"command": "npm test", "exit_code": 1})
        adapter.inspected_commands.add("npm test")
        adapter.assert_required_repair_sequence("patch")

    def test_missing_owned_file_uses_create_as_the_next_action(self):
        packet = TaskPacket(
            packet_id="create-next", task="create owned file", allowed_read_paths=("src.js",),
            allowed_edit_paths=("new.js",), allowed_create_paths=("new.js",), allowed_commands=(),
            required_successful_commands=(), required_changed_paths=("new.js",),
        )
        adapter = LocalQwenAdapter(AdapterConfig(repo=self.repo, event_path=self.events, packet=packet))
        self.assertEqual("create", adapter.next_required_action()["action"])
        self.assertIn("do not use edit", adapter.next_action_instruction())

    def test_tool_result_includes_small_patch_recovery_instruction(self):
        packet = TaskPacket(
            packet_id="patch-next", task="repair", allowed_read_paths=("src.js",),
            allowed_edit_paths=("src.js",), allowed_commands=(), required_successful_commands=(),
            required_changed_paths=("src.js",),
        )
        adapter = LocalQwenAdapter(AdapterConfig(repo=self.repo, event_path=self.events, packet=packet))
        messages = [{"role": "system", "content": "protocol"}, {"role": "user", "content": "task"}]
        adapter.append_tool_result(messages, False, "invalid", error="bad action")
        self.assertIn("NEXT ACTION ONLY: patch src.js", messages[-1]["content"])

    def test_runs_an_allowed_command_and_inspects_real_result(self):
        result = self.adapter.action_command({"command": "git status --short"})
        self.assertEqual(0, result["exit_code"])
        inspected = self.adapter.action_inspect_test_output({"command": "git status --short"})
        self.assertEqual(0, inspected["exit_code"])

    def test_command_timeout_is_recorded(self):
        import subprocess
        from unittest.mock import patch
        with patch("local_qwen_adapter.subprocess.run", side_effect=subprocess.TimeoutExpired(["git"], 1)):
            result = self.adapter.action_command({"command": "git status --short"})
        self.assertTrue(result["timed_out"])
        self.assertIsNone(result["exit_code"])

    def test_run_requires_successful_full_test_before_finish(self):
        replies = iter(
            [
                '{"action":"read","path":"src.js"}',
                '{"action":"finish","report":"done"}',
                '{"action":"finish","report":"still done"}',
            ]
        )
        self.adapter.model_reply = lambda _messages: next(replies)
        self.adapter.config = AdapterConfig(
            repo=self.repo, event_path=self.events, max_steps=3
        )
        result = self.adapter.run("Read the file and then finish.")
        self.assertFalse(result["completed"])
        self.assertIn("3-step limit", result["reason"])
        events = [json.loads(line) for line in self.events.read_text(encoding="utf-8").splitlines()]
        self.assertEqual("blocked", events[-1]["type"])
        self.assertEqual(2, sum(event["type"] == "rejected" for event in events))

    def test_default_event_path_is_stable_for_one_run(self):
        adapter = LocalQwenAdapter(AdapterConfig(repo=self.repo))
        first = adapter.event_path
        adapter.emit("started")
        adapter.emit("completed")
        self.assertEqual(first, adapter.event_path)
        self.assertEqual(2, len(first.read_text(encoding="utf-8").splitlines()))

    def test_run_records_a_model_failure(self):
        self.adapter.model_reply = lambda _messages: (_ for _ in ()).throw(
            AdapterError("Local Ollama request failed: timeout")
        )
        result = self.adapter.run("Do one safe action.")
        self.assertFalse(result["completed"])
        self.assertIn("timeout", result["reason"])
        events = [json.loads(line) for line in self.events.read_text(encoding="utf-8").splitlines()]
        self.assertEqual("failed", events[-1]["type"])

    def test_run_returns_a_rejected_action_to_the_worker(self):
        replies = iter(
            [
                '{"action":"read","path":"missing.js"}',
                '{"action":"read","path":"src.js"}',
                '{"action":"finish","report":"done"}',
            ]
        )
        self.adapter.model_reply = lambda _messages: next(replies)
        self.adapter.config = AdapterConfig(repo=self.repo, event_path=self.events, max_steps=3)
        result = self.adapter.run("Recover from invalid paths.")
        self.assertFalse(result["completed"])
        self.assertEqual(["src.js"], result["files_read"])
        events = [json.loads(line) for line in self.events.read_text(encoding="utf-8").splitlines()]
        self.assertEqual("rejected", events[3]["type"])

    def test_repeated_identical_action_is_rejected(self):
        self.adapter.record_action_attempt("list", {"path": "."})
        self.adapter.record_action_attempt("list", {"path": "."})
        with self.assertRaisesRegex(AdapterError, "Repeated identical"):
            self.adapter.record_action_attempt("list", {"path": "."})

    def test_repeated_action_counter_resets_after_a_distinct_action(self):
        self.adapter.record_action_attempt("command", {"command": "npm test"})
        self.adapter.record_action_attempt("read", {"path": "src.js"})
        self.adapter.record_action_attempt("command", {"command": "npm test"})

    def test_noop_edit_is_rejected_without_changing_the_file(self):
        with self.assertRaisesRegex(AdapterError, "would not change"):
            self.adapter.action_edit({"path": "src.js", "old_text": "'old'", "new_text": "'old'"})

    def test_failed_exact_edit_forces_a_fresh_read_before_next_action(self):
        self.adapter.rejected_action_payload(
            "edit", {"path": "src.js", "old_text": "missing", "new_text": "new"},
            "Edit old_text must match exactly once; found 0 matches.",
        )
        with self.assertRaisesRegex(AdapterError, "Read src.js again"):
            self.adapter.assert_reread_after_edit_rejection("edit", {"path": "src.js"})
        self.adapter.assert_reread_after_edit_rejection("read", {"path": "src.js"})

    def test_mutation_requires_the_packet_retest_before_finish(self):
        packet = TaskPacket(
            packet_id="retest", task="retest after edit", allowed_read_paths=("src.js",),
            allowed_edit_paths=("src.js",), allowed_commands=("npm test",),
            required_successful_commands=(), required_retest_after_edit_commands=("npm test",),
        )
        adapter = LocalQwenAdapter(AdapterConfig(repo=self.repo, event_path=self.events, packet=packet))
        adapter._pending_retest_commands.add("npm test")
        with self.assertRaisesRegex(AdapterError, "required verification command"):
            adapter.assert_retest_after_mutation("finish", {})
        adapter.assert_retest_after_mutation("command", {"command": "npm test"})

    def test_rejected_edit_payload_resynchronizes_with_real_unchanged_file(self):
        payload = self.adapter.rejected_action_payload("edit", {"path": "src.js"}, "exact match failed")
        self.assertEqual("UNCHANGED", payload["repository_state"])
        self.assertEqual("export const value = 'old';\n", payload["current_file"]["content"])

    def test_no_progress_loop_becomes_blocked(self):
        replies = iter(['{"action":"list","path":"."}', '{"action":"list","path":"."}'])
        self.adapter.model_reply = lambda _messages: next(replies)
        self.adapter.config = AdapterConfig(repo=self.repo, event_path=self.events, max_steps=3, max_repeated_actions=3, max_no_progress_actions=1)
        result = self.adapter.run("Inspect without changing anything.")
        self.assertFalse(result["completed"])
        self.assertIn("No-progress", result["reason"])

    def test_valid_completion_requires_real_packet_evidence(self):
        packet = TaskPacket(
            packet_id="valid", task="read, edit, test, finish", allowed_read_paths=("src.js",),
            allowed_edit_paths=("src.js",), allowed_commands=("git status --short",),
            required_successful_commands=("git status --short",), required_read_paths=("src.js",),
        )
        replies = iter([
            '{"action":"read_file","path":"src.js"}',
            '{"action":"replace_text","path":"src.js","old_text":"old","new_text":"new"}',
            '{"action":"run_command","command":"git status --short"}',
            '{"action":"report_completion","report":"read, edited, and verified."}',
        ])
        adapter = LocalQwenAdapter(AdapterConfig(repo=self.repo, event_path=self.events, packet=packet, max_steps=4))
        adapter.model_reply = lambda _messages: next(replies)
        result = adapter.run(packet.task)
        self.assertTrue(result["completed"])
        self.assertEqual(["src.js"], result["files_changed"])

    def test_report_blocked_is_a_real_terminal_state(self):
        packet = TaskPacket(
            packet_id="external", task="report external blocker", allowed_read_paths=("src.js",),
            allowed_edit_paths=("src.js",), allowed_commands=("git status --short",),
            required_successful_commands=("git status --short",), allow_report_blocked=True,
        )
        adapter = LocalQwenAdapter(AdapterConfig(repo=self.repo, event_path=self.events, packet=packet))
        adapter.model_reply = lambda _messages: '{"action":"report_blocked","reason":"missing local dependency"}'
        result = adapter.run("Report a real blocker.")
        self.assertFalse(result["completed"])
        self.assertTrue(result["worker_reported_blocked"])

    def test_packet_enforces_file_ownership_and_required_commands(self):
        packet = TaskPacket(
            packet_id="packet-1",
            task="Edit the owned source file and pass its test.",
            allowed_read_paths=("src.js",),
            allowed_edit_paths=("src.js",),
            allowed_commands=("npm test", "npm run test:all"),
            required_successful_commands=("npm run test:all",),
            required_read_paths=("src.js",),
            required_observed_failures=("npm test",),
        )
        adapter = LocalQwenAdapter(
            AdapterConfig(repo=self.repo, event_path=self.events, packet=packet)
        )
        (self.repo / "unowned.js").write_text("export const unowned = true;\n", encoding="utf-8")
        with self.assertRaises(AdapterError):
            adapter.action_read({"path": "unowned.js"})
        adapter.files_read.add("src.js")
        adapter.action_edit({"path": "src.js", "old_text": "'old'", "new_text": "'new'"})
        adapter.commands.extend(
            [
                {"command": "npm test", "exit_code": 1},
                {"command": "npm run test:all", "exit_code": 0},
            ]
        )
        self.assertTrue(adapter.verify_packet()["passed"])

    def test_packet_verification_requires_declared_reads_and_failures(self):
        packet = TaskPacket(
            packet_id="evidence-required",
            task="Prove the failure first.",
            allowed_read_paths=("src.js",),
            allowed_edit_paths=("src.js",),
            allowed_commands=("npm test", "npm run test:all"),
            required_successful_commands=("npm run test:all",),
            required_read_paths=("src.js",),
            required_observed_failures=("npm test",),
        )
        adapter = LocalQwenAdapter(AdapterConfig(repo=self.repo, event_path=self.events, packet=packet))
        adapter.files_changed.add("src.js")
        adapter.commands.append({"command": "npm run test:all", "exit_code": 0})
        failures = adapter.verify_packet()["failures"]
        self.assertIn("Required file was not read: src.js", failures)
        self.assertIn("Required failing command was not observed: npm test", failures)

    def test_packet_requires_declared_reads_and_baseline_before_edit(self):
        packet = TaskPacket(
            packet_id="ordered", task="inspect first", allowed_read_paths=("src.js",),
            allowed_edit_paths=("src.js",), allowed_commands=("git status --short",),
            required_successful_commands=("git status --short",), required_read_paths=("src.js",),
            required_pre_edit_commands=("git status --short",),
        )
        adapter = LocalQwenAdapter(AdapterConfig(repo=self.repo, event_path=self.events, packet=packet))
        with self.assertRaisesRegex(AdapterError, "Read required"):
            adapter.action_edit({"path": "src.js", "old_text": "old", "new_text": "new"})
        adapter.action_read({"path": "src.js"})
        with self.assertRaisesRegex(AdapterError, "baseline"):
            adapter.action_edit({"path": "src.js", "old_text": "old", "new_text": "new"})
        adapter.action_command({"command": "git status --short"})
        adapter.action_edit({"path": "src.js", "old_text": "old", "new_text": "new"})

    def test_initial_reads_and_baseline_command_are_enforced_in_order(self):
        packet = TaskPacket(
            packet_id="sequence", task="follow sequence", allowed_read_paths=("src.js",),
            allowed_edit_paths=("src.js",), allowed_commands=("git status --short",),
            required_successful_commands=("git status --short",),
            required_initial_read_paths=("src.js",), required_pre_edit_commands=("git status --short",),
        )
        adapter = LocalQwenAdapter(AdapterConfig(repo=self.repo, event_path=self.events, packet=packet))
        with self.assertRaisesRegex(AdapterError, "Before any other action"):
            adapter.assert_initial_read_sequence("list", {"path": "."})
        adapter.action_read({"path": "src.js"})
        with self.assertRaisesRegex(AdapterError, "baseline command"):
            adapter.assert_baseline_command_sequence("command", {"command": "git diff"})

    def test_required_failure_can_be_enforced_before_repair(self):
        packet = TaskPacket(
            packet_id="failure-first", task="observe before repair", allowed_read_paths=("src.js",),
            allowed_edit_paths=("src.js",), allowed_commands=("npm test",),
            required_successful_commands=("npm test",), required_pre_edit_failure_commands=("npm test",),
        )
        adapter = LocalQwenAdapter(AdapterConfig(repo=self.repo, event_path=self.events, packet=packet))
        with self.assertRaisesRegex(AdapterError, "Observe required failing"):
            adapter.action_edit({"path": "src.js", "old_text": "old", "new_text": "new"})
        adapter.commands.append({"command": "npm test", "exit_code": 1})
        adapter.action_edit({"path": "src.js", "old_text": "old", "new_text": "new"})

    def test_required_failure_inspection_must_happen_before_any_other_action(self):
        packet = TaskPacket(
            packet_id="inspect-next", task="inspect failure immediately", allowed_read_paths=("src.js",),
            allowed_edit_paths=("src.js",), allowed_commands=("npm test", "git status --short"),
            required_successful_commands=(),
            required_inspected_commands=("npm test",),
        )
        adapter = LocalQwenAdapter(AdapterConfig(repo=self.repo, event_path=self.events, packet=packet))
        adapter.commands.append({"command": "npm test", "exit_code": 1})
        with self.assertRaisesRegex(AdapterError, "REQUIRED NEXT ACTION"):
            adapter.assert_required_inspection_sequence("command", {"command": "git status --short"})
        adapter.assert_required_inspection_sequence("inspect_test_output", {"command": "npm test"})

    def test_required_repair_must_follow_inspected_failure(self):
        packet = TaskPacket(
            packet_id="repair-next", task="repair after evidence", allowed_read_paths=("src.js",),
            allowed_edit_paths=("src.js",), allowed_commands=("npm test",),
            required_successful_commands=(), required_pre_edit_failure_commands=("npm test",),
            require_change=True,
        )
        adapter = LocalQwenAdapter(AdapterConfig(repo=self.repo, event_path=self.events, packet=packet))
        adapter.commands.append({"command": "npm test", "exit_code": 1})
        adapter.inspected_commands.add("npm test")
        with self.assertRaisesRegex(AdapterError, "Apply one evidence-backed repair"):
            adapter.assert_required_repair_sequence("finish")
        adapter.assert_required_repair_sequence("edit")

    def test_unapproved_report_blocked_returns_actionable_rejection(self):
        packet = TaskPacket(
            packet_id="repair", task="repair ordinary failures", allowed_read_paths=("src.js",),
            allowed_edit_paths=("src.js",), allowed_commands=("git status --short",),
            required_successful_commands=("git status --short",),
        )
        adapter = LocalQwenAdapter(AdapterConfig(repo=self.repo, event_path=self.events, packet=packet))
        with self.assertRaisesRegex(AdapterError, "no approved external blocker"):
            adapter.execute("report_blocked", {"reason": "test failed"})

    def test_verification_requires_inspection_of_declared_failure(self):
        packet = TaskPacket(
            packet_id="inspect", task="inspect failure", allowed_read_paths=("src.js",),
            allowed_edit_paths=("src.js",), allowed_commands=("npm test",),
            required_successful_commands=("npm test",), required_inspected_commands=("npm test",),
        )
        adapter = LocalQwenAdapter(AdapterConfig(repo=self.repo, event_path=self.events, packet=packet))
        adapter.files_changed.add("src.js")
        adapter.commands.append({"command": "npm test", "exit_code": 0})
        self.assertIn("Required command output was not inspected: npm test", adapter.verify_packet()["failures"])

    def test_verification_requires_each_declared_owned_change(self):
        packet = TaskPacket(
            packet_id="multi-change", task="change both files", allowed_read_paths=("src.js",),
            allowed_edit_paths=("src.js", "second.js"), allowed_commands=("npm test",),
            required_successful_commands=(), required_changed_paths=("src.js", "second.js"),
        )
        (self.repo / "second.js").write_text("export const second = true;\n", encoding="utf-8")
        adapter = LocalQwenAdapter(AdapterConfig(repo=self.repo, event_path=self.events, packet=packet))
        adapter.files_changed.add("src.js")
        self.assertIn("Required owned files were not changed", adapter.verify_packet()["failures"][0])

    def test_destructive_actions_require_approval(self):
        with self.assertRaises(ApprovalRequired):
            self.adapter.execute("delete", {"path": "src.js"})
        with self.assertRaises(ApprovalRequired):
            self.adapter.action_edit({"path": "src.js", "old_text": "'old'", "new_text": ""})

    def test_packet_can_grant_one_auditable_exact_content_removal(self):
        packet = TaskPacket(
            packet_id="approved-removal",
            task="Remove one approved call.",
            allowed_read_paths=("src.js",),
            allowed_edit_paths=("src.js",),
            allowed_commands=("npm test",),
            required_successful_commands=(),
            approved_content_removals=(("src.js", "'old'"),),
        )
        adapter = LocalQwenAdapter(AdapterConfig(repo=self.repo, event_path=self.events, packet=packet))
        result = adapter.action_edit({"path": "src.js", "old_text": "'old'", "new_text": ""})
        self.assertTrue(result["approved_removal"])

    def test_windows_command_resolver_finds_installed_npm(self):
        npm = self.adapter.resolve_command_executable("npm")
        self.assertIsNotNone(npm)
        self.assertTrue(npm.lower().endswith(("npm.cmd", "npm")))

    def test_packet_can_allow_a_named_npm_script_without_opening_arbitrary_shell(self):
        packet = TaskPacket(
            packet_id="named-script", task="run feature test", allowed_read_paths=("src.js",),
            allowed_edit_paths=("src.js",), allowed_commands=("npm run test:feature",),
            required_successful_commands=(),
        )
        adapter = LocalQwenAdapter(AdapterConfig(repo=self.repo, event_path=self.events, packet=packet))
        result = adapter.action_command({"command": "npm run test:feature"})
        self.assertNotEqual(127, result["exit_code"])
        with self.assertRaisesRegex(AdapterError, "Exact approved commands"):
            adapter.action_command({"command": "npm run test:feature -- --watch"})
