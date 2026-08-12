import os
import tempfile
import unittest
from pathlib import Path

import watchdog


class WatchdogTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.root = Path(self.tempdir.name)
        self.state = self.root / "watchdog.json"
        self.log = self.root / "installer.log"
        self.target = self.root / "bin" / "pi.cmd"

    def test_progress_stall_completion_and_failed_states_are_evidence_backed(self):
        first = watchdog.observe(
            self.state, "pi-installer", os.getpid(), [self.target], [self.log],
            "WAITING_FOR_DEPENDENCY", 10, "2026-08-11T10:00:00",
        )
        self.assertEqual("STARTING", first["state"])

        self.log.write_text("downloaded package", encoding="utf-8")
        working = watchdog.observe(
            self.state, "pi-installer", os.getpid(), [self.target], [self.log],
            "WAITING_FOR_DEPENDENCY", 10, "2026-08-11T10:00:03",
        )
        self.assertEqual("WORKING", working["state"])

        stalled = watchdog.observe(
            self.state, "pi-installer", os.getpid(), [self.target], [self.log],
            "WAITING_FOR_DEPENDENCY", 10, "2026-08-11T10:00:14",
        )
        self.assertEqual("STALLED", stalled["state"])

        self.target.parent.mkdir()
        self.target.write_text("launcher", encoding="utf-8")
        complete = watchdog.observe(
            self.state, "pi-installer", os.getpid(), [self.target], [self.log],
            "WAITING_FOR_DEPENDENCY", 10, "2026-08-11T10:00:15",
        )
        self.assertEqual("COMPLETE", complete["state"])

        failed = watchdog.observe(
            self.root / "failed.json", "pi-installer", 99999999, [self.root / "missing"], [],
            "WAITING_FOR_DEPENDENCY", 10, "2026-08-11T10:00:00",
        )
        self.assertEqual("FAILED", failed["state"])
