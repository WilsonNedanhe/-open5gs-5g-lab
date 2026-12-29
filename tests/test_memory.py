"""Restart safety, bounded local persistence and repair outcome summaries."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core_agent.history import History
from core_agent.labcheck import REQUIRED
from core_agent.memory import Checkpoint, repair_outcomes
from core_agent.monitor import Monitor
from core_agent.session_check import STEPS
from core_agent.telemetry import Snapshot, Trial


URL = "http://127.0.0.1:9090"


def sample(t, registered=1, n6=1, trial=None):
    values = dict(amf=1, smf=1, upf=1, pcf=1, registered=registered, sessions=1,
                  n3_in_pps=10, n3_out_pps=10, rejects_5m=0, smf_peers=1, upf_peers=1,
                  n6_success=n6)
    return Snapshot(values, dict.fromkeys(values, t), trial=trial)


class MemoryTests(unittest.TestCase):
    def setUp(self):
        store = tempfile.TemporaryDirectory()
        self.addCleanup(store.cleanup)
        self.directory = Path(store.name)
        self.audit = self.directory / "repairs.jsonl"

    def load(self, now=90, **kwargs):
        with patch("core_agent.history.time.time", return_value=now):
            return History.persistent(Monitor(**kwargs), URL, self.directory)

    def test_reboot_preserves_evidence_but_requires_two_new_measurements(self):
        history = self.load()
        original = history.observe(sample(100, 0), 100)["incidents"][0]
        self.assertEqual(history.checkpoint.path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(history.observe(sample(105), 105)["active"], {"registration": 1})
        restored = self.load(110)
        self.assertEqual(restored.opened["registration"], original)
        self.assertFalse(restored.series)
        for t, expected in [(105, 0), (110, 0), (111, 1), (111, 1)]:
            self.assertEqual(restored.observe(sample(t), 111)["active"], {"registration": expected})
        restored.observe(Snapshot({}, {}), 112)
        self.assertEqual(restored.observe(sample(115), 115)["active"], {"registration": 1})
        result = restored.observe(sample(120), 120)
        self.assertFalse(result["active"])
        item = result["incidents"][0]
        self.assertEqual((item["opened"], item["resolved"]), (100, 120))
        self.assertEqual(item["evidence"], original["evidence"])
        self.assertEqual(item["after"]["registered"], 1)
        again = self.load(125).observe(sample(130), 130)
        self.assertEqual(again["incidents"], [item])
        self.assertEqual(again["memory"]["by_fault"]["registration"], {"count": 1, "median_seconds": 20})

    def test_temporary_repair_hold_survives_missing_guest_metadata(self):
        old = self.load(cloud_lab=True)
        old.observe(sample(100, n6=0, trial=Trial(7, "pending", 99, 97)), 100)
        old.observe(sample(105, trial=Trial(7, "verifying", 102, 104)), 105)
        restored = self.load(110, cloud_lab=True)
        for t in (115, 120):
            result = restored.observe(sample(t), t)
            self.assertIn("reachability", result["waiting"])
            self.assertEqual(result["active"], {"reachability": 0})
        for t in (125, 130):
            result = restored.observe(sample(t, trial=Trial(7, "committed", 121, t-1)), t)
        self.assertEqual(result["status"], "clear")
        self.assertEqual(result["incidents"][0]["repair"]["stage"], "committed")

    def test_late_session_result_updates_recovered_association_after_restart(self):
        history = self.load(cloud_lab=True)
        loss = sample(100, trial=Trial(9, "pending", 99, 97, "n4", True))
        loss.values.update(smf_peers=0, upf_peers=0)
        history.observe(loss, 100)
        for t in (110, 115):
            result = history.observe(sample(t, trial=Trial(9, "committed", 105, t-1, "n4", True)), t)
        self.assertFalse(result["active"])
        self.assertEqual(result["session_check"]["state"], "running")
        restored = self.load(120, cloud_lab=True)
        later = sample(145, trial=Trial(9, "committed", 105, 143, "n4", True))
        later.log_times.update({key: 121+i for i, key in enumerate(STEPS)})
        restored.observe(later, 145)
        retained = self.load(150, cloud_lab=True).resolved
        self.assertEqual(len(retained), 1)
        self.assertEqual(retained[0]["resolved"], 115)
        self.assertEqual(retained[0]["session_check"]["state"], "passed")

    def test_live_warning_is_ephemeral_but_matched_lead_time_is_preserved(self):
        history = self.load(expect_data=True)
        for i, rate in enumerate([10]*8 + [9, 7, 5, 3, 0]):
            t = 100 + 5*i
            reading = sample(t)
            reading.values["n3_out_pps"] = rate
            result = history.observe(reading, t)
            if rate == 3:
                self.assertTrue(result["forecast"])
                self.assertFalse(self.load(t, expect_data=True).monitor.trend.warning)
        restored = self.load(165, expect_data=True)
        self.assertEqual(restored.opened["traffic"]["lead_seconds"], 5)
        self.assertEqual(restored.opened["traffic"]["warning"]["drop"], 70)
        self.assertFalse(restored.monitor.trend.samples)

    def test_history_retention_and_reader_workload_isolation(self):
        history = self.load()
        for i in range(65):
            t = 100 + i*10
            history.observe(sample(t, 0), t)
            history.observe(sample(t+2), t+2)
            history.observe(sample(t+4), t+4)
        self.assertEqual(len(history.resolved), 64)
        self.assertEqual(self.load().resolved[-1]["opened"], 110)
        for monitor, url, reader in ((Monitor(), URL, "watch"), (Monitor(min_ues=2), URL, "dashboard"),
                                     (Monitor(), "https://other", "dashboard"),
                                     (Monitor(expect_data=True), URL, "dashboard"),
                                     (Monitor(cloud_lab=True), URL, "dashboard")):
            self.assertFalse(History.persistent(monitor, url, self.directory, reader).resolved)
        self.assertIsNone(History.persistent(Monitor(), URL, None).checkpoint)

    def test_bad_checkpoint_is_preserved_and_failed_save_retries(self):
        path = Checkpoint(self.directory, URL, Monitor()).path
        for bad in (b"{", b'{"version":3}', b'{"version":1,"open":[],"resolved":[],"bad":"<div>"}'):
            path.write_bytes(bad)
            result = self.load().observe(sample(101, 0), 101)
            self.assertEqual(result["memory"]["storage"], "unavailable")
            self.assertTrue(result["active"])
            self.assertEqual(path.read_bytes(), bad)
        history = self.load(cloud_lab=True)
        with patch("core_agent.memory.os.replace", side_effect=PermissionError):
            result = history.observe(sample(102, n6=0), 102)
            self.assertEqual(result["memory"]["storage"], "write_failed")
            self.assertFalse(history.checkpoint.path.exists())
        self.assertEqual(history.observe(sample(103, n6=0), 103)["memory"]["storage"], "local")
        self.assertEqual(set(self.directory.iterdir()), {path, history.checkpoint.path})

    def record(self, ticket, events, **approval):
        with self.audit.open("a") as stream:
            for n, event in enumerate(["approved", *events]):
                details = approval if not n else {}
                if event == "verification_pass":
                    details = {"stamps": dict.fromkeys(REQUIRED, 100+n)}
                print(json.dumps(dict(time=100+n, trial=ticket, event=event, **details)), file=stream)

    def test_distinguish_commit_rollback_unknown_and_new_session_outcomes(self):
        commit = ["verification_pass", "verification_pass", "commit_requested", "committed"]
        self.record(1, commit, before={"icmp_echo_ignore_all": 1})
        self.record(2, ["verification_pass", "rollback_requested", "rolled_back"], scope="n6")
        self.record(3, commit[:-1], scope="n6")
        for i, events in enumerate((["second_session_seen", "session_verified"],
                                    ["session_failed"], ["session_verified"])):
            self.record(i+4, commit+events, scope="n4", validate=True)
        self.record(7, ["committed"], scope="n4")
        with self.audit.open("a") as stream:
            print('null\n{"bad"', file=stream)
        summary = repair_outcomes(self.audit)
        self.assertEqual(summary["n4"], dict(approved=4, committed=3, rolled_back=0, unconfirmed=1,
                                             passed=1, failed=1, incomplete=1))
        self.assertEqual(summary["n6"], dict(approved=3, committed=1, rolled_back=1, unconfirmed=1,
                                             passed=0, failed=0, incomplete=0))
        with patch.dict("os.environ", {"LAB_PROM_PORT": "9090"}):
            local = self.load(cloud_lab=True)
            remote = History.persistent(Monitor(cloud_lab=True), "https://other", self.directory)
        now = sample(135, trial=Trial(7, "pending", 120, 131, "n4"))
        memory = local.observe(now, 135)["memory"]
        self.assertEqual(memory["repairs"]["n4"]["approved"], 3)
        self.assertIn("fresh PDU session", memory["repairs"]["n4"]["advice"])
        self.assertNotIn("stamps", json.dumps(memory))
        self.assertFalse(remote.observe(now, 135)["memory"]["repairs"])
        self.assertFalse(self.load().observe(now, 135)["memory"]["repairs"])

    def test_repeated_verification_and_history_limit(self):
        self.record(1, ["verification_pass", "verification_pass", "commit_requested", "committed"], scope="n4")
        rows = self.audit.read_text().splitlines()
        rows[2] = rows[1]
        self.audit.write_text("\n".join(rows)+"\n")
        self.assertEqual(repair_outcomes(self.audit)["n4"]["unconfirmed"], 1)
        for i in range(2, 102):
            self.record(i, [], scope="n6")
        result = repair_outcomes(self.audit)
        self.assertNotIn("n4", result)
        self.assertEqual(result["n6"]["approved"], 100)
