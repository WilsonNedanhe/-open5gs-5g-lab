"""Multi-signal risk evidence, measured timings and separation from control."""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from random import Random
from unittest.mock import patch

from core_agent import drills, risk, simulation
from core_agent.copilot import answer
from core_agent.dashboard import RISK, question_frame, replay
from core_agent.history import History
from core_agent.maintenance import Maintenance
from core_agent.monitor import Monitor


END = drills.ORIGIN
REQUEST = "[2026-12-30 05:26:41.491] [nas] [debug] Sending PDU Session Establishment Request"
ACCEPT = "[2026-12-30 05:26:42.058] [nas] [debug] PDU Session Establishment Accept received"


def rows():
    history = []
    for minute in range(-12, 1):
        stamp = END + minute * 60
        row = drills.history_row("amf", minute, 20)
        drills.add_quality(row, stamp)
        row["probe", "setups"] = minute + 13
        history.append(row)
    return history


def classify(*lines):
    script = Path(__file__).resolve().parents[1] / "cloud-lab/events.sh"
    with tempfile.TemporaryDirectory() as tmp:
        output = Path(tmp) / "quality.prom"
        subprocess.run(["sh", script, tmp, output], input="\n".join(lines) + "\n",
                       text=True, check=True, stdout=subprocess.DEVNULL)
        data = output.read_text()
        return {key: float(value) for key, value in (line.split() for line in data.splitlines())}


class QualityEvents(unittest.TestCase):
    def test_real_timestamps_and_only_fixed_measurements(self):
        result = classify(REQUEST, ACCEPT, "NGAP failure 1234567890", "[nas] Initial Registration failed [test]",
                          "No Heartbeat from SMF (../src/upf/pfcp-sm.c:200)",
                          "No Heartbeat from UPF (../src/smf/pfcp-sm.c:300)",
                          "No Heartbeat from SMF (../src/amf/gmm-sm.c:100)")
        self.assertGreater(result.pop("corescope_pdu_setup_observed_seconds"), 0)
        self.assertEqual(result, dict(corescope_pfcp_heartbeat_timeouts_total=2,
                                      corescope_registration_failures_total=1,
                                      corescope_pdu_setups_total=1, corescope_pdu_setup_seconds=.567))

    def test_unmatched_retried_rejected_and_ambiguous_requests(self):
        for lines in ((ACCEPT,), (REQUEST, REQUEST, ACCEPT),
                      (REQUEST, "[nas] PDU Session Establishment Reject received", ACCEPT),
                      (REQUEST, "[nas] Retransmitting PDU Session Establishment Request due to T3580 expiry", ACCEPT),
                      (REQUEST, ACCEPT.replace("42.058", "40.000")), (REQUEST, ACCEPT.replace("05:26", "05:28")),
                      (REQUEST, ACCEPT.replace("12-30", "12-31")), (REQUEST, ACCEPT.replace("42.058", "broken"))):
            with self.subTest(lines=lines):
                result = classify(*lines)
                self.assertEqual(result["corescope_pdu_setups_total"], 0)
                self.assertNotIn("corescope_pdu_setup_seconds", result)

    def test_minute_boundary_and_late_duplicate_accept(self):
        result = classify(REQUEST.replace("41.491", "59.491"), ACCEPT.replace("26:42", "27:00"), ACCEPT)
        self.assertEqual(result["corescope_pdu_setup_seconds"], .567)
        self.assertEqual(result["corescope_pdu_setups_total"], 1)


class RiskRules(unittest.TestCase):
    def test_requires_complete_window_and_marks_old_or_missing_timings(self):
        history = rows()
        self.assertEqual(risk.assess(history[-5:], END)["state"], "learning")
        healthy = risk.assess(history, END)
        self.assertEqual(healthy["state"], "quiet")
        self.assertEqual(healthy["available"], 4)
        self.assertTrue(all(s["trend"] == [0]*7 for s in healthy["signals"]))
        for value in (END - 300, END + 1, None):
            history[-1]["probe", "observed"] = value
            result = risk.assess(history, END)
            self.assertEqual(result["state"], "partial")
            self.assertEqual(result["available"], 3)
            self.assertIsNone(result["signals"][2]["trend"][-1])

    def test_gaps_restarts_trials_and_unhealthy_workloads_block_forecast(self):
        for key, value in ((("probe", "drill"), 1), (("amf", "boot"), 2), (("smf", "ok"), 0),
                           (("probe", "checked"), END-16), (("probe", "echo"), 0),
                           (("smf", "peers"), 0), (("smf", "sessions"), 0)):
            history = rows()
            history[-1][key] = value
            self.assertEqual(risk.assess(history, END)["signals"], [])
        history = rows()
        del history[-2]["probe", "ok"]
        self.assertEqual(risk.assess(history, END)["state"], "learning")

    def test_counter_resets_and_missing_process_data_do_not_mean_zero(self):
        history = rows()
        history[-3]["probe", "failures"] = 2
        del history[-2]["probe", "timeouts"]
        del history[-1]["amf", "rss"]
        result = risk.assess(history, END)
        self.assertEqual(result["available"], 1)
        self.assertEqual(result["active"], [])

    def test_recounting_one_pair_cannot_confirm_warning(self):
        history = rows()
        for row in history[-2:]:
            row["probe", "timeouts"] = 1
            row["probe", "failures"] = 2
        result = risk.assess(history, END)
        self.assertEqual(result["state"], "watch")
        self.assertEqual(result["persistent"], ["pfcp", "registration"])
        self.assertEqual(result["fresh"], [])
        history[-1]["probe", "failures"] = 3
        result = risk.assess(history, END)
        self.assertEqual(result["state"], "warning")
        self.assertEqual(result["fresh"], ["registration"])

    def test_stale_setup_timestamp_cannot_confirm_a_warning(self):
        history = rows()
        for row in history[-2:]:
            row["probe", "timeouts"] = 1
            row["probe", "latency"] = 1.2
            row["probe", "observed"] = END-60
        self.assertEqual(risk.assess(history, END)["state"], "watch")
        history[-1]["probe", "observed"] = END-10
        self.assertEqual(risk.assess(history, END)["state"], "warning")

    def test_process_table_shows_only_available_aggregate_measurements(self):
        history = rows()
        history[-1]["smf", "cpu"] = .324
        history[-1]["smf", "rss"] = 40 * risk.MIB
        del history[-1]["upf", "rss"]
        resource = risk.assess(history, END)["signals"][-1]
        self.assertFalse(resource["available"])
        self.assertEqual(len(resource["processes"]), 3)
        self.assertIn(dict(nf="SMF", cpu=32.4, memory=40, growth=8, files=3.2), resource["processes"])

    def test_one_source_or_changing_pairs_are_insufficient(self):
        history = rows()
        for row in history[-2:]:
            row["probe", "timeouts"] = 2
        history[-2]["probe", "latency"] = 1.0
        history[-1]["probe", "failures"] = 3
        result = risk.assess(history, END)
        self.assertEqual(result["active"], ["pfcp", "registration"])
        self.assertEqual(result["persistent"], ["pfcp"])
        self.assertEqual(result["state"], "watch")

    def test_resources_share_one_vote_and_require_sustained_pressure(self):
        for field, value in (("cpu", .75), ("rss", 48*risk.MIB), ("open", 800)):
            history = rows()
            history[-1]["smf", field] = value
            self.assertFalse(risk.assess(history, END)["active"])
            for row in history[-3:]:
                row["smf", field] = value
            self.assertEqual(risk.assess(history, END)["active"], ["resources"])
        for row in history[-3:]:
            row["smf", "cpu"] = .98
            row["amf", "cpu"] = .92
        result = risk.assess(history, END)
        self.assertEqual(result["state"], "watch")
        self.assertEqual(result["persistent"], ["resources"])

    def test_live_advisory_cannot_open_an_incident_or_send_a_repair(self):
        history = rows()
        for row in history[-2:]:
            row["probe", "timeouts"] = 1
            row["probe", "latency"] = 1.1
        monitor = History(Monitor(cloud_lab=True))
        monitor.maintenance = Maintenance("http://example.invalid")
        with patch("core_agent.ranges.read", return_value=history), patch("core_agent.repair.send") as send:
            report = monitor.observe(drills.snapshot("smf", 0, 20, False), END)
            self.assertEqual(report["prevention"]["risk"]["state"], "warning")
            self.assertEqual(report["status"], "clear")
            self.assertFalse(report["incidents"])
            self.assertIsNone(report["recommendation"])
            self.assertIsNone(report["repair"])
            send.assert_not_called()


class PairedTests(unittest.TestCase):
    def test_support_does_not_read_any_future_or_profile_label(self):
        for key in drills.SIGNALS:
            ramp, relief = [drills.exercise(key, drills.trace(key, profile, Random(8)), context=Random(7))
                            for profile in ("ramp", "ease")]
            self.assertEqual(ramp["support"], relief["support"])
            self.assertNotEqual(ramp["opened"], relief["opened"])

    def test_original_learner_and_paired_union_use_identical_holdouts(self):
        result = simulation.benchmark(2)
        base, combined = result["fault"], result["combined"]
        self.assertEqual((combined["scored"], combined["excluded"]), (70, 10))
        self.assertGreaterEqual(combined["tp"], base["tp"])
        self.assertGreaterEqual(combined["fp"], base["fp"])
        self.assertEqual(result["profiles"]["sudden"]["combined"]["tp"], 0)
        self.assertNotIn("brier", combined)
        self.assertTrue(all(c["support"] is None for c in drills.batch(1, "train")))

    def test_demo_warnings_are_separate_from_fault_and_recovery(self):
        for name, target in zip(RISK, ("association", "registration")):
            frames = replay(name, END)
            json.dumps(frames, allow_nan=False)
            self.assertEqual([f["active"] for f in frames], [{}, {}, {target: 0}, {target: 1}, {}])
            self.assertEqual([f["prevention"].get("risk", {}).get("state") for f in frames],
                             ["watch", "warning", None, None, "partial"])
            self.assertTrue(all(f["repair"] is None and f["policy"] is None for f in frames))
            self.assertIn("resolved", frames[-1]["incidents"][0])
            request = dict(source="demo", scenario=name, step=1, start=END, question="What is the fault risk?")
            frame, query, _ = question_frame(request, None, END)
            self.assertEqual(frame, frames[1])
            with patch("core_agent.copilot.classify", side_effect=AssertionError):
                response = answer(frame, query, source="demo", now=END, port=9999)
            self.assertEqual(response["intent"], "risk")
            self.assertEqual(len(response["facts"]), 4)
            self.assertIn("Warning", response["title"])
            stale = answer(frame, query, source="live", now=END+400)
            self.assertEqual(stale["facts"], [])
            with self.assertRaises(ValueError):
                question_frame(request | {"risk": {}}, None, END)
