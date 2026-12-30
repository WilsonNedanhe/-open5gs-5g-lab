"""Service-specific forecast evidence, calibration and separation from controls."""

import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from random import Random
from unittest.mock import patch

from core_agent import function_models as fm, function_study as study, maintenance
from core_agent.copilot import answer
from core_agent.dashboard import FUNCTION_REPLAYS, Live, question_frame, replay
from core_agent.monitor import Monitor
from core_agent.runbooks import FUNCTIONS, GUIDANCE
from core_agent.telemetry import Snapshot, Trial


END = 120_000
LOAD = [.92, .94, .55, .95]


def history(nf="amf", stressed=False):
    return study.prefix(nf, END, "varying", Random(0), LOAD if stressed else [0]*4)


def cards(rows):
    return {item["id"]: item for item in fm.assess(rows, END)["items"]}


def healthy():
    values = study.observation("amf", False)
    return Snapshot(values, dict.fromkeys(values, END))


class EvidenceTests(unittest.TestCase):
    def test_four_independent_targets_and_explanations(self):
        for nf in FUNCTIONS:
            with self.subTest(nf=nf):
                rows = history(nf, True)
                predictions = cards(rows)
                item = predictions[nf]
                self.assertEqual([k for k in predictions if predictions[k]["state"] == "elevated"], [nf])
                self.assertEqual(item["reason"], fm.CAUSES[fm.ROLE_KEYS[nf][0]])
                self.assertIn(item["guide"], GUIDANCE)
                self.assertGreaterEqual(item["confidence"]["count"], fm.MIN_SUPPORT)
                self.assertLess(item["confidence"]["rate"], 1)
                self.assertTrue(item["alternative"])
                # Old readings outside the issue window do not affect a forecast.
                self.assertEqual(predictions, cards([{}] + rows))
                self.assertEqual([e["key"] for e in item["evidence"]], fm.load_models()[nf]["keys"])

    def test_local_evidence_loss_cannot_change_another_score(self):
        rows = history()
        before = cards(rows)
        for nf, key in (("pcf", "requests"), ("amf", "cpu"), ("upf", "rss"), ("smf", "open")):
            broken = deepcopy(rows)
            del broken[-1][nf, key]
            after = cards(broken)
            self.assertIsNone(after[nf]["score"])
            self.assertIsNone(after[nf]["confidence"])
            for other in set(FUNCTIONS) - {nf}:
                self.assertEqual(after[other], before[other])

    def test_resets_and_changes_in_identity_or_workload(self):
        for key, value, affected in ((("pcf", "successes"), 15, ["pcf"]),
                                     (("amf", "boot"), 3, ["amf"]),
                                     (("smf", "limit"), 900, ["smf"]),
                                     (("probe", "timeouts"), 4, ["smf", "upf"]),
                                     (("probe", "failures"), 4, ["amf"]),
                                     (("probe", "drill"), 1, FUNCTIONS),
                                     (("probe", "checked"), END - 500, FUNCTIONS),
                                     (("probe", "echo"), 0, FUNCTIONS),
                                     (("smf", "sessions"), 1, FUNCTIONS),
                                     (("amf", "registered"), 0, FUNCTIONS),
                                     (("smf", "peers"), 0, FUNCTIONS)):
            with self.subTest(key=key):
                rows = history()
                rows[-2][key] = value
                self.assertEqual({k for k, r in cards(rows).items() if r["score"] is None}, set(affected))
        self.assertEqual(fm.assess(history()[1:], END)["ready"], 0)

    def test_stale_timing_is_idle_but_malformed_timing_is_unknown(self):
        rows = history("smf", True)
        rows[-1]["probe", "observed"] = END-300
        result = cards(rows)["smf"]
        self.assertEqual(result["evidence"][0]["value"], "Idle")
        self.assertEqual(result["evidence"][0]["contribution"], 0)
        rows[-1]["probe", "observed"] = END+1
        self.assertIsNone(cards(rows)["smf"]["score"])

    def test_upf_requires_steady_ingress_and_sustained_change(self):
        rows = history()
        rows[-1]["probe", "tx"] = 5
        self.assertEqual(cards(rows)["upf"]["evidence"][0]["pressure"], 0)
        rows[-2]["probe", "tx"] = 5
        self.assertEqual(cards(rows)["upf"]["evidence"][0]["pressure"], 1)
        rows[-1]["probe", "rx"] = 150
        self.assertIsNone(cards(rows)["upf"]["score"])

    def test_policy_deficit_uses_deltas_and_positive_session_gauge(self):
        rows = history("pcf", True)
        for row in rows:
            row["pcf", "requests"] += 100
            row["pcf", "successes"] += 100
        result = cards(rows)["pcf"]
        self.assertIn("4 requests", result["evidence"][0]["value"])
        rows[-1]["pcf", "successes"] += 4
        self.assertEqual(cards(rows)["pcf"]["evidence"][0]["pressure"], 0)
        rows[-1]["pcf", "policies"] = 0
        result = cards(rows)["pcf"]
        self.assertIsNone(result["score"])
        self.assertIn("already reports zero", result["reason"])

    def test_minor_growth_does_not_claim_a_memory_fault(self):
        rows = history()
        for row in rows[-2:]:
            row["pcf", "rss"] += fm.MIB
        r = cards(rows)["pcf"]
        self.assertEqual(r["state"], "low")
        self.assertNotIn("unreleased", r["reason"])


class CalibrationTests(unittest.TestCase):
    def test_calibration_agreement_follows_decision_with_minimum_support(self):
        self.assertIsNone(fm.confidence(29, 15, True))
        self.assertEqual([fm.band(s) for s in (0, .25, .5, .75, 1)], [0, 1, 2, 3, 3])
        for positive, rate in ((True, .8), (False, .2)):
            conf = fm.confidence(100, 80, positive)
            self.assertEqual(conf["rate"], rate)
            self.assertLess(conf["low"], rate)
            self.assertGreater(conf["high"], rate)
            self.assertTrue(0 <= conf["low"] <= conf["high"] <= 1)

    def test_versioned_model_reproduces_from_independent_splits(self):
        fitted = study.build()
        self.assertEqual(fitted, json.loads(fm.MODEL_FILE.read_text()))
        for nf, model in fitted["models"].items():
            self.assertEqual(sum(pair[0] for pair in model["bins"]), 2280)
            self.assertEqual(len(model["keys"])+1, len(model["weights"]))
            self.assertTrue(all(w >= 0 for w in model["weights"][1:]))
            self.assertNotEqual(next(study.variable(nf, "train", 1)), next(study.variable(nf, "test", 1)))
            result = study.benchmark(nf, model, repeats=4)
            self.assertEqual(result["scored"], 76)
            self.assertEqual(result["excluded"], 4)
            self.assertGreater(result["fn"], 0)

    def test_challenge_cases_remain_ambiguous_without_lookahead(self):
        for nf in FUNCTIONS:
            pairs = list(study.challenges(nf, "test", 1))
            self.assertEqual(len(pairs), 7)
            progressive, relief = pairs[4:6]
            self.assertEqual(progressive[0], relief[0])
            self.assertTrue(progressive[1])
            self.assertFalse(relief[1])

    def test_outcomes_distinguish_dependencies_gaps_and_horizon(self):
        for nf in FUNCTIONS:
            passing = study.observation(nf, False)
            event = study.observation(nf, True)
            self.assertEqual(study.outcome(nf, iter([passing]*14+[event])), 15)
            self.assertEqual(study.outcome(nf, iter([passing]*15+[event])), 0)
            self.assertIsNone(study.outcome(nf, iter([passing]*14)))
            self.assertIsNone(study.outcome(nf, iter([{}, event])))
            self.assertIsNone(study.occurred(nf, event | {nf: 0}))
        self.assertIsNone(study.occurred("upf", study.observation("smf", True)))
        self.assertIsNone(study.occurred("pcf", study.observation("smf", True)))
        self.assertIsNone(study.occurred("smf", study.observation("amf", True)))

    def test_unreadable_weights_and_wrong_schema_suppress_forecasts(self):
        self.addCleanup(fm.load_models.cache_clear)
        with tempfile.TemporaryDirectory() as tmp, patch.object(fm, "MODEL_FILE", Path(tmp)/"model.json"):
            fm.load_models.cache_clear()
            self.assertEqual(fm.assess(history(), END)["ready"], 0)
            for invalid in ("{", "[]" * 9000, '{"version": 0}'):
                fm.MODEL_FILE.write_text(invalid)
                fm.load_models.cache_clear()
                self.assertEqual(fm.load_models(), {})
        bad = json.loads(fm.MODEL_FILE.read_text())
        for change in ({"weights": [float("nan")]*5}, {"bins": [[-1,0]]*4},
                       {"weights": [0,0,-2,1,1]}, {"keys": ["cpu"]*4}):
            data = deepcopy(bad)
            data["models"]["amf"].update(change)
            with patch.object(fm.json, "loads", return_value=data):
                fm.load_models.cache_clear()
                self.assertEqual(fm.load_models(), {})


class IntegrationTests(unittest.TestCase):
    def test_live_scores_use_single_cached_range_and_no_control(self):
        observer = Live("http://test.invalid", Monitor(cloud_lab=True), 5)
        observer.history.maintenance = maintenance.Maintenance(observer.url)
        with patch("core_agent.ranges.read", return_value=history("pcf", True)) as read, \
                patch("core_agent.dashboard.poll", return_value=healthy()), \
                patch("core_agent.dashboard.time.time", return_value=END), \
                patch("core_agent.repair.send") as send:
            observer.refresh()
            observer.refresh()
            read.assert_called_once_with(observer.url, END)
            frame = observer.latest
            self.assertEqual(frame["prevention"]["functions"]["items"][3]["state"], "elevated")
            self.assertEqual(frame["status"], "clear")
            self.assertFalse(frame["incidents"])
            self.assertIsNone(frame["recommendation"])
            self.assertIsNone(frame["repair"])
            self.assertEqual(frame["validation"]["scored"], 0)
            send.assert_not_called()

    def test_pause_on_incident_exercise_and_stale_snapshot(self):
        observer = maintenance.Maintenance("http://test.invalid")
        sample = healthy()
        trial = Snapshot(sample.values, sample.stamps, trial=Trial(1, "pending", END, END))
        with patch("core_agent.ranges.read") as read:
            for status, snap, now in (("incident", sample, END), ("clear", trial, END), ("clear", sample, END+16)):
                self.assertNotIn("functions", observer.observe({"status": status}, snap, now))
            read.assert_not_called()

    def test_demo_freezes_each_forecast_and_checks_separate_service_recovery(self):
        for scenario, nf in FUNCTION_REPLAYS.items():
            frames = replay(scenario, END)
            json.dumps(frames, allow_nan=False)
            f = frames[0]["prevention"]["functions"]
            self.assertEqual([r["id"] for r in f["items"] if r["state"] == "elevated"], [nf])
            self.assertTrue(all(frame["prevention"]["functions"] == f for frame in frames))
            self.assertTrue(all(frame["repair"] is None and frame["policy"] is None for frame in frames))
            traces = [frame["prevention"]["trace"] for frame in frames]
            self.assertEqual([t["passes"] for t in traces], [0, 0, 1, 2])
            self.assertEqual([t["failed"] for t in traces], [False, True, False, False])
            key = fm.TARGETS[nf][-1]
            if nf == "pcf":
                self.assertTrue(all(frame["status"] == "clear" for frame in frames))
                self.assertEqual(frames[1]["series"][-1]["metrics"]["policies"], 0)
            else:
                self.assertEqual([r["active"] for r in frames], [{}, {key: 0}, {key: 1}, {}])

    def test_copilot_uses_server_evidence_and_preserves_existing_routes(self):
        request = dict(source="demo", scenario="predict_upf", step=0, start=END, question="What is the UPF risk?")
        frame, query, _ = question_frame(request, None, END)
        with self.assertRaises(ValueError):
            question_frame(request | {"functions": {}}, None, END)
        with patch("core_agent.copilot.classify", side_effect=AssertionError):
            response = answer(frame, query, source="demo", now=END, port=9000)
        self.assertEqual(response["intent"], "functions")
        self.assertEqual(len(response["facts"]), 1)
        self.assertTrue(response["references"])
        self.assertIn("Live accuracy is unknown", " ".join(response["lines"]))
        self.assertEqual(len(answer(frame, "Which function is at risk?", source="demo", now=END)["facts"]), 4)
        self.assertEqual(answer(frame, query, source="live", now=END+31)["facts"], [])
        for question, intent in (("Restart UPF prediction", "action"), ("IMSI UPF risk", "private"),
                                 ("UPF capacity forecasts", "maintenance"), ("What is the fault risk?", "risk")):
            self.assertEqual(answer(frame, question, source="demo", now=END)["intent"], intent)
