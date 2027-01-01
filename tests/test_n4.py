"""N4 association monitoring and the single-peer exercise."""

import unittest
from dataclasses import replace
from unittest.mock import call, patch

from core_agent import repair
from core_agent.dashboard import History
from core_agent.monitor import Monitor
from core_agent.telemetry import Snapshot, Trial, parse, query


def frame(stamp=100, stage="pending", **updates):
    lost = stage in ("pending", "rolled_back")
    values = dict(amf=1, smf=1, upf=1, pcf=1, registered=1, sessions=1, rejects_5m=0,
                  n3_in_pps=0.5, n3_out_pps=0.4, n6_success=1,
                  smf_peers=int(not lost), upf_peers=int(not lost))
    values.update(updates)
    values = {k: v for k, v in values.items() if v is not None}
    times = dict(pfcp_up=65, upf_pfcp_up=65, n4_isolated=85, pfcp_down=94, upf_pfcp_down=95)
    if stage in ("verifying", "committed") and stamp >= 108:
        times.update(n4_restored=102, pfcp_up=106, upf_pfcp_up=108)
    changed = dict(pending=85, verifying=102, committed=120, rolled_back=125)
    trial = Trial(42, stage, changed[stage], stamp - 1, "n4") if stage else None
    return Snapshot(values, dict.fromkeys(values, stamp), times, trial)


class AssociationTests(unittest.TestCase):
    def test_cloud_only_and_missing_or_invalid_samples(self):
        self.assertNotIn("pfcp_peers_active", query())
        for nf in ("smf", "upf"):
            self.assertIn(f'pfcp_peers_active{{job="open5gs-{nf}"}}', query(True))
            key = nf + "_peers"
            for value, stamp in ((1.5, 99), (-1, 99), (0, 69), (1, 101), ("NaN", 98)):
                rows = [{"metric": {"signal": name}, "value": [100, val]}
                        for name, val in ((key, value), (key + "_ts", stamp))]
                vector = {"status": "success", "data": {"resultType": "vector", "result": rows}}
                self.assertNotIn(key, parse(vector, 100).values)
            for update in ({key: None}, {nf: 0}):
                report = Monitor(cloud_lab=True).observe(frame(**update))
                self.assertIn("association", report["unknown"])
                self.assertNotIn("association", report["active"])

    def test_either_side_can_detect_loss_without_declaring_user_traffic_down(self):
        for gauge in repair.PEERS:
            sample = frame(**{gauge: 1})
            self.assertEqual(Monitor(expect_data=True).observe(sample)["status"], "clear")
            report = Monitor(cloud_lab=True).observe(sample)
            self.assertEqual(report["active"], {"association": 0})
            event, = report["events"]
            self.assertEqual(event["diagnosis"]["level"], "observed")
            self.assertTrue(event["sources"])
            self.assertIn("PFCP", event["first_check"])
            self.assertFalse(repair.eligible(sample, 101, "n4"))

    def test_no_drill_attribution_without_ordered_events(self):
        for updates in ({"n4_isolated": 96}, {"n4_restored": 96}, {"n4_isolated": 0}):
            sample = frame()
            sample.log_times.update(updates)
            report = Monitor(cloud_lab=True).observe(sample)
            self.assertEqual(report["events"][0]["diagnosis"]["level"], "corroborated")
        sample = frame()
        sample.log_times.clear()
        event, = Monitor(cloud_lab=True).observe(sample)["events"]
        self.assertNotIn("diagnosis", event)

    def test_late_logs_explain_the_original_sample_without_rewriting_it(self):
        history = History(Monitor(cloud_lab=True))
        opening = frame()
        del opening.log_times["pfcp_down"], opening.log_times["upf_pfcp_down"]
        original = history.observe(opening, 101)["incidents"][0]
        self.assertEqual(original["diagnosis"]["level"], "inconclusive")
        later = frame(105)
        later.log_times.update(pfcp_down=103, upf_pfcp_down=104)
        self.assertNotIn("follow_up", history.observe(later, 105)["incidents"][0])
        updated = history.observe(frame(110), 110)["incidents"][0]
        self.assertEqual(updated["diagnosis"], original["diagnosis"])
        self.assertEqual(updated["follow_up"]["level"], "observed")
        self.assertEqual(updated["follow_up"]["observed"], 100)
        self.assertNotIn("follow_up", original)

    def test_hold_until_commit_and_two_independent_scrapes(self):
        history = History(Monitor(cloud_lab=True))
        history.observe(frame(), 100)
        for t in (110, 115):
            self.assertIn("association", history.observe(frame(t, "verifying"), t)["waiting"])
        history.observe(frame(123, "committed"), 123)
        replayed = frame(128, "committed")
        replayed.stamps["upf_peers"] = 123
        self.assertEqual(history.observe(replayed, 128)["active"], {"association": 1})
        self.assertEqual(history.observe(frame(130, "committed", smf_peers=None), 130)["active"],
                         {"association": 0})
        history.observe(frame(135, "committed"), 135)
        result = history.observe(frame(140, "committed"), 140)
        incident, = result["incidents"]
        self.assertEqual(result["status"], "clear")
        self.assertEqual(incident["repair"]["stage"], "committed")
        self.assertEqual(incident["after"]["upf_peers"], 1)
        self.assertEqual(incident["evidence"]["upf_peers"], 0)

    def test_rollback_cannot_recover_during_heartbeat_grace_period(self):
        monitor = Monitor(cloud_lab=True)
        monitor.observe(frame())
        monitor.observe(frame(115, "verifying"))
        for stamp in (130, 135):
            sample = frame(stamp, "rolled_back", smf_peers=1, upf_peers=1)
            sample.log_times.update(n4_restored=102, n4_isolated=125)
            self.assertIn("association", monitor.observe(sample)["waiting"])
        monitor.observe(frame(140, "rolled_back"))
        for stamp in (195, 200):
            sample = frame(stamp, "rolled_back", smf_peers=1, upf_peers=1)
            sample.log_times.update(n4_restored=190, n4_isolated=125)
            report = monitor.observe(sample)
        self.assertEqual(report["status"], "clear")


class RepairTests(unittest.TestCase):
    def test_both_losses_and_same_exercise_required(self):
        self.assertTrue(repair.eligible(frame(), 101, "n4"))
        self.assertFalse(repair.eligible(frame(), 101))
        for key in frame().log_times:
            sample = frame()
            del sample.log_times[key]
            self.assertFalse(repair.eligible(sample, 101, "n4"), key)
        for fault in (dict(n6_success=0), dict(sessions=2), dict(rejects_5m=1),
                      dict(n3_in_pps=0), dict(pcf=0), dict(smf_peers=1), dict(upf_peers=None)):
            self.assertFalse(repair.eligible(frame(**fault), 101, "n4"))
        for updates in (dict(n4_restored=98), dict(n4_isolated=80), dict(pfcp_up=96),
                        dict(upf_pfcp_down=83), dict(upf_pfcp_down=101)):
            sample = frame()
            sample.log_times.update(updates)
            self.assertFalse(repair.eligible(sample, 101, "n4"))

    @patch("core_agent.repair.subprocess.run")
    @patch("core_agent.repair.poll", return_value=frame())
    def test_default_approval_and_unknown_scope_cannot_act(self, poll, run):
        for reject in (False, True):
            with self.assertRaises(repair.Refused):
                repair.execute("local", 42, reject=reject)
        with self.assertRaises(repair.Refused):
            repair.send(42, "apply", "other")
        run.assert_not_called()
        repair.send(42, "apply", "n4")
        self.assertEqual(run.call_args.args[0][-3:], ["/tmp/n4.in", "apply", "42"])

    def setUp(self):
        for name in ("time", "audit", "check_configuration"):
            mock = patch.object(repair, name)
            setattr(self, name, mock.start())
            self.addCleanup(mock.stop)
        self.time.time.return_value = 101
        self.time.monotonic.return_value = 0

    @patch("core_agent.repair.send")
    @patch("core_agent.repair.poll")
    def test_wait_for_both_reassociations_and_two_subsequent_probes(self, poll, send):
        partial = frame(115, "verifying")
        partial.stamps["smf_peers"] = 110
        repeated = frame(116, "verifying")
        repeated = replace(repeated, trial=replace(repeated.trial, probe_started=109))
        poll.side_effect = [frame(), frame(105, "verifying", upf_peers=0), frame(109, "verifying"),
                            frame(110, "verifying"), partial, repeated, frame(117, "verifying"), frame(125, "committed")]
        repair.execute("local", 42, scope="n4")
        self.assertEqual(send.call_args_list, [call(42, "apply", "n4"), call(42, "commit", "n4")])
        passes = [c.kwargs["stamps"]["n6_success"] for c in self.audit.call_args_list
                  if c.args[1] == "verification_pass"]
        self.assertEqual(passes, [110, 117])

    @patch("core_agent.repair.send")
    @patch("core_agent.repair.poll")
    def test_loss_of_evidence_after_first_pass_reverts(self, poll, send):
        missing_log = frame(115, "verifying")
        del missing_log.log_times["upf_pfcp_up"]
        for bad in (missing_log, frame(115, "verifying", n6_success=0),
                    frame(115, "verifying", smf_peers=0), frame(115, "verifying", upf_peers=None)):
            send.reset_mock()
            poll.side_effect = [frame(), frame(110, "verifying"), bad, frame(126, "rolled_back")]
            with self.assertRaises(repair.Refused):
                repair.execute("local", 42, scope="n4")
            self.assertEqual(send.call_args_list, [call(42, "apply", "n4"), call(42, "rollback", "n4")])
