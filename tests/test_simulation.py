"""Synthetic forecast evaluation, learner isolation and restart behavior."""

import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from random import Random
from unittest.mock import patch

from core_agent import drills, simulation as sim
from core_agent.copilot import answer
from core_agent.dashboard import question_frame, replay


class ExerciseTests(unittest.TestCase):
    def test_identical_prefix_gives_identical_inputs_despite_different_outcomes(self):
        for key in drills.SIGNALS:
            with self.subTest(key=key):
                ramp, relief = (drills.exercise(key, drills.trace(key, p, Random(80)))
                                for p in ("ramp", "ease"))
                for k in ("forecast", "inputs", "past", "due", "boundary"):
                    self.assertEqual(ramp[k], relief[k])
                self.assertTrue(ramp["forecast"])
                self.assertIsNotNone(ramp["opened"])
                self.assertIsNotNone(ramp["crossed"])
                self.assertIsNone(relief["opened"])
                self.assertIsNone(relief["crossed"])

    def test_monitor_requires_two_fresh_readings_after_injection(self):
        for key in drills.SIGNALS:
            samples = list(drills.trace(key, "sudden", Random(100)))
            result = drills.exercise(key, samples)
            self.assertEqual(result["incident"], "traffic" if key == "n3" else key)
            self.assertEqual(result["opened"], result["injected"])
            self.assertEqual(result["recovered"], sim.HORIZON + 2)
            self.assertIsNone(drills.exercise(key, samples[:-1])["recovered"])
            self.assertIsNone(drills.exercise(key, samples[:-1] + [samples[-2]])["recovered"])

    def test_threshold_and_fault_are_distinct(self):
        only = drills.exercise("smf", drills.trace("smf", "boundary", Random(4)))
        sudden = drills.exercise("pcf", drills.trace("pcf", "sudden", Random(4)))
        self.assertIsNotNone(only["crossed"])
        self.assertIsNone(only["opened"])
        self.assertIsNone(sudden["crossed"])
        self.assertIsNotNone(sudden["opened"])
        self.assertFalse(sudden["forecast"])

    def test_missing_or_incorrect_detections_cannot_become_training_negatives(self):
        samples = list(drills.trace("n3", "gap", Random(17)))
        gap = drills.exercise("n3", samples)
        self.assertFalse(gap["complete"])
        self.assertIn(None, gap["future"])
        with patch.object(drills.Monitor, "observe", return_value={"unknown": [], "events": []}):
            failed = drills.exercise("amf", drills.trace("amf", "ramp", Random(10)))
        self.assertFalse(failed["complete"])
        self.assertEqual(sim.learn(sim.INITIAL, [gap, failed], 1), (sim.INITIAL, 0))
        for weights in (None, sim.INITIAL):
            score = sim.score([gap, failed], weights)
            self.assertEqual(score["excluded"], 2)
            for key in ("brier", "lead", "precision", "recall"):
                self.assertIsNone(score[key])

    def test_batch_is_deterministic_with_separate_seeds(self):
        original = drills.batch(1, "train")
        self.assertEqual(original, drills.batch(1, "train"))
        self.assertEqual(len(original), 40)
        self.assertEqual(sum(c["complete"] for c in original), 35)
        for new in (drills.batch(1, "test"), drills.batch(1, "validation"), drills.batch(2, "train")):
            self.assertTrue(all(a["past"] != b["past"] for a, b in zip(original, new)))

    def test_confusion_and_lead_are_based_on_decision_time(self):
        cases = [dict(forecast=warn, crossed=at, complete=True)
                 for warn, at in [(True, 4), (True, 10), (True, None), (False, 2), (False, None)]]
        result = sim.score(cases)
        self.assertEqual([result[k] for k in ("tp", "tn", "fp", "fn")], [2, 1, 1, 1])
        self.assertEqual(result["precision"], 2/3)
        self.assertEqual(result["recall"], 2/3)
        self.assertEqual(result["lead"], 7)
        self.assertEqual(result["brier"], 0.4)


class LearningTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.path = self.directory / sim.CHECKPOINT

    def test_strict_validation_gate(self):
        base = dict(brier=.3, fp=2, fn=1)
        self.assertFalse(sim.qualifies(base, base))
        self.assertFalse(sim.qualifies(base, dict(base, brier=None)))
        self.assertFalse(sim.qualifies(base, dict(base, brier=.1, fp=3)))
        self.assertFalse(sim.qualifies(base, dict(base, brier=.1, fn=2)))
        self.assertTrue(sim.qualifies(base, dict(base, brier=.29)))

    def test_benchmark_compares_the_same_holdout_without_reading_or_saving_state(self):
        with patch.object(sim, "restore", side_effect=AssertionError), patch.object(sim, "save", side_effect=AssertionError):
            report = sim.benchmark(2)
        cases = drills.batch(1, "test") + drills.batch(2, "test")
        self.assertEqual(report["initial"], sim.score(cases, sim.INITIAL))
        self.assertEqual(report["threshold"], sim.score(cases))
        self.assertEqual(report["verified"], 30)
        self.assertEqual(report["trained"], 140)
        self.assertEqual(report["fault"]["excluded"], 10)
        self.assertEqual(report["fault"]["scored"], 70)
        self.assertEqual(report["profiles"]["gap"]["fault"]["scored"], 0)
        for field in ("tp", "fp", "fn", "tn"):
            self.assertEqual(report["fault"][field], sum(r["fault"][field] for r in report["profiles"].values()))

    def test_benchmark_reproduces_a_single_persisted_round(self):
        report = sim.run(self.directory, 1)
        summary = sim.benchmark(1)
        for k in ("trained", "fault", "initial", "threshold", "injected", "detected", "verified"):
            self.assertEqual(summary[k], report[k])

    def test_selection_precedes_unseen_test_and_rejection_preserves_selected_weights(self):
        calls = []

        def record(number, split, repeats=1):
            calls.append((split, repeats))
            return drills.batch(number, split, repeats)

        def reject(*args):
            self.assertEqual(calls, [("train", 2), ("validation", 1)])
            return False

        with patch.object(sim, "batch", side_effect=record), patch.object(sim, "qualifies", side_effect=reject):
            report = sim.run(self.directory, 1)
        self.assertEqual(calls[-1], ("test", 1))
        state = sim.restore(self.path)
        self.assertEqual(state["selected"], sim.INITIAL)
        self.assertNotEqual(state["online"], sim.INITIAL)
        self.assertEqual(report["fault"], sim.score(drills.batch(1, "test"), sim.INITIAL))
        self.assertEqual(report["trained"], 70)
        self.assertEqual(report["detected"], report["verified"])
        self.assertEqual(report["verified"], 15)

    def test_restart_and_cli_batch_equivalence(self):
        self.assertEqual(sim.run(self.directory)["status"], "empty")
        self.assertFalse(self.path.exists())
        sim.run(self.directory, 1, now=500)
        resumed = sim.run(self.directory, 1, now=600)
        self.assertEqual(resumed, sim.run(self.directory))
        self.assertEqual(resumed, sim.run(self.directory / "other", 2, now=600))
        self.assertEqual(resumed["round"], 2)
        self.assertEqual(resumed["trained"], 140)
        self.assertNotIn("cases", sim.restore(self.path))
        self.assertNotIn("online", resumed)
        self.assertNotIn("inputs", resumed["cases"][0])

    def test_concurrent_workers_cannot_double_train_or_backfill(self):
        def tick(stamp):
            return sim.run(self.directory, interval=900, now=stamp)["round"]
        with ThreadPoolExecutor(max_workers=2) as jobs:
            self.assertEqual(list(jobs.map(tick, [5000, 5000])), [1, 1])
        self.assertEqual(tick(4900), 1)
        self.assertEqual(tick(5899), 1)
        self.assertEqual(tick(5900), 2)
        self.assertEqual(tick(99999), 3)

    def test_history_is_bounded_and_only_numeric(self):
        with patch.object(sim, "batch", return_value=drills.batch(1, "test")):
            report = sim.run(self.directory, sim.WINDOW + 2)
        self.assertEqual(len(report["history"]), sim.WINDOW)
        self.assertEqual(report["history"][0]["round"], 3)
        self.assertLess(self.path.stat().st_size, 16384)
        state = sim.restore(self.path)
        self.assertFalse(sim.valid(dict(state, selected=[float("nan")] * 5)))
        self.assertFalse(sim.valid(dict(state, online=["<script>"] * 5)))
        self.assertFalse(sim.valid(dict(state, updated=True)))
        self.assertFalse(sim.valid(dict(state, version=0)))
        state["history"][-1]["brier"] = float("inf")
        self.assertFalse(sim.valid(state))

    def test_corrupt_checkpoint_is_preserved_and_unavailable(self):
        worker = sim.Simulations(self.directory, 900)
        for damaged in (b"{", b"{}", b"[]", b"0"*16385, b'{"version":NaN}'):
            self.path.write_bytes(damaged)
            with self.assertLogs(level="ERROR"):
                worker.refresh()
            self.assertEqual(worker.latest, {"status": "unavailable"})
            self.assertEqual(self.path.read_bytes(), damaged)

    def test_failed_atomic_replace_keeps_last_good_round(self):
        sim.run(self.directory, 1)
        saved = self.path.read_bytes()
        with patch("os.replace", side_effect=OSError):
            with self.assertRaises(OSError):
                sim.run(self.directory, 1)
        self.assertEqual(saved, self.path.read_bytes())
        self.assertEqual(len(list(self.directory.iterdir())), 2)

    def test_no_history_and_read_only_worker(self):
        disabled = sim.Simulations(None, 0)
        disabled.refresh()
        self.assertEqual(disabled.latest["status"], "disabled")
        observer = sim.Simulations(self.directory, 0)
        observer.refresh()
        self.assertEqual(observer.latest["status"], "empty")
        self.assertFalse(list(self.directory.iterdir()))
        report = sim.run(self.directory, 1)
        observer.refresh()
        self.assertEqual(observer.latest, report)
        with patch.object(sim, "run", side_effect=AssertionError):
            observer.refresh()

    def test_simulated_round_has_no_network_or_live_incident_writes(self):
        with patch("socket.socket", side_effect=AssertionError), patch("subprocess.Popen", side_effect=AssertionError):
            result = sim.run(self.directory, 1)
        self.assertEqual({p.name for p in self.directory.iterdir()}, {sim.CHECKPOINT, "simulation.lock"})
        self.assertEqual(result["fault"]["scored"], 35)
        self.assertEqual(result["threshold"]["excluded"], 5)
        json.dumps(result, allow_nan=False)

    def test_question_uses_only_server_report_and_keeps_read_only_limits(self):
        report = sim.run(self.directory, 1)
        data = replay("traffic", 2000)[0]
        query = "How did the simulations perform?"
        with self.assertRaises(ValueError):
            question_frame(dict(source="live", question=query, simulation=report), data, 2000)
        def ask(text, status=report):
            return answer(data, text, source="live", now=3000, port=1234, simulation=status)
        result = ask(query)
        self.assertEqual(result["intent"], "simulation")
        self.assertEqual(result["time"], report["updated"])
        self.assertFalse(result["stale"])
        self.assertIn("Synthetic", result["title"])
        self.assertIn("No simulation results", ask(query, None)["title"])
        self.assertEqual(ask("Start a simulation")["intent"], "action")
        self.assertEqual(ask("Show the simulation password")["intent"], "private")
