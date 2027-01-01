"""Isolated lab validation is never an approval for the ordinary cloud lab."""

import json
import os
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from core_agent import access, access_faults, autonomy, trial_history, copilot, dashboard, repair, trial_results as results, trials
from core_agent.monitor import Monitor
from core_agent.telemetry import Snapshot, TelemetryError, Trial


T = 120000
PLAN = dict(risk="partial", minute=T, scores=dict(amf=.1, smf=.2, upf=.3, pcf=.4), available=3)


def sample(offset, stage=None, scope="n6", ticket=62, **changes):
    now = T+offset
    ok = stage != "pending"
    v = dict(amf=1, smf=1, upf=1, pcf=1, registered=1, sessions=1, policies=1, rejects_5m=0,
             smf_peers=int(ok or scope == "n6"), upf_peers=int(ok or scope == "n6"),
             n3_in_pps=.5, n3_out_pps=.3, n6_success=int(ok or scope == "n4"),
             n3_rx_total=100+offset, n3_tx_total=100+offset if ok or scope == "n4" else 110)
    times = dict(pfcp_up=T-500, upf_pfcp_up=T-490)
    trial = None
    if stage:
        changed = dict(pending=15, verifying=36, committed=50, rolled_back=48)
        trial = Trial(ticket, stage, T+changed[stage], now-1, scope)
        if scope == "n4":
            times.update(n4_isolated=T+15, pfcp_down=T+20, upf_pfcp_down=T+21)
            if ok:
                times.update(n4_restored=T+36, pfcp_up=T+37, upf_pfcp_up=T+38)
        else:
            times.update(echo_disabled=T+15, probe_lost=T+18)
    v.update(changes)
    return Snapshot(v, dict.fromkeys(v, now), times, trial)


def http(**changes):
    return dict(dict(id=62, baseline_seconds=T-440, first_seconds=0, second_seconds=0, failed=0,
                     published=T+68), **changes)


def verified(scope):
    return dict(results.empty(scope, T), **PLAN, stage="verified", updated=T+70, frozen=T+10,
                injected=T+15, detected=T+25, applied=T+30, committed=T+50,
                checks=2, temporary=2, proofs=2, http_first=T+53, http_second=T+61, final_probe=T+69)


class TrialInputs(unittest.TestCase):
    def vector(self, scope="n6", **changes):
        rows = []
        for name, v in http(**changes).items():
            key = "corescope_events_published_seconds" if name=="published" else "corescope_challenge_"+name
            rows.append(dict(metric=dict(__name__=key, instance="core:9095", scope=scope), value=[T, str(v)]))
        return rows

    def test_unique_guest_and_fresh_publication(self):
        parse = trials.parse_witness
        rows = self.vector()
        self.assertEqual(parse(rows, "n6", T+70), http())
        for bad in (rows[:-1], rows+[rows[0]], self.vector(scope="n4"), self.vector(id=0),
                    self.vector(failed=2), self.vector(first_seconds=T+69),
                    self.vector(published=T+40), self.vector(published=T+71), self.vector(id=3.5)):
            with self.assertRaises(ValueError):
                parse(bad, "n6", T+70)

    @patch("core_agent.repair.subprocess.run")
    def test_begin_only_uses_trial_project(self, run):
        with self.assertRaises(repair.Refused):
            repair.send(62, "begin", "n6")
        with self.assertRaises(repair.Refused):
            repair.send(62, "begin", "main", challenge=True)
        run.assert_not_called()
        for scope in trials.URLS:
            repair.send(62, "begin", scope, challenge=True)
            args = run.call_args.args[0]
            self.assertEqual(args[3:5], ["-p", "corescope-trial-"+scope])
            self.assertEqual(args[-3:], ["/tmp/"+scope+".in", "begin", "62"])
            self.assertIn("65534:65534", args)
            self.assertIn("--host=unix:///var/run/docker.sock", args)

    def test_emulated_serial_write_is_one_complete_line_for_long_tickets(self):
        with tempfile.TemporaryDirectory() as folder:
            fifo = Path(folder)/"command"
            os.mkfifo(fifo)
            lines = []
            def receive():
                with fifo.open() as stream:
                    lines.extend(stream.readlines())
            for action in ("begin", "apply", "commit", "rollback"):
                with patch("core_agent.repair.subprocess.run") as run:
                    repair.send(2**48-1, action, "n4", challenge=True)
                args = run.call_args.args[0]
                cmd = args[args.index("timeout"):]
                cmd[cmd.index("/tmp/n4.in")] = str(fifo)
                worker = threading.Thread(target=receive, daemon=True)
                worker.start()
                subprocess.run(cmd, check=True, timeout=4)
                worker.join(2)
                self.assertFalse(worker.is_alive())
            self.assertEqual(lines, [f"{a} {2**48-1}\n" for a in ("begin", "apply", "commit", "rollback")])

    def test_guest_reader_keeps_split_decisions_across_watchdog_ticks(self):
        # Exercise only the blocking serial reader with a pipe and private files.
        # No guest networking, signal changes or Docker commands are involved.
        script = (Path(__file__).resolve().parents[1]/"cloud-lab/repair.sh").read_text()
        reader = script.split("    (\n        n=1", 1)[1].split("    ) &", 1)[0]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            code = "set -eu\nexec 3<&0\nn=1" + reader.replace("/run/", "./")
            with subprocess.Popen(["sh", "-c", code], cwd=folder, stdin=subprocess.PIPE) as guest:
                try:
                    guest.stdin.write(b"apply 281474")
                    guest.stdin.flush()
                    time.sleep(1.1)
                    self.assertFalse((root/"decision.1").exists())
                    guest.stdin.write(b"976710655\ncommit 281474976710655\nrollback 62\nreject 62\n")
                    guest.stdin.close()
                    self.assertEqual(guest.wait(timeout=4), 0)
                finally:
                    if guest.poll() is None:
                        guest.terminate()
            self.assertEqual([(root/f"decision.{i}").read_text().strip() for i in range(1, 5)],
                             ["apply 281474976710655", "commit 281474976710655", "rollback 62", "reject 62"])
            self.assertFalse((root/"decision.next").exists())

    def test_wait_never_arms_a_trial(self):
        with patch.object(repair, "check_configuration"), \
                patch("core_agent.trials.baseline", side_effect=[TelemetryError(), (http(), sample(0))]), \
                patch("core_agent.trials.forecast", return_value=PLAN), patch("core_agent.trials.time.sleep"), \
                patch("core_agent.repair.send") as send:
            self.assertEqual(trials.preflight("n6", 60), PLAN)
            send.assert_not_called()

    def test_misconfigured_original_ue_stops_preflight_even_without_registration(self):
        with patch.object(trials, "baseline", side_effect=TelemetryError()), \
                patch.object(repair, "check_configuration", side_effect=repair.ConfigurationBlocked()) as guard, \
                patch.object(trials.time, "sleep") as sleep, self.assertRaises(repair.ConfigurationBlocked):
            trials.preflight("n6", 600)
        guard.assert_called_once_with("n6", starting=True)
        sleep.assert_not_called()

    def test_wait_cannot_be_combined_with_an_approval(self):
        for flags in (["--run", "n4", "--wait", "90"], ["--check", "n4", "--wait", "901"],
                      ["--run", "n6", "--check", "n6"]):
            with patch("sys.argv", ["trials", *flags]), patch("sys.stderr"), self.assertRaises(SystemExit):
                trials.main()

    @patch("core_agent.trials.poll")
    @patch("core_agent.trials.witness")
    def test_baseline_rejects_reuse_wrong_guest_and_incomplete_workload(self, witness, poll):
        with patch("core_agent.trials.time.time", return_value=T+5):
            for item, proof in ((sample(5, "pending"), http()), (sample(5, policies=0), http()),
                                (sample(-10), http()), (sample(5), http(first_seconds=T+1)),
                                (sample(5), http(failed=1)), (sample(5), http(id=12))):
                poll.return_value, witness.return_value = item, proof
                with self.assertRaises(repair.Refused):
                    trials.baseline("n6", 62)

    @patch("core_agent.trials.ranges.read", return_value=[{}]*7)
    def test_no_forecast_without_complete_minutes(self, read):
        with self.assertRaises(repair.Refused):
            trials.forecast("n4", T-600)


class TrialLifecycle(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.clock = Mock()
        self.clock.time.return_value = T
        self.clock.monotonic.return_value = 0
        self.clock.sleep.side_effect = lambda _: None
        self.dispatch = Mock()
        self.config_check = Mock()
        for item in [patch.object(repair, "check_configuration", self.config_check),
                     patch.object(autonomy, "time", self.clock), patch.object(trials, "time", self.clock),
                     patch.object(repair, "time", self.clock), patch.object(repair, "send", self.dispatch),
                     patch.object(repair, "poll", self.poll), patch.object(trials, "poll", self.poll),
                     patch.object(trials, "forecast", return_value=PLAN),
                     patch.object(trials, "witness", self.witness), patch("builtins.print"),
                     patch.object(autonomy, "evidence_matches", return_value=True)]:
            item.start()
            self.addCleanup(item.stop)

    def poll(self, url, *, cloud_lab):
        self.assertEqual(url, trials.URLS[self.scope])
        self.assertTrue(cloud_lab)
        s = next(self.samples)
        if isinstance(s, Exception):
            raise s
        self.clock.time.return_value = max(self.clock.time.return_value, max(s.stamps.values())+.5)
        return s

    def witness(self, scope):
        self.assertEqual(scope, self.scope)
        if self.controller.proofs == 2:
            return self.proof
        return http()

    def exercise(self, scope="n6", *, proof=None, fault=None, final=None, assure=False, extra=()):
        self.scope = scope
        self.proof = proof or http(first_seconds=T+53, second_seconds=T+61)
        self.controller = trials.TrialApproval(scope, self.folder, assure=assure)
        first = sample(25, "pending", scope)
        self.samples = iter([sample(0), sample(5), sample(10), sample(13),
                             first, fault or sample(30, "pending", scope), sample(31, "pending", scope),
                             sample(40, "verifying", scope), sample(45, "verifying", scope),
                             sample(52, "committed", scope), sample(58, "committed", scope),
                             sample(64, "committed", scope), final or sample(70, "committed", scope), *extra])
        self.controller.run()

    def assurance(self, scope="n6", *, event_changes=None, counters=None, dual=None, final=None, fail=False,
                  stop=None):
        baseline = dict(id=62, auth=1, reject=0, registrations=1, created=1, upf=1,
                        **dict.fromkeys(access.BOOTS, 100))
        events = dict(zip(access.STEPS, (T+i for i in (71, 72, 73, 74, 75, 76, 77, 79, 85, 100, 103))))
        events.update(event_changes or {})
        ticks = iter([83, 91, 108])
        def read(url, path, ticket):
            self.assertEqual((url, path, ticket), (trials.URLS[scope], scope, 62))
            now = next(ticks)
            self.clock.time.return_value = T+now
            data = dict(baseline, auth=2, registrations=2, created=2, upf=2 if now < 100 else 1, published=T+now)
            data.update(counters or {})
            if stop:
                last, code = stop
                data.update(failure=code)
                return data, {k:v for k,v in events.items() if v <= events[last]}, T+now
            if now == 108:
                self.clock.monotonic.return_value = 125
            return data, {k: v for k, v in events.items() if v <= T+now}, T+now if fail else 0
        kwargs = dict(registered=2, sessions=2, policies=2)
        kwargs.update(dual or {})
        extra = [sample(i, "committed", scope, **kwargs) for i in (83, 91)]
        extra.append(sample(108, "committed", scope, **(final or {})))
        with patch.object(access, "baseline", return_value=baseline), patch.object(access, "read", read):
            self.exercise(scope, assure=True, extra=extra)

    def test_new_subscriber_checks_follow_original_service_verification(self):
        for scope in ("n4", "n6"):
            with self.subTest(scope=scope), tempfile.TemporaryDirectory() as work:
                self.folder = Path(work)
                self.clock.time.return_value = T
                self.clock.monotonic.return_value = 0
                self.dispatch.reset_mock()
                self.assurance(scope)
                self.assertEqual([c.args[1] for c in self.dispatch.call_args_list], ["begin", "apply", "commit", "assure"])
                row = results.read(self.folder, T+110)[scope]
                self.assertEqual(row["stage"], "verified")
                proof = row["access"]
                self.assertEqual((proof["original"], proof["checks"], proof["final"]), (T+70, [T+82, T+90], T+107))
                audit = [json.loads(line)["event"] for line in (self.folder/"repairs.jsonl").read_text().splitlines()]
                self.assertEqual(audit[-5:], ["http_verified", "access_requested", "access_dual",
                                              "access_dual", "access_restored"])
                report = trial_history.report(self.folder, T+110)["paths"][scope]
                self.assertEqual((report["fresh_verified"], report["fresh_attempts"]), (1, 1))
                self.assertEqual(report["median_seconds"], 55)
                self.assertEqual(report["timeline"][0]["assurance_seconds"], 93)
                frame = dashboard.replay("abrupt", T)[0]
                frame.update(time=T+110, trials={scope:row})
                answer = copilot.answer(frame, "Review "+scope+" fresh UE", source="live", now=T+110)
                self.assertIn("Authentication challenge", json.dumps(answer["facts"]))
                self.assertNotIn("access_requested", json.dumps(answer))

    def test_bad_configuration_prevents_injection_or_subsequent_repair(self):
        for previous, actions in (([], []), ([None], ["begin"])):
            with self.subTest(actions=actions), tempfile.TemporaryDirectory() as work:
                self.folder = Path(work)
                self.clock.time.return_value = T
                self.dispatch.reset_mock()
                self.config_check.reset_mock()
                self.config_check.side_effect = [*previous, repair.ConfigurationBlocked()]
                with patch.object(access, "baseline"), self.assertRaises(repair.ConfigurationBlocked):
                    self.exercise(assure=True)
                self.assertEqual([c.args[1] for c in self.dispatch.call_args_list], actions)
                for check in self.config_check.call_args_list:
                    self.assertEqual(check.args, ("n6", 62))
                    self.assertEqual(check.kwargs, dict(directory=self.folder.parent, assure=True))
                row = results.read(self.folder, T+40)["n6"]
                self.assertEqual((row["stage"], row["reason"]), ("blocked", "configuration"))
                self.assertEqual(list(self.folder.glob("claimed-*")), [])

    def test_never_dispatch_without_guest_capability(self):
        with patch.object(access, "baseline", side_effect=TelemetryError("not prepared")), self.assertRaises(TelemetryError):
            self.exercise(assure=True)
        self.dispatch.assert_not_called()

    def test_guest_failure_is_localized_without_another_command_or_false_recovery(self):
        for scope, last, code, stage in (
            ("n4", "challenge", "auth_reject", "authentication"),
            ("n6", "security", "registration_failed", "registration"),
            ("n4", "registered", "session_reject", "session"),
            ("n6", "registered", "dnn_slice", "session"),
            ("n6", "registered", "sm_forwarding", "session"),
            ("n6", "pdu", "tunnel", "tunnel"),
            ("n4", "first", "http", "http"),
            ("n6", "challenge", "nas_timeout", "authentication"),
        ):
            with self.subTest(code=code), tempfile.TemporaryDirectory() as work:
                self.folder = Path(work)
                self.clock.time.return_value = T
                self.clock.monotonic.return_value = 0
                self.dispatch.reset_mock()
                with self.assertRaises(repair.Refused):
                    self.assurance(scope, stop=(last,code))
                self.assertEqual([c.args[1] for c in self.dispatch.call_args_list], ["begin","apply","commit","assure"])
                rows = results.read(self.folder, T+110)
                row = rows[scope]
                self.assertEqual((row["stage"],row["reason"]), ("unverified","access"))
                self.assertEqual(row["access"]["failure"], dict(code=code, at=T+83))
                diagnosis = access_faults.present(rows)[scope]["diagnosis"]
                self.assertEqual((diagnosis["last"], diagnosis["stage"]), (last, stage))
                self.assertNotIn("diagnosis", row)
                self.assertTrue(trial_history.report(self.folder, T+110)["paths"][scope]["hold"])
                frame = dashboard.replay("abrupt",T)[0]
                frame.update(time=T+110, trials=rows)
                question = "What was the cause of the " + scope + " fresh UE failure?"
                answer = copilot.answer(frame,question,source="live",now=T+111)
                for field in ("detail","advice","verify"):
                    self.assertIn(diagnosis[field], [v["value"] for v in answer["facts"]])
                self.assertEqual([ref["url"] for ref in answer["references"]], list(diagnosis["sources"]))
                self.assertFalse(copilot.answer(frame,question,source="live",now=T+150)["facts"])

    def test_conflicting_counters_and_incomplete_observations_are_not_ue_rejections(self):
        for case, code in ((dict(counters={"reject":1}),"reject_count"),
                           (dict(counters={"open5gs-smf":12}),"counters"),
                           (dict(event_changes={"started":T+50}),"inconsistent"),
                           (dict(dual={"policies":1}),"dual"),
                           (dict(final={"n6_success":0}),"service"),
                           (dict(final={"registered":2}),"timeout")):
            with self.subTest(code=code), tempfile.TemporaryDirectory() as work:
                self.folder = Path(work)
                self.clock.time.return_value = T
                self.clock.monotonic.return_value = 0
                with self.assertRaises(repair.Refused):
                    self.assurance(**case)
                row = results.read(self.folder, T+112)["n6"]
                finding = access_faults.diagnose(row)
                self.assertEqual(finding["code"], code)
                self.assertNotEqual(finding["basis"], "Guest observation")

    def test_no_fresh_ue_on_original_http_failure(self):
        with patch.object(access, "baseline", return_value={}), self.assertRaises(repair.Refused):
            self.exercise(assure=True, proof=http(failed=1))
        self.assertEqual([c.args[1] for c in self.dispatch.call_args_list], ["begin", "apply", "commit"])

    def test_no_credit_for_incomplete_fresh_ue_or_failed_release(self):
        for case in (dict(fail=True), dict(event_changes={"started":T+50}),
                     dict(counters={"auth":1}), dict(counters={"reject":1}), dict(counters={"open5gs-smf":101}),
                     dict(dual={"registered":1}), dict(dual={"sessions":1}), dict(dual={"policies":1}),
                     dict(final={"registered":2}), dict(final={"n6_success":0}), dict(final={"n3_tx_total":191})):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as work:
                self.folder = Path(work)
                self.clock.time.return_value = T
                self.clock.monotonic.return_value = 0
                self.dispatch.reset_mock()
                with self.assertRaises((repair.Refused, TelemetryError)):
                    self.assurance(**case)
                row = results.read(self.folder, T+112)["n6"]
                self.assertEqual(row["stage"], "unverified")
                self.assertEqual(self.dispatch.call_args.args[1], "assure")
                self.assertTrue(trial_history.report(self.folder, T+112)["paths"]["n6"]["hold"])


    def test_full_cycle_is_written_separately_and_forecasts_stay_fixed(self):
        for scope in ("n4", "n6"):
            with self.subTest(scope=scope), tempfile.TemporaryDirectory() as work:
                self.folder = Path(work)
                self.clock.time.return_value = T
                self.dispatch.reset_mock()
                self.exercise(scope)
                row = results.read(self.folder, T+70)[scope]
                self.assertEqual(row["stage"], "verified")
                self.assertTrue(row["frozen"] < row["injected"] < row["detected"])
                self.assertEqual(row["scores"], PLAN["scores"])
                self.assertEqual([r.args[1] for r in self.dispatch.call_args_list], ["begin", "apply", "commit"])
                self.assertTrue(all(r.kwargs["challenge"] for r in self.dispatch.call_args_list))
                self.assertEqual([row[k] for k in results.COUNTS], [2, 2, 2])
                self.assertEqual(row["observed"], [])
                audit = (self.folder/"repairs.jsonl").read_text().splitlines()
                self.assertEqual(json.loads(audit[0])["event"], "frozen")
                self.assertEqual(json.loads(audit[-1])["event"], "http_verified")

    def test_wrong_trial_id_cannot_receive_a_repair(self):
        with self.assertRaises(repair.Refused):
            self.exercise(fault=sample(30, "pending", ticket=64))
        self.assertEqual(self.dispatch.call_count, 1)
        self.assertEqual(results.read(self.folder, T+70)["n6"]["stage"], "blocked")

    def test_fault_telemetry_loss_blocks_action(self):
        with self.assertRaises(TelemetryError):
            self.exercise(fault=TelemetryError())
        self.assertEqual(self.dispatch.call_count, 1)
        self.assertEqual(results.read(self.folder, T+70)["n6"]["reason"], "telemetry")

    def test_no_begin_if_authorization_withdrawn_after_freeze(self):
        def withdraw(*_):
            (self.folder/f"cancel-{self.controller.id}").touch()
            return PLAN
        with patch.object(trials, "forecast", side_effect=withdraw), self.assertRaises(repair.Refused):
            self.exercise()
        self.dispatch.assert_not_called()
        self.assertEqual(results.read(self.folder,T+70)["n6"]["stage"], "cancelled")

    def test_tentative_failure_requests_rollback_only_in_the_isolated_channel(self):
        def result(url, ticket, scope, expected, journal):
            self.assertEqual(expected, "rolled_back")
            self.assertEqual(url, trials.URLS["n6"])
            self.assertEqual(journal, self.controller.audit)
        with patch.object(repair, "verify", side_effect=repair.Refused("unhealthy")), \
                patch.object(repair, "await_stage", side_effect=result), self.assertRaises(repair.Refused):
            self.exercise()
        self.assertEqual([r.args[1] for r in self.dispatch.call_args_list], ["begin", "apply", "rollback"])
        self.assertTrue(all(r.kwargs["challenge"] for r in self.dispatch.call_args_list))
        self.assertEqual(results.read(self.folder,T+70)["n6"]["stage"], "rolled_back")

    def test_repeated_counters_after_commit_cannot_prove_recovery(self):
        # Force the independent verification deadline after one incomplete check.
        def pause(seconds):
            if getattr(self, "controller", None) and self.controller.proofs == 2:
                self.clock.monotonic.return_value += 25
        self.clock.sleep.side_effect = pause
        with self.assertRaises(repair.Refused):
            self.exercise(final=sample(70, "committed", n3_tx_total=164))
        self.assertEqual(results.read(self.folder, T+70)["n6"]["stage"], "unverified")

    def test_commit_cannot_compensate_for_bad_http_evidence(self):
        for changes in [dict(id=42), dict(failed=1), dict(first_seconds=T+50),
                        dict(second_seconds=T+64), dict(first_seconds=T+60, second_seconds=T+60)]:
            with self.subTest(changes=changes), tempfile.TemporaryDirectory() as work:
                self.folder = Path(work)
                self.clock.time.return_value = T
                with self.assertRaises(repair.Refused):
                    self.exercise(proof=http(**changes))
                row = results.read(self.folder,T+70)["n6"]
                self.assertEqual(row["stage"], "unverified")
                self.assertEqual(row["proofs"], 2)
                self.assertEqual(row["reason"], "http")
                self.assertEqual(self.dispatch.call_args.args[1], "commit")

    def test_service_must_still_pass_after_application_probe(self):
        with self.assertRaises(repair.Refused):
            self.exercise(final=sample(70, "committed", n6_success=0))
        self.assertEqual(results.read(self.folder, T+70)["n6"]["stage"], "unverified")

    @patch("core_agent.trials.baseline", side_effect=repair.Refused("preflight"))
    def test_failed_preflight_never_injects(self, baseline):
        with self.assertRaises(repair.Refused):
            self.exercise()
        self.dispatch.assert_not_called()


class ReportTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.directory = self.root/"trials"
        self.directory.mkdir()
        self.path = self.directory/"n4.json"

    def test_no_false_success_from_corrupt_or_inconsistent_records(self):
        row = verified("n4")
        for change in [dict(committed=T+58), dict(scope="n6"), dict(proofs=True), dict(http_second=T+53),
                       dict(temporary=1), dict(stage="<b>"), dict(observed=["<img>"]), dict(reason="http"),
                       dict(scores=dict(row["scores"], amf=float("nan"))), dict(frozen=T+18), dict(unknown=True)]:
            self.path.write_text(json.dumps(dict(row, **change)))
            self.assertEqual(results.read(self.directory, T+70), {"n4": dict(scope="n4",stage="unavailable")})
        for raw in ("{", " "*5000):
            self.path.write_text(raw)
            self.assertEqual(results.read(self.directory,T+70)["n4"]["stage"], "unavailable")

    def test_old_active_status_cannot_imply_a_running_controller(self):
        row = dict(results.empty("n4",T), stage="applying")
        self.path.write_text(json.dumps(row))
        self.assertEqual(results.read(self.directory,T+10)["n4"]["stage"], "applying")
        self.assertEqual(results.read(self.directory,T+31)["n4"]["stage"], "interrupted")

    def test_only_valid_earlier_outcomes_are_visible(self):
        self.path.write_text(json.dumps(verified("n4")))
        prev = self.directory/"n4-previous.json"
        for status, stamp in [("verified", T+80), ("<tag>", T-10), ("observing", T-10)]:
            prev.write_text(json.dumps(dict(stage=status, issued=T-60, updated=stamp)))
            self.assertNotIn("previous", results.read(self.directory,T+70)["n4"])
        prev.write_text(json.dumps(dict(stage="unconfirmed", issued=T-60, updated=T-10)))
        self.assertEqual(results.read(self.directory,T+70)["n4"]["previous"]["stage"],"unconfirmed")

    def test_trial_report_is_local_only_and_client_cannot_replace_evidence(self):
        self.path.write_text(json.dumps(verified("n4")))
        with patch("core_agent.dashboard.poll",return_value=sample(70)), patch("core_agent.dashboard.time.time",return_value=T+70):
            for url, folder, enabled in (("http://127.0.0.1:9090", self.root, True),
                                         ("http://127.0.0.1:9090", None, False),
                                         ("http://remote", self.root, False)):
                live = dashboard.Live(url, Monitor(cloud_lab=True), 5, folder)
                live.refresh()
                self.assertEqual("trials" in live.latest, enabled)
                if enabled:
                    self.assertEqual(live.latest["trials"]["n4"]["stage"], "verified")
        with self.assertRaises(ValueError):
            dashboard.question_frame(dict(question="Review N4 trial", source="live", trials={}), {}, T+70)

    def test_read_only_copilot_refuses_actions_and_uses_saved_proofs(self):
        frame = dashboard.replay("abrupt",T)[0]
        frame["trials"] = {"n4":verified("n4")}
        frame["time"] = T+70
        for question in ("Run N4 trial", "Inject a fault in the N6 trial", "Start recovery trials"):
            self.assertEqual(copilot.route(question, {}, None)[0], "action")
        for source, age in [("live",31),("demo",0)]:
            reply = copilot.answer(frame, "Review N4 trial",source=source,now=T+70+age)
            self.assertFalse(reply["facts"])
        response = copilot.answer(frame,"Review N4 trial",source="live",now=T+70)
        self.assertEqual(response["facts"][0]["value"],"verified")
        self.assertIn("HTTP",response["facts"][-1]["value"])
        self.assertEqual(response["focus"]["topic"],"association")
        self.assertFalse(copilot.answer(frame,"Review N6 trial",source="live",now=T+70)["facts"])
