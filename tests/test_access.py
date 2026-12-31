"""Evidence and safety boundaries for fresh subscriber assurance."""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core_agent import access, copilot, repair, resilience, trials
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


class GuestLogTests(unittest.TestCase):
    messages = ["Sending Initial Registration", "Authentication Request received",
                "Security Mode Command received", "Initial Registration is successful",
                "PDU Session establishment is successful PSI[1]"]

    def collect(self, messages):
        script = (repair.ROOT/"cloud-lab/assurance.sh").read_text()
        code = script.split('[ "$(hostname)"', 1)[0].replace("/run/", "./")
        code += '\nmark() { echo "$1"; }\ncollect\n'
        lines = "".join("[nas] [debug] "+msg+"\n" for msg in messages)
        with tempfile.TemporaryDirectory() as folder:
            result = subprocess.run(["sh", "-c", code], cwd=folder, check=True, text=True,
                                    input=lines, capture_output=True, timeout=3)
            return result.stdout.splitlines(), (Path(folder)/"access.pdu").exists()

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
