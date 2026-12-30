"""Independent service outcomes, frozen prediction scores and rapid N3 observations."""

import json
import tempfile
import unittest
from copy import deepcopy
from unittest.mock import patch

from core_agent import copilot, dashboard, function_audit as audit, function_validation as fv
from core_agent.diagnosis import EVENTS
from core_agent.function_study import observation
from core_agent.memory import Checkpoint
from core_agent.monitor import Monitor
from core_agent.runbooks import FUNCTIONS
from core_agent.service_watch import ServiceWatch, archive
from core_agent.telemetry import Snapshot, Trial, parse


START = 120000
CLEAR = {"status": "clear"}


def sample(now, **changes):
    values = dict(observation("amf", False), **changes)
    return Snapshot(values, dict.fromkeys(values, now))


def plan(now, score=.2):
    forecasts = dict(end=now // 60 * 60, items=[dict(id=nf, score=score) for nf in FUNCTIONS])
    return dict(status="clear", prevention={"functions": forecasts})


def issued(score=.2):
    state = fv.new_state()
    fv.observe(state, plan(START, score), sample(START), START)
    return state


class FunctionOutcomes(unittest.TestCase):
    def test_each_target_with_and_without_prior_warning(self):
        for nf in FUNCTIONS:
            for score, expected in ((.499, "fn"), (.5, "tp")):
                with self.subTest(nf=nf, score=score):
                    state = issued(score)
                    now = START + 5
                    v = observation(nf, True)
                    fv.observe(state, {"status": "active"}, Snapshot(v, dict.fromkeys(v, now)), now)
                    items = fv.summary(state)["items"]
                    self.assertEqual(items[nf]["baseline"][expected], 1)
                    self.assertEqual(items[nf]["baseline"]["lead_seconds"], 5 if expected == "tp" else None)
                    self.assertEqual(sum(r["scored"] for r in items.values()), 1)
                    self.assertIsNone(items[nf]["pending"])
                    self.assertTrue(fv.valid(state))

    def test_lost_dependencies_do_not_create_downstream_cases(self):
        for changes, blocked in ((dict(registered=0), ("smf", "pcf", "upf")),
                                 (dict(sessions=0), ("upf", "pcf")),
                                 (dict(n3_in_pps=0, n3_out_pps=0), ("upf",))):
            state = issued()
            fv.observe(state, CLEAR, sample(START+5, **changes), START+5)
            for nf in blocked:
                item = state["functions"][nf]
                self.assertEqual(item["excluded"]["dependency"], 1)
                self.assertFalse(item["rows"])
                self.assertIsNone(item["pending"])

    def test_exclusions_are_scoped_and_counted_once(self):
        now = START + 5
        for reason in ("scrape", "timing", "gap"):
            state = issued()
            s = sample(now, policies=0)
            if reason == "scrape":
                s.values["pcf"] = 0
                del s.values["policies"]
            else:
                s.stamps["policies"] = START if reason == "timing" else now-16
            fv.observe(state, CLEAR, s, now)
            fv.observe(state, CLEAR, s, now+1)
            channels = state["functions"]
            self.assertEqual(channels["pcf"]["excluded"][reason], 1)
            self.assertFalse(channels["pcf"]["rows"])
            self.assertIsNotNone(channels["smf"]["pending"])

    def test_exercises_during_and_before_windows(self):
        now = START+10
        s = sample(now)
        for exercise in (Snapshot(s.values, s.stamps, {"test_start": now}),
                         Snapshot(s.values, s.stamps, {"echo_disabled": START-60, "echo_enabled": START-5}),
                         Snapshot(s.values, s.stamps, trial=Trial(123, "verifying", START, START))):
            state = issued()
            fv.observe(state, plan(now), exercise, now)
            for item in state["functions"].values():
                self.assertEqual(item["excluded"]["exercise"], 1)
                self.assertIsNone(item["pending"])
            new = fv.new_state()
            fv.observe(new, plan(now), exercise, now)
            self.assertIsNone(new["functions"]["amf"]["pending"])

    def test_first_elevated_score_replaces_quiet_window_only_once(self):
        state = issued()
        for offset, score in ((5, .95), (15, .3), (30, .4), (45, .2), (60, .52),
                              (75, .7), (90, .1), (105, .3), (120, .95)):
            now = START+offset
            fv.observe(state, plan(now, score), sample(now), now)
        channel = state["functions"]["upf"]
        self.assertEqual(channel["pending"]["start"], START+60)
        self.assertEqual(channel["pending"]["score"], .52)
        fv.observe(state, plan(START+125), sample(START+125, n3_out_pps=0), START+125)
        self.assertEqual(channel["completed"], 1)
        self.assertEqual(channel["rows"][0]["score"], .52)
        self.assertIsNone(channel["pending"])

    def test_complete_window_requires_all_sources_through_deadline(self):
        state = issued(.6)
        for offset in range(15, fv.SPAN, 15):
            fv.observe(state, CLEAR, sample(START+offset), START+offset)
        end = START+fv.SPAN
        final = sample(end)
        final.stamps["pcf"] -= 1
        final.stamps["n3_out_pps"] -= 1
        fv.observe(state, CLEAR, final, end)
        items = fv.summary(state)["items"]
        self.assertEqual(items["smf"]["baseline"]["fp"], 1)
        self.assertIsNone(items["smf"]["baseline"]["recall"])
        self.assertIsNone(items["upf"]["baseline"]["brier"])
        self.assertIsNotNone(items["pcf"]["pending"])
        fv.observe(state, CLEAR, sample(end+5, n3_out_pps=0), end+5)
        items = fv.summary(state)["items"]
        self.assertEqual(items["upf"]["excluded"]["timing"], 1)
        self.assertEqual(items["pcf"]["baseline"]["fp"], 1)
        self.assertAlmostEqual(items["pcf"]["baseline"]["brier"], .36)
        self.assertTrue(fv.valid(state))

    def test_no_reissue_during_a_fault_or_from_old_minutes(self):
        for report in (plan(START-60), plan(START+60), plan(START, None), dict(plan(START), status="active")):
            state = fv.new_state()
            fv.observe(state, report, sample(START), START)
            self.assertTrue(all(i["pending"] is None for i in state["functions"].values()))
        state = fv.new_state()
        fv.observe(state, plan(START), sample(START, policies=0), START)
        self.assertIsNone(state["functions"]["pcf"]["pending"])
        self.assertIsNotNone(state["functions"]["amf"]["pending"])

    def test_learning_needs_both_outcomes_and_same_band(self):
        clear = dict(score=.25, fault=False)
        fault = dict(score=.49, fault=True)
        for rows in ([clear]*5 + [fault]*2, [clear]*7 + [fault], [clear]+[fault]*9,
                     [clear]*6 + [dict(fault, score=.5)]*2):
            self.assertFalse(fv.learn(rows, .35)["learned"])
        learned = fv.learn([clear]*6 + [fault]*2, .35)
        self.assertTrue(learned["learned"])
        self.assertAlmostEqual(learned["shadow"], (8*.35+2)/16)

    def test_learning_is_chronological_bounded_and_isolated(self):
        state = fv.new_state()
        for index in range(fv.KEEP + 3):
            row = audit.episode(state, "amf", START+index*960, .1, 1 if index % 2 else 0)
            self.assertEqual(row["samples"], min(index, fv.KEEP))
            self.assertEqual(row["learned"], index >= 8)
            if index == 8:
                self.assertEqual(row["faults"], 4)
                self.assertAlmostEqual(row["shadow"], .3)
        result = fv.summary(state)["items"]
        self.assertEqual(result["amf"]["completed"], fv.KEEP+3)
        self.assertEqual(result["amf"]["scored"], fv.KEEP)
        self.assertEqual(result["smf"]["scored"], 0)
        self.assertIsNone(result["amf"]["baseline"]["precision"])
        self.assertTrue(fv.valid(state))
        self.assertEqual(audit.compare("smf", 1)["scored"], 19)


class FunctionStorage(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.checkpoint = Checkpoint(directory.name, "http://source", Monitor(cloud_lab=True))
        self.path = fv.filename(self.checkpoint)

    def test_restart_continuity_and_gap(self):
        observer = fv.Observer(self.checkpoint)
        observer.update(plan(START), sample(START), START)
        self.assertEqual(fv.read(self.path), observer.state)
        self.assertNotEqual(self.path, self.checkpoint.path)
        other = Checkpoint(self.path.parent, "http://other", Monitor(cloud_lab=True))
        self.assertNotEqual(self.path, fv.filename(other))
        result = fv.Observer(self.checkpoint).update(CLEAR, sample(START+5), START+5)
        self.assertEqual(result["items"]["pcf"]["pending"]["start"], START)
        result = fv.Observer(self.checkpoint).update(CLEAR, sample(START+26), START+26)
        self.assertEqual(result["items"]["pcf"]["excluded"]["gap"], 1)
        self.assertEqual(fv.Observer().storage, "memory")

    def test_bad_checkpoints_are_preserved(self):
        for data in ("{", " " * 128001, json.dumps(dict(issued(), model=-1))):
            self.path.write_text(data)
            observer = fv.Observer(self.checkpoint)
            self.assertEqual(observer.update(plan(START), sample(START), START)["storage"], "unavailable")
            self.assertEqual(self.path.read_text(), data)
        for value in ("<script>", float("nan"), True, 2):
            state = issued()
            state["functions"]["smf"]["pending"]["score"] = value
            self.assertFalse(fv.valid(state))
        state = fv.new_state()
        row = audit.episode(state, "amf", START, .3, 3)
        state["functions"]["amf"]["rows"].append(deepcopy(row))
        state["functions"]["amf"]["completed"] += 1
        self.assertFalse(fv.valid(state))

    def test_failed_write_preserves_previous_file_then_retries(self):
        observer = fv.Observer(self.checkpoint)
        observer.update(plan(START), sample(START), START)
        with patch("core_agent.validation.os.replace", side_effect=OSError):
            result = observer.update(CLEAR, sample(START+5), START+5)
        self.assertEqual(result["storage"], "write_failed")
        self.assertEqual(fv.read(self.path)["last"], START)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])
        observer.update(CLEAR, sample(START+10), START+10)
        self.assertEqual(fv.read(self.path)["last"], START+10)


class ServiceObservations(unittest.TestCase):
    def setUp(self):
        self.watcher = ServiceWatch()

    def counters(self, offset, rx, tx, **changes):
        now = START + offset
        s = sample(now, n3_rx_total=rx, n3_tx_total=tx, **changes)
        return self.watcher.update(s, now)["n3"]

    def baseline(self):
        self.counters(0, 100, 100)
        self.counters(5, 102, 102)
        self.assertEqual(self.counters(10, 104, 104)["state"], "flowing")

    def test_rapid_detection_requires_sustained_ingress_and_two_recovery_checks(self):
        self.baseline()
        self.assertEqual(self.counters(15, 105, 104)["state"], "watch")
        self.assertEqual(self.counters(20, 106, 104)["state"], "watch")
        stall = self.counters(25, 107, 104)
        self.assertEqual((stall["state"], stall["packets"], stall["seconds"]), ("stall", 3, 15))
        self.assertEqual(self.counters(30, 110, 106)["state"], "checking")
        self.assertEqual(self.counters(30, 110, 106)["state"], "checking")
        again = self.counters(35, 112, 106)
        self.assertEqual((again["state"], again["packets"], again["seconds"]), ("stall", 2, 5))
        self.assertEqual(self.counters(40, 114, 107)["state"], "checking")
        self.assertEqual(self.counters(45, 116, 108)["state"], "flowing")

    def test_counter_reset_idle_load_change_and_time_reversal_discard_baseline(self):
        for offset, rx, tx, changes, expected in (
                (15, 2, 1, {}, "waiting"), (15, 104, 104, {}, "idle"),
                (15, 106, 104, {"sessions": 3}, "waiting"), (9, 106, 104, {}, "unavailable"),
                (10, 105, 104, {}, "unavailable"), (31, 110, 104, {}, "waiting")):
            with self.subTest(offset=offset, rx=rx):
                self.watcher = ServiceWatch()
                self.baseline()
                self.assertEqual(self.counters(offset, rx, tx, **changes)["state"], expected)
                self.assertEqual(self.counters(offset+5, rx+5, tx, **changes)["state"], "waiting")

    def test_unpaired_or_stale_probe_counters_pause_rapid_check_only(self):
        for age in (1, 16):
            s = sample(START, n3_rx_total=100, n3_tx_total=100)
            s.stamps["n3_rx_total"] -= age
            watch = self.watcher.update(s, START)
            self.assertEqual(watch["n3"]["state"], "unavailable")
            self.assertEqual(watch["targets"]["upf"]["state"], "clear")

    def test_no_upf_forecast_after_one_way_activity_starts(self):
        self.baseline()
        state = fv.new_state()
        for offset in (15, 20, 25):
            now = START+offset
            s = sample(now, n3_rx_total=105+offset, n3_tx_total=104)
            watch = self.watcher.update(s, now)
            fv.observe(state, plan(now, .95), s, now, watch)
        self.assertEqual(watch["n3"]["state"], "stall")
        self.assertIsNone(state["functions"]["upf"]["pending"])
        self.assertIsNotNone(state["functions"]["smf"]["pending"])

    def test_policy_gauge_needs_fresh_passing_observations(self):
        for offset, measurement, policies, expected in (
                (0, 0, 0, "observed"), (5, 5, 3, "checking"), (7, 5, 3, "checking"),
                (10, 10, 3, "clear")):
            watch = self.watcher.update(sample(START+measurement, policies=policies), START+offset)
            self.assertEqual(watch["targets"]["pcf"]["state"], expected)
        self.assertEqual(self.watcher.update(sample(START+15, sessions=0, policies=0),
                                              START+15)["targets"]["pcf"]["state"], "dependency")

    def test_unpaired_incidents_and_exercises_do_not_turn_into_predictions(self):
        record = dict(id="traffic", opened=100, resolved=120, evidence=observation("upf", True))
        timeline = [dict(message=EVENTS["echo_disabled"][1])]
        history = archive([record, dict(record, resolved=150, diagnosis={"timeline": [{"message": []}]}),
                           dict(record, investigation={"timeline": timeline}), dict(record, repair={"id": 12}),
                           dict(record, evidence={"n3_out_pps": 0}), dict(record, id="upf")])
        self.assertEqual(history["upf"], dict(matches=2, median_recovery=35, exercises=2))
        self.assertEqual(history["pcf"]["matches"], 0)

    def test_optional_counters_and_gauge_reject_nonsensical_values(self):
        inputs = dict(policies=.5, n3_rx_total=float("nan"), n3_tx_total=-1, pcf=1)
        rows = [{"metric": {"signal": k+suffix}, "value": [START, str(value)]}
                for k, v in inputs.items() for suffix, value in (("", v), ("_ts", START))]
        parsed = parse(dict(status="success", data=dict(resultType="vector", result=rows)), START)
        self.assertEqual(parsed.values, dict(pcf=1))

    def test_detection_delay_changes_with_measurement_interval_and_packet_count(self):
        for interval, packets, expected in ((5, 2, 10), (5, 1, 15), (10, 4, 20)):
            result = audit.detect(60, interval, packets)
            self.assertEqual(result["stall_seconds"], expected)
            self.assertEqual(result["traffic_incident_seconds"], 60)
        for length in (0, 5):
            self.assertIsNone(audit.detect(length, 5, 2)["stall_seconds"])
        short = audit.detect(15, 5, 2)
        self.assertEqual(short["stall_seconds"], 10)
        self.assertIsNone(short["traffic_incident_seconds"])


class DashboardIntegration(unittest.TestCase):
    def test_replay_preserves_miss_and_independent_recovery(self):
        frames = dashboard.replay("abrupt", START)
        observations = [f["function_validation"] for f in frames]
        self.assertEqual([f["elapsed"] for f in observations], [0, 10, 60, 65, 70])
        self.assertEqual([f["watch"]["n3"]["state"] for f in observations],
                         ["flowing", "stall", "stall", "checking", "flowing"])
        self.assertFalse(frames[1]["active"])
        self.assertIn("traffic", frames[2]["active"])
        self.assertIn("traffic", frames[3]["active"])
        self.assertFalse(frames[4]["active"])
        upf = [f["items"]["upf"] for f in observations]
        self.assertEqual(upf[0]["pending"], upf[1]["pending"])
        self.assertEqual(upf[0]["pending"]["faults"], 3)
        self.assertTrue(upf[0]["pending"]["learned"])
        for key in ("baseline", "shadow"):
            self.assertEqual(upf[-1][key]["fn"], upf[0][key]["fn"]+1)
            self.assertEqual(upf[-1][key]["tp"], 0)

    def test_only_server_frames_can_supply_copilot_outcomes(self):
        request = dict(question="Review UPF outcomes", source="demo", scenario="abrupt", start=START, step=1)
        with self.assertRaises(ValueError):
            dashboard.question_frame(dict(request, function_validation={}), None, START)
        frame, question, _ = dashboard.question_frame(request, None, START)
        reply = copilot.answer(frame, question, source="demo", now=START)
        self.assertEqual(reply["intent"], "outcomes")
        self.assertIn("N3 return stall", " ".join(reply["lines"]))
        self.assertEqual(reply["facts"][0]["label"], "UPF · stall")
        stale = copilot.answer(frame, question, source="live", now=START+50)
        self.assertEqual(stale["facts"], [])
        self.assertIn("unavailable", stale["title"])
        self.assertEqual(copilot.route("Restart UPF after an abrupt fault", {}, None)[0], "action")

    @patch("core_agent.dashboard.poll")
    def test_only_cloud_dashboard_collects_outcomes(self, poll):
        poll.return_value = sample(START)
        with patch("core_agent.dashboard.time.time", return_value=START):
            for cloud in (True, False):
                live = dashboard.Live("http://fixture", Monitor(cloud_lab=cloud), 5)
                live.refresh()
                self.assertEqual("function_validation" in live.latest, cloud)
                if cloud:
                    self.assertEqual(live.latest["function_validation"]["storage"], "memory")
                    self.assertEqual(live.latest["function_validation"]["watch"]["targets"]["amf"]["state"], "clear")
