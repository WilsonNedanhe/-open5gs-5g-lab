"""A recovered N4 link and successful new session are separate claims."""

from dataclasses import replace
import unittest
from unittest.mock import patch

from core_agent import repair
from core_agent.dashboard import History
from core_agent.monitor import Monitor
from core_agent.session_check import STEPS, session_check
from core_agent.telemetry import Snapshot, Trial, parse


def frame(stamp=140, **updates):
    values = dict(amf=1, smf=1, upf=1, pcf=1, registered=1, sessions=1, rejects_5m=0,
                  n3_in_pps=0.5, n3_out_pps=0.4, n6_success=1, smf_peers=1, upf_peers=1)
    values.update(updates)
    times = dict(pfcp_up=92, upf_pfcp_up=93, test_start=102, second_upf=103,
                 second_pdu=104, test_tunnel=105, test_echo=108, test_complete=122)
    return Snapshot(values, dict.fromkeys(values, stamp), {k: v for k, v in times.items() if v <= stamp},
                    Trial(12, "committed", 100, stamp - 1, "n4", True))


class SessionTests(unittest.TestCase):
    def test_parse_only_known_validation_modes_on_n4(self):
        def sample(scope, validate):
            rows = [{"metric": {"signal": key, "stage": "committed", "scope": scope, "validate": validate},
                     "value": [150, value]} for key, value in
                    (("published", 149), ("repair_id", 12), ("repair_stage_seconds", 100),
                     ("n6_success", 1), ("n6_success_ts", 140), ("ue_n6_started_seconds", 139))]
            return parse({"status": "success", "data": {"resultType": "vector", "result": rows}}, 150)
        self.assertTrue(sample("n4", "1").trial.validate)
        self.assertFalse(sample("n4", "0").trial.validate)
        self.assertIsNone(sample("n6", "1").trial)
        self.assertIsNone(sample("n4", "maybe").trial)

    def test_no_implicit_success_from_commit_or_ordinary_traffic(self):
        s = frame()
        for trial in (None, replace(s.trial, validate=False), replace(s.trial, stage="rolled_back")):
            self.assertIsNone(session_check(replace(s, trial=trial)))
        self.assertEqual(session_check(frame(101))["state"], "running")
        self.assertEqual(session_check(frame(110, sessions=2))["state"], "running")
        self.assertEqual(session_check(s)["state"], "passed")
        for key in STEPS:
            broken = frame()
            broken.log_times[key] = 99
            self.assertNotEqual(session_check(broken)["state"], "passed")
        for times in (dict(test_tunnel=103), dict(test_echo=105), dict(second_pdu=109)):
            broken = frame()
            broken.log_times.update(times)
            self.assertEqual(session_check(broken)["state"], "unknown")
        self.assertEqual(session_check(replace(frame(225), log_times={}))["state"], "unknown")

    def test_retransmission_is_context_not_success(self):
        pending = frame(120)
        pending.log_times.clear()
        pending.log_times.update(test_start=102, pdu_retry=119)
        self.assertEqual(session_check(pending)["state"], "running")
        delayed = frame(160)
        delayed.log_times.update(pending.log_times, second_upf=120, second_pdu=120,
                                 test_tunnel=121, test_echo=124, test_complete=142)
        result = session_check(delayed)
        self.assertEqual(result["state"], "passed")
        self.assertIn("T3580", result["timeline"][1]["message"])

    def test_history_captures_late_test_result_without_changing_old_frames(self):
        history = History(Monitor(cloud_lab=True))
        s = frame(91, smf_peers=0, upf_peers=0)
        history.observe(replace(s, trial=replace(s.trial, stage="pending", changed=81)), 91)
        history.observe(frame(107, sessions=2), 107)
        before = history.observe(frame(112, sessions=2), 112)
        self.assertEqual(before["status"], "clear")
        latest = history.observe(frame(), 140)
        self.assertEqual(before["incidents"][0]["session_check"]["state"], "running")
        self.assertEqual(latest["incidents"][0]["session_check"]["state"], "passed")
        self.assertEqual(latest["incidents"][0]["resolved"], 112)

    @patch("core_agent.repair.audit")
    @patch("core_agent.repair.time")
    @patch("core_agent.repair.poll")
    def test_controller_requires_a_second_smf_session_and_fresh_cleanup(self, poll, clock, audit):
        clock.monotonic.return_value = 0
        stale = frame(125)
        stale.stamps["smf_peers"] = 121
        poll.side_effect = [frame(110, sessions=2), stale, frame(130, sessions=2), frame(135, n6_success=0), frame()]
        repair.verify_session("local", 12)
        self.assertEqual(poll.call_count, 5)
        self.assertEqual([c.args[1] for c in audit.call_args_list], ["second_session_seen", "session_verified"])
        poll.side_effect = [frame(110), frame()]
        with self.assertRaisesRegex(repair.Refused, "missed"):
            repair.verify_session("local", 12)

    @patch("core_agent.repair.send")
    @patch("core_agent.repair.audit")
    @patch("core_agent.repair.poll")
    def test_session_failure_leaves_committed_association_alone(self, poll, audit, send):
        failed = frame()
        failed.log_times["test_failed"] = 129
        poll.return_value = failed
        self.assertEqual(session_check(failed)["state"], "failed")
        self.assertEqual(Monitor(cloud_lab=True).observe(failed)["repair"]["stage"], "committed")
        with self.assertRaisesRegex(repair.Refused, "committed"):
            repair.verify_session("local", 12)
        send.assert_not_called()
