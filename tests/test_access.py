"""Evidence and safety boundaries for fresh subscriber assurance."""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core_agent import access, access_faults, copilot, repair, resilience, trial_history, trial_results, trials
from core_agent.telemetry import TelemetryError

T = 120000


def vector(**changes):
    entries = []
    def entry(name, job, value, **labels):
        metric = dict(__name__=name, instance=access.TARGETS[job], job=job, **labels)
        entries.append(dict(metric=metric, value=[T, str(value)]))
    data = dict(id=15, published=T, auth=2, reject=0, created=1, registrations=1, upf=1)
    data.update(changes)
    for name, (job, key) in access.METRICS.items():
        entry(name, job, data[key], **(dict(scope="n4") if key == "id" else {}))
    for nf in access.BOOTS:
        entry("process_start_time_seconds", nf, 45)
    return entries


class ProbeTests(unittest.TestCase):
    def test_guest_stop_requires_a_known_code_consistent_with_the_last_step(self):
        def event(step, stamp=T, **labels):
            return dict(metric=dict(job="corescope-probe", instance="core:9095",
                                    __name__="corescope_access_seconds", step=step, **labels), value=[T,str(stamp)])
        for code, steps in access.GUEST_FAILURES.items():
            for last in steps:
                end = access.STEPS.index(last)+1 if last else 0
                rows = vector()+[event(k,T-end+i) for i,k in enumerate(access.STEPS[:end])]
                rows.append(event("failed",reason=code))
                data, events, failed = access.parse(rows, "n4", 15, T)
                self.assertEqual((data["failure"], access.last_step(events), failed), (code,last,T))
        rows = vector()+[event("started"),event("request")]
        for extra in ([event("failed", reason="session_reject")], [event("failed", reason="<private>")],
                      [event("challenge", reason="auth_reject")], [event("failed", reason="counters")],
                      [event("failed",T-1)], [event("failed",reason="auth_reject"),event("failed")]):
            with self.assertRaises(ValueError):
                access.parse(rows+extra, "n4", 15, T)
        data, _, failed = access.parse(rows+[event("failed")], "n4", 15, T)
        self.assertEqual(failed, T)
        self.assertNotIn("failure", data)

    def test_one_scrape_for_matching_guest_only(self):
        rows = vector()
        counters, events, failed = access.parse(rows, "n4", 15, T)
        self.assertEqual(counters["auth"], 2)
        self.assertEqual((events, failed), ({}, 0))
        for bad in (rows[:-1], rows+[rows[0]], vector(id=13), vector(published=T-13),
                    vector(published=T+1), vector(auth=-1), vector(upf=1.1), vector(reject=float("nan"))):
            with self.assertRaises(ValueError):
                access.parse(bad, "n4", 15, T)
        with self.assertRaises(ValueError):
            access.parse(rows, "n6", 15, T)
        rows[0]["metric"]["instance"] = "core:9093"
        with self.assertRaises(ValueError):
            access.parse(rows, "n4", 15, T)

    def test_no_foreign_repeated_or_ambiguous_event(self):
        def step(name, stamp=T):
            return dict(metric=dict(job="corescope-probe", instance="core:9095",
                                    __name__="corescope_access_seconds", step=name), value=[T, str(stamp)])
        for extra in ([step("pdu")], [step("started")]*2, [step("unknown")], [step("failed", 0)],
                      [step("started"), step("request", T-10)], [step("started", T+1)]):
            with self.assertRaises(ValueError):
                access.parse(vector()+extra, "n4", 15, T)

    def test_no_restarts_rejects_counter_resets_or_other_ues(self):
        before = access.parse(vector(), "n4", 15, T)[0]
        after = dict(before, auth=4, registrations=2, created=2, upf=2)
        self.assertTrue(access.changed(before, after))
        for key in ("auth", "registrations", "created"):
            self.assertFalse(access.changed(before, dict(after, **{key:before[key]})))
        for edit in (dict(auth=1), dict(id=10), dict(registrations=3), dict(created=3), dict(upf=3),
                     dict(reject=1), *({k:46} for k in access.BOOTS)):
            with self.assertRaises(TelemetryError):
                access.changed(before, dict(after, **edit))

    def test_archived_success_needs_full_proof_and_new_clocks(self):
        events = dict(zip(access.STEPS, range(T+1, T+12)))
        events.update(first=T+10, second=T+20, release=T+30, restored=T+35)
        data = dict(original=T, requested=T+1, events=events, checks=[T+15, T+25], final=T+40)
        row = dict(stage="verified", issued=T-60, updated=T+41, final_probe=T-1, access=data)
        self.assertTrue(access.valid(row))
        for edit in (dict(checks=[T+15]), dict(checks=[T+25]*2), dict(checks=[T+15, T+30]),
                     dict(events=dict(events, challenge=T-1)), dict(events=dict(events, release=T+20)),
                     dict(events=dict(events, extra="secret")), dict(requested=T+5), dict(original=False),
                     dict(final=T+35), dict(final=0), dict(final=T+42), dict(unexpected="text")):
            self.assertFalse(access.valid(dict(row, access=dict(data, **edit))))
        for step in access.STEPS:
            self.assertFalse(access.valid(dict(row, access=dict(data, events={k:v for k,v in events.items() if k!=step}))))

    def test_no_ordinary_guest_or_dashboard_command(self):
        with patch.object(repair.subprocess, "run") as run:
            with self.assertRaises(repair.Refused):
                repair.send(62, "assure", "n4")
            with tempfile.TemporaryDirectory() as directory:
                approval = trials.TrialApproval("n6", Path(directory), assure=True)
                approval.ticket = 62
                with self.assertRaises(repair.Refused):
                    approval.send(62, "assure", "n6")
            run.assert_not_called()
        for request in ("Start N4 fresh UE", "Run service assurance", "Launch fresh UE check"):
            self.assertEqual(copilot.route(request, {}, None)[0], "action")

    def test_series_prepares_assurance_only_when_selected(self):
        guest = resilience.Guest("n6")
        with patch.object(guest, "command") as command, patch.object(guest, "owned"):
            guest.prepare()
            self.assertNotIn("--assure",command.call_args.args[0])
            guest.prepare(assure=True)
            self.assertEqual(command.call_args.args[0], ["./cloud-lab/prepare-trial.sh", "n6", "--assure"])
        with tempfile.TemporaryDirectory() as directory:
            series = resilience.Series(["n6","n4"], Path(directory), assure=True)
            self.assertEqual(resilience.SeriesApproval("n4", series).row["access"], access.empty())

    def test_assure_never_implicitly_authorizes(self):
        for module in (trials, resilience):
            for flags in (["--assure"], ["--assure","--cancel"], ["--assure","--check","n4"]):
                with patch("sys.argv", ["test",*flags]), patch("sys.stderr"), self.assertRaises(SystemExit):
                    module.main()


class DiagnosisTests(unittest.TestCase):
    def stopped(self, code="session_reject", last="registered", start=T):
        steps = access.STEPS[:access.STEPS.index(last)+1] if last else ()
        events = {k:start+50+i for i,k in enumerate(steps)}
        data = dict(access.empty(), original=start+43, requested=start+44, events=events,
                    failure=dict(code=code, at=start+65))
        return dict(trial_results.empty("n4",start), stage="unverified", reason="access", updated=start+70,
                    risk="quiet", minute=start, frozen=start+3, scores=dict(amf=.1,smf=.1,upf=.1,pcf=.1),
                    available=4, injected=start+6, detected=start+13, applied=start+20, committed=start+30,
                    checks=2, temporary=2, proofs=2, http_first=start+34, http_second=start+39,
                    final_probe=start+42, access=data)

    def test_terminal_failure_cannot_be_contradictory_or_contain_untrusted_text(self):
        row = self.stopped()
        self.assertTrue(trial_results.valid(row,"n4"))
        for stage in ("verified", "confirming", "cancelled", "blocked"):
            self.assertFalse(trial_results.valid(dict(row,stage=stage),"n4"))
        for change in (dict(at=T+51), dict(at=T+80), dict(code="<private>"), dict(code="http"),
                       dict(code="dual"), dict(at=True), dict(code=[]), dict(raw="private")):
            data = dict(row["access"],failure=dict(row["access"]["failure"],**change))
            self.assertFalse(trial_results.valid(dict(row,access=data),"n4"))
        self.assertTrue(trial_results.valid(self.stopped("setup",None),"n4"))

    def test_no_diagnosis_for_active_ineligible_or_pre_dispatch_checks(self):
        for stage in ("cancelled","confirming","interrupted","verified","unavailable"):
            self.assertIsNone(access_faults.diagnose(dict(self.stopped(), stage=stage)))
        for reason in ("storage","expired","cancelled"):
            self.assertIsNone(access_faults.diagnose(dict(self.stopped(),reason=reason)))
        self.assertIsNone(access_faults.diagnose(dict(self.stopped(), access=access.empty())))

    def test_old_incomplete_record_and_telemetry_do_not_become_rejections(self):
        row = self.stopped()
        row["access"].pop("failure")
        self.assertTrue(trial_results.valid(row,"n4"))
        self.assertEqual(access_faults.diagnose(row)["basis"],"Missing evidence")
        row["reason"] = "telemetry"
        self.assertEqual(access_faults.diagnose(row)["stage"],"evidence")
        for last in (None,*access.STEPS):
            row=self.stopped("timeout",last)
            self.assertEqual(access_faults.diagnose(row)["basis"],"Missing evidence")

    def test_lesson_counts_the_same_finding_and_not_every_incomplete_trial(self):
        rows=[self.stopped(), self.stopped("auth_reject","challenge",T+120),
              self.stopped("timeout","registered",T+240), self.stopped(start=T+360)]
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            (root/"n4-history.json").write_text(json.dumps(rows[:-1], sort_keys=True))
            (root/"n4.json").write_text(json.dumps(rows[-1]))
            path=trial_history.report(root,T+500)["paths"]["n4"]
            self.assertEqual(path["lesson"]["occurrences"],2)
            self.assertIn("DNN",path["lesson"]["advice"])
            self.assertEqual(path["fresh_attempts"],4)
            self.assertTrue(path["hold"])
            self.assertIn("unknown",path["timeline"][1]["finding"])
            self.assertIn("Authentication Reject",path["timeline"][2]["finding"])

    def test_examples_are_isolated_and_use_the_live_rules(self):
        examples=access_faults.examples()
        self.assertEqual(len(examples),7)
        finding=access_faults.diagnose(self.stopped("dnn_slice"))
        session=next(d for d in examples if d["stage"]=="session")
        self.assertTrue(all(finding[k]==v for k,v in session.items()))
        self.assertTrue(all(s.startswith("https://open5gs.org/") for d in examples for s in d["sources"]))
        self.assertEqual(set(access_faults.NEXT),{None,*access.STEPS})
        self.assertEqual(set(access.GUEST_FAILURES).union(access.CONTROLLER_FAILURES)
                         -set(access_faults.SIGNALS),{"timeout","nas_timeout"})


class GuestLogTests(unittest.TestCase):
    messages = ["Sending Initial Registration", "Authentication Request received",
                "Security Mode Command received", "Initial Registration is successful",
                "PDU Session establishment is successful PSI[1]"]

    def collect(self, messages, *, failure=False):
        script = (repair.ROOT/"cloud-lab/assurance.sh").read_text()
        code = script.split('[ "$(hostname)"', 1)[0].replace("/run/", "./")
        code += '\nmark() { echo "$1"; }\ncollect\n'
        lines = "".join("[nas] [debug] "+msg+"\n" for msg in messages)
        with tempfile.TemporaryDirectory() as folder:
            result = subprocess.run(["sh", "-c", code], cwd=folder, check=True, text=True,
                                    input=lines, capture_output=True, timeout=3)
            if failure:
                self.assertFalse((Path(folder)/"access.pdu").exists())
                return (Path(folder)/"access.invalid").read_text().strip()
            return result.stdout.splitlines(), (Path(folder)/"access.pdu").exists()

    def test_nas_failures_export_only_the_first_expected_label(self):
        for n, line, code in (
            (2, "Authentication Reject received", "auth_reject"),
            (3, "Initial Registration failed [private]", "registration_failed"),
            (4, "PDU Session Establishment Reject received [private]", "session_reject"),
            (4, "SM forwarding failure for message type [private]", "sm_forwarding"),
            (2, "PDU Session Establishment Reject received", "sequence"),
            (3, "Authentication Reject received", "sequence"),
        ):
            with self.subTest(code=code, n=n):
                lines = self.messages[:n] + [line] + self.messages
                self.assertEqual(self.collect(lines, failure=True), code)

    def test_failure_marker_is_a_fixed_metric_and_preserves_the_trial(self):
        script = (repair.ROOT/"cloud-lab/assurance.sh").read_text()
        code = "set -eu\n" + script[script.index("printf 'corescope_access_id"):script.index("until [ -f /run/access.start")]
        code = code.replace("/run/", "./") + "\nreason=http\nfailed\n"
        with tempfile.TemporaryDirectory() as folder:
            subprocess.run(["sh", "-c", code], cwd=folder, check=True, capture_output=True, timeout=3,
                           env={"CHALLENGE":"n6", "LAB_TRIAL":"72"})
            lines = (Path(folder)/"access.prom").read_text().splitlines()
            self.assertEqual(len(lines), 2)
            self.assertEqual(lines[0], 'corescope_access_id{scope="n6"} 72')
            self.assertRegex(lines[1], r'^corescope_access_seconds\{step="failed",reason="http"\} \d+$')

    def test_amf_warning_is_private_and_bound_to_the_registered_ue_wait(self):
        directory = repair.ROOT/"cloud-lab"
        script = (directory/"assurance.sh").read_text()
        collected = (directory/"events.sh").read_text()
        warning = ('WARNING: [private] Ue requested DNN "private" Not Supported OR Not Subscribed '
                   'in the Slice (../src/amf/gmm-handler.c:1370)\n')
        clock = 'date() { echo "$AT"; }\n'
        fragment = script[script.index("printf 'corescope_access_id"):script.index("until [ -f /run/access.start")]
        trap = clock + "set -eu\n" + fragment.replace("/run/", "./")
        trap += '\nAT=70\nif [ "$REGISTERED" = 1 ]; then mark registered; fi\nAT=100\nfailed\n'
        for at, assure, registered, reason, source, expected in (
                (75,1,1,"nas_timeout","amf","dnn_slice"),
                (70,1,1,"nas_timeout","amf","dnn_slice"),
                (69,1,1,"nas_timeout","amf","nas_timeout"),
                (101,1,1,"nas_timeout","amf","nas_timeout"),
                (75,0,1,"nas_timeout","amf","nas_timeout"),
                (75,1,0,"nas_timeout","amf","nas_timeout"),
                (75,1,1,"http","amf","http"),
                (75,1,1,"nas_timeout","smf","nas_timeout")):
            with self.subTest(at=at, source=source, reason=reason), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                (root/"events").mkdir()
                env = dict(CHALLENGE="n4", LAB_TRIAL="62", ASSURE=str(assure), AT=str(at),
                           REGISTERED=str(registered), reason=reason)
                subprocess.run(["sh","-c",clock+collected,"test","events"], input=warning.replace("/amf/",f"/{source}/"),
                               env=env, cwd=root, check=True, capture_output=True, text=True, timeout=3)
                self.assertFalse(list((root/"events").glob("[!.]*")))
                subprocess.run(["sh","-c",trap], cwd=root, env=env, check=True, capture_output=True, timeout=3)
                metrics = (root/"access.prom").read_text()
                self.assertIn(f'reason="{expected}"',metrics)
                self.assertNotIn("private",metrics)

    def test_only_fixed_names_leave_the_guest_fifo(self):
        messages = self.messages[:2]+["Received SQN [private]", self.messages[1]]+self.messages[2:]
        events, passed = self.collect(messages)
        self.assertTrue(passed)
        self.assertEqual(events, list(access.STEPS[1:6]))
        self.assertNotIn("private", json.dumps(events))

    def test_rejects_ambiguous_or_missing_authentication(self):
        for bad in (self.messages[1:], self.messages[:1]+self.messages[2:], self.messages[:2]+self.messages[3:],
                    self.messages[:2]+["Authentication Reject received"]+self.messages[2:],
                    self.messages[:4]+["PDU Session establishment is successful PSI[2]"]):
            self.assertFalse(self.collect(bad)[1])
