"""Recovery series, history integrity, and separation from ordinary monitoring."""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from core_agent import copilot, dashboard, resilience, trial_history as history, trial_results, trials
from core_agent.repair import Refused
from core_agent.validation import save


T = 120000


def result(scope="n6", start=T, duration=50, stage="verified"):
    row = trial_results.empty(scope, start)
    row.update(stage=stage, minute=start//60*60, frozen=start+3, injected=start+10, detected=start+16,
               available=3, risk="partial", scores=dict(amf=.1, smf=.1, upf=.1, pcf=.1),
               applied=start+22, checks=2, updated=start+10+duration)
    if stage == "verified":
        row.update(temporary=2, proofs=2, committed=start+30, http_first=start+35,
                   http_second=start+39, final_probe=start+43)
    else:
        row["reason"] = "ack" if stage == "unconfirmed" else "verification"
    return row


class Local(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.archive = self.folder / "n6-history.json"
        self.current = self.folder / "n6.json"
        self.progress = self.folder / "series.json"

    def path(self, scope="n6", now=T+6000):
        return history.report(self.folder, now)["paths"][scope]


class OutcomeTests(Local):
    def test_denominator_includes_rollbacks_and_uncertain_commits(self):
        save(self.archive, [result(), result(start=T+120, stage="rolled_back"),
                            result(start=T+240, stage="unconfirmed"), result(start=T+360, duration=61)])
        save(self.current, result(start=T+480, duration=49))
        path = self.path()
        self.assertEqual((path["verified"], path["injected"], path["streak"]), (3, 5, 2))
        self.assertEqual(path["counts"], {"unconfirmed": 1, "rolled_back": 1, "verified": 3})
        self.assertEqual((path["median_seconds"], path["slowest_seconds"]), (50, 61))
        self.assertFalse(path["hold"])
        self.assertEqual(path["lesson"]["stage"], "unconfirmed")
        self.assertIn("serial", path["lesson"]["advice"])
        self.assertEqual([r["seconds"] for r in path["timeline"]], [49, 61, None, None, 50])
        self.assertEqual(self.path("n4")["attempts"], 0)

    def test_partial_baseline_and_withdrawal_do_not_inflate_injections(self):
        save(self.archive, [result(stage="unconfirmed"), result(start=T+120, stage="unconfirmed")])
        save(self.current, dict(trial_results.empty("n6", T+300), stage="cancelled", reason="cancelled"))
        path = self.path()
        self.assertEqual((path["injected"], path["excluded"], path["verified"]), (2, 1, 0))
        self.assertIsNone(path["median_seconds"])
        self.assertIsNone(path["slowest_seconds"])
        self.assertTrue(path["hold"])
        self.assertFalse(path["timeline"][0]["injected"])
        self.assertIn("authorization", path["lesson"]["advice"])

    def test_no_credit_for_active_or_abandoned_attempt(self):
        save(self.archive, [result(stage="unconfirmed")])
        save(self.current, result(start=T+120, stage="verifying"))
        self.assertEqual(self.path(now=T+185)["attempts"], 1)
        path = self.path(now=T+230)
        self.assertEqual(path["counts"], {"unconfirmed": 1, "interrupted": 1})
        self.assertTrue(path["hold"])
        self.assertEqual(path["streak"], 0)

    def test_recurrence_and_follow_up_require_real_verification(self):
        save(self.archive, [result(stage="unconfirmed"), result(start=T+120, stage="unconfirmed")])
        self.assertEqual(self.path()["lesson"]["occurrences"], 2)
        self.assertTrue(self.path()["hold"])
        save(self.current, result(start=T+240))
        self.assertFalse(self.path()["hold"])
        self.assertEqual(self.path()["streak"], 1)
        self.assertEqual(self.path()["lesson"]["occurrences"], 2)

    def test_rotation_is_idempotent_and_preserves_a_failure(self):
        save(self.current, result(stage="unconfirmed"))
        with patch.object(trials.time, "time", return_value=T+120), \
                patch.object(trials.autonomy.Approval, "run"):
            for _ in range(2):
                trials.TrialApproval("n6", self.folder).run()
                self.assertEqual(self.path()["injected"], 1)
        save(self.current, result(start=T+120, duration=51))
        self.assertEqual(self.path()["counts"], {"unconfirmed": 1, "verified": 1})

    def test_rolling_window_limits_rows_and_counts(self):
        save(self.archive, [result(start=T+120*i) for i in range(history.LIMIT)])
        save(self.current, result(start=T+120*history.LIMIT, duration=51))
        path = self.path()
        self.assertEqual(len(path["timeline"]), history.LIMIT)
        self.assertEqual(path["streak"], history.LIMIT)
        self.assertEqual(path["timeline"][-1]["at"], T+180)

    def test_history_cannot_turn_damaged_evidence_into_a_success(self):
        for invalid in ([result("n4")], [result(), result()], [dict(result(), temporary=True)],
                        [dict(result(), final_probe=0)], [dict(result(), reason="<img>")],
                        [result(start=T+7000)], [result(stage="armed")], [dict(result(), stage="unconfirmed", injected=T+35)],
                        [result()]*33, [None], {"scope": "n6"}, "<script>"):
            with self.subTest(invalid=str(invalid)[:50]):
                save(self.archive, invalid)
                self.assertEqual(self.path(), {"unavailable": True, "hold": True})
                self.assertNotIn("<", json.dumps(history.report(self.folder, T+6000)))
        self.archive.write_bytes(b" "*(4096*history.LIMIT+1))
        self.assertTrue(self.path()["unavailable"])

    def test_no_overwrite_or_command_on_corruption_or_active_controller(self):
        for raw in ("{", json.dumps(dict(trial_results.empty("n6", T), stage="observing"))):
            self.current.write_text(raw)
            with patch.object(trials.time, "time", return_value=T+10), patch.object(trials, "baseline") as baseline:
                with self.assertRaises(Refused):
                    trials.TrialApproval("n6", self.folder).run()
                baseline.assert_not_called()
            self.assertEqual(self.current.read_text(), raw)

    def test_series_needs_ordered_outcomes_from_its_own_window(self):
        row = dict(id=1, plan=["n6", "n4"], started=T, updated=T+300, step=2, stage="complete", verified=2)
        save(self.progress, row)
        def state():
            return history.report(self.folder, T+600)["series"]["stage"]
        self.assertEqual(state(), "unavailable")
        save(self.current, result())
        self.assertEqual(state(), "unavailable")
        for at in (T-120, T+30, T+250, T+360):
            save(self.folder / "n4.json", result("n4", at))
            self.assertEqual(state(), "unavailable")
        save(self.folder / "n4.json", result("n4", T+120))
        self.assertEqual(state(), "complete")
        save(self.progress, dict(row, plan=["n4", "n6"]))
        self.assertEqual(state(), "unavailable")
        save(self.progress, dict(row, plan=["n6", "n6"]))
        self.assertEqual(state(), "unavailable")

    def test_series_record_is_bounded_redacted_and_expires(self):
        with patch.object(resilience.time, "time", return_value=T):
            series = resilience.Series(["n6", "n4"], self.folder)
            series.publish("baseline")
        self.assertNotIn("id", history.report(self.folder, T)["series"])
        self.assertEqual(history.report(self.folder, T+50)["series"]["stage"], "interrupted")
        row = json.loads(self.progress.read_text())
        for change in (dict(stage="<script>"), dict(plan=["n6", "main"]), dict(step=True), dict(verified=3),
                       dict(id="x"), dict(updated=T+1), dict(stage="complete"), dict(unsafe="x")):
            save(self.progress, dict(row, **change))
            self.assertEqual(history.report(self.folder, T)["series"], {"stage": "unavailable"})


class SeriesTests(Local):
    def setUp(self):
        super().setUp()
        self.now = T
        self.guests = []
        self.approvals = []
        self.log = []
        for ctx in (patch("builtins.print"), patch.object(resilience, "Guest", side_effect=self.guest),
                    patch.object(resilience.time, "time", side_effect=lambda: self.now),
                    patch.object(trials, "preflight", side_effect=self.wait)):
            ctx.start()
            self.addCleanup(ctx.stop)

    def guest(self, scope):
        guest = Mock()
        guest.prepare.side_effect = lambda *, assure: self.log.append(("prepare", scope))
        guest.cleanup.side_effect = lambda: self.log.append(("cleanup", scope))
        self.guests.append(guest)
        return guest

    def wait(self, scope, seconds, *, progress):
        self.assertEqual(seconds, 900)
        self.now += 420
        progress()
        self.log.append(("ready", scope))

    def complete(self, approval):
        self.approvals.append(approval)
        approval.check()
        scope = approval.scope
        self.log.append(("run", scope))
        approval.row = result(scope=scope, start=self.now)
        approval.stage = "verified"
        self.now += 60
        save(self.folder / f"{scope}.json", approval.row)

    def status(self):
        return history.report(self.folder, self.now)["series"]

    def test_fresh_guest_and_new_local_grant_only_after_full_baseline(self):
        with patch.object(trials.autonomy.Approval, "run", autospec=True, side_effect=self.complete):
            plan = ["n6", "n4", "n6"]
            resilience.Series(plan, self.folder).run()
        self.assertEqual(self.log, [(e, s) for s in plan for e in ("prepare", "ready", "run", "cleanup")])
        self.assertEqual([a.issued for a in self.approvals], [T+420, T+900, T+1380])
        self.assertEqual([a.expires-a.issued for a in self.approvals], [150]*3)
        self.assertEqual(len(set(a.id for a in self.approvals)), 3)
        self.assertEqual(len(set(self.guests)), 3)
        self.assertEqual(self.status()["stage"], "complete")
        self.assertEqual(self.status()["verified"], 3)

    def test_reject_unbounded_or_ordinary_scope(self):
        for plan in ([], ["n6"], ["n4"]*5, ["n4", "main"], ["n4", "n6;exit"]):
            with self.assertRaises(Refused):
                resilience.Series(plan, self.folder)
        self.assertFalse(self.guests)

    def test_existing_failure_blocks_entire_plan_but_only_affected_path(self):
        save(self.current, result(start=T-120, stage="unconfirmed"))
        with self.assertRaises(Refused):
            resilience.Series(["n4", "n6"], self.folder).run()
        self.assertFalse(self.guests)
        resilience.Series(["n4", "n4"], self.folder).ready("n4")

    def test_corrupt_archive_prevents_setup(self):
        self.archive.write_text("{")
        with self.assertRaises(Refused):
            resilience.Series(["n6", "n4"], self.folder).run()
        self.assertFalse(self.guests)

    def test_series_stops_after_inconclusive_repair_without_cleanup_or_retry(self):
        def fail(approval):
            save(self.current, result(start=self.now-60, stage="unconfirmed"))
            raise Refused("Guest did not confirm")
        with patch.object(trials.autonomy.Approval, "run", autospec=True, side_effect=fail):
            with self.assertRaises(Refused):
                resilience.Series(["n6", "n6"], self.folder).run()
        self.assertEqual(self.status()["stage"], "stopped")
        self.assertEqual(self.status()["verified"], 0)
        self.assertEqual(len(self.guests), 1)
        self.guests[0].cleanup.assert_not_called()
        self.assertTrue(self.path()["hold"])

    def test_saved_success_must_match_the_current_approval(self):
        def swapped(approval):
            self.complete(approval)
            save(self.current, result(start=T-120))
        with patch.object(trials.autonomy.Approval, "run", autospec=True, side_effect=swapped):
            with self.assertRaises(Refused):
                resilience.Series(["n6", "n4"], self.folder).run()
        self.assertEqual(len(self.guests), 1)
        self.guests[0].cleanup.assert_not_called()
        self.assertEqual(self.status()["verified"], 0)

    def test_cleanup_failure_prevents_provisioning_next_guest(self):
        def changed(approval):
            self.complete(approval)
            self.guests[0].cleanup.side_effect = Refused("Ownership changed")
        with patch.object(trials.autonomy.Approval, "run", autospec=True, side_effect=changed):
            with self.assertRaises(Refused):
                resilience.Series(["n6", "n4"], self.folder).run()
        self.assertEqual(len(self.guests), 1)
        self.assertEqual(self.status()["verified"], 1)
        self.assertEqual(self.status()["stage"], "stopped")

    def test_withdraw_during_readiness_does_not_arm_next_guest(self):
        def cancel(*args, progress):
            progress()
            resilience.cancel(self.folder)
            progress()
        with patch.object(trials, "preflight", side_effect=cancel), patch.object(resilience, "SeriesApproval") as grant:
            with self.assertRaises(Refused):
                resilience.Series(["n6", "n4"], self.folder).run()
            grant.assert_not_called()
        self.assertEqual(self.status()["stage"], "cancelled")
        self.assertEqual(len(self.guests), 1)
        self.guests[0].cleanup.assert_not_called()

    def test_withdraw_reaches_existing_policy_checks_only_for_that_plan(self):
        first = resilience.Series(["n4", "n6"], self.folder)
        first.publish("testing")
        approval = resilience.SeriesApproval("n4", first)
        approval.check()
        resilience.cancel(self.folder)
        with self.assertRaises(Refused):
            approval.check()
        self.assertEqual(approval.stop, "cancelled")
        resilience.Series(["n4", "n6"], self.folder).check()

    def test_expiry_or_clock_jump_cannot_extend_authority(self):
        series = resilience.Series(["n6", "n4"], self.folder)
        for self.now in (T-1, T+2400):
            with self.assertRaises(Refused):
                series.check()
        self.now = T+20
        with patch.object(resilience.time, "monotonic", return_value=series.deadline):
            with self.assertRaises(Refused):
                series.check()

    def test_same_foreground_authorization_cannot_be_reused(self):
        series = resilience.Series(["n6", "n4"], self.folder)
        with patch.object(trials.autonomy.Approval, "run", autospec=True, side_effect=self.complete):
            series.run()
            with self.assertRaises(Refused):
                series.run()
        self.assertEqual(len(self.approvals), 2)
        self.assertEqual(len(self.guests), 2)

    def test_saved_plan_is_read_only_and_cannot_be_resumed(self):
        series = resilience.Series(["n6", "n4"], self.folder)
        series.publish("baseline")
        with patch.object(trials, "DIRECTORY", self.folder), patch("sys.argv", ["resilience"]):
            self.assertEqual(resilience.main(), 0)
        self.assertFalse(self.guests)
        self.now += 90
        with self.assertRaises(Refused):
            resilience.cancel(self.folder)

    def test_cli_refuses_ambiguous_or_overlong_grants(self):
        for flags in (["--r", "n6", "n4"], ["--run", "n4"], ["--run", "n4", "n4", "--cancel"],
                      ["--run", "n6", "ordinary"], ["--run"]+["n6"]*5):
            with patch("sys.argv", ["resilience", *flags]), patch("sys.stderr"), self.assertRaises(SystemExit):
                resilience.main()
        self.assertFalse(self.guests)


class ProjectTests(unittest.TestCase):
    def test_resources_require_the_same_owner_before_down(self):
        guest = resilience.Guest("n4")
        for replies in ([guest.owner+"\n"]*3, [("other\n"+guest.owner+"\n"*2)],
                        [(guest.owner+"\n")*3, (guest.owner+"\n")*2, "foreign\nforeign\n"]):
            with patch.object(guest, "docker", side_effect=replies) as docker:
                with self.assertRaises(Refused):
                    guest.cleanup()
                self.assertTrue(all(c.args[0]=="inspect" for c in docker.call_args_list))

    def test_no_user_target_or_foreign_project_cleanup(self):
        with patch.dict(os.environ, DOCKER_HOST="tcp://remote", COMPOSE_PROJECT_NAME="ordinary", LAB_N6_DRILL="1"):
            guest = resilience.Guest("n6")
        self.assertNotIn("DOCKER_HOST", guest.env)
        self.assertNotIn("COMPOSE_PROJECT_NAME", guest.env)
        self.assertNotIn("LAB_N6_DRILL", guest.env)
        self.assertEqual(guest.env["LAB_PROM_PORT"], "19096")
        self.assertNotEqual(guest.owner, resilience.Guest("n6").owner)
        with self.assertRaises(Refused):
            resilience.Guest("production")
        with patch.object(resilience.subprocess, "run") as run:
            run.side_effect = [subprocess.CompletedProcess([], 0, stdout=(guest.owner+"\n")*n)
                               for n in (3, 2, 2, 0)]
            guest.cleanup()
            for call in run.call_args_list:
                self.assertEqual(call.args[0][:2], ["docker", "--host=unix:///var/run/docker.sock"])
                self.assertGreater(call.kwargs["timeout"], 0)
            self.assertEqual(run.call_args.args[0][2:5], ["compose", "-p", "corescope-trial-n6"])
            self.assertEqual(run.call_args.args[0][-2:], ["down", "--volumes"])


class ReadOnlyTests(Local):
    def test_copilot_only_uses_live_local_data_and_scope(self):
        save(self.archive, [result(stage="unconfirmed")])
        save(self.current, result(start=T+120))
        frame = dashboard.replay("abrupt", T)[0]
        frame.update(resilience=history.report(self.folder, T+180), time=T+180)
        q = "Review N6 recovery reliability"
        for source, now in (("demo", T+180), ("live", T+211)):
            self.assertFalse(copilot.answer(frame, q, source=source, now=now)["facts"])
        reply = copilot.answer(frame, q, source="live", now=T+180)
        facts = json.dumps(reply["facts"])
        self.assertIn("1 of 2 confirmed injections verified", facts)
        self.assertIn("Median 50 s", facts)
        self.assertIn("serial delivery", facts)
        self.assertNotIn("N4", facts)
        self.assertEqual(reply["focus"]["topic"], "reachability")

    def test_api_cannot_accept_results_or_commands_from_a_question(self):
        for q in ("Start recovery series", "Cancel the trial series", "Launch resilience tests"):
            self.assertEqual(copilot.route(q, {}, None)[0], "action")
        with self.assertRaises(ValueError):
            dashboard.question_frame(dict(source="live", question="Trial history", resilience={}), {}, T)
