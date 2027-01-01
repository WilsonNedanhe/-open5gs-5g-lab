"""A temporal association may inform an investigation but never authorize a write."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from core_agent import configuration, copilot, dashboard, drift, drift_demo, repair
from core_agent.drift_demo import START, reading
from core_agent.monitor import Monitor
from core_agent.telemetry import Snapshot, Trial
from core_agent.validation import save


class Tracking(unittest.TestCase):
    def setUp(self):
        self.model = configuration.example_model()
        self.changed = configuration.example_model()
        self.changed["profiles"][0]["dnn"] = "labtest"
        self.monitor = Monitor(cloud_lab=True)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.checkpoint = SimpleNamespace(path=Path(folder.name)/"incidents-test.json")
        self.tracker = drift.Tracker(self.checkpoint)

    def step(self, offset, scan=0, model=None, sample=None, **values):
        sample = sample or reading(START+offset, **values)
        return self.tracker.observe(model or self.model, START+scan, sample, self.monitor.observe(sample), START+offset)

    def learn(self):
        self.assertEqual(self.step(5)["passes"], 1)
        self.assertEqual(self.step(10)["state"], "clear")
        return self.step(15)["baseline"]

    def test_health_checks_require_independent_post_scan_readings(self):
        self.assertEqual(self.step(0)["passes"], 0)
        self.assertEqual(self.step(5)["passes"], 1)
        self.assertEqual(self.step(6, sample=reading(START+5))["passes"], 1)
        frozen = reading(START+7)
        frozen.stamps["policies"] = START+5
        self.assertEqual(self.step(7, sample=frozen)["passes"], 1)
        self.assertEqual(self.step(10, n3_tx_total=95)["passes"], 1)
        self.assertEqual(self.step(11, policies=0)["passes"], 0)
        self.assertFalse(self.tracker.path.exists())
        self.assertEqual(self.step(20)["passes"], 1)
        self.assertEqual(self.step(55)["passes"], 1)
        self.assertEqual(self.step(60)["baseline"]["checks"], [START+55, START+60])

    def test_no_learning_from_incomplete_stale_or_mismatched_input(self):
        self.step(5)
        self.assertEqual(self.step(6, 6, self.changed)["passes"], 0)
        self.assertEqual(self.step(10, 5)["passes"], 1)
        self.assertEqual(self.step(15, 12)["passes"], 1)
        sample = reading(START+16)
        del sample.values["n3_tx_total"]
        self.assertEqual(self.step(16, 12, sample=sample)["passes"], 0)
        self.assertEqual(self.step(21, 22)["state"], "waiting")
        self.assertEqual(self.step(330, 20)["state"], "waiting")
        self.assertFalse(self.tracker.path.exists())

    def test_compatible_drift_cannot_replace_the_reference(self):
        base = self.learn()
        other = configuration.example_model()
        other["nssf"].extend(["2", "3"])
        self.step(25, 20, other)
        result = self.step(30, 20, other)
        self.assertEqual(result["baseline"], base)
        self.assertEqual(result["state"], "changed")
        self.assertEqual(result["changes"][0]["fixes"], [])
        self.assertIn("compatible", result["changes"][0]["advice"])
        reordered = dict(other, nssf=["3", "1", "2", "3"])
        result = self.step(45, 40, reordered)
        self.assertEqual(len(result["history"]), 1)
        self.assertEqual(result["changes"][0]["since"], START+20)

    def test_hold_the_first_change_time_across_an_unrelated_update(self):
        self.learn()
        self.step(25, 20, self.changed)
        other = dict(self.changed, nssf=["1", "2"])
        self.step(35, 30, other)
        result = self.step(40, 30, other, sessions=0)
        link, = result["correlations"]
        field, = link["fields"]
        self.assertEqual((field["field"], field["since"], field["earlier"]), ("ue.dnn", START+20, START))
        self.assertEqual(link["sample"], START+40)
        self.assertEqual(len(result["changes"]), 2)
        self.assertIn("internet", field["advice"])
        self.assertEqual(self.step(45, 30, other, sessions=0)["correlations"], [link])

    def test_recovery_keeps_incident_and_requires_two_new_service_passes(self):
        base = self.learn()
        self.step(25, 20, self.changed)
        loss = self.step(35, 20, self.changed, sessions=0)
        self.assertEqual(self.step(45, 40)["state"], "checking")
        self.assertEqual(self.step(50, 40)["passes"], 1)
        self.assertEqual(self.step(52, 40, sample=reading(START+50))["state"], "checking")
        restored = self.step(55, 40)
        self.assertEqual(restored["state"], "restored")
        self.assertEqual(restored["changes"], [])
        self.assertEqual(restored["history"][0]["checks"], [START+50, START+55])
        self.tracker = drift.Tracker(self.checkpoint)
        resumed = self.step(60, 40)
        self.assertEqual(resumed["correlations"], loss["correlations"])
        self.assertEqual(resumed["baseline"], base)
        self.assertEqual(resumed["state"], "restored")
        self.assertFalse(self.tracker.broken)

    def test_first_scan_after_fault_or_same_second_cannot_explain_fault(self):
        for when in (25, 26):
            with self.subTest(when=when):
                self.tracker = drift.Tracker()
                self.monitor = Monitor(cloud_lab=True)
                self.step(5)
                self.step(10)
                loss = self.step(30, when, self.changed, sample=reading(START+25, sessions=0))
                self.assertEqual(loss["state"], "changed")
                self.assertFalse(loss["correlations"])
                self.assertFalse(self.step(35, when, self.changed, sessions=0)["correlations"])

    def test_rejection_before_change_is_conflicting_evidence(self):
        self.learn()
        loss = reading(START+25, sessions=0)
        loss.log_times["pdu_reject"] = START+18
        self.assertFalse(self.step(25, 20, self.changed, sample=loss)["correlations"])

    def test_recent_repeat_scan_does_not_renew_old_drift(self):
        self.learn()
        for offset in (20, 130, 250, 340):
            self.step(offset+5, offset, self.changed)
        result = self.step(350, 340, self.changed, sessions=0)
        self.assertFalse(result["correlations"])
        self.assertEqual(result["changes"][0]["since"], START+20)

    def test_stale_scan_and_telemetry_gap_cannot_create_a_link(self):
        self.learn()
        self.assertEqual(self.step(301)["state"], "stale")
        self.assertEqual(self.step(310, 305, self.changed)["changes"][0]["since"], None)
        self.assertFalse(self.step(315, 305, self.changed, sessions=0)["correlations"])
        self.assertEqual(self.step(316, 300)["state"], "stale")
        self.assertEqual(self.step(317, 305)["state"], "stale")

    def test_restart_does_not_reuse_a_previous_healthy_measurement(self):
        self.learn()
        self.step(25, 20, self.changed)
        self.tracker = drift.Tracker(self.checkpoint)
        self.assertFalse(self.step(30, 20, self.changed, sessions=0)["correlations"])

    def test_exercises_missing_telemetry_and_unrelated_faults_are_excluded(self):
        self.learn()
        self.step(25, 20, self.changed)
        self.assertFalse(self.step(30, 20, self.changed, n6_success=0)["correlations"])
        self.step(35, 20, self.changed, sample=Snapshot({}, {}))
        self.assertFalse(self.step(40, 20, self.changed, sessions=0)["correlations"])
        sample = reading(START+45)
        trial = Trial(42, "pending", START+40, START+44, "n6")
        exercise = Snapshot(sample.values, sample.stamps, {}, trial)
        state = self.step(45, 20, self.changed, sample=exercise)
        self.assertEqual((state["state"], state["changes"]), ("paused", []))

    def test_authentication_needs_a_timestamped_reject(self):
        self.learn()
        self.changed = configuration.example_model()
        self.changed["profiles"][0]["status"] = "barred"
        self.step(25, 20, self.changed)
        rejected = reading(START+35, rejects_5m=1)
        without = drift.Tracker()
        without.data = self.tracker.data
        without.previous = self.tracker.previous
        report = self.monitor.observe(rejected)
        self.assertFalse(without.correlate(report, rejected, START+35))
        rejected.log_times["auth_reject"] = START+31
        result = self.tracker.observe(self.changed, START+20, rejected, report, START+35)
        link, = result["correlations"]
        self.assertEqual(link["evidence"], START+31)
        self.assertIn("authorization", link["fields"][0]["advice"])

    def test_history_is_bounded_and_uses_the_original_reference(self):
        base = self.learn()
        for i in range(drift.KEEP+5):
            other = dict(self.changed, smf=["internet", f"enterprise-{i}"])
            result = self.step(25+i*5, 20+i*5, other)
        self.assertEqual(len(result["history"]), drift.KEEP-1)
        self.assertEqual(result["baseline"], base)
        self.assertEqual(len(self.tracker.data["versions"]), drift.KEEP)
        self.tracker = drift.Tracker(self.checkpoint)
        self.assertEqual(self.step(115, 110, self.changed)["state"], "changed")

    def test_preserve_unreadable_or_fabricated_checkpoint(self):
        self.learn()
        path = self.tracker.path
        saved = json.loads(path.read_text())
        saved["versions"][0]["model"]["smf"] = ["<script>"]
        for raw in (b"{", b"x"*512001, json.dumps(saved).encode()):
            path.write_bytes(raw)
            self.tracker = drift.Tracker(self.checkpoint)
            result = self.step(22)
            self.assertEqual(result["state"], "unavailable")
            self.assertNotIn("<script>", json.dumps(result))
            self.assertEqual(path.read_bytes(), raw)

    def test_failed_write_cannot_publish_a_verified_reference(self):
        self.step(5)
        with patch.object(drift, "save", side_effect=OSError()):
            result = self.step(10)
        self.assertEqual((result["state"], result["baseline"]), ("unavailable", None))
        self.assertEqual(self.step(15)["state"], "unavailable")



class Presentation(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        env = patch.dict(os.environ, LAB_PROM_PORT="9090")
        env.start()
        self.addCleanup(env.stop)
        self.live = dashboard.Live("http://127.0.0.1:9090", Monitor(cloud_lab=True), 5, self.directory)
        self.model = configuration.example_model()
        self.changed = configuration.example_model()
        self.changed["profiles"][0]["dnn"] = "labtest"

    def refresh(self, offset, **values):
        now = START+offset
        sample = reading(now, **values)
        with patch.object(dashboard, "poll", return_value=sample), \
                patch.object(dashboard.time, "time", return_value=now):
            self.live.refresh()
        return self.live.latest

    def scan(self, offset, model, scope="lab"):
        save(self.directory/f"config-{scope}.json", dict(scope=scope, at=START+offset, model=model))

    def fault(self):
        self.scan(0, self.model)
        self.refresh(5)
        self.refresh(10)
        self.scan(20, self.changed)
        self.refresh(25)
        return self.refresh(30, sessions=0, n6_success=0)

    def test_problem_and_copilot_use_the_server_observation_without_dispatch(self):
        with patch.object(repair, "send") as dispatch:
            frame = self.fault()
            link, = frame["drift"]["correlations"]
            self.assertEqual(link["id"], "session")
            self.assertEqual(set(frame["active"]), {"session", "reachability"})
            self.assertNotIn('"model":', json.dumps(frame["drift"]))
            def ask(question, source="live", age=0):
                return copilot.answer(frame, question, source=source, now=frame["time"]+age)
            result = ask("What changed before the PDU session failure?")
            self.assertEqual(result["intent"], "drift")
            self.assertIn("Prior change", json.dumps(result["facts"]))
            self.assertIn("Earlier change", json.dumps(ask("Why did the PDU session fail?")["facts"]))
            self.assertNotIn("Earlier change", json.dumps(ask("Why did the N6 echo fail?")["facts"]))
            self.assertNotIn("Prior change", json.dumps(ask("What changed before the N6 failure?")["facts"]))
            self.assertEqual(ask("Review N4 guest configuration drift")["facts"], [])
            self.assertEqual(ask("Revert the configuration drift")["intent"], "action")
            self.assertEqual(ask("Review drift for IMSI 123456789")["intent"], "private")
            self.assertEqual(ask("Review drift", "demo")["facts"], [])
            self.assertEqual(ask("Review drift", age=31)["facts"], [])
            with self.assertRaises(ValueError):
                dashboard.question_frame(dict(source="live", question="Drift?", drift={}), frame, START+30)
            dispatch.assert_not_called()

    def test_drift_projection_does_not_cross_incidents(self):
        frame = self.fault()
        frame["incidents"].insert(0, dict(id="session", opened=START+31))
        answer = copilot.answer(frame, "What changed before the last session failure?", source="live", now=START+32)
        self.assertNotIn("Prior change", json.dumps(answer["facts"]))

    def test_only_main_lab_readings_qualify_for_drift(self):
        self.scan(0, self.changed, "n6")
        self.assertEqual(self.refresh(5)["drift"]["state"], "waiting")
        self.scan(0, self.model)
        self.assertEqual(self.refresh(10)["drift"]["state"], "learning")
        frame = self.refresh(15)
        self.assertEqual(frame["drift"]["state"], "clear")
        self.assertNotIn("labtest", json.dumps(frame["drift"]))
        self.assertEqual(frame["configuration"]["n6"]["state"], "blocked")
        for url, folder in (("http://other:9090", self.directory), ("http://127.0.0.1:9090", None)):
            with patch.object(configuration, "read_with_model") as read:
                self.live = dashboard.Live(url, Monitor(cloud_lab=True), 5, folder)
                self.assertNotIn("drift", self.refresh(20))
                read.assert_not_called()

    def test_examples_use_the_same_tracker_but_no_disk(self):
        with patch.object(drift, "save") as write:
            examples = drift_demo.examples()
            write.assert_not_called()
        for case in ("dnn", "tac", "compatible", "late", "restored"):
            result = examples[case]
            self.assertTrue(result["simulated"])
            self.assertEqual(len(result["correlations"]), int(case not in ("compatible", "late")))
        self.assertEqual(examples["restored"]["state"], "restored")
        self.assertEqual(examples["tac"]["correlations"][0]["id"], "registration")
        self.assertEqual(examples["compatible"]["changes"][0]["fixes"], [])
