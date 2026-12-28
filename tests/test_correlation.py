"""Fault relationships require evidence and never relax recovery or repair gates."""

import unittest

from core_agent import repair
from core_agent.dashboard import MULTIPLE, replay
from core_agent.monitor import Monitor
from core_agent.telemetry import Snapshot, Trial


def sample(stamp=100, times=None, **changes):
    values = dict(amf=1, smf=1, upf=1, pcf=1, registered=1, sessions=0, rejects_5m=0,
                  n3_in_pps=0.5, n3_out_pps=0.5, n6_success=1, smf_peers=0, upf_peers=0)
    values.update(changes)
    return Snapshot(values, dict.fromkeys(values, stamp), times or {})


class CorrelationTests(unittest.TestCase):
    def test_n4_loss_must_precede_rejection_and_be_unresolved(self):
        for times in ({}, {"pfcp_down": 85}, {"pfcp_down": 92, "pdu_reject": 92},
                      {"pfcp_down": 95, "pdu_reject": 90}, {"pfcp_down": 35, "pdu_reject": 80},
                      {"pfcp_down": 85, "pdu_reject": 90, "pfcp_up": 94},
                      {"pfcp_down": 85, "pdu_reject": 90, "pdu_active": 95},
                      {"pfcp_down": 85, "pdu_reject": 101}):
            report = Monitor(cloud_lab=True).observe(sample(times=times))
            self.assertEqual(len(report["investigations"]), 2, times)
            self.assertTrue(all(not g["related"] for g in report["investigations"]))
        late = sample(times={"pfcp_down": 85, "pdu_reject": 90})
        late.stamps["sessions"] = 89
        self.assertEqual(len(Monitor(cloud_lab=True).observe(late)["investigations"]), 2)

    def test_only_current_faults_group_and_each_recovers_separately(self):
        mon = Monitor(cloud_lab=True)
        report = mon.observe(sample(times={"upf_pfcp_down": 70, "pdu_reject": 90}, pcf=0))
        linked, separate = report["investigations"]
        self.assertEqual((linked["lead"], linked["related"]), ("association", ["session"]))
        self.assertEqual([e["time"] for e in linked["timeline"]], [70, 90])
        self.assertEqual(separate["lead"], "pcf")
        after = mon.observe(sample(105, smf_peers=1, upf_peers=1))
        self.assertFalse(after["investigations"])
        self.assertEqual(after["active"], {"pcf": 1, "association": 1, "session": 0})
        self.assertEqual(mon.observe(sample(110, smf_peers=1, upf_peers=1))["active"], {"session": 0})

    def test_access_needs_ue_evidence_and_no_later_success(self):
        for times, count in (({}, 2), ({"auth_reject": 98}, 1),
                             ({"auth_reject": 98, "registered": 99}, 2)):
            snap = sample(times=times, registered=0, rejects_5m=1)
            report = Monitor().observe(snap)
            self.assertEqual(len(report["investigations"]), count)

    def test_independent_faults_cannot_authorize_a_repair(self):
        times = dict(n4_isolated=70, pfcp_up=40, upf_pfcp_up=40, pfcp_down=80,
                     upf_pfcp_down=81, echo_disabled=90, probe_lost=93)
        sample1 = sample(times=times, sessions=1, n6_success=0)
        snap = Snapshot(sample1.values, sample1.stamps, times, Trial(42, "pending", 70, 98, "n4"))
        groups = Monitor(cloud_lab=True).observe(snap)["investigations"]
        self.assertEqual([g["lead"] for g in groups], ["association", "reachability"])
        self.assertTrue(all(g["level"] == "observed" and not g["related"] for g in groups))
        self.assertFalse(repair.eligible(snap, 101, "n4"))

    def test_replays_keep_original_explanations_after_independent_recovery(self):
        for name in MULTIPLE:
            first, second, last = replay(name, 10000)
            self.assertEqual(len(first["active"]), 2)
            self.assertEqual(len(first["investigations"]), 2 if name == "n4_echo" else 1)
            self.assertEqual(list(second["active"].values()), [1, 1])
            self.assertEqual(last["status"], "clear")
            self.assertFalse(last["investigations"])
            for item in last["incidents"][:2]:
                self.assertTrue(item["investigation"])
                self.assertTrue(item["resolved"])
                for event in item["investigation"]["timeline"]:
                    self.assertLessEqual(event["time"], item["opened"])
