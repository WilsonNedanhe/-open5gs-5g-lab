"""Bounded log classification and fault correlation, without live subscribers."""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core_agent.dashboard import History, replay
from core_agent.diagnosis import EVENTS
from core_agent.monitor import Monitor
from core_agent.telemetry import Snapshot, parse


def sample(stamp, times, **changes):
    metrics = dict(amf=1, smf=1, upf=1, pcf=1, registered=1, sessions=1, smf_peers=1, upf_peers=1,
                   n3_in_pps=0.5, n3_out_pps=0.5, n6_success=1, rejects_5m=0)
    metrics.update(changes)
    return Snapshot(metrics, dict.fromkeys(metrics, stamp), times)


class LogTests(unittest.TestCase):
    def test_console_classifier_keeps_only_fixed_timestamp_files(self):
        script = Path(__file__).resolve().parents[1] / "cloud-lab/events.sh"
        messages = {
            "registered": "[\x1b[33mgmm\x1b[0m] INFO: [imsi-123456789012345] Registration complete (../src/amf/gmm-sm.c:2698)",
            "pfcp_up": "[smf] INFO: PFCP associated [127.0.0.7]:8805 (../src/smf/pfcp-sm.c:188)",
            "pfcp_down": "[smf] WARN: No Heartbeat from UPF [127.0.0.7] (../src/smf/pfcp-sm.c:330)",
            "upf_pfcp_up": "[upf] INFO: PFCP associated [198.18.0.13]:8805 (../src/upf/pfcp-sm.c:168)",
            "upf_pfcp_down": "[upf] WARNING: No Heartbeat from SMF [198.18.0.13]:8805 (../src/upf/pfcp-sm.c:309)",
            "n4_isolated": "LAB: private N4 path isolated",
            "n4_restored": "LAB: private N4 path restored",
            "upf_session": "[upf] INFO: [Added] Number of UPF-Sessions is now 1 (../src/upf/context.c:212)",
            "second_upf": "[upf] INFO: [Added] Number of UPF-Sessions is now 2 (../src/upf/context.c:212)",
            "ng_setup": "[ngap] [info] NG Setup procedure is successful",
            "ng_failed": "[ngap] [error] NG Setup procedure is failed. Cause: test",
            "auth_reject": "[nas] [error] Authentication Reject received",
            "reg_reject": "[nas] [error] Initial Registration failed [test]",
            "pdu_reject": "[nas] [error] PDU Session Establishment Reject received [test]",
            "pdu_active": "[nas] [info] PDU Session establishment is successful PSI[1]",
            "second_pdu": "[nas] [info] PDU Session establishment is successful PSI[2]",
            "test_start": "LAB: requesting a second PDU session",
            "pdu_retry": "[nas] [warning] Retransmitting PDU Session Establishment Request due to T3580 expiry",
            "test_tunnel": "LAB: second PDU tunnel active",
            "test_echo": "LAB: second PDU echo verified",
            "test_complete": "LAB: second PDU released and original echo verified",
            "test_failed": "LAB: new PDU check failed",
            "echo_disabled": "LAB: private N6 echo replies disabled",
            "echo_enabled": "LAB: private N6 echo replies enabled",
            "probe_lost": "LAB: UE to N6 echo success=0",
            "probe_ok": "LAB: UE to N6 echo success=1",
        }
        self.assertEqual(messages.keys(), EVENTS.keys())
        with tempfile.TemporaryDirectory() as directory:
            for key, line in messages.items():
                subprocess.run(["sh", script, directory], input=line + "\nunknown subscriber payload\n",
                               stdout=subprocess.DEVNULL, text=True, check=True)
                result, = Path(directory).iterdir()
                self.assertEqual(result.name, key)
                self.assertTrue(result.read_text().strip().isdecimal())
                result.unlink()

    def test_untrusted_event_labels_and_stale_files(self):
        def vector(published):
            results = [
                {"metric": {"signal": "event", "event": key}, "value": [1000, value]}
                for key, value in (("registered", 980), ("ng_failed", 1001), ("auth_reject", "NaN"),
                                   ("<unsafe>", 990), ("pfcp_down", 999), ("pdu_active", 0))
            ]
            results.append({"metric": {"signal": "published"}, "value": [1000, published]})
            return parse({"status": "success", "data": {"resultType": "vector", "result": results}}, 1000)
        self.assertEqual(vector(995).log_times, {"registered": 980})
        for published in (950, 1001):
            self.assertFalse(vector(published).log_times)


class DiagnosisTests(unittest.TestCase):
    def test_drill_preserves_evidence_through_recovery(self):
        history = History(Monitor(cloud_lab=True))
        times = {"registered": 971, "pdu_active": 978, "echo_disabled": 989, "probe_lost": 992}
        initial = history.observe(sample(1000, times, n6_success=0), 1001)
        finding = initial["incidents"][0]["diagnosis"]
        self.assertEqual(finding["level"], "observed")
        self.assertEqual([r["time"] for r in finding["timeline"]], sorted(times.values()))
        times["echo_enabled"] = 1014
        self.assertEqual(history.observe(sample(1015, times), 1016)["active"], {"reachability": 1})
        # Additional log evidence cannot satisfy a second recovery check.
        times["probe_ok"] = 1016
        self.assertEqual(history.observe(sample(1015, times), 1017)["active"], {"reachability": 1})
        recovered = history.observe(sample(1020, times), 1021)
        self.assertEqual(recovered["status"], "clear")
        self.assertEqual(recovered["incidents"][0]["diagnosis"], finding)
        self.assertEqual(len(recovered["timeline"]), 6)

    def test_late_old_and_contradictory_logs_do_not_explain_a_fault(self):
        for times in ({"echo_disabled": 974, "probe_lost": 990}, {"echo_disabled": 1001},
                      {"echo_disabled": 990, "echo_enabled": 998, "probe_lost": 993},
                      {"echo_disabled": 990}, {"echo_disabled": 990, "probe_lost": 989},
                      {"echo_disabled": 990, "probe_lost": 992, "probe_ok": 998},
                      {"pfcp_down": 982, "pfcp_up": 982}, {"pfcp_down": 939}):
            snapshot = sample(1000, {"pdu_active": 925, **times}, n6_success=0)
            event, = Monitor(cloud_lab=True).observe(snapshot)["events"]
            self.assertEqual(event["diagnosis"]["level"], "inconclusive")
        old = sample(1000, {"echo_disabled": 650}, n6_success=0)
        self.assertNotIn("diagnosis", Monitor(cloud_lab=True).observe(old)["events"][0])

    def test_each_demo_diagnosis_has_scoped_evidence(self):
        for problem, title in (("traffic", "N4"), ("session", "PDU"), ("registration", "N2"),
                               ("authentication", "Authentication")):
            frame = replay(problem, 10000)[0]
            finding = frame["incidents"][0]["diagnosis"]
            self.assertIn(title, finding["title"])
            self.assertTrue(finding["timeline"])
        self.assertNotIn("diagnosis", replay("upf", 10000)[0]["incidents"][0])

    @patch("core_agent.monitor.prioritize", return_value=0)
    def test_logs_never_open_incidents_or_enter_model_input(self, rank):
        times = {"ng_failed": 999, "auth_reject": 999, "pfcp_down": 999}
        monitor = Monitor(cloud_lab=True, ai_port=1234)
        self.assertEqual(monitor.observe(sample(1000, times))["status"], "clear")
        rank.assert_not_called()
        event, = monitor.observe(sample(1005, times, sessions=0))["events"]
        self.assertIn("N4", event["diagnosis"]["title"])
        self.assertNotIn("ng_failed", json.dumps(rank.call_args.args[1]))
        self.assertNotIn("log_times", rank.call_args.args[1])
        self.assertEqual([e["source"] for e in event["diagnosis"]["timeline"]], ["SMF"])
