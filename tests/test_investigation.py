"""Evidence collection, ranking, temporal boundaries and advisory-only behavior."""

import json
import tempfile
import unittest
from unittest.mock import Mock, patch

from core_agent.dashboard import FAULTS, MULTIPLE, replay
from core_agent.evidence import PLANS, parse, query, reader
from core_agent.history import History
from core_agent.investigation import compare
from core_agent.monitor import Monitor
from core_agent.telemetry import Snapshot, TelemetryError, Trial


def sample(t, events=None, trial=None, **changes):
    values = dict(amf=1, smf=1, upf=1, pcf=1, registered=1, sessions=1,
                  n3_in_pps=0.5, n3_out_pps=0.4, rejects_5m=0, n6_success=1,
                  smf_peers=1, upf_peers=1)
    values.update(changes)
    return Snapshot(values, dict.fromkeys(values, t), events or {}, trial)


def complete(plan):
    return {(key, bound): (0 if key.endswith("_restarts") else 1, bound-1) for key, bound in plan}


class EvidenceTests(unittest.TestCase):
    def test_plan_is_fixed_and_bound_to_failure_time(self):
        expr = query([("upf_state", 150.125), ("flows", 152)])
        self.assertIn("fivegs_upffunction_upf_sessionnbr", expr)
        self.assertIn("@ 150.125", expr)
        self.assertIn("@ 152.000", expr)
        self.assertNotIn("amf", expr)
        with self.assertRaises(KeyError):
            query([("unknown", 100)])

    def test_ignore_invalid_missing_stale_future_untrusted_or_ambiguous_rows(self):
        plan = [("flows", 100)]

        def readings(*pairs):
            rows = [{"metric": {"signal": k, "instance": "private"}, "value": [200, v]} for k, v in pairs]
            return parse({"status": "success", "data": {"resultType": "vector", "result": rows}}, plan)

        for value, stamp in [("NaN", 99), (-1, 99), (1, 69), (1, 101), (0.5, 99), (1, "NaN")]:
            self.assertEqual(readings(("x0", value), ("x0_ts", stamp)), {})
        self.assertFalse(readings(("x0", 1)))
        self.assertEqual(readings(("x0", 0), ("x0_ts", 99), ("unsafe", "x")),
                         {("flows", 100): (0, 99)})
        with self.assertRaises(ValueError):
            readings(("x0", 0), ("x0", 1), ("x0_ts", 99))

    @patch("core_agent.evidence.urlopen", side_effect=TimeoutError)
    def test_transport_error_is_bounded(self, request):
        with self.assertRaises(TelemetryError):
            reader("http://localhost:9090")([("flows", 100)])
        self.assertEqual(request.call_args.kwargs["timeout"], 2)


class InvestigationTests(unittest.TestCase):
    def test_all_replays_rank_competitors_without_affecting_closure(self):
        for scenario in [*FAULTS, *MULTIPLE, "decline", "investigate"]:
            with self.subTest(scenario=scenario):
                frames = replay(scenario, 1000)
                final = frames[-1]
                self.assertFalse(final["active"])
                for item in final["incidents"]:
                    result = item["root_cause"]
                    self.assertGreaterEqual(len(result["candidates"]), 2)
                    self.assertTrue(result["next_check"])
                    self.assertTrue(item["sources"])
                self.assertTrue(all(f["recommendation"] is None for f in frames))

    def test_late_proof_reorders_causes_but_does_not_count_as_recovery(self):
        initial, updated, passing, final = replay("investigate", 1000)
        original = initial["incidents"][0]
        self.assertIsNone(original["root_cause"]["leading"])
        self.assertNotIn("follow_up", original)
        later = updated["incidents"][0]
        self.assertEqual(original["diagnosis"], later["diagnosis"])
        self.assertEqual(later["root_cause"]["leading"], "N6 host suppressed echo replies")
        self.assertEqual(later["root_cause"]["observed"], 1000)
        self.assertEqual(later["root_cause"]["updated"], 1005)
        self.assertEqual(updated["active"], {"reachability": 0})
        self.assertEqual(passing["active"], {"reachability": 1})
        self.assertEqual(final["incidents"][0]["root_cause"], later["root_cause"])

    def test_newer_or_late_outside_window_does_not_explain_earlier_loss(self):
        for now, when in ((110, 102), (131, 91)):
            history = History(Monitor(cloud_lab=True), collect=complete)
            history.observe(sample(100, {"probe_lost": 98}, n6_success=0), 100)
            latest = history.observe(sample(now, {"echo_disabled": when}, n6_success=0), now)
            self.assertIsNone(latest["incidents"][0]["root_cause"]["leading"])
            self.assertNotIn("follow_up", latest["incidents"][0])

    def test_late_evidence_on_closing_poll_is_saved_without_altering_opening(self):
        history = History(Monitor(cloud_lab=True), collect=complete)
        history.observe(sample(100, {"probe_lost": 98}, n6_success=0), 100)
        history.observe(sample(105), 105)
        result = history.observe(sample(110, {"echo_disabled": 92, "probe_ok": 108}), 110)
        item = result["incidents"][0]
        self.assertEqual(item["resolved"], 110)
        self.assertIsNone(item["root_cause"]["initial_leading"])
        self.assertEqual(item["root_cause"]["leading"], "N6 host suppressed echo replies")
        self.assertEqual(item["diagnosis"]["level"], "inconclusive")
        self.assertFalse(history.investigator.pending)

    def test_peer_loss_alone_cannot_establish_a_rejected_session(self):
        for times in ({"pfcp_down": 95}, {"pfcp_down": 95, "pdu_reject": 92}):
            result = compare("session", sample(100, times, sessions=0, smf_peers=0), {})
            self.assertNotEqual(result["leading"], "N4 loss during session setup")

    def test_simultaneous_faults_share_one_batch_and_have_independent_results(self):
        collect = Mock(side_effect=complete)
        history = History(Monitor(cloud_lab=True), collect=collect)
        history.observe(sample(95), 95)
        collect.assert_not_called()
        failure = sample(100, {"pfcp_down": 85, "pdu_reject": 95}, sessions=0, smf_peers=0, upf_peers=0)
        history.observe(failure, 100)
        history.observe(failure, 101)
        collect.assert_called_once()
        plan = collect.call_args.args[0]
        self.assertEqual(len(plan), len(set(PLANS["session"] + PLANS["association"])))
        causes = history.report["root_causes"]
        self.assertEqual(causes["session"]["leading"], "N4 loss during session setup")
        self.assertEqual(causes["association"]["leading"], "PFCP transport or heartbeat failure")
        self.assertFalse(history.report["updated_causes"])

    def test_timeout_then_one_retry_on_distinct_failed_sample_only(self):
        collect = Mock(side_effect=[TelemetryError(), {("flows", 100): (1, 99)}])
        history = History(Monitor(cloud_lab=True), collect=collect)
        for t, stamp in ((100, 100), (100, 102), (105, 105), (110, 110)):
            result = history.observe(sample(t, n6_success=0), stamp)
            self.assertEqual(result["active"], {"reachability": 0})
            self.assertEqual(collect.call_count, 1 if t == 100 else 2)
        self.assertEqual(collect.call_args_list[0], collect.call_args_list[1])
        checks = result["incidents"][0]["root_cause"]["checks"]
        self.assertEqual([r["value"] for r in checks], [None, None, 1])
        self.assertIsNone(result["incidents"][0]["root_cause"]["leading"])
        self.assertEqual(history.observe(sample(115), 115)["active"], {"reachability": 1})
        self.assertFalse(history.observe(sample(120), 120)["active"])

    def test_tied_or_contradictory_evidence_cannot_choose_a_winner(self):
        tied = compare("registration", sample(100, {"ng_failed": 90, "auth_reject": 95},
                                               registered=0, rejects_5m=2), {})
        self.assertIsNone(tied["leading"])
        self.assertEqual([c["level"] for c in tied["candidates"][:2]], ["supported", "supported"])
        mixed = compare("registration", sample(100, {"ng_failed": 90}, registered=0), {"gnbs": (1, 99)})
        self.assertIsNone(mixed["leading"])
        candidate = mixed["candidates"][0]
        self.assertEqual(candidate["level"], "mixed")
        self.assertTrue(candidate["support"] and candidate["against"])

    def test_aggregate_disagreement_changes_priority_without_claiming_proof(self):
        result = compare("reachability", sample(100, n6_success=0),
                         {"smf_state": (1, 99), "upf_state": (0, 99), "flows": (0, 99)})
        self.assertIn("disagree", result["leading"])
        self.assertEqual(result["candidates"][0]["level"], "supported")

    def test_checkpoint_preserves_ranking_without_requery_or_replaying_permission(self):
        with tempfile.TemporaryDirectory() as directory:
            def load(now):
                with patch("core_agent.history.time.time", return_value=now):
                    return History.persistent(Monitor(cloud_lab=True), "https://example.test", directory, collect=collect)
            collect = Mock(side_effect=complete)
            history = load(90)
            item = history.observe(sample(100, n6_success=0), 100)["incidents"][0]
            restored = load(105)
            self.assertEqual(restored.opened["reachability"]["root_cause"], item["root_cause"])
            self.assertEqual(restored.observe(sample(110), 110)["active"], {"reachability": 1})
            recovered = restored.observe(sample(115), 115)
            self.assertFalse(recovered["active"])
            self.assertEqual(load(120).resolved[0]["root_cause"], item["root_cause"])
            self.assertNotIn("recommendation", json.dumps(recovered["incidents"]))
            collect.assert_called_once()

    @patch("core_agent.repair.send")
    def test_advice_requires_full_uncontested_evidence_and_fresh_live_preflight(self, send):
        events = dict(pfcp_up=65, upf_pfcp_up=65, echo_disabled=90, probe_lost=94)
        trial = Trial(42, "pending", 90, 99)
        opening = sample(100, events, trial, n6_success=0)
        history = History(Monitor(cloud_lab=True), collect=complete)
        result = history.observe(opening, 100)
        self.assertEqual(result["recommendation"]["id"], 42)
        self.assertIsNone(history.observe(opening, 113)["recommendation"])
        for collector, snapshot in [(lambda p: {}, opening),
                                    (lambda p: complete(p) | {("flows", 100): (0, 99)}, opening),
                                    (complete, sample(100, events, trial, pcf=0, n6_success=0)),
                                    (complete, sample(100, events, n6_success=0))]:
            other = History(Monitor(cloud_lab=True), collect=collector)
            self.assertIsNone(other.observe(snapshot, 100)["recommendation"])
        send.assert_not_called()

    def test_n4_recommendation_requires_both_peer_logs_and_no_restart(self):
        events = dict(pfcp_up=50, upf_pfcp_up=50, n4_isolated=75, pfcp_down=88, upf_pfcp_down=89)
        trial = Trial(7, "pending", 75, 99, "n4")
        for missing, restart, expected in ((False, 0, True), (True, 0, False), (False, 1, False)):
            logs = events.copy()
            if missing:
                del logs["upf_pfcp_down"]
            history = History(Monitor(cloud_lab=True),
                              collect=lambda plan: complete(plan) | {("smf_restarts", 100): (restart, 99)})
            result = history.observe(sample(100, logs, trial, smf_peers=0, upf_peers=0), 100)
            self.assertEqual(bool(result["recommendation"]), expected)
