import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import builder


class LeadSelectionTests(unittest.TestCase):
    def test_cloud_lock_physically_rejects_cloud_dispatch(self):
        config = {"policy": {"cloud_lock": True}}
        result = builder.worker_call("grok", "do not run", Path.cwd(), config)
        self.assertIn("Cloud Lock is enabled", result)

    def test_explicit_lead_overrides_council(self):
        lead, votes = builder.select_lead(
            "grok", {"ollama": "LEAD_RECOMMENDATION: ollama"}
        )
        self.assertEqual("grok", lead)
        self.assertEqual([], votes)

    def test_auto_uses_council_majority(self):
        lead, votes = builder.select_lead(
            "auto",
            {
                "codex": "LEAD_RECOMMENDATION: grok",
                "claude": "LEAD_RECOMMENDATION: grok",
                "grok": "LEAD_RECOMMENDATION: codex",
                "ollama": "LEAD_RECOMMENDATION: ollama",
            },
        )
        self.assertEqual("grok", lead)
        self.assertEqual(["grok", "grok", "codex", "ollama"], votes)

    def test_auto_falls_back_to_local_on_missing_votes(self):
        lead, votes = builder.select_lead("auto", {"codex": "No structured answer."})
        self.assertEqual("ollama", lead)
        self.assertEqual([], votes)

    def test_council_failures_rejects_missing_or_erroring_workers(self):
        failures = builder.council_failures(
            {
                "codex": "WORKER=codex\nERROR: command not found",
                "claude": "useful plan",
                "grok": "None",
                "ollama": "",
            }
        )
        self.assertEqual({"codex", "grok", "ollama"}, set(failures))

    def test_council_failures_rejects_nonzero_worker_exit(self):
        failures = builder.council_failures(
            {
                "codex": "WORKER=codex\nEXIT=1\n\ncommand failed",
                "claude": "valid plan",
                "grok": "valid plan",
                "ollama": "valid plan",
            }
        )
        self.assertIn("codex", failures)

    def test_council_failures_allows_plan_content_that_mentions_errors(self):
        outputs = {
            worker: "Plan should display an error: message when validation fails."
            for worker in builder.WORKERS
        }
        self.assertEqual({}, builder.council_failures(outputs))

    def test_final_plan_requires_substantive_content(self):
        headings_only = (
            "A. Product blueprint\n\nB. Architecture decision\n\nC. Task dependency map\n\n"
            "D. Task packets\n\nE. Verification plan\n\nF. Escalation map\n\nG. Definition of done"
        )
        self.assertFalse(builder.final_plan_is_substantive(headings_only))
        substantive = headings_only + "\n\n" + ("Evidence-backed implementation detail. " * 20)
        self.assertTrue(builder.final_plan_is_substantive(substantive))

    def test_final_plan_rejects_a_legacy_plan_without_blueprint_or_dependency_map(self):
        legacy = (
            "Architecture decision\nTask packets\nVerification plan\nEscalation map\nDefinition of done\n"
            + ("Legacy detail. " * 80)
        )
        self.assertFalse(builder.final_plan_is_substantive(legacy))

    def test_render_cmd_includes_temp_output_file(self):
        command = builder.render_cmd(
            ["worker", "--out", "{output_file}", "{prompt_file}", "{cwd}"],
            "ignored prompt",
            Path("G:/repo"),
            Path("G:/state/prompt.txt"),
            Path("G:/state/response.txt"),
        )
        self.assertEqual(
            ["worker", "--out", "G:\\state\\response.txt", "G:\\state\\prompt.txt", "G:\\repo"],
            command,
        )

    def test_raw_build_dispatch_is_blocked_until_a_governed_packet_exists(self):
        with patch.object(builder, "worker_call") as worker_call:
            result = builder.local_heavy_execute(
                "change code", "approved plan", Path.cwd(), {"policy": {"enforce_master_build_charter": True}}, "job-guard"
            )
        self.assertIn("BLOCKED", result)
        self.assertIn("validated, plan-bound task packets", result)
        worker_call.assert_not_called()

    def test_governed_packets_are_dispatched_to_the_local_queue(self):
        tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(tempdir.cleanup)
        old_state = builder.STATE_DIR
        builder.STATE_DIR = Path(tempdir.name) / ".builder_state"
        builder.STATE_DIR.mkdir()
        self.addCleanup(setattr, builder, "STATE_DIR", old_state)
        repo = Path(tempdir.name) / "packet-repo"
        repo.mkdir()
        run_id = "job-packets"
        run_dir = builder.STATE_DIR / run_id
        run_dir.mkdir()
        packet = {
            "packet_id": "pkt-1",
            "plan_id": "123e4567-e89b-12d3-a456-426614174000",
            "repo_id": builder.repo_identity(repo),
            "contract_version": "1.0.0",
            "charter_version": builder.MASTER_BUILD_CHARTER_VERSION,
            "owner": "ollama",
            "task": "Add builder_ok",
            "allowed_files": ["app.py"],
            "forbidden_scope": ["secrets"],
            "acceptance_criteria": ["builder_ok returns builder-ok"],
            "verification": {"required_commands": ["python -m unittest"]},
            "escalation_conditions": ["tests fail"],
            "workspace": {"mode": "local-repo"},
            "git_checkpoint": {"required_after_verification": False},
        }
        (run_dir / "TASK_PACKETS.json").write_text(json.dumps([packet]), encoding="utf-8")
        (run_dir / "PLAN_MANIFEST.json").write_text(
            json.dumps({
                "plan_id": packet["plan_id"],
                "repo_id": packet["repo_id"],
                "shared_contract_version": "1.0.0",
            }),
            encoding="utf-8",
        )
        with patch.object(builder, "worker_call") as worker_call, patch.object(
            builder.VerifiedPacketQueue, "run", return_value={"completed": True, "results": [{"packet_id": "pkt-1"}]}
        ) as queued:
            result = builder.local_heavy_execute(
                "change code",
                "approved plan",
                repo,
                {"policy": {"enforce_master_build_charter": True}, "workers": {"ollama": {"model": "qwen2.5-coder:3b"}}},
                run_id,
            )
        self.assertIn("COMPLETED", result)
        self.assertIn("governed packet", result)
        worker_call.assert_not_called()
        queued.assert_called_once()


class SavedPlanTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.old_state_dir = builder.STATE_DIR
        builder.STATE_DIR = Path(self.tempdir.name) / ".builder_state"
        builder.STATE_DIR.mkdir()
        self.addCleanup(setattr, builder, "STATE_DIR", self.old_state_dir)
        self.repo = Path(self.tempdir.name) / "repo"
        self.repo.mkdir()

    def write_plan(self, run_id, task):
        run_dir = builder.STATE_DIR / run_id
        run_dir.mkdir()
        (run_dir / "FINAL_PLAN.md").write_text(task, encoding="utf-8")
        (run_dir / "PLAN_MANIFEST.json").write_text(
            json.dumps(
                {
                    "run_id": run_id,
                    "plan_id": f"plan-{run_id}",
                    "status": "planned",
                    "repo": str(self.repo.resolve()),
                    "repo_id": builder.repo_identity(self.repo),
                    "task": task,
                    "selected_lead": "claude",
                }
            ),
            encoding="utf-8",
        )

    def test_latest_matching_plan_is_loaded_and_approved(self):
        self.write_plan("20260811_140000", "older plan")
        self.write_plan("20260811_150000", "newer plan")

        run_dir, manifest, plan_text = builder.find_latest_plan(self.repo)
        self.assertEqual("20260811_150000", run_dir.name)
        self.assertEqual("newer plan", plan_text)
        self.assertEqual("planned", manifest["status"])
        self.assertEqual("plan-20260811_150000", manifest["plan_id"])

        approved = builder.approve_plan(manifest["run_id"])
        self.assertEqual("approved", approved["status"])
        self.assertIn("approved_at", approved)

    def test_event_log_is_append_only_and_ui_consumable(self):
        first = builder.emit_event(
            "job-123",
            "planning",
            "claude",
            "started",
            "Reviewing architecture.",
            "message",
        )
        second = builder.emit_event(
            "job-123",
            "grading",
            "grok",
            "failed",
            "Repair required.",
            "grade",
            score=88,
            verdict="REPAIR",
        )
        events = [
            json.loads(line)
            for line in (builder.STATE_DIR / "job-123" / "events.jsonl").read_text(encoding="utf-8").splitlines()
        ]
        self.assertEqual([first, second], events)
        self.assertEqual("job-123", events[0]["job_id"])
        self.assertEqual("message", events[0]["type"])
        self.assertEqual(88, events[1]["score"])
        self.assertEqual("REPAIR", events[1]["verdict"])

    def test_plan_id_selects_one_plan_without_crossing_repositories(self):
        self.write_plan("20260811_140000", "older plan")
        self.write_plan("20260811_150000", "newer plan")

        _, manifest, plan_text = builder.find_latest_plan(self.repo, "plan-20260811_140000")
        self.assertEqual("plan-20260811_140000", manifest["plan_id"])
        self.assertEqual("older plan", plan_text)

        other_repo = Path(self.tempdir.name) / "other-repo"
        other_repo.mkdir()
        with self.assertRaises(FileNotFoundError):
            builder.find_latest_plan(other_repo, "plan-20260811_140000")

    def test_plan_records_the_selected_lead_in_its_manifest(self):
        config = {
            "workers": {name: {"enabled": True} for name in builder.WORKERS},
            "project": {"rules_file": ".builder/RULES.md"},
        }

        def fake_worker(name, prompt, cwd, _config):
            if "Freeze the one shared contract" in prompt:
                plan_id = prompt.split("PLAN ID: ", 1)[1].splitlines()[0]
                return json.dumps(
                    {
                        "schema_version": 1,
                        "contract_version": builder.SHARED_CONTRACT_VERSION,
                        "master_build_charter_version": builder.MASTER_BUILD_CHARTER_VERSION,
                        "contract_status": "frozen",
                        "plan_id": plan_id,
                        "repo_id": builder.repo_identity(cwd),
                        "event_schema": {"required_fields": ["time", "job_id"]},
                        "command_schema": {"commands": ["plan"]},
                        "approval_schema": {"requires_plan_id": True, "requires_repo_id": True},
                        "quality_gates": {
                            "acceptance_criteria": ["measurable"],
                            "independent_verification": ["evidence"],
                            "protected_actions": ["approval"],
                            "ui_quality": ["responsive"],
                        },
                        "product_blueprint_requirements": ["user"],
                        "dependency_graph_requirements": ["dependencies"],
                        "git_checkpoint_policy": ["checkpoint after verification"],
                        "worker_roles": {worker: {"capability_verified": False} for worker in builder.WORKERS},
                        "task_packet_requirements": ["contract_version", "charter_version", "plan_id", "repo_id", "workspace", "git_checkpoint", "acceptance_criteria", "verification"],
                        "handoff_required_fields": ["completed_work", "changed_files", "contract_relied_on", "blockers", "next_worker_notes"],
                    }
                )
            if "PLANNING LEAD:" in prompt:
                return (
                    "A. Product blueprint\nA safe test request.\n\n"
                    "B. Architecture decision\nUse the existing engine.\n\n"
                    "C. Task dependency map\nPlan before build.\n\n"
                    "D. Task packets\nCONTRACT_VERSION: 1.0.0\nCHARTER_VERSION: " + builder.MASTER_BUILD_CHARTER_VERSION + "\nImplement one small packet.\n\n"
                    "E. Verification plan\nRun focused tests.\n\n"
                    "F. Escalation map\nEscalate only after evidence.\n\n"
                    "G. Definition of done\n" + ("All acceptance checks have passed. " * 16)
                )
            return "LEAD_RECOMMENDATION: codex"

        with patch.object(builder, "worker_call", side_effect=fake_worker):
            _, _, selected = builder.plan("test task", self.repo, config, "20260811_160000", "auto")

        self.assertEqual("codex", selected)
        manifest = json.loads(
            (builder.STATE_DIR / "20260811_160000" / "PLAN_MANIFEST.json").read_text(encoding="utf-8")
        )
        self.assertEqual("auto", manifest["requested_lead"])
        self.assertEqual("codex", manifest["selected_lead"])
        self.assertEqual(builder.repo_identity(self.repo), manifest["repo_id"])
        self.assertEqual("FINAL_PLAN.md", manifest["final_plan_file"])
        self.assertEqual(builder.SHARED_CONTRACT_FILE, manifest["shared_contract_file"])
        self.assertEqual(builder.SHARED_CONTRACT_VERSION, manifest["shared_contract_version"])
        self.assertEqual(builder.MASTER_BUILD_CHARTER_VERSION, manifest["master_build_charter_version"])
        self.assertTrue((builder.STATE_DIR / "20260811_160000" / builder.SHARED_CONTRACT_FILE).exists())
        self.assertIn("Architecture decision", manifest["final_plan"])
        self.assertEqual(set(builder.DEFAULT_COUNCIL), set(manifest["council_outputs"]))
        event_lines = (builder.STATE_DIR / "20260811_160000" / "events.jsonl").read_text(encoding="utf-8").splitlines()
        events = [json.loads(line) for line in event_lines]
        self.assertEqual("started", events[0]["status"])
        self.assertEqual("planning", events[0]["phase"])
        self.assertTrue(any(event["message"] == "Final plan is ready for approval." for event in events))
        self.assertTrue(any(event["phase"] == "contract" and event["status"] == "completed" for event in events))

    def test_shared_contract_rejects_a_cross_project_or_unfrozen_response(self):
        contract = {
            "schema_version": 1,
            "contract_version": builder.SHARED_CONTRACT_VERSION,
            "master_build_charter_version": builder.MASTER_BUILD_CHARTER_VERSION,
            "contract_status": "frozen",
            "plan_id": "plan-1",
            "repo_id": builder.repo_identity(self.repo),
            "event_schema": {"required_fields": ["time"]},
            "command_schema": {"commands": ["plan"]},
            "approval_schema": {},
            "quality_gates": {
                "acceptance_criteria": ["measurable"],
                "independent_verification": ["evidence"],
                "protected_actions": ["approval"],
                "ui_quality": ["responsive"],
            },
            "product_blueprint_requirements": ["user"],
            "dependency_graph_requirements": ["dependencies"],
            "git_checkpoint_policy": ["checkpoint after verification"],
            "worker_roles": {worker: {} for worker in builder.WORKERS},
            "task_packet_requirements": ["contract_version", "charter_version", "plan_id", "repo_id", "workspace", "git_checkpoint", "acceptance_criteria", "verification"],
            "handoff_required_fields": ["a", "b", "c", "d", "e"],
        }
        self.assertIsNone(builder.validate_shared_contract(contract, "plan-1", self.repo))
        contract["contract_status"] = "proposed"
        self.assertIn("frozen", builder.validate_shared_contract(contract, "plan-1", self.repo))

    def test_shared_contract_rejects_missing_factory_requirements(self):
        contract = {
            "schema_version": 1,
            "contract_version": builder.SHARED_CONTRACT_VERSION,
            "master_build_charter_version": builder.MASTER_BUILD_CHARTER_VERSION,
            "contract_status": "frozen",
            "plan_id": "plan-1",
            "repo_id": builder.repo_identity(self.repo),
            "event_schema": {"required_fields": ["time"]},
            "command_schema": {"commands": ["plan"]},
            "approval_schema": {},
            "quality_gates": {"acceptance_criteria": ["measurable"], "independent_verification": ["evidence"], "protected_actions": ["approval"], "ui_quality": ["responsive"]},
            "worker_roles": {worker: {} for worker in builder.WORKERS},
            "task_packet_requirements": ["contract_version", "charter_version", "plan_id", "repo_id", "workspace", "git_checkpoint", "acceptance_criteria", "verification"],
            "handoff_required_fields": ["a", "b", "c", "d", "e"],
        }
        self.assertIn("product_blueprint_requirements", builder.validate_shared_contract(contract, "plan-1", self.repo))

    def test_contract_parser_accepts_the_cli_worker_envelope(self):
        parsed = builder.parse_json_object('WORKER=claude\nEXIT=0\n\n{"ok": true}')
        self.assertEqual({"ok": True}, parsed)


class DurableRunIdentityTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.old_state_dir = builder.STATE_DIR
        builder.STATE_DIR = Path(self.tempdir.name) / ".builder_state"
        builder.STATE_DIR.mkdir()
        self.addCleanup(setattr, builder, "STATE_DIR", self.old_state_dir)

    def test_valid_run_ids_match_contract_format(self):
        self.assertTrue(builder.is_valid_run_id("panel-20260811_120000-plan"))
        self.assertTrue(builder.is_valid_run_id("20260811_120000"))
        self.assertTrue(builder.is_valid_run_id("a"))
        self.assertTrue(builder.is_valid_run_id("A_Z-0_9" + "x" * 73))
        self.assertEqual(80, len("A_Z-0_9" + "x" * 73))

    def test_invalid_run_ids_are_rejected(self):
        for value in (
            "",
            "has space",
            "path/../traversal",
            "id.with.dots",
            "id@host",
            "x" * 81,
            None,
            123,
        ):
            self.assertFalse(builder.is_valid_run_id(value), msg=repr(value))

    def test_prepare_run_directory_creates_missing_dir(self):
        path = builder.prepare_run_directory("fresh-run-id")
        self.assertEqual(builder.STATE_DIR / "fresh-run-id", path)
        self.assertTrue(path.is_dir())
        self.assertEqual([], list(path.iterdir()))

    def test_prepare_run_directory_allows_empty_or_panel_log_only(self):
        empty = builder.STATE_DIR / "empty-ok"
        empty.mkdir()
        self.assertEqual(empty, builder.prepare_run_directory("empty-ok"))

        panel_only = builder.STATE_DIR / "panel-only-ok"
        panel_only.mkdir()
        (panel_only / builder.PANEL_JOB_LOG_NAME).write_text("panel launch\n", encoding="utf-8")
        self.assertEqual(panel_only, builder.prepare_run_directory("panel-only-ok"))
        self.assertEqual(
            "panel launch\n",
            (panel_only / builder.PANEL_JOB_LOG_NAME).read_text(encoding="utf-8"),
        )

    def test_prepare_run_directory_rejects_builder_artifact_collision(self):
        occupied = builder.STATE_DIR / "occupied"
        occupied.mkdir()
        (occupied / "events.jsonl").write_text("{}\n", encoding="utf-8")
        with self.assertRaises(FileExistsError):
            builder.prepare_run_directory("occupied")
        self.assertEqual("{}\n", (occupied / "events.jsonl").read_text(encoding="utf-8"))

        mixed = builder.STATE_DIR / "mixed"
        mixed.mkdir()
        (mixed / builder.PANEL_JOB_LOG_NAME).write_text("panel\n", encoding="utf-8")
        (mixed / "FINAL_PLAN.md").write_text("plan\n", encoding="utf-8")
        with self.assertRaises(FileExistsError):
            builder.prepare_run_directory("mixed")
        self.assertTrue((mixed / "FINAL_PLAN.md").exists())

    def test_resolve_run_id_uses_supplied_id_without_generating_another(self):
        resolved = builder.resolve_run_id("panel-fixed-id-plan")
        self.assertEqual("panel-fixed-id-plan", resolved)
        self.assertTrue((builder.STATE_DIR / "panel-fixed-id-plan").is_dir())

    def test_cli_parser_accepts_valid_run_id_and_rejects_invalid(self):
        with patch("sys.argv", ["builder.py", "plan", "task", "--run-id", "good_id-1"]):
            with patch.object(builder, "load_config", return_value={}):
                with patch.object(builder, "plan", return_value=("plan text", None, "ollama")) as plan_mock:
                    with patch.object(builder, "resolve_run_id", return_value="good_id-1") as resolve_mock:
                        code = builder.main()
        self.assertIn(code, (0, None))
        resolve_mock.assert_called_once_with("good_id-1")
        plan_mock.assert_called_once()
        self.assertEqual("good_id-1", plan_mock.call_args.args[3])

        with patch("sys.argv", ["builder.py", "plan", "task", "--run-id", "bad id"]):
            with patch.object(builder, "load_config", return_value={}):
                with self.assertRaises(SystemExit) as raised:
                    builder.main()
        self.assertNotEqual(0, raised.exception.code)


if __name__ == "__main__":
    unittest.main()
