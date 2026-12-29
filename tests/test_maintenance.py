"""Historical forecasts are advisory, time-bounded and isolated from recovery."""

import json
import unittest
from dataclasses import replace
from unittest.mock import patch

from core_agent import backtest, maintenance, ranges
from core_agent.copilot import answer
from core_agent.dashboard import PREVENTION, question_frame, replay
from core_agent.history import History
from core_agent.monitor import Monitor
from core_agent.runbooks import FUNCTIONS
from core_agent.telemetry import Snapshot, TelemetryError, Trial


END = 120000
URL = "http://127.0.0.1:9090"


def minutes(count=60, end=END):
    rows = []
    for n in range(count):
        row = {("probe", "ok"): 1, ("probe", "echo"): 1,
               ("probe", "checked"): end - 60 * (count - n - 1) - 3,
               ("probe", "rx"): 100, ("probe", "tx"): 100,
               ("amf", "registered"): 4, ("smf", "sessions"): 4,
               ("smf", "peers"): 1, ("upf", "peers"): 1}
        for nf in FUNCTIONS:
            row[nf, "ok"] = row[nf, "boot"] = 1
            row[nf, "limit"] = 1000
            row[nf, "open"] = 350
        rows.append(row)
    return rows


def rising(size=10, extra=0):
    rows = minutes(50 + size + extra)
    for i, row in enumerate(rows[50:50+size], 1):
        row["smf", "open"] = 350 + 25*i
        row["probe", "tx"] = 100 - 3*i
    return rows


def current(stamp=END):
    values = dict(amf=1, smf=1, upf=1, pcf=1, registered=4, sessions=4, rejects_5m=0,
                  n3_in_pps=100, n3_out_pps=100, smf_peers=1, upf_peers=1, n6_success=1)
    return Snapshot(values, dict.fromkeys(values, stamp))


class HistoricalData(unittest.TestCase):
    def payload(self, *series):
        return {"status": "success", "data": {"resultType": "matrix", "result": series}}

    def series(self, key="open", data=None, instance="core:9092"):
        return {"metric": {"job": "open5gs-smf", "instance": instance, "signal": key},
                "values": data or [[END, "35"]]}

    def test_aligned_window_preserves_gaps_and_releases_no_target_labels(self):
        rows = ranges.parse(self.payload(self.series(data=[[END-3540, "30"], [END, "31"]])), END)
        self.assertEqual(len(rows), 60)
        self.assertEqual(rows[0], {("smf", "open"): 30})
        self.assertEqual(rows[1:-1], [{}] * 58)
        self.assertEqual(rows[-1], {("smf", "open"): 31})
        self.assertIn("count_over_time(up", ranges.query())
        self.assertIn("resets(corescope_n3_tx_packets_total", ranges.query())

    def test_invalid_values_times_and_multiple_targets_fail_closed(self):
        for series in [self.series(key="message"), *(self.series(data=[[END, v]]) for v in ("NaN", "Inf", "-1")),
                       *(self.series(data=[[t, 1]]) for t in (END-1, END+60, END-3600)),
                       self.series(data=[[END, 1], [END, 2]])]:
            with self.assertRaises(ValueError):
                ranges.parse(self.payload(series), END)
        for other in (self.series(), self.series(key="boot", instance="other")):
            with self.assertRaises(ValueError):
                ranges.parse(self.payload(self.series(), other), END)
        with self.assertRaises(ValueError):
            ranges.parse(self.payload() | {"warnings": ["partial"]}, END)

    @patch("core_agent.ranges.urlopen")
    def test_request_is_bounded_and_failures_are_isolated(self, open_url):
        stream = open_url.return_value.__enter__.return_value
        stream.read.return_value = json.dumps(self.payload()).encode()
        self.assertEqual(ranges.read(URL, END), [{} for _ in range(60)])
        request = open_url.call_args.args[0]
        self.assertEqual(request.full_url, URL + "/api/v1/query_range")
        self.assertIn(b"step=60", request.data)
        stream.read.assert_called_once_with(262144)
        open_url.side_effect = TimeoutError
        with self.assertRaises(TelemetryError):
            ranges.read(URL, END)


class ForecastTests(unittest.TestCase):
    def test_quiet_hour_and_partial_coverage(self):
        rows = minutes()
        report = maintenance.analyze(rows, END)
        self.assertEqual((report["state"], report["attention"], report["ready"]), ("ready", 0, 5))
        del rows[-1]["upf", "open"]
        report = maintenance.analyze(rows, END)
        self.assertEqual(report["ready"], 4)
        self.assertEqual(report["state"], "partial")
        self.assertEqual(report["items"][-1]["id"], "upf")
        self.assertIsNone(report["items"][-1]["current"])

    def test_earliest_deadline_first_two_independent_projections_required(self):
        first_sample = maintenance.analyze(rising(7), END)
        self.assertEqual(first_sample["attention"], 0)
        self.assertEqual(first_sample["items"][0]["state"], "pending")
        plan = maintenance.analyze(rising(), END)
        self.assertEqual(plan["attention"], 2)
        first, second = plan["items"][:2]
        self.assertEqual((first["id"], first["due"], first["slope"]), ("n3", END+420, -3))
        self.assertEqual((second["id"], second["due"], second["slope"]), ("smf", END+480, 2.5))
        self.assertEqual(second["limit"], 1000)
        self.assertEqual(second["used"], 600)
        self.assertIn("smf.log", second["action"])

    def test_single_spikes_slow_changes_and_shifts_in_demand(self):
        rows = minutes()
        rows[-1]["smf", "open"] = 990
        rows[-1]["probe", "tx"] = 1
        self.assertFalse(maintenance.analyze(rows, END)["attention"])
        rows = rising()
        for i, row in enumerate(rows[-10:]):
            row["smf", "open"] = 350 + i*6
            row["probe", "rx"] = 100 + i*10
        self.assertFalse(maintenance.analyze(rows, END)["attention"])
        self.assertEqual(maintenance.assess("n3", rows, END)["state"], "learning")

    def test_process_identity_or_limit_change_breaks_the_baseline(self):
        for field, value in (("boot", 2), ("ok", 0), ("limit", 2000), ("open", 15.5), ("open", 1001)):
            rows = rising()
            rows[-4]["smf", field] = value
            item = maintenance.assess("smf", rows, END)
            self.assertEqual((item["state"], item["samples"]), ("learning", 3))
            self.assertIsNone(item["episode"])

    def test_unhealthy_or_incomparable_n3_minutes_are_never_bridged(self):
        for (job, key), value in [(("probe", "echo"), 0), (("probe", "ok"), 0), (("probe", "rx"), 0),
                                  (("probe", "checked"), END-300), (("smf", "peers"), 0),
                                  (("upf", "boot"), 7), (("amf", "registered"), 1),
                                  (("smf", "sessions"), 2), (("probe", "drill"), 1)]:
            rows = rising()
            rows[-4][job, key] = value
            item = maintenance.assess("n3", rows, END)
            self.assertEqual(item["state"], "learning", key)
            self.assertEqual(item["samples"], 3)

    def test_breach_requires_two_fresh_safe_minutes_and_a_relapse_resets_progress(self):
        for extra, expected in [(0, "breach"), (1, "checking"), (2, "recovered")]:
            rows = rising(18, extra)
            for key in ("smf", "n3"):
                item = maintenance.assess(key, rows, END)
                self.assertEqual(item["state"], expected)
                self.assertEqual(item["episode"]["passes"], extra)
                self.assertGreater(item["episode"]["crossed"], item["episode"]["since"])
        rows[-1]["smf", "open"] = 850
        item = maintenance.assess("smf", rows, END)
        self.assertEqual((item["state"], item["episode"]["passes"]), ("breach", 0))

    def test_a_decline_under_unsteady_ingress_cannot_clear_or_project(self):
        rows = rising(18, 2)
        rows[-1]["probe", "rx"] = 50
        item = maintenance.assess("n3", rows, END)
        self.assertEqual(item["state"], "learning")
        self.assertIsNone(item["episode"])

    def test_15_minute_horizon_and_frozen_reference(self):
        values = [30]*20 + list(range(30, 40))
        self.assertIsNone(maintenance.estimate("smf", values, [])["minutes"])
        item = maintenance.assess("n3", rising(18), END)
        self.assertEqual(item["boundary"], 50)
        self.assertEqual(item["baseline"], 100)


class ReplayTests(unittest.TestCase):
    def test_measured_threshold_crossing_is_counted_once(self):
        for key, lead in (("smf", 10), ("n3", 9)):
            counts = backtest.score(key, rising(19), END)
            self.assertEqual(counts["forecasts"], 1)
            self.assertEqual(counts["crossed"], 1)
            self.assertEqual(counts["median_lead_min"], lead)

    def test_no_lookahead_and_no_success_on_lost_coverage_or_end_of_history(self):
        for extra, outcome in [(0, "incomplete"), (16, "elapsed")]:
            counts = backtest.score("smf", rising(10, extra), END)
            self.assertEqual((counts["forecasts"], counts[outcome], counts["crossed"]), (1, 1, 0))
        rows = rising(19)
        rows[61] = {}
        counts = backtest.score("smf", rows, END)
        self.assertEqual((counts["incomplete"], counts["crossed"]), (1, 0))

    def test_scenarios_show_evidence_without_starting_an_incident_or_repair(self):
        for scenario in PREVENTION:
            frames = replay(scenario, END)
            self.assertEqual([f["prevention"]["items"][0]["state"] for f in frames],
                             ["forecast", "breach", "checking", "recovered"])
            for frame in frames:
                self.assertEqual(frame["status"], "clear")
                self.assertFalse(frame["incidents"])
                self.assertIsNone(frame["policy"])
                self.assertIsNone(frame["repair"])
                self.assertIsNone(frame["recommendation"])
            request = dict(source="demo", scenario=scenario, step=0, start=END, question="Any maintenance?")
            frame, text, _ = question_frame(request, None, END)
            self.assertEqual(frame, frames[0])
            reply = answer(frame, text, source="demo", now=END)
            self.assertIn("7 minutes", reply["lines"][0])
            self.assertTrue(reply["references"])
            with self.assertRaises(ValueError):
                question_frame(request | {"prevention": {}}, None, END)
            self.assertEqual(answer(frame, text, source="live", now=END+40)["title"], "Forecast unavailable")


class IsolationTests(unittest.TestCase):
    @patch("core_agent.ranges.read")
    def test_only_one_fetch_per_complete_minute_and_no_stale_reuse(self, read):
        read.side_effect = [rising(), TelemetryError(), minutes(end=END+120)]
        service = maintenance.Maintenance(URL)
        for offset in (0, 2, 10, 59):
            plan = service.observe({"status": "clear"}, current(END+offset), END+offset)
            self.assertEqual(plan["attention"], 2)
        read.assert_called_once_with(URL, END)
        for offset in (60, 75):
            self.assertEqual(service.observe({"status": "clear"}, current(END+offset),
                                             END+offset), {"state": "unavailable", "end": END+60})
        self.assertEqual(service.observe({"status": "clear"}, current(END+120), END+120)["state"], "ready")
        self.assertEqual(service.observe({"status": "clear"}, current(), END)["state"], "paused")

    @patch("core_agent.ranges.read")
    def test_missing_active_stale_or_exercise_observations_do_not_query(self, read):
        service = maintenance.Maintenance(URL)
        trial = Trial(42, "pending", END-5, END-1)
        for status, sample in [("unknown", current()), ("incident", current()), ("clear", current(END-20)),
                               ("clear", replace(current(), trial=trial)), ("clear", Snapshot({}, {}))]:
            self.assertEqual(service.observe({"status": status}, sample, END)["state"], "paused")
        read.assert_not_called()

    @patch("core_agent.repair.send")
    @patch("core_agent.ranges.read")
    def test_advisories_do_not_change_recovery_status_or_command_the_lab(self, read, send):
        read.return_value = rising()
        observer = History(Monitor(cloud_lab=True))
        observer.maintenance = maintenance.Maintenance(URL)
        result = observer.observe(current(), END)
        self.assertEqual(result["prevention"]["attention"], 2)
        self.assertEqual(result["status"], "clear")
        self.assertIsNone(result["recommendation"])
        self.assertFalse(observer.opened)
        self.assertEqual(observer.report["prevention"], result["prevention"])
        send.assert_not_called()

    @patch("core_agent.ranges.read")
    def test_changed_live_workload_invalidates_cache_immediately(self, read):
        for field in ("registered", "sessions"):
            read.reset_mock()
            read.return_value = rising()
            service = maintenance.Maintenance(URL)
            self.assertEqual(service.observe({"status": "clear"}, current(), END)["attention"], 2)
            different = current(END+5)
            different.values[field] += 1
            self.assertEqual(service.observe({"status": "clear"}, different, END+5)["state"], "paused")
            self.assertEqual(service.observe({"status": "clear"}, current(END+10), END+10)["state"], "paused")
            read.assert_called_once()
