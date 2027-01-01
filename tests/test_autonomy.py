"""Preapproval must be narrow, short lived, one-use and independently verified."""

import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, call, patch

from core_agent import autonomy, copilot, policy_status, repair
from core_agent.history import History
from core_agent.memory import repair_outcomes
from core_agent.monitor import Monitor
from core_agent.telemetry import Snapshot, TelemetryError, Trial


URL = "http://127.0.0.1:9090"


def sample(stamp=100, stage="pending", scope="n6", ticket=42, validate=False, **extra):
    faulty = stage in ("pending", "rolled_back")
    peers = int(scope != "n4" or not faulty)
    values = dict(amf=1, smf=1, upf=1, pcf=1, registered=1, sessions=1,
                  n3_in_pps=0.5, n3_out_pps=0.4, rejects_5m=0, smf_peers=peers,
                  upf_peers=peers, n6_success=int(scope != "n6" or not faulty))
    values.update(extra)
    logs = dict(pfcp_up=60, upf_pfcp_up=62)
    if scope == "n6":
        logs.update(echo_disabled=90, probe_lost=94)
    else:
        logs.update(n4_isolated=90, pfcp_down=93, upf_pfcp_down=95)
        if not faulty:
            logs.update(n4_restored=108, pfcp_up=109, upf_pfcp_up=110)
    changed = dict(pending=90, verifying=108, committed=120, rolled_back=119)
    trial = Trial(ticket, stage, changed[stage], stamp-1, scope, validate)
    return Snapshot(values, dict.fromkeys(values, stamp), logs, trial)


def checks(plan):
    return {(name, stamp): (0 if name.endswith("_restarts") else 1, stamp-1) for name, stamp in plan}


class PolicyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.clock = Mock()
        self.clock.time.return_value = 80
        self.clock.monotonic.return_value = 0
        self.clock.sleep.side_effect = lambda _: None
        self.send = Mock()
        self.collect = Mock(side_effect=checks)
        for stub in [patch.object(repair, "check_configuration"),
                     patch.object(repair, "AUDIT", self.folder / "repairs.jsonl"),
                     patch.object(autonomy, "time", self.clock), patch.object(repair, "time", self.clock),
                     patch.object(repair, "send", self.send), patch.object(repair, "poll", self.poll),
                     patch.object(autonomy, "reader", return_value=self.collect), patch("builtins.print")]:
            stub.start()
            self.addCleanup(stub.stop)
        self.policy = autonomy.Approval(URL, "n6", 180)

    def poll(self, url, *, cloud_lab):
        self.assertTrue(cloud_lab)
        self.assertEqual(url, URL)
        item = next(self.samples)
        if callable(item):
            item = item()
        if isinstance(item, Exception):
            raise item
        self.clock.time.return_value = max(self.clock.time.return_value, max(item.stamps.values()) + .7)
        return item

    def exercise(self, *samples):
        self.samples = iter(samples)
        with repair.controller_lock():
            self.policy.run()

    def status(self):
        return policy_status.summary(self.folder, self.clock.time())

    def test_two_faults_two_tentative_passes_and_two_new_probes_after_commit(self):
        first = sample()
        first.stamps["smf_peers"] += .3  # Same second as the observation.
        partial = sample(103)
        partial.stamps["pcf"] = 100
        passing = sample(125, "committed")
        repeated = replace(sample(128, "committed"), trial=passing.trial)
        self.exercise(first, first, partial, sample(105), sample(105),
                      sample(112, "verifying"), sample(117, "verifying"),
                      sample(121, "committed"), passing, passing, repeated, sample(130, "committed"))
        self.assertEqual(self.send.call_args_list, [call(42, "apply", "n6"), call(42, "commit", "n6")])
        self.assertEqual(self.status()["stage"], "verified")
        self.assertEqual(self.collect.call_count, 3)
        self.assertEqual(repair_outcomes(repair.AUDIT)["n6"]["committed"], 1)
        rows = [json.loads(line) for line in (self.folder / "policy.jsonl").read_text().splitlines()]
        self.assertEqual([r["probe"] for r in rows if "probe" in r], [99, 104, 124, 129])
        self.assertEqual(rows[-1]["proofs"], 2)
        self.assertNotIn("id", self.status())

    def test_n4_waits_for_both_heartbeats_and_maintains_existing_tunnel(self):
        self.policy = autonomy.Approval(URL, "n4", 180)
        self.exercise(sample(97, scope="n4", upf_peers=1),
                      *(sample(t, stage, "n4") for t, stage in (
                          (100, "pending"), (105, "pending"), (105, "pending"),
                          (112, "verifying"), (117, "verifying"), (121, "committed"),
                          (125, "committed"), (130, "committed"))))
        self.assertEqual(self.status()["stage"], "verified")
        self.assertEqual(self.send.call_args_list, [call(42, "apply", "n4"), call(42, "commit", "n4")])

    def test_replaced_scope_mode_and_trial_are_blocked(self):
        for second in [sample(105, scope="n4"), sample(105, ticket=7), sample(105, validate=True),
                       sample(105, "committed"), sample(105, upf=0), sample(105, sessions=2),
                       sample(105, n6_success=1)]:
            self.clock.time.return_value = 80
            self.policy = autonomy.Approval(URL, "n6", 180)
            with self.assertRaises(repair.Refused):
                self.exercise(sample(), second)
            self.assertEqual(self.status()["stage"], "blocked")
        self.send.assert_not_called()

    def test_investigation_rejects_a_restart_incomplete_or_stale_evidence(self):
        self.policy = autonomy.Approval(URL, "n4", 180)
        for reader in [lambda plan: {}, lambda plan: checks(plan) | {("smf_restarts", 100): (1, 99)},
                       lambda plan: checks(plan) | {("upf_state", 100): (1, 80)}]:
            self.collect.side_effect = reader
            with self.assertRaises(repair.Refused):
                self.exercise(sample(scope="n4"))
        self.send.assert_not_called()

    def test_final_check_must_still_match_preapproval(self):
        self.collect.side_effect = [checks([("smf_state", 100), ("upf_state", 100), ("flows", 100)]),
                                    checks([("smf_state", 105), ("upf_state", 105), ("flows", 105)]), {}]
        with self.assertRaises(repair.Refused):
            self.exercise(sample(), sample(105), sample(106))
        self.send.assert_not_called()

    def test_claim_is_exclusive_even_after_controller_restart(self):
        (self.folder / "claimed-42").touch()
        with self.assertRaisesRegex(repair.Refused, "already claimed"):
            self.exercise(sample(), sample(105), sample(105))
        self.send.assert_not_called()
        with repair.controller_lock(), self.assertRaises(repair.Refused), repair.controller_lock():
            self.fail("A second controller took the lock")

    def test_existing_trial_does_not_qualify_and_no_grant_is_resumed(self):
        self.clock.time.return_value = 95
        self.policy = autonomy.Approval(URL, "n6", 20)
        def expire():
            self.clock.monotonic.return_value = 21
            return sample(105)
        with self.assertRaisesRegex(repair.Refused, "expired"):
            self.exercise(sample(), expire)
        self.assertEqual(self.status()["stage"], "expired")
        with patch("sys.argv", ["autonomy"]):
            self.assertEqual(autonomy.main(), 0)
        self.send.assert_not_called()

    def test_withdrawal_before_final_check_sends_nothing(self):
        def withdraw():
            autonomy.cancel(self.folder)
            return sample(106)
        with self.assertRaisesRegex(repair.Refused, "withdrawn"):
            self.exercise(sample(), sample(105), withdraw)
        self.assertEqual(self.status()["stage"], "cancelled")
        self.send.assert_not_called()

    def test_withdrawal_in_verification_rolls_back_and_waits_for_ack(self):
        def withdraw():
            autonomy.cancel(self.folder)
            return sample(117, "verifying")
        with self.assertRaisesRegex(repair.Refused, "withdrawn"):
            self.exercise(sample(), sample(105), sample(105), sample(112, "verifying"),
                          withdraw, sample(120, "rolled_back"))
        self.assertEqual(self.status()["stage"], "rolled_back")
        self.assertIn("withdrew", self.status()["reason"])
        self.assertEqual(self.send.call_args_list, [call(42, "apply", "n6"), call(42, "rollback", "n6")])
        self.assertEqual(repair_outcomes(repair.AUDIT)["n6"]["rolled_back"], 1)

    def test_expiry_during_verification_also_rolls_back(self):
        self.policy = autonomy.Approval(URL, "n6", 35)
        with self.assertRaisesRegex(repair.Refused, "expired"):
            self.exercise(sample(), sample(105), sample(105), sample(112, "verifying"),
                          sample(117, "verifying"), sample(120, "rolled_back"))
        self.assertEqual(self.status()["stage"], "rolled_back")
        self.assertIn("window closed", self.status()["reason"])
        self.assertEqual(self.send.call_args_list[-1], call(42, "rollback", "n6"))

    def test_rollback_must_be_acknowledged(self):
        with self.assertRaises(TelemetryError):
            self.exercise(sample(), sample(105), sample(105), TelemetryError(), TelemetryError())
        self.assertEqual(self.send.call_args_list[-1], call(42, "rollback", "n6"))
        self.assertEqual(self.status()["stage"], "unconfirmed")

    def test_commit_does_not_prove_service_and_cannot_be_rolled_back(self):
        with self.assertRaises(repair.Refused):
            self.exercise(sample(), sample(105), sample(105), sample(112, "verifying"),
                          sample(117, "verifying"), sample(121, "committed"),
                          sample(125, "committed"), sample(130, "committed", n6_success=0))
        self.assertEqual(self.status()["stage"], "unverified")
        self.assertIn("Post-commit", self.status()["reason"])
        self.assertEqual(self.status()["proofs"], 1)
        self.assertEqual(self.send.call_args_list, [call(42, "apply", "n6"), call(42, "commit", "n6")])
        with self.assertRaises(repair.Refused):
            autonomy.cancel(self.folder)

    def test_durable_audit_required_before_apply_and_commit(self):
        with patch.object(repair, "audit", side_effect=OSError()), self.assertRaises(OSError):
            self.exercise(sample(), sample(105), sample(105))
        self.send.assert_not_called()
        self.clock.time.return_value = 80
        self.policy = autonomy.Approval(URL, "n6", 180)
        def write(ticket, event, **kwargs):
            if event == "commit_requested":
                raise OSError()
        with patch.object(repair, "audit", side_effect=write), self.assertRaises(OSError):
            self.exercise(*(sample(t, s, ticket=43) for t, s in (
                (100, "pending"), (105, "pending"), (105, "pending"), (112, "verifying"),
                (117, "verifying"), (121, "rolled_back"))))
        self.assertEqual(self.send.call_args_list, [call(43, "apply", "n6"), call(43, "rollback", "n6")])

    def test_local_read_only_status_is_bounded_sanitized_and_expires(self):
        self.policy.record("armed")
        def read(now):
            return policy_status.summary(self.folder, now)

        self.assertEqual(read(101)["stage"], "interrupted")
        path = self.folder / "policy.jsonl"
        row = policy_status.latest(self.folder)
        row["private"] = "unexpected value"
        row["reason"] = "<script>"
        path.write_text(json.dumps(row) + "\n")
        self.assertNotIn("private", read(80))
        self.assertNotIn("reason", read(80))
        for invalid in ({"scope": "<script>"}, {"stage": "new"}, {"trial": -1}, {"proofs": True}):
            path.write_text(json.dumps(row | invalid) + "\n")
            self.assertEqual(read(80), {"stage": "unavailable"})
        path.write_text("x" * 10000)
        self.assertEqual(read(80), {"stage": "unavailable"})

    def test_dashboard_and_chat_cannot_issue_commands_or_mix_sources(self):
        self.policy.record("armed")
        with patch.dict("os.environ", {"LAB_PROM_PORT": "9090"}):
            for url, directory, lab in [(URL, None, True), ("https://other", self.folder, True),
                                        (URL, self.folder, False)]:
                h = History.persistent(Monitor(cloud_lab=lab), url, directory)
                self.assertIsNone(h.observe(sample(), 100)["policy"])
            h = History.persistent(Monitor(cloud_lab=True), URL, self.folder)
            data = h.observe(sample(), 99)
            self.assertEqual(data["policy"]["stage"], "armed")
            self.assertEqual(h.report["policy"], data["policy"])
            for question, intent in [("Is automation armed?", "policy"), ("Cancel the policy", "action"),
                                     ("Preapprove N6", "action")]:
                result = copilot.answer(data, question, source="live", now=100)
                self.assertEqual(result["intent"], intent)
            self.policy.check()
            self.send.assert_not_called()

    def test_disallow_the_optional_n4_session_client(self):
        self.policy = autonomy.Approval(URL, "n4", 180)
        with self.assertRaisesRegex(repair.Refused, "scope"):
            self.exercise(sample(scope="n4", validate=True))
        self.collect.assert_not_called()
        self.send.assert_not_called()

    def test_no_session_or_zero_qos_flows_is_insufficient_for_n4(self):
        self.clock.time.return_value = 101
        for key in ("smf_state", "upf_state", "flows"):
            self.collect.side_effect = lambda plan: checks(plan) | {(key, 100): (0, 99)}
            self.assertFalse(autonomy.evidence_matches(URL, sample(scope="n4"), "n4"))
        self.send.assert_not_called()

    def test_probe_already_in_flight_at_injection_is_not_a_new_observation(self):
        self.clock.time.return_value = 101
        s = sample()
        s = replace(s, trial=replace(s.trial, probe_started=s.trial.changed))
        self.assertFalse(autonomy.evidence_matches(URL, s, "n6"))

    def test_lost_authorization_at_commit_boundary_still_reverts(self):
        def timeout(ticket, event, **kwargs):
            if event == "commit_requested":
                self.clock.monotonic.return_value = 181
            original(ticket, event, **kwargs)
        original = repair.audit
        with patch.object(repair, "audit", side_effect=timeout), self.assertRaises(repair.Refused):
            self.exercise(sample(), sample(105), sample(105), sample(112, "verifying"),
                          sample(117, "verifying"), sample(120, "rolled_back"))
        self.assertEqual(self.send.call_args_list, [call(42, "apply", "n6"), call(42, "rollback", "n6")])
        self.assertEqual(repair_outcomes(repair.AUDIT)["n6"]["rolled_back"], 1)

    def test_partial_and_replaced_post_commit_samples_never_prove_recovery(self):
        bad = sample(130, "committed")
        del bad.stamps["pcf"]
        for problem in (bad, sample(130, "committed", ticket=23), sample(130, "rolled_back"),
                        sample(130, "committed", registered=2), sample(130, "committed", upf_peers=0)):
            self.clock.time.return_value = 121
            self.policy = autonomy.Approval(URL, "n6", 180)
            self.policy.trial = sample().trial
            self.samples = iter([sample(125, "committed"), problem])
            with self.assertRaises(repair.Refused):
                self.policy.confirm_service(sample(121, "committed"))
            self.assertEqual(self.policy.proofs, 1)
        self.send.assert_not_called()

    def test_cli_rejects_unbounded_grants_or_combined_decisions(self):
        for args in (["--preapprove", "n6", "--window", "301"], ["--preapprove", "n4", "--window", "0"],
                     ["--preapprove", "upf"], ["--preapprove", "n4", "--cancel"]):
            with patch("sys.argv", ["autonomy", *args]), patch("sys.stderr"), self.assertRaises(SystemExit):
                autonomy.main()
        self.send.assert_not_called()
