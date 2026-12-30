"""Prospective warning scores, chronological calibration and dashboard isolation."""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from core_agent import calibration as cal, drills, risk, simulation, validation
from core_agent.copilot import answer
from core_agent.dashboard import Live, question_frame, replay
from core_agent.maintenance import Maintenance
from core_agent.memory import Checkpoint
from core_agent.monitor import Monitor
from core_agent.telemetry import Snapshot, Trial
from core_agent.validation_demo import advisory


START = 100_800
QUIET, WEAK, STRONG = (advisory(n) for n in (.25, 1.2, 1.8))


def sample(now, **changes):
    values = drills.snapshot("smf", 0, 10, False).values | changes
    return Snapshot(values, dict.fromkeys(values, now))


def report(now, snapshot, plan=QUIET):
    frame = Monitor(cloud_lab=True).observe(snapshot)
    if frame["status"] == "clear":
        frame["prevention"] = dict(risk=dict(plan, end=now // 60 * 60))
    return frame


def tick(state, offset=0, plan=QUIET, snapshot=None):
    now = START + offset
    snapshot = snapshot or sample(now)
    validation.observe(state, report(now, snapshot, plan), snapshot, now)


def batch(count=cal.BATCH):
    state = cal.new_state()
    for i in range(count):
        now = START + i * 1200
        cal.issue(state, now, (STRONG, QUIET, WEAK, QUIET)[i % 4])
        fault = i % 4 == 0
        state["last"] = now + (420 if fault else cal.SPAN)
        cal.finish(state, state["last"], "association" if fault else "clear")
    return state


class Gates(unittest.TestCase):
    def test_votes_must_retain_two_signals_and_freshness_in_original_windows(self):
        self.assertEqual(QUIET["votes"], [])
        self.assertNotIn("setup", WEAK["votes"])
        self.assertIn("setup", STRONG["votes"])
        self.assertNotIn("pfcp", STRONG["votes"])
        p = ["pfcp", "registration", "setup"]
        earlier = [dict(id=k, reading=n) for k, n in risk.RAISED.items()]
        later = [dict(id=k, reading=5) for k in risk.RAISED]
        self.assertEqual(set(risk.votes(earlier, later, p, p)), set(risk.PROFILES))
        earlier[0]["reading"] = 1
        votes = risk.votes(earlier, later, p, ["pfcp"])
        self.assertEqual(set(votes), {"default", "registration", "setup", "three"})
        self.assertIn("pfcp", risk.votes(earlier, later, p, ["setup"]))
        self.assertEqual(risk.votes(earlier, later, p, []), [])

    def test_selection_never_rescores_its_own_training_or_check_windows(self):
        state = batch(47)
        self.assertEqual(cal.selection(state)["reason"], "collecting")
        result = cal.summary(batch())
        self.assertEqual(result["selection"]["policy"], "setup")
        for half in ("train", "check"):
            self.assertEqual(result["selection"][half], dict(saved=6, lost=0))
        self.assertEqual(result["stricter_cases"], 0)
        self.assertEqual(result["baseline"], result["shadow"])
        later = cal.summary(batch(60))
        self.assertEqual(later["stricter_cases"], 12)
        self.assertEqual(later["baseline"]["fp"] - later["shadow"]["fp"], 3)
        self.assertEqual(later["shadow"]["recall"], 1)
        self.assertEqual(later["shadow"]["lead"], 420)

    def test_holdout_can_veto_but_cannot_choose_another_rule(self):
        rows = batch()["rows"]
        rows[26]["outcome"] = "session"
        rejected = cal.calibrate(rows)
        self.assertEqual((rejected["reason"], rejected["policy"]), ("rejected", "default"))
        self.assertEqual(rejected["check"]["lost"], 1)
        rows[24:] = [dict(r, outcome="clear") for r in rows[24:]]
        self.assertEqual(cal.calibrate(rows)["reason"], "insufficient")
        self.assertIsNone(cal.calibrate(rows)["check"])
        rows[:24] = [dict(r, outcome="session") for r in rows[:24]]
        self.assertIsNone(cal.calibrate(rows)["candidate"])
        rows = [dict(r, votes=[]) for r in batch()["rows"]]
        self.assertEqual(cal.calibrate(rows)["reason"], "no_gain")
        for invalid in (rows[:-1], rows[:-1] + [dict(rows[-1], outcome="gap")]):
            with self.assertRaises(ValueError):
                cal.calibrate(invalid)

    def test_lost_baseline_hit_reverts_only_future_shadow_decisions(self):
        state = batch()
        now = state["last"] + 1
        cal.issue(state, now, WEAK)
        cal.finish(state, now + 5, "reachability")
        self.assertEqual(cal.selection(state)["reason"], "reverted")
        cal.issue(state, now + 60, WEAK)
        self.assertEqual(state["pending"]["policy"], "default")
        self.assertEqual(state["rows"][-1]["policy"], "setup")
        self.assertEqual(cal.summary(state)["shadow"]["fn"], 1)
        self.assertEqual(cal.summary(state)["baseline"]["fn"], 0)

    def test_rolling_limit_keeps_last_full_batch_and_current_partial_batch(self):
        state = batch(cal.KEEP + 47)
        self.assertTrue(validation.valid(state))
        result = cal.summary(state)
        self.assertEqual(result["scored"], cal.KEEP)
        self.assertEqual(result["completed"], cal.KEEP + 47)
        self.assertEqual(result["selection"]["policy"], "setup")
        self.assertEqual(result["progress"], 47)
        self.assertEqual(len(result["recent"]), 12)

    def test_benchmark_preserves_combined_votes_and_excludes_incomplete_cases(self):
        result = simulation.benchmark(2)
        scores = result["calibration"]
        for k in ("tp", "fp", "fn", "tn", "recall", "precision"):
            self.assertEqual(scores["baseline"][k], result["combined"][k])
        self.assertEqual(scores["baseline"]["lead"], result["combined"]["lead"] * 60)
        self.assertEqual(sum(scores["baseline"][k] for k in ("tp", "fp", "fn", "tn")), 70)


class Observations(unittest.TestCase):
    def test_clear_requires_all_sources_to_cover_deadline_once(self):
        for plan in (QUIET, WEAK):
            state = cal.new_state()
            for i in range(0, cal.SPAN, 15):
                tick(state, i, plan)
            final = sample(START + cal.SPAN)
            final.stamps["smf_peers"] -= 1
            tick(state, cal.SPAN, plan, final)
            self.assertEqual(state["completed"], 0)
            tick(state, cal.SPAN + 5, plan)
            tick(state, cal.SPAN + 5, plan)
            tick(state, cal.SPAN - 5, plan)
            result = cal.summary(state)
            self.assertEqual(result["completed"], 1)
            self.assertEqual(result["baseline"]["fp" if plan["votes"] else "tn"], 1)
            self.assertIsNone(result["baseline"]["recall"])
            self.assertIsNone(result["baseline"]["lead"])

    def test_wait_for_lagging_source_then_start_next_observation_in_same_minute(self):
        state = cal.new_state()
        for i in range(5, cal.SPAN + 1, 5):
            tick(state, i)
        final = sample(START + cal.SPAN + 5)
        final.stamps["upf_peers"] -= 1
        tick(state, cal.SPAN + 5, snapshot=final)
        self.assertEqual(state["completed"], 0)
        tick(state, cal.SPAN + 10)
        self.assertEqual(state["pending"]["start"], state["rows"][-1]["closed"])
        tick(state, cal.SPAN + 15, snapshot=sample(START + cal.SPAN + 15, smf_peers=0))
        self.assertEqual([r["outcome"] for r in state["rows"]], ["clear", "association"])
        self.assertEqual(cal.summary(state)["baseline"]["fn"], 1)
        self.assertTrue(validation.valid(state))

    def test_warning_supersedes_quiet_and_repetitions_do_not_move_decision(self):
        state = cal.new_state()
        for i in range(0, 126, 15):
            tick(state, i, QUIET if i < 60 else WEAK if i < 120 else STRONG)
        self.assertEqual(state["pending"]["start"], START + 60)
        self.assertEqual(state["pending"]["votes"], WEAK["votes"])
        tick(state, 130, snapshot=sample(START + 130, smf_peers=0, n6_success=0))
        tick(state, 135, snapshot=sample(START + 135, smf_peers=0))
        result = cal.summary(state)
        self.assertEqual(result["completed"], 1)
        self.assertEqual(result["recent"][0]["outcome"], "association")
        self.assertEqual(result["baseline"]["lead"], 70)
        self.assertEqual(result["excluded"], 0)

    def test_unwarned_service_faults_count_as_misses(self):
        for name, changes in (("registration", dict(registered=0)), ("authentication", dict(rejects_5m=1)),
                              ("session", dict(sessions=0)), ("traffic", dict(n3_in_pps=0)),
                              ("association", dict(upf_peers=0)), ("reachability", dict(n6_success=0))):
            with self.subTest(name=name):
                state = cal.new_state()
                tick(state)
                tick(state, 5, snapshot=sample(START+5, **changes))
                summary = cal.summary(state)
                self.assertEqual(summary["recent"][0]["outcome"], name)
                self.assertEqual(summary["baseline"]["fn"], 1)
                self.assertEqual(summary["baseline"]["recall"], 0)
                self.assertIsNone(summary["baseline"]["precision"])

    def test_uncertain_boundary_is_neither_a_hit_nor_a_false_alarm(self):
        for delay, measured, result in ((5, .9, "uncertain"), (900, 900, "session"), (901, 899, "uncertain")):
            state = cal.new_state()
            for i in range(0, min(delay, cal.SPAN), 15):
                tick(state, i, STRONG)
            snap = sample(START+delay, sessions=0)
            snap.stamps["sessions"] = START + measured
            tick(state, delay, snapshot=snap)
            self.assertEqual(cal.summary(state)["recent"][0]["outcome"], result)
            self.assertEqual(state["completed"], int(result == "session"))

    def test_missing_evidence_and_controlled_tests_are_excluded(self):
        fresh = sample(START + 10)
        stale = sample(START + 10)
        stale.stamps["sessions"] -= 16
        trial = Trial(1, "pending", START, START+1)
        for reason, snap in (("gap", Snapshot({}, {})), ("gap", stale),
                             ("exercise", Snapshot(fresh.values, fresh.stamps, trial=trial)),
                             ("exercise", Snapshot(fresh.values, fresh.stamps, {"test_start": START+1})),
                             ("scrape", sample(START+10, smf=0, n6_success=0))):
            with self.subTest(reason=reason):
                state = cal.new_state()
                tick(state, plan=STRONG)
                tick(state, 10, snapshot=snap)
                summary = cal.summary(state)
                self.assertEqual(summary["recent"][0]["outcome"], reason)
                self.assertEqual((summary["scored"], summary["excluded"]), (0, 1))
                self.assertIsNone(summary["pending"])

    def test_drill_cannot_start_a_new_window_while_active_or_in_the_signal_history(self):
        for start, end in (("n4_isolated", "n4_restored"), ("echo_disabled", "echo_enabled"),
                           ("test_start", "test_complete"), ("test_start", "test_failed")):
            snap = sample(START)
            snap.log_times[start] = START - 600
            state = cal.new_state()
            tick(state, snapshot=snap)
            self.assertIsNone(state["pending"])
            snap.log_times[end] = START - 360
            tick(state, 5, snapshot=snap)
            self.assertIsNone(state["pending"])
            snap.log_times[end] -= 1
            tick(state, 10, snapshot=snap)
            self.assertIsNotNone(state["pending"])

    def test_no_quiet_control_if_signals_disappear_at_end_of_warning(self):
        state = cal.new_state()
        for i in range(0, cal.SPAN, 15):
            tick(state, i, WEAK)
        tick(state, cal.SPAN, dict(QUIET, signals=QUIET["signals"][1:]))
        self.assertEqual(cal.summary(state)["baseline"]["fp"], 1)
        self.assertIsNone(state["pending"])

    def test_idle_timing_permits_control_but_incomplete_final_forecast_cannot_close_it(self):
        state = cal.new_state()
        plan = deepcopy(QUIET)
        plan["signals"][2].update(available=False, idle=True)
        for i in range(0, cal.SPAN, 15):
            tick(state, i, plan)
        self.assertIsNotNone(state["pending"])
        plan["signals"][2].pop("idle")
        tick(state, cal.SPAN, plan)
        self.assertEqual(state["skipped"][-1]["outcome"], "gap")
        self.assertEqual(state["completed"], 0)
        tick(state, cal.SPAN+5, dict(plan, state="learning"))
        self.assertIsNone(state["pending"])


class PersistenceAndUI(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.url = "http://example.invalid"
        self.checkpoint = Checkpoint(self.directory, self.url, Monitor(cloud_lab=True))
        self.path = validation.filename(self.checkpoint)

    def update(self, observer, delay, plan=QUIET):
        now = START + delay
        snap = sample(now)
        return observer.update(report(now, snap, plan), snap, now)

    def test_short_restart_resumes_and_long_interruption_excludes(self):
        self.update(validation.Validator(self.checkpoint), 0, WEAK)
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        resumed = self.update(validation.Validator(self.checkpoint), 10)
        self.assertEqual(resumed["pending"]["start"], START)
        self.assertEqual(resumed["pending"]["votes"], WEAK["votes"])
        expired = self.update(validation.Validator(self.checkpoint), 10 + validation.MAX_GAP + 1)
        self.assertEqual(expired["recent"][0]["outcome"], "gap")
        self.assertEqual(expired["excluded"], 1)
        self.assertTrue(validation.valid(validation.read(self.path)))
        for url, minimum in ((self.url, 2), ("http://different.invalid", 1)):
            other = Checkpoint(self.directory, url, Monitor(minimum, cloud_lab=True))
            self.assertFalse(validation.filename(other).exists())
        self.assertFalse(self.checkpoint.path.exists())

    def test_corrupt_storage_remains_untouched_and_cannot_supply_display_text(self):
        self.update(validation.Validator(self.checkpoint), 0, WEAK)
        state = validation.read(self.path)
        for patch_row in ({"signals": ["<b>bad</b>"]}, {"policy": []}, {"policy": "setup"},
                          {"closed": True}, {"votes": ["pfcp"]}, {"start": START+1}):
            stored = json.dumps(dict(state, pending=state["pending"] | patch_row))
            self.path.write_text(stored)
            result = self.update(validation.Validator(self.checkpoint), 5)
            self.assertEqual(result["storage"], "unavailable")
            self.assertEqual(result["pending"]["votes"], [])
            self.assertEqual(self.path.read_text(), stored)
        self.path.write_text(" " * (validation.MAX_SIZE + 1))
        self.assertEqual(validation.Validator(self.checkpoint).storage, "unavailable")

    def test_failed_write_leaves_prior_checkpoint_and_next_poll_retries(self):
        validator = validation.Validator(self.checkpoint)
        self.update(validator, 0)
        with patch("core_agent.validation.os.replace", side_effect=OSError):
            self.assertEqual(self.update(validator, 5)["storage"], "write_failed")
        self.assertEqual(validation.read(self.path)["last"], START)
        self.assertEqual(list(self.directory.iterdir()), [self.path])
        self.assertEqual(self.update(validator, 10)["storage"], "local")
        self.assertEqual(validation.read(self.path)["last"], START+10)

    def test_cli_reads_local_state_without_modifying_it(self):
        self.update(validation.Validator(self.checkpoint), 0)
        original = self.path.stat().st_mtime_ns
        argv = ["validation", "--prometheus", self.url, "--history-dir", str(self.directory), "--json"]
        with patch("sys.argv", argv), redirect_stdout(io.StringIO()) as out:
            validation.main()
        result = json.loads(out.getvalue())
        self.assertTrue(result["stale"])
        self.assertEqual(result["pending"]["start"], START)
        self.assertEqual(self.path.stat().st_mtime_ns, original)

    def test_dashboard_only_collects_on_cloud_poll_and_readers_cannot_inject(self):
        live = Live(self.url, Monitor(cloud_lab=True), 5)
        generic = Live(self.url, Monitor(), 5)
        with patch("core_agent.dashboard.poll", return_value=sample(START)), \
                patch("core_agent.dashboard.time.time", return_value=START), \
                patch("core_agent.repair.send") as send:
            live.history.maintenance = Maintenance(self.url)
            with patch.object(live.history.maintenance, "observe", return_value={"risk": dict(WEAK, end=START)}):
                live.refresh()
            generic.refresh()
            self.assertNotIn("validation", generic.latest)
            result = live.latest["validation"]
            self.assertEqual(result["storage"], "memory")
            self.assertEqual(result["pending"]["start"], START)
            old = deepcopy(live.validation.state)
            request = dict(source="live", question="How many false alarms?")
            with self.assertRaises(ValueError):
                question_frame(request | {"validation": {}}, live.latest, START)
            for delay in (1, 2, 3, 31):
                frame, query, _ = question_frame(request, live.latest, START+delay)
                reply = answer(frame, query, source="live", now=START+delay)
                self.assertEqual(reply["intent"], "validation")
                self.assertEqual(bool(reply["facts"]), delay <= 30)
                if delay <= 30:
                    self.assertIn("Recall is unknown", " ".join(reply["lines"]))
            for query, intent in (("Approve calibration", "action"), ("imsi and false alarms", "private")):
                self.assertEqual(answer(frame, query, source="live", now=START)["intent"], intent)
            self.assertEqual(live.validation.state, old)
            self.assertFalse(live.latest["active"])
            self.assertIsNone(live.latest["repair"])
            send.assert_not_called()

    def test_scripted_replay_runs_real_monitor_separately(self):
        frames = replay("calibration", START)
        results = [f["validation"] for f in frames]
        self.assertEqual([r["selection"]["reason"] for r in results],
                         ["collecting", "accepted", "accepted", "reverted"])
        self.assertEqual([r["stricter_cases"] for r in results], [0, 0, 12, 13])
        self.assertTrue(all(r["storage"] == "demo" for r in results))
        self.assertTrue(all(f["repair"] is None and f["policy"] is None for f in frames))
        self.assertEqual(results[-1]["shadow"]["fn"], 1)
        request = dict(source="demo", question="Explain calibration", scenario="calibration", step=3, start=START)
        frame, query, _ = question_frame(request, None, START)
        self.assertEqual(frame, frames[-1])
        response = answer(frame, query, source="demo", now=START)
        self.assertIn("missed", " ".join(response["lines"]))
        self.assertEqual(response["title"], "Calibration replay")
        with patch("sys.argv", ["validation", "--demo"]), patch("time.time", return_value=START), \
                redirect_stdout(io.StringIO()) as out:
            validation.main()
        self.assertEqual(json.loads(out.getvalue()), results)
        self.assertFalse(list(self.directory.iterdir()))
