import hashlib
import io
import json
import struct
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import panel
from builder_memory import BuilderMemory


def _minimal_favicon() -> bytes:
    """Tiny valid 16x16 ICO used by fixture tests."""
    width = height = 16
    xor_size = width * height * 4
    and_row = ((width + 31) // 32) * 4
    and_size = and_row * height
    header = struct.pack("<IIIHHIIIIII", 40, width, height * 2, 1, 32, 0, xor_size + and_size, 0, 0, 0, 0)
    pixels = bytearray()
    for y in range(height):
        for x in range(width):
            if 4 <= x < 12 and 4 <= y < 12:
                pixels.extend(b"\xff\xff\xff\xff")
            else:
                pixels.extend(b"\x11\x11\x11\xff")
    image = header + bytes(pixels) + (b"\x00" * and_size)
    return struct.pack("<HHH", 0, 1, 1) + struct.pack("<BBBBHHII", width, height, 0, 0, 1, 32, len(image), 22) + image


class _FakeProcess:
    def __init__(self, code=None):
        self._code = code

    def poll(self):
        return self._code


class PanelContractTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.old_state = panel.STATE_DIR
        self.old_job = panel._active_job
        self.old_ui_dist = panel.UI_DIST
        self.old_chat_ui = panel.CHAT_UI
        panel.STATE_DIR = Path(self.tempdir.name) / "state"
        panel.STATE_DIR.mkdir()
        panel._active_job = None
        self.repo = Path(self.tempdir.name) / "repo"
        self.repo.mkdir()

    def tearDown(self):
        active = panel._active_job
        if active and active is not self.old_job:
            handle = active.get("log_handle")
            if handle and not handle.closed:
                handle.close()
        panel.STATE_DIR = self.old_state
        panel._active_job = self.old_job
        panel.UI_DIST = self.old_ui_dist
        panel.CHAT_UI = self.old_chat_ui

    def manifest(self, name="run", status="planned"):
        directory = panel.STATE_DIR / name
        directory.mkdir()
        value = {
            "run_id": name, "plan_id": "123e4567-e89b-12d3-a456-426614174000",
            "repo_id": hashlib.sha256(str(self.repo.resolve()).encode("utf-8")).hexdigest(),
            "repo": str(self.repo.resolve()), "status": status,
            "created_at": "2026-08-11T10:00:00", "task": "test task",
            "selected_lead": "ollama", "final_plan_valid": True,
            "council_outputs": {"ollama": "hidden"}, "final_plan": "hidden",
        }
        (directory / "PLAN_MANIFEST.json").write_text(json.dumps(value), encoding="utf-8")
        return directory, value

    def activate_job(self, job_id="panel-test-job", running=True):
        handle = io.StringIO()
        panel._active_job = {
            "job_id": job_id,
            "kind": "plan",
            "repo": str(self.repo),
            "plan_id": None,
            "process": _FakeProcess(None if running else 0),
            "log_path": str(panel.STATE_DIR / "job.log"),
            "started_at": "2026-08-11T10:00:00",
            "log_handle": handle,
        }
        return job_id

    def test_list_runs_filters_manifest_blobs(self):
        self.manifest()
        summary = panel.list_runs()[0]
        self.assertEqual("run", summary["run_id"])
        self.assertTrue(summary["final_plan_valid"])
        self.assertNotIn("final_plan", summary)

    def test_list_runs_excludes_internal_state_directories(self):
        self.manifest("governed-run")
        for name in ("memory", "job-guard", "handoffs"):
            directory = panel.STATE_DIR / name
            directory.mkdir()
            (directory / "events.jsonl").write_text('{"internal":true}\n', encoding="utf-8")

        self.assertEqual(["governed-run"], [run["run_id"] for run in panel.list_runs()])

    def test_events_are_incremental(self):
        directory, _ = self.manifest()
        (directory / "events.jsonl").write_text(
            '{"worker":"ollama"}\nnot-json\n{"worker":"foreman"}\n', encoding="utf-8"
        )
        events, total = panel.read_events(directory, 1)
        self.assertEqual(3, total)
        self.assertEqual(["foreman"], [event["worker"] for event in events])

    def test_plan_identity_requires_exact_repository(self):
        self.manifest()
        directory, manifest = panel.plan_for(self.repo, "123e4567-e89b-12d3-a456-426614174000")
        self.assertEqual("run", directory.name)
        self.assertEqual("planned", manifest["status"])
        other = Path(self.tempdir.name) / "other"
        other.mkdir()
        with self.assertRaises(FileNotFoundError):
            panel.plan_for(other, "123e4567-e89b-12d3-a456-426614174000")

    def test_run_dir_rejects_traversal(self):
        self.assertIsNone(panel.run_dir("../run"))

    def test_artifact_allowlist_excludes_manifest(self):
        self.assertNotIn("PLAN_MANIFEST.json", panel.ARTIFACT_ALLOWLIST)

    def test_memory_profile_is_read_only_and_returns_only_evidence_counts(self):
        memory = BuilderMemory(panel.STATE_DIR / "memory")
        memory.record_packet_outcome(
            {
                "completed": True,
                "verification": {"passed": True},
                "files_changed": ["ui/src/styles.css"],
                "commands": [{"command": "npm run build", "exit_code": 0}],
            },
            source_run_id="panel-memory-run", packet_id="panel-memory-packet", worker="ollama",
        )
        profile = panel.memory_profile("ollama")
        self.assertEqual("ollama", profile["worker"])
        self.assertEqual(1, profile["attempts"])
        self.assertEqual(1, profile["verified_completions"])
        self.assertEqual(1.0, profile["local_completion_rate"])
        with self.assertRaisesRegex(ValueError, "memory worker"):
            panel.memory_profile("foreman")

    def test_memory_profile_endpoint_validates_worker(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), panel.PanelHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        host, port = server.server_address
        try:
            conn = HTTPConnection(host, port, timeout=5)
            conn.request("GET", "/api/memory/profiles/ollama")
            response = conn.getresponse()
            profile = json.loads(response.read().decode("utf-8"))
            self.assertEqual(200, response.status)
            self.assertEqual(0, profile["attempts"])
            self.assertIsNone(profile["local_completion_rate"])
            conn.close()

            conn = HTTPConnection(host, port, timeout=5)
            conn.request("GET", "/api/memory/profiles/foreman")
            response = conn.getresponse()
            self.assertEqual(400, response.status)
            self.assertEqual({"error": "memory worker is invalid"}, json.loads(response.read().decode("utf-8")))
            conn.close()
        finally:
            server.shutdown()
            thread.join(timeout=5)
            server.server_close()

    def test_capabilities_idle_disables_all_actions(self):
        payload = panel.job_capabilities()
        self.assertIsNone(payload["job_id"])
        self.assertEqual(
            {
                "pause": False,
                "resume": False,
                "stop": False,
                "replan": False,
                "grade_now": False,
                "ask_worker": False,
            },
            payload["actions"],
        )
        self.assertEqual("no active job to stop", payload["reasons"]["stop"])
        self.assertEqual("active CLI does not support cooperative pause", payload["reasons"]["pause"])
        self.assertEqual("active CLI does not support cooperative pause", payload["reasons"]["resume"])
        self.assertEqual("replan dispatch is not implemented yet", payload["reasons"]["replan"])
        self.assertEqual("no governed grade packet is active", payload["reasons"]["grade_now"])
        self.assertEqual("no active job to queue a message", payload["reasons"]["ask_worker"])
        for action, enabled in payload["actions"].items():
            if not enabled:
                self.assertIn(action, payload["reasons"])
                self.assertTrue(payload["reasons"][action])

    def test_capabilities_active_job_allows_stop_and_durable_message_queue(self):
        job_id = self.activate_job("panel-active-1", running=True)
        payload = panel.job_capabilities()
        self.assertEqual(job_id, payload["job_id"])
        self.assertTrue(payload["actions"]["stop"])
        self.assertTrue(payload["actions"]["ask_worker"])
        self.assertNotIn("stop", payload["reasons"])
        self.assertNotIn("ask_worker", payload["reasons"])
        for action in ("pause", "resume", "replan", "grade_now"):
            self.assertFalse(payload["actions"][action], msg=action)
            self.assertIn(action, payload["reasons"])
            self.assertTrue(payload["reasons"][action])

    def test_capabilities_endpoint_idle_and_active(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), panel.PanelHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        host, port = server.server_address
        try:
            conn = HTTPConnection(host, port, timeout=5)
            conn.request("GET", "/api/jobs/current/capabilities")
            response = conn.getresponse()
            idle = json.loads(response.read().decode("utf-8"))
            self.assertEqual(200, response.status)
            self.assertIsNone(idle["job_id"])
            self.assertFalse(idle["actions"]["stop"])
            self.assertFalse(idle["actions"]["pause"])
            conn.close()

            job_id = self.activate_job("panel-http-active", running=True)
            conn = HTTPConnection(host, port, timeout=5)
            conn.request("GET", "/api/jobs/current/capabilities")
            response = conn.getresponse()
            active = json.loads(response.read().decode("utf-8"))
            self.assertEqual(200, response.status)
            self.assertEqual(job_id, active["job_id"])
            self.assertTrue(active["actions"]["stop"])
            self.assertFalse(active["actions"]["replan"])
            self.assertTrue(active["actions"]["ask_worker"])
            conn.close()
        finally:
            server.shutdown()
            thread.join(timeout=5)
            server.server_close()

    def test_queue_message_persists_matching_event_and_inbox_envelope(self):
        run_id = self.activate_job("panel-message-active")
        directory = panel.STATE_DIR / run_id
        directory.mkdir()
        result = panel.queue_message(run_id, "Check the current test failure.", "ollama")
        self.assertEqual("queued", result["status"])
        event = json.loads((directory / "events.jsonl").read_text(encoding="utf-8").splitlines()[0])
        envelope = json.loads((directory / "control_inbox.jsonl").read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual(event, envelope)
        self.assertEqual(result["message_id"], event["message_id"])
        self.assertEqual("user", event["worker"])
        self.assertEqual("queued", event["status"])
        self.assertEqual("ollama", event["recipient"])

    def test_message_endpoint_validates_and_rejects_inactive_or_mismatched_runs(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), panel.PanelHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        host, port = server.server_address
        try:
            conn = HTTPConnection(host, port, timeout=5)
            conn.request("POST", "/api/runs/panel-missing/messages", body=json.dumps({"text": "hello"}), headers={"Content-Type": "application/json"})
            response = conn.getresponse()
            self.assertEqual(409, response.status)
            self.assertEqual({"error": "run is not active; message was not queued"}, json.loads(response.read().decode("utf-8")))
            conn.close()

            run_id = self.activate_job("panel-message-http")
            (panel.STATE_DIR / run_id).mkdir()
            conn = HTTPConnection(host, port, timeout=5)
            conn.request("POST", f"/api/runs/{run_id}/messages", body=json.dumps({"text": "  ", "recipient": "unknown"}), headers={"Content-Type": "application/json"})
            response = conn.getresponse()
            self.assertEqual(400, response.status)
            self.assertEqual({"error": "text must contain 1 to 1000 characters"}, json.loads(response.read().decode("utf-8")))
            conn.close()

            conn = HTTPConnection(host, port, timeout=5)
            conn.request("POST", f"/api/runs/{run_id}/messages", body=json.dumps({"text": "queued work", "recipient": "grok"}), headers={"Content-Type": "application/json"})
            response = conn.getresponse()
            self.assertEqual(202, response.status)
            self.assertEqual("queued", json.loads(response.read().decode("utf-8"))["status"])
            conn.close()
        finally:
            server.shutdown()
            thread.join(timeout=5)
            server.server_close()

    def test_panel_error_shape_invariant(self):
        handler = mock.Mock()
        panel.json_error(handler, 404, "route not found")
        handler.send_json.assert_called_once_with(404, {"error": "route not found"})

        server = ThreadingHTTPServer(("127.0.0.1", 0), panel.PanelHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        host, port = server.server_address
        try:
            conn = HTTPConnection(host, port, timeout=5)
            conn.request("GET", "/api/does-not-exist")
            response = conn.getresponse()
            body = json.loads(response.read().decode("utf-8"))
            self.assertEqual(404, response.status)
            self.assertEqual({"error": "route not found"}, body)
            conn.close()
        finally:
            server.shutdown()
            thread.join(timeout=5)
            server.server_close()

    def test_start_job_propagates_job_id_as_single_run_id_arg(self):
        fake_process = mock.Mock()
        fake_process.poll.return_value = None
        command = ["python", str(panel.BUILDER_PATH), "plan", "do work", "--repo", str(self.repo), "--lead", "auto"]
        with mock.patch("panel.subprocess.Popen", return_value=fake_process) as popen:
            result = panel.start_job(command, "plan", self.repo)
        job_id = result["job_id"]
        self.assertTrue(job_id.startswith("panel-"))
        self.assertTrue(job_id.endswith("-plan"))
        self.assertEqual("started", result["status"])

        argv = popen.call_args.args[0]
        kwargs = popen.call_args.kwargs
        self.assertEqual(1, argv.count("--run-id"))
        self.assertEqual(job_id, argv[argv.index("--run-id") + 1])
        self.assertEqual(command + ["--run-id", job_id], argv)
        self.assertFalse(kwargs.get("shell", True))
        self.assertTrue((panel.STATE_DIR / job_id / "panel_job.log").is_file())

    def test_start_job_single_flight_rejects_second_active_job(self):
        fake_process = mock.Mock()
        fake_process.poll.return_value = None
        with mock.patch("panel.subprocess.Popen", return_value=fake_process):
            first = panel.start_job(["python", "builder.py", "plan", "one"], "plan", self.repo)
            with self.assertRaises(RuntimeError) as raised:
                panel.start_job(["python", "builder.py", "plan", "two"], "plan", self.repo)
        self.assertEqual(first["job_id"], str(raised.exception))

    def test_project_history_empty_by_default(self):
        self.assertEqual([], panel.list_projects())
        server = ThreadingHTTPServer(("127.0.0.1", 0), panel.PanelHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        host, port = server.server_address
        try:
            conn = HTTPConnection(host, port, timeout=5)
            conn.request("GET", "/api/projects")
            response = conn.getresponse()
            body = json.loads(response.read().decode("utf-8"))
            self.assertEqual(200, response.status)
            self.assertEqual({"projects": []}, body)
            conn.close()
        finally:
            server.shutdown()
            thread.join(timeout=5)
            server.server_close()

    def test_project_history_persists_orders_and_deduplicates(self):
        first = Path(self.tempdir.name) / "alpha"
        second = Path(self.tempdir.name) / "beta"
        first.mkdir()
        second.mkdir()

        panel.record_project(first)
        panel.record_project(second)
        panel.record_project(first)

        projects = panel.list_projects()
        self.assertEqual(2, len(projects))
        self.assertEqual(str(first.resolve()), projects[0]["path"])
        self.assertEqual("alpha", projects[0]["label"])
        self.assertEqual(str(second.resolve()), projects[1]["path"])
        self.assertEqual("beta", projects[1]["label"])
        self.assertTrue(projects[0]["last_used_at"])
        self.assertTrue(projects[1]["last_used_at"])

        # Fresh load from the durable file under the temp state directory.
        reloaded = panel.load_project_history()
        self.assertEqual(2, len(reloaded))
        self.assertEqual(str(first.resolve()), reloaded[0]["path"])
        self.assertEqual(str(second.resolve()), reloaded[1]["path"])

    def test_project_history_excludes_nonexistent_paths(self):
        missing = Path(self.tempdir.name) / "gone"
        missing.mkdir()
        panel.record_project(missing)
        missing.rmdir()

        panel.record_project(self.repo)
        projects = panel.list_projects()
        self.assertEqual(1, len(projects))
        self.assertEqual(str(self.repo.resolve()), projects[0]["path"])
        self.assertEqual(self.repo.name, projects[0]["label"])

        server = ThreadingHTTPServer(("127.0.0.1", 0), panel.PanelHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        host, port = server.server_address
        try:
            conn = HTTPConnection(host, port, timeout=5)
            conn.request("GET", "/api/projects")
            response = conn.getresponse()
            body = json.loads(response.read().decode("utf-8"))
            self.assertEqual(200, response.status)
            self.assertEqual(1, len(body["projects"]))
            self.assertEqual(str(self.repo.resolve()), body["projects"][0]["path"])
            conn.close()
        finally:
            server.shutdown()
            thread.join(timeout=5)
            server.server_close()

    def test_accepted_plan_records_project_history(self):
        fake_process = mock.Mock()
        fake_process.poll.return_value = None
        server = ThreadingHTTPServer(("127.0.0.1", 0), panel.PanelHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        host, port = server.server_address
        try:
            with mock.patch("panel.subprocess.Popen", return_value=fake_process):
                conn = HTTPConnection(host, port, timeout=5)
                payload = {
                    "repo": str(self.repo),
                    "task": "implement project history",
                    "lead": "auto",
                }
                conn.request(
                    "POST",
                    "/api/plan",
                    body=json.dumps(payload),
                    headers={"Content-Type": "application/json"},
                )
                response = conn.getresponse()
                body = json.loads(response.read().decode("utf-8"))
                self.assertEqual(202, response.status)
                self.assertEqual("started", body["status"])
                self.assertTrue(body["job_id"].startswith("panel-"))
                conn.close()

            projects = panel.list_projects()
            self.assertEqual(1, len(projects))
            self.assertEqual(str(self.repo.resolve()), projects[0]["path"])
            self.assertEqual(self.repo.name, projects[0]["label"])
            self.assertTrue(projects[0]["last_used_at"])

            conn = HTTPConnection(host, port, timeout=5)
            conn.request("GET", "/api/projects")
            response = conn.getresponse()
            listed = json.loads(response.read().decode("utf-8"))
            self.assertEqual(200, response.status)
            self.assertEqual({"projects": projects}, listed)
            conn.close()
        finally:
            server.shutdown()
            thread.join(timeout=5)
            server.server_close()

    def test_rejected_plan_does_not_record_project_history(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), panel.PanelHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        host, port = server.server_address
        try:
            # Invalid repository path is rejected before any history write.
            conn = HTTPConnection(host, port, timeout=5)
            conn.request(
                "POST",
                "/api/plan",
                body=json.dumps({
                    "repo": str(Path(self.tempdir.name) / "does-not-exist"),
                    "task": "should not record",
                    "lead": "auto",
                }),
                headers={"Content-Type": "application/json"},
            )
            response = conn.getresponse()
            body = json.loads(response.read().decode("utf-8"))
            self.assertEqual(400, response.status)
            self.assertEqual({"error": "repo must be an existing directory"}, body)
            conn.close()
            self.assertEqual([], panel.list_projects())
            self.assertFalse(panel.project_history_path().exists())

            # Validation failure before job start must not create history.
            conn = HTTPConnection(host, port, timeout=5)
            conn.request(
                "POST",
                "/api/plan",
                body=json.dumps({
                    "repo": str(self.repo),
                    "task": "",
                    "lead": "auto",
                }),
                headers={"Content-Type": "application/json"},
            )
            response = conn.getresponse()
            body = json.loads(response.read().decode("utf-8"))
            self.assertEqual(400, response.status)
            self.assertEqual({"error": "task must contain 1 to 2000 characters"}, body)
            conn.close()
            self.assertEqual([], panel.list_projects())
            self.assertFalse(panel.project_history_path().exists())

            # Single-flight conflict rejects a second plan without recording it.
            fake_process = mock.Mock()
            fake_process.poll.return_value = None
            with mock.patch("panel.subprocess.Popen", return_value=fake_process):
                conn = HTTPConnection(host, port, timeout=5)
                conn.request(
                    "POST",
                    "/api/plan",
                    body=json.dumps({
                        "repo": str(self.repo),
                        "task": "first accepted plan",
                        "lead": "auto",
                    }),
                    headers={"Content-Type": "application/json"},
                )
                response = conn.getresponse()
                self.assertEqual(202, response.status)
                response.read()
                conn.close()

                other = Path(self.tempdir.name) / "other-repo"
                other.mkdir()
                conn = HTTPConnection(host, port, timeout=5)
                conn.request(
                    "POST",
                    "/api/plan",
                    body=json.dumps({
                        "repo": str(other),
                        "task": "second blocked plan",
                        "lead": "auto",
                    }),
                    headers={"Content-Type": "application/json"},
                )
                response = conn.getresponse()
                body = json.loads(response.read().decode("utf-8"))
                self.assertEqual(409, response.status)
                self.assertEqual({"error": "job already running"}, body)
                conn.close()

            projects = panel.list_projects()
            self.assertEqual(1, len(projects))
            self.assertEqual(str(self.repo.resolve()), projects[0]["path"])
        finally:
            server.shutdown()
            thread.join(timeout=5)
            server.server_close()

    def test_run_plan_returns_buildable_read_only_plan(self):
        directory, manifest = self.manifest("buildable-run", status="planned")
        # Use a nonblank plan body distinct from the list/detail redaction fixture.
        manifest["final_plan"] = "# Ready plan\n\nImplement the review endpoint."
        (directory / "PLAN_MANIFEST.json").write_text(json.dumps(manifest), encoding="utf-8")

        payload = panel.run_plan(directory)
        self.assertEqual("buildable-run", payload["run_id"])
        self.assertEqual(manifest["plan_id"], payload["plan_id"])
        self.assertEqual(str(self.repo.resolve()), payload["repo"])
        self.assertEqual("test task", payload["task"])
        self.assertEqual("ollama", payload["selected_lead"])
        self.assertEqual("planned", payload["status"])
        self.assertEqual(manifest["created_at"], payload["created_at"])
        self.assertTrue(payload["final_plan_valid"])
        self.assertTrue(payload["buildable"])
        self.assertEqual(manifest["final_plan"], payload["final_plan"])
        self.assertNotIn("council_outputs", payload)

        server = ThreadingHTTPServer(("127.0.0.1", 0), panel.PanelHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        host, port = server.server_address
        try:
            conn = HTTPConnection(host, port, timeout=5)
            conn.request("GET", "/api/runs/buildable-run/plan")
            response = conn.getresponse()
            body = json.loads(response.read().decode("utf-8"))
            self.assertEqual(200, response.status)
            self.assertEqual(payload, body)
            conn.close()
        finally:
            server.shutdown()
            thread.join(timeout=5)
            server.server_close()

    def test_run_plan_rejects_invalid_or_non_buildable_state(self):
        directory, manifest = self.manifest("invalid-plan-run", status="plan_invalid")
        manifest["final_plan_valid"] = False
        manifest["final_plan"] = "not ready"
        (directory / "PLAN_MANIFEST.json").write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaisesRegex(RuntimeError, "plan is not valid"):
            panel.run_plan(directory)

        directory, manifest = self.manifest("blank-plan-run", status="planned")
        manifest["final_plan"] = "   "
        (directory / "PLAN_MANIFEST.json").write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaisesRegex(RuntimeError, "incomplete or malformed"):
            panel.run_plan(directory)

        directory, manifest = self.manifest("bad-status-run", status="council_failed")
        (directory / "PLAN_MANIFEST.json").write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaisesRegex(RuntimeError, "not in buildable state"):
            panel.run_plan(directory)

        directory, manifest = self.manifest("expired-plan-run", status="planned")
        manifest["created_at"] = "2000-01-01T00:00:00"
        (directory / "PLAN_MANIFEST.json").write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaisesRegex(RuntimeError, "plan expired"):
            panel.run_plan(directory)

        incomplete = panel.STATE_DIR / "incomplete-run"
        incomplete.mkdir()

        server = ThreadingHTTPServer(("127.0.0.1", 0), panel.PanelHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        host, port = server.server_address
        try:
            for run_id, expected in (
                ("invalid-plan-run", "plan is not valid"),
                ("blank-plan-run", "plan is incomplete or malformed"),
                ("bad-status-run", "plan not in buildable state: council_failed"),
                ("expired-plan-run", "plan expired"),
                ("incomplete-run", "plan is incomplete or malformed"),
            ):
                conn = HTTPConnection(host, port, timeout=5)
                conn.request("GET", f"/api/runs/{run_id}/plan")
                response = conn.getresponse()
                body = json.loads(response.read().decode("utf-8"))
                self.assertEqual(409, response.status, msg=run_id)
                self.assertEqual({"error": expected}, body, msg=run_id)
                conn.close()
        finally:
            server.shutdown()
            thread.join(timeout=5)
            server.server_close()

    def test_run_plan_endpoint_missing_run_is_404(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), panel.PanelHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        host, port = server.server_address
        try:
            conn = HTTPConnection(host, port, timeout=5)
            conn.request("GET", "/api/runs/does-not-exist/plan")
            response = conn.getresponse()
            body = json.loads(response.read().decode("utf-8"))
            self.assertEqual(404, response.status)
            self.assertEqual({"error": "run not found"}, body)
            conn.close()
        finally:
            server.shutdown()
            thread.join(timeout=5)
            server.server_close()

    def test_run_detail_still_omits_final_plan_and_council_outputs(self):
        directory, manifest = self.manifest("detail-redaction-run", status="planned")
        manifest["final_plan"] = "SECRET PLAN BODY"
        manifest["council_outputs"] = {"ollama": "SECRET COUNCIL"}
        (directory / "PLAN_MANIFEST.json").write_text(json.dumps(manifest), encoding="utf-8")

        server = ThreadingHTTPServer(("127.0.0.1", 0), panel.PanelHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        host, port = server.server_address
        try:
            conn = HTTPConnection(host, port, timeout=5)
            conn.request("GET", "/api/runs/detail-redaction-run")
            response = conn.getresponse()
            detail = json.loads(response.read().decode("utf-8"))
            self.assertEqual(200, response.status)
            self.assertNotIn("final_plan", detail)
            self.assertNotIn("council_outputs", detail)
            self.assertTrue(detail["final_plan_valid"])
            conn.close()

            conn = HTTPConnection(host, port, timeout=5)
            conn.request("GET", "/api/runs/detail-redaction-run/plan")
            response = conn.getresponse()
            plan = json.loads(response.read().decode("utf-8"))
            self.assertEqual(200, response.status)
            self.assertEqual("SECRET PLAN BODY", plan["final_plan"])
            self.assertNotIn("council_outputs", plan)
            conn.close()
        finally:
            server.shutdown()
            thread.join(timeout=5)
            server.server_close()

    def _install_ui_fixtures(self, with_chat=True, with_favicon=False):
        ui_dist = Path(self.tempdir.name) / "ui_dist"
        ui_dist.mkdir(exist_ok=True)
        (ui_dist / "index.html").write_text(
            "<html><body><small>COMMAND CENTER</small>"
            "<aside class=\"conversation-rail\">AI Builder command center</aside></body></html>",
            encoding="utf-8",
        )
        chat_ui = Path(self.tempdir.name) / "ui_chat.html"
        if with_chat:
            chat_ui.write_text(
                "<html><body><h1>What are we building?</h1></body></html>",
                encoding="utf-8",
            )
        elif chat_ui.exists():
            chat_ui.unlink()
        if with_favicon:
            (ui_dist / "favicon.ico").write_bytes(_minimal_favicon())
        panel.UI_DIST = ui_dist
        panel.CHAT_UI = chat_ui
        return ui_dist, chat_ui

    def _serve(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), panel.PanelHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        return server, thread, server.server_address

    def _stop(self, server, thread):
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()

    def test_root_serves_command_center_not_chat(self):
        self._install_ui_fixtures(with_chat=True)
        server, thread, (host, port) = self._serve()
        try:
            conn = HTTPConnection(host, port, timeout=5)
            conn.request("GET", "/")
            response = conn.getresponse()
            body = response.read().decode("utf-8")
            self.assertEqual(200, response.status)
            self.assertIn("COMMAND CENTER", body)
            self.assertIn("conversation-rail", body)
            self.assertNotIn("What are we building?", body)
            conn.close()
        finally:
            self._stop(server, thread)

    def test_chat_route_serves_chat_html_when_present(self):
        self._install_ui_fixtures(with_chat=True)
        server, thread, (host, port) = self._serve()
        try:
            for path in ("/chat", "/chat/"):
                conn = HTTPConnection(host, port, timeout=5)
                conn.request("GET", path)
                response = conn.getresponse()
                body = response.read().decode("utf-8")
                self.assertEqual(200, response.status, msg=path)
                self.assertIn("What are we building?", body)
                self.assertNotIn("COMMAND CENTER", body)
                conn.close()
        finally:
            self._stop(server, thread)

    def test_chat_route_is_404_when_chat_html_missing(self):
        self._install_ui_fixtures(with_chat=False)
        server, thread, (host, port) = self._serve()
        try:
            conn = HTTPConnection(host, port, timeout=5)
            conn.request("GET", "/chat")
            response = conn.getresponse()
            body = json.loads(response.read().decode("utf-8"))
            self.assertEqual(404, response.status)
            self.assertEqual({"error": "route not found"}, body)
            conn.close()
        finally:
            self._stop(server, thread)

    def test_root_still_serves_command_center_after_restart_with_chat_present(self):
        self._install_ui_fixtures(with_chat=True)
        server, thread, (host, port) = self._serve()
        try:
            conn = HTTPConnection(host, port, timeout=5)
            conn.request("GET", "/")
            response = conn.getresponse()
            body = response.read().decode("utf-8")
            self.assertEqual(200, response.status)
            self.assertIn("COMMAND CENTER", body)
            self.assertNotIn("What are we building?", body)
            conn.close()
        finally:
            self._stop(server, thread)

        # Simulated restart: new ThreadingHTTPServer / PanelHandler with the same files.
        server, thread, (host, port) = self._serve()
        try:
            conn = HTTPConnection(host, port, timeout=5)
            conn.request("GET", "/")
            response = conn.getresponse()
            body = response.read().decode("utf-8")
            self.assertEqual(200, response.status)
            self.assertIn("COMMAND CENTER", body)
            self.assertIn("conversation-rail", body)
            self.assertNotIn("What are we building?", body)
            conn.close()

            conn = HTTPConnection(host, port, timeout=5)
            conn.request("GET", "/chat")
            response = conn.getresponse()
            chat = response.read().decode("utf-8")
            self.assertEqual(200, response.status)
            self.assertIn("What are we building?", chat)
            conn.close()
        finally:
            self._stop(server, thread)

    def test_favicon_is_served_from_ui_dist(self):
        self._install_ui_fixtures(with_favicon=True)
        server, thread, (host, port) = self._serve()
        try:
            conn = HTTPConnection(host, port, timeout=5)
            conn.request("GET", "/favicon.ico")
            response = conn.getresponse()
            data = response.read()
            self.assertEqual(200, response.status)
            self.assertGreater(len(data), 0)
            self.assertEqual(b"\x00\x00\x01\x00", data[:4])
            conn.close()
        finally:
            self._stop(server, thread)

    def test_plan_task_length_limit_is_2000(self):
        started = {"job_id": "panel-length-plan", "status": "started"}
        server, thread, (host, port) = self._serve()
        try:
            conn = HTTPConnection(host, port, timeout=5)
            conn.request(
                "POST",
                "/api/plan",
                body=json.dumps({"repo": str(self.repo), "task": "", "lead": "auto"}),
                headers={"Content-Type": "application/json"},
            )
            response = conn.getresponse()
            body = json.loads(response.read().decode("utf-8"))
            self.assertEqual(400, response.status)
            self.assertEqual({"error": "task must contain 1 to 2000 characters"}, body)
            conn.close()

            conn = HTTPConnection(host, port, timeout=5)
            conn.request(
                "POST",
                "/api/plan",
                body=json.dumps({"repo": str(self.repo), "task": "x" * 2001, "lead": "auto"}),
                headers={"Content-Type": "application/json"},
            )
            response = conn.getresponse()
            body = json.loads(response.read().decode("utf-8"))
            self.assertEqual(400, response.status)
            self.assertEqual({"error": "task must contain 1 to 2000 characters"}, body)
            conn.close()

            with mock.patch("panel.start_job", return_value=started) as start_job:
                conn = HTTPConnection(host, port, timeout=5)
                conn.request(
                    "POST",
                    "/api/plan",
                    body=json.dumps({"repo": str(self.repo), "task": "x" * 501, "lead": "auto"}),
                    headers={"Content-Type": "application/json"},
                )
                response = conn.getresponse()
                body = json.loads(response.read().decode("utf-8"))
                self.assertEqual(202, response.status)
                self.assertEqual(started, body)
                conn.close()

                conn = HTTPConnection(host, port, timeout=5)
                conn.request(
                    "POST",
                    "/api/plan",
                    body=json.dumps({"repo": str(self.repo), "task": "y" * 2000, "lead": "auto"}),
                    headers={"Content-Type": "application/json"},
                )
                response = conn.getresponse()
                body = json.loads(response.read().decode("utf-8"))
                self.assertEqual(202, response.status)
                self.assertEqual(started, body)
                conn.close()

            self.assertEqual(2, start_job.call_count)
            self.assertEqual(501, len(start_job.call_args_list[0].args[0][3]))
            self.assertEqual(2000, len(start_job.call_args_list[1].args[0][3]))
        finally:
            self._stop(server, thread)
