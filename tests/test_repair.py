"""Fixed-scope N6 exercise, operator decisions, verification and rollback."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import call, patch

from core_agent import repair
from core_agent.dashboard import History
from core_agent.monitor import Monitor
from core_agent.telemetry import Snapshot, TelemetryError, Trial, parse


URL = "http://127.0.0.1:9090"


def frame(stage="pending", stamp=100, ticket=42, **changes):
    values = dict(amf=1, smf=1, upf=1, pcf=1, registered=1, sessions=1, smf_peers=1, upf_peers=1, rejects_5m=0,
                  n3_in_pps=0.5, n3_out_pps=0.4, n6_success=int(stage in ("verifying", "committed")))
    values.update(changes)
    logs = dict(pfcp_up=65, upf_pfcp_up=65, registered=70, pdu_active=75, echo_disabled=90, probe_lost=94)
    changed = dict(pending=90, verifying=102, committed=115, rolled_back=138, rejected=105)
    trial = Trial(ticket, stage, changed[stage], stamp - 1) if stage else None
    return Snapshot(values, dict.fromkeys(values, stamp), logs, trial)


class GuardTests(unittest.TestCase):
    def test_only_the_isolated_diagnosed_fault_is_eligible(self):
        self.assertTrue(repair.eligible(frame(), 101))
        for sample in (frame(None), frame("rejected"), frame(n6_success=1), frame(upf=0),
                       frame(sessions=2), frame(registered=0), frame(n3_in_pps=0), frame(rejects_5m=2)):
            self.assertFalse(repair.eligible(sample, 101))
        for key in ("echo_disabled", "probe_lost"):
            sample = frame()
            del sample.log_times[key]
            self.assertFalse(repair.eligible(sample, 101))
        sample = frame()
        sample.log_times["pfcp_down"] = 93
        self.assertFalse(repair.eligible(sample, 101))
        self.assertFalse(repair.eligible(frame(), 113))
        self.assertFalse(repair.eligible(frame(stamp=145), 145))

    def test_trial_requires_fresh_publication_and_safe_values(self):
        def snapshot(stage="pending", ticket=42, published=99, **extra):
            rows = [{"metric": {"signal": signal, "stage": stage, **extra}, "value": [100, value]}
                    for signal, value in (("published", published), ("repair_id", ticket),
                                          ("repair_stage_seconds", 90), ("ue_n6_started_seconds", 95),
                                          ("n6_success", 0), ("n6_success_ts", 96))]
            return parse({"status": "success", "data": {"resultType": "vector", "result": rows}}, 100)
        self.assertEqual(snapshot().trial, Trial(42, "pending", 90, 95))
        self.assertEqual(snapshot(scope="n4").trial.incident, "association")
        for row in (snapshot("<script>"), snapshot(scope="unknown"), snapshot(ticket=-1), snapshot(ticket=1.5),
                    snapshot(ticket=2**48), snapshot(published=15), snapshot(published=101)):
            self.assertIsNone(row.trial)

    @patch("core_agent.repair.subprocess.run")
    def test_command_is_fixed_and_never_includes_user_shell_text(self, run):
        for ticket, action in (("12;exit", "apply"), (0, "reject"), (42, "custom")):
            with self.assertRaises(repair.Refused):
                repair.send(ticket, action, "n6")
        run.assert_not_called()
        repair.send(42, "apply", "n6")
        self.assertEqual(run.call_args.args[0][-2:], ["apply", "42"])
        self.assertIn("--host=unix:///var/run/docker.sock", run.call_args.args[0])
        self.assertIn("65534:65534", run.call_args.args[0])
        self.assertNotIn("shell", run.call_args.kwargs)

    def test_audit_contains_no_raw_subscriber_information(self):
        with tempfile.TemporaryDirectory() as folder, patch("builtins.print"):
            path = Path(folder) / "state" / "audit"
            with patch.object(repair, "AUDIT", path):
                repair.audit(42, "approved")
                repair.audit(42, "committed")
                rows = list(map(json.loads, path.read_text().splitlines()))
            self.assertEqual([r["event"] for r in rows], ["approved", "committed"])
            self.assertEqual(set(rows[0]), {"time", "event", "trial"})


class Decisions(unittest.TestCase):
    def setUp(self):
        for name in ("poll", "send", "time", "audit", "check_configuration"):
            mock = patch.object(repair, name)
            setattr(self, name, mock.start())
            self.addCleanup(mock.stop)
        self.time.time.return_value = 101
        self.time.monotonic.return_value = 0

    def test_writes_only_after_matching_approval(self):
        for sample in (frame(ticket=8), frame("committed"), frame(pcf=0), frame(None)):
            self.poll.return_value = sample
            with self.assertRaises(repair.Refused):
                repair.execute(URL, 42)
        self.poll.return_value = frame()
        with patch("sys.argv", ["repair"]), patch("builtins.print"):
            self.assertEqual(repair.main(), 0)
        self.send.assert_not_called()

    def test_rejection_never_applies(self):
        self.poll.side_effect = [frame(), frame("rejected", 105)]
        repair.execute(URL, 42, reject=True)
        self.check_configuration.assert_not_called()
        self.send.assert_called_once_with(42, "reject", "n6")

    def test_commit_requires_distinct_full_samples_and_guest_ack(self):
        partial = frame("verifying", 110)
        partial.stamps["n6_success"] = 105
        self.poll.side_effect = [frame(), frame("verifying", 103, n6_success=0), frame("verifying", 105), partial,
                                 frame("verifying", 114), frame("committed", 117)]
        repair.execute(URL, 42)
        self.assertEqual(self.send.call_args_list, [call(42, "apply", "n6"), call(42, "commit", "n6")])
        self.assertEqual(self.poll.call_count, 6)
        self.assertEqual([c.args[1] for c in self.audit.call_args_list],
                         ["approved", "verification_pass", "verification_pass", "commit_requested", "committed"])

    def test_fault_or_loss_of_telemetry_requests_rollback(self):
        for fault in (frame("verifying", 112, upf=0), frame("verifying", 112, sessions=2),
                      TelemetryError(), frame("verifying", 112, ticket=999)):
            self.send.reset_mock()
            self.poll.side_effect = [frame(), frame("verifying", 105), fault, frame("rolled_back", 140)]
            with self.assertRaises((repair.Refused, TelemetryError)):
                repair.execute(URL, 42)
            self.assertEqual(self.send.call_args_list, [call(42, "apply", "n6"), call(42, "rollback", "n6")])

    def test_verification_timeout_requests_rollback(self):
        self.time.monotonic.side_effect = [0, 23, 24, 25]
        self.poll.side_effect = [frame(), frame("rolled_back", 140)]
        with self.assertRaises(repair.Refused):
            repair.execute(URL, 42)
        self.assertEqual(self.send.call_args_list, [call(42, "apply", "n6"), call(42, "rollback", "n6")])

    def test_temporary_replies_cannot_close_a_live_incident(self):
        history = History(Monitor(cloud_lab=True))
        history.observe(frame(), 100)
        history.observe(frame("verifying", 105), 105)
        held = history.observe(frame("verifying", 110), 110)
        self.assertIn("reachability", held["waiting"])
        self.assertEqual(held["active"], {"reachability": 0})
        history.observe(frame("committed", 120), 120)
        final = history.observe(frame("committed", 125), 125)
        self.assertEqual(final["status"], "clear")
        self.assertEqual(final["incidents"][0]["repair"]["stage"], "committed")

    def test_missing_trial_needs_new_guest_evidence(self):
        monitor = Monitor(cloud_lab=True)
        monitor.observe(frame())
        monitor.observe(frame("verifying", 110))
        self.assertIn("reachability", monitor.observe(frame(None, 115, n6_success=1))["waiting"])
        for stamp in (125, 130):
            fresh = frame(None, stamp, n6_success=1)
            fresh.log_times["ng_setup"] = 120
            report = monitor.observe(fresh)
        self.assertEqual(report["status"], "clear")
