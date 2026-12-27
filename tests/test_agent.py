import json
import unittest
from unittest.mock import patch

from core_agent.__main__ import demo
from core_agent.model import prioritize
from core_agent.monitor import Monitor
from core_agent.runbooks import FUNCTIONS, GUIDES
from core_agent.telemetry import Snapshot, TelemetryError, parse, poll, query


def sample(t, **changes):
    values = dict(amf=1, smf=1, upf=1, pcf=1, registered=3, sessions=3,
                  rejects_5m=0, reject_samples=60, reg_success_5m=2,
                  n3_in_pps=15, n3_out_pps=4)
    values.update(changes)
    values = {k: v for k, v in values.items() if v is not None}
    return Snapshot(values, {k: t for k in values})


class IncidentTests(unittest.TestCase):
    def test_demo_documents_every_open_and_recovery(self):
        agent = Monitor(expect_data=True)
        events = [event for _, snap in demo() for event in agent.observe(snap)["events"]]
        expected = {"registration", "authentication", "session", "traffic", "upf"}
        for kind in ("opened", "recovered"):
            self.assertCountEqual((e["id"] for e in events if e["event"] == kind), expected)
        for event in events:
            self.assertTrue(event["evidence"])
            self.assertTrue(event["sources"])
            for url in event["sources"]:
                self.assertTrue(url.startswith("https://open5gs.org/open5gs/docs/"))
        self.assertFalse(agent.active)

    def test_scrape_failure_is_scoped_and_deduplicated(self):
        for nf in FUNCTIONS:
            with self.subTest(nf=nf):
                agent = Monitor()
                down = sample(1, **{nf: 0})
                event, = agent.observe(down)["events"]
                self.assertIn("scrape", event["title"])
                self.assertFalse(agent.observe(down)["events"])
                self.assertEqual(agent.observe(sample(2))["active"], {nf: 1})
                self.assertEqual(agent.observe(sample(3))["status"], "clear")

    def test_same_scrape_or_gap_does_not_confirm_recovery(self):
        agent = Monitor(min_ues=3)
        agent.observe(sample(1, registered=2))
        self.assertEqual(agent.observe(sample(2))["active"], {"registration": 1})
        repeated = sample(3)
        repeated.stamps["registered"] = 2
        self.assertEqual(agent.observe(repeated)["active"], {"registration": 1})
        self.assertEqual(agent.observe(Snapshot({}, {}))["active"], {"registration": 0})
        agent.observe(sample(4))
        agent.observe(sample(5, registered=1))
        self.assertEqual(agent.observe(sample(6))["active"], {"registration": 1})
        recovered, = agent.observe(sample(7))["events"]
        self.assertEqual(recovered["at_open"]["registered"], 2)
        self.assertEqual(recovered["evidence"]["registered"], 3)

    def test_auth_requires_positive_registration_and_enough_samples(self):
        agent = Monitor()
        agent.observe(sample(1, rejects_5m=2))
        for t, fields in enumerate((
            {"reg_success_5m": 0}, {"reject_samples": 58},
            {"reg_success_5m": None}, {"registered": 0}, {"amf": 0},
        ), 2):
            result = agent.observe(sample(t, **fields))
            self.assertEqual(result["active"]["authentication"], 0)
        self.assertEqual(agent.observe(sample(310))["active"]["authentication"], 1)
        self.assertEqual(agent.observe(sample(320))["status"], "clear")

    def test_data_tests_are_opt_in_and_depend_on_registration_and_sessions(self):
        idle = sample(1, sessions=0, n3_out_pps=0)
        self.assertEqual(Monitor().observe(idle)["status"], "clear")
        self.assertEqual(Monitor(min_ues=0).observe(sample(1, registered=0))["status"], "clear")
        agent = Monitor(expect_data=True)
        self.assertEqual(agent.observe(idle)["active"], {"session": 0})
        agent.observe(sample(2, n3_out_pps=0))
        self.assertEqual(agent.observe(sample(3, registered=0))["active"]["traffic"], 0)
        self.assertEqual(agent.observe(sample(4, n3_in_pps=None))["active"]["traffic"], 0)
        self.assertEqual(agent.observe(sample(5, upf=0))["active"]["traffic"], 0)
        agent.observe(sample(6))
        self.assertEqual(agent.observe(sample(7))["status"], "clear")

    def test_missing_telemetry_cannot_create_a_fault_or_signal_health(self):
        result = Monitor().observe(Snapshot({}, {}))
        self.assertEqual(result["status"], "unknown")
        self.assertFalse(result["events"])
        self.assertIn("registration", result["unknown"])

    @patch("core_agent.monitor.prioritize", return_value=1)
    def test_direct_auth_evidence_overrides_model(self, model):
        agent = Monitor(ai_port=18085)
        events = agent.observe(sample(1, registered=0, rejects_5m=1))["events"]
        self.assertIn("UDM", events[0]["first_check"])
        self.assertEqual(events[1]["prioritized_by"], "local_model")
        agent.observe(sample(2, registered=0, rejects_5m=1))
        model.assert_called_once()

    @patch("core_agent.model.HTTPConnection")
    def test_invalid_model_output_falls_back_and_cannot_close_incidents(self, connection):
        response = connection.return_value.getresponse.return_value
        response.status = 200
        for content in ('{"check":-1}', '{"check":true}', '{"check":100}', "recovered"):
            response.read.return_value = json.dumps({"choices": [{"message": {"content": content}}]})
            result = Monitor(ai_port=18085).observe(sample(1, smf=0))
            self.assertEqual(result["active"], {"smf": 0})
            self.assertEqual(result["events"][0]["prioritized_by"], "runbook_fallback")
        connection.return_value.request.side_effect = TimeoutError
        with self.assertRaises(ValueError):
            prioritize(GUIDES["smf"], {}, 18085)


class TelemetryTests(unittest.TestCase):
    def test_query_uses_lab_jobs_and_excludes_subscriber_data(self):
        expr = query()
        for job in FUNCTIONS:
            self.assertIn('job="open5gs-' + job + '"', expr)
        self.assertNotIn("subscriber_info", expr)
        self.assertIn("sum(increase(", expr)

    def test_stale_invalid_and_unrecognized_series_are_dropped(self):
        samples = {"amf": "1", "amf_ts": "99", "pcf": "1", "pcf_ts": "55",
                   "upf": "NaN", "upf_ts": "99", "registered": "0", "registered_ts": "98",
                   "sessions": "+Inf", "sessions_ts": "100", "smf": "2", "smf_ts": "99",
                   "imsi": "1234", "imsi_ts": "99"}
        rows = [{"metric": {"signal": k}, "value": [100, v]} for k, v in samples.items()]
        result = parse({"status": "success", "data": {"resultType": "vector", "result": rows}}, 100)
        self.assertEqual(result, Snapshot({"amf": 1, "registered": 0}, {"amf": 99, "registered": 98}))

    @patch("core_agent.telemetry.urlopen")
    def test_invalid_prometheus_responses_fail_closed(self, get):
        response = get.return_value.__enter__.return_value
        for broken in (b"oops", b'{"status":"error"}', b'{}', b'null'):
            response.read.return_value = broken
            with self.assertRaises(TelemetryError):
                poll("http://localhost")
        get.side_effect = TimeoutError
        with self.assertRaises(TelemetryError):
            poll("http://localhost")
