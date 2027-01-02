"""Configuration proposals must stay independent from both authorizations and live recovery."""

import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import Mock, patch

from core_agent import configuration, copilot, dashboard, drift, rehearsal, remediation, repair
from core_agent.drift_demo import START, reading
from core_agent.monitor import Monitor
from core_agent.telemetry import TelemetryError
from core_agent.validation import save


def evidence(plan, end=START+100):
    def row(at):
        sample = reading(at-1)
        return dict(at=at, published=at-1, values=sample.values, stamps=sample.stamps)

    negative = dict(registered=end-65, warning=end-62, no_session=end-60)
    target = dict(registered=end-40, pdu=end-39, upf=end-39, http=[end-35, end-28])
    return dict(plan=plan["id"], started=end-70, boot=end-50,
                negative=negative if plan["mode"] == "pair" else None, target=target,
                checked=end-20, samples=[row(end-12), row(end-6)], finished=end)


class Plans(unittest.TestCase):
    def setUp(self):
        self.base = dict(model=configuration.example_model(), checks=[5, 10])

    def proposal(self, current, at=20):
        return remediation.plan(self.base, dict(at=at, model=current))

    def test_compound_correction_and_unchanged_inputs(self):
        model = remediation.example("combined")
        original = deepcopy(model)
        plan = self.proposal(model)
        self.assertEqual([row["field"] for row in plan["edits"]], ["gnb.tac", "ue.dnn"])
        self.assertEqual(plan["scope"], "Cell")
        self.assertEqual(plan["matched"], 3)
        self.assertEqual(model, original)
        self.assertEqual(self.base["model"], configuration.example_model())

    def test_preserve_compatible_advertisement_and_refuse_partial_guest_match(self):
        model = remediation.example("dnn")
        model["smf"].append("enterprise")
        plan = self.proposal(model)
        self.assertEqual([row["field"] for row in plan["edits"]], ["ue.dnn"])
        self.assertIsNone(plan["mode"])
        self.assertEqual(remediation.demo("compatible")["state"], "compatible")
        self.assertEqual(self.proposal(configuration.example_model())["state"], "clear")

    def test_impact_and_access(self):
        self.assertEqual(remediation.demo("dnn")["scope"], "UE")
        self.assertEqual(remediation.demo("core")["scope"], "Core")
        for field, value in (("status", "barred"), ("identity", False), ("allowed", [])):
            model = remediation.example("dnn")
            model["profiles"][0][field] = value
            result = self.proposal(model)
            self.assertEqual(result["edits"], [])
            self.assertEqual(result["state"], "manual")

    def test_ambiguous_equal_size_options_and_over_budget(self):
        base = self.base["model"]
        base["profiles"][0]["allowed"].append(["1", "other"])
        base["smf"].append("other")
        base["upf"].append("other")
        model = deepcopy(base)
        model["profiles"][0]["dnn"] = "other"
        model["smf"] = ["internet"]
        self.assertIn("equally", self.proposal(model)["message"])
        model = remediation.example("combined")
        model["gnb"]["slices"] = ["2"]
        model["upf"] = ["enterprise"]
        self.assertEqual(self.proposal(model)["state"], "manual")

    def test_invalid_baseline_or_profile_cannot_plan(self):
        model = remediation.example("dnn")
        self.base["model"] = model
        with self.assertRaises(ValueError):
            self.proposal(model)
        self.base["model"] = configuration.example_model()
        model["profiles"][0]["dnn"] = "<script>"
        with self.assertRaises(ValueError):
            self.proposal(model)

    def test_fingerprint_covers_entire_transition_reference_and_source(self):
        model = remediation.example("dnn")
        key = self.proposal(model)["id"]
        self.assertNotEqual(key, remediation.demo("dnn")["id"])
        self.assertNotEqual(key, self.proposal(model, 50)["id"])
        self.base["checks"] = [7, 12]
        self.assertNotEqual(key, self.proposal(model)["id"])
        self.base["checks"] = [5, 10]
        model["gnb"]["slices"].append("1")
        self.assertEqual(key, self.proposal(model)["id"])
        model["gnb"]["slices"].append("2")
        self.assertNotEqual(key, self.proposal(model)["id"])


class Verification(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.plan = remediation.demo("dnn")
        self.record = evidence(self.plan)
        self.path = remediation.path(self.directory, "dnn")

    def read(self, now=START+100):
        return remediation.read(self.plan, self.directory, now, "dnn")

    def test_stale_future_corrupt_or_replayed_files(self):
        self.assertEqual(self.read()["state"], "pending")
        save(self.path, self.record)
        self.assertEqual(self.read()["packets"], [6, 6])
        for now in (START+99, START+1001):
            self.assertEqual(self.read(now)["state"], "unverified")
        self.path.write_text("x"*16385)
        self.assertEqual(self.read()["state"], "unverified")
        for bad in (dict(state="passed"), dict(self.record, plan="different"),
                    dict(self.record, negative=None), dict(self.record, verdict="passed"),
                    dict(self.record, checked=False), dict(self.record, samples=[])):
            save(self.path, bad)
            self.assertEqual(self.read()["state"], "unverified")

    def test_all_evidence_must_advance_without_gaps_or_stalls(self):
        for mutation in (
            lambda a, b: b["values"].update(n3_tx_total=a["values"]["n3_tx_total"]),
            lambda a, b: b["stamps"].update(policies=a["stamps"]["policies"]),
            lambda a, b: b.update(published=a["published"]),
            lambda a, b: b["values"].update(rejects_5m=1),
            lambda a, b: b["values"].update(n6_success=0),
            lambda a, b: b["values"].update(sessions=2),
            lambda a, b: b["values"].update(registered=True),
            lambda a, b: b["values"].update(n3_in_pps=float("nan")),
            lambda a, b: b["values"].update(smf_peers=0),
            lambda a, b: a["stamps"].update(upf=START+30),
        ):
            record = deepcopy(self.record)
            mutation(*record["samples"])
            self.path.write_text(json.dumps(record))
            self.assertEqual(self.read()["state"], "unverified")

    def test_wrong_order_and_duplicate_http_cannot_verify(self):
        self.record["negative"]["warning"] = START+90
        save(self.path, self.record)
        self.assertEqual(self.read()["state"], "unverified")
        self.record = evidence(self.plan)
        self.record["target"]["http"][1] = self.record["target"]["http"][0]
        save(self.path, self.record)
        self.assertEqual(self.read()["state"], "unverified")

    def test_unrelated_or_multiple_probe_instances(self):
        row = dict(metric=dict(trial="123", instance="core:9095"), value=[0, "123"])
        for rows in ([], [row, row], [dict(row, metric=dict(trial="123", instance="other"))]):
            with patch.object(rehearsal, "vector", return_value=rows), self.assertRaises(TelemetryError):
                rehearsal.marker("warning")

    def test_both_zero_counts_required_after_amf_warning(self):
        def observation(port, stamp):
            return [dict(metric=dict(instance=f"core:{port}"), value=[100, str(stamp)])]

        upf, ue = observation(9093, 96), observation(9095, 98)
        with patch.object(rehearsal.time, "time", return_value=100):
            with patch.object(rehearsal, "vector", side_effect=[upf, ue]):
                self.assertEqual(rehearsal.no_session(95), 96)
            for rows in ([upf, []], [upf, ue+ue], [ue, upf], [observation(9093, 95), ue]):
                with patch.object(rehearsal, "vector", side_effect=rows), self.assertRaises(TelemetryError):
                    rehearsal.no_session(95)

    def test_boot_requires_warning_registration_and_independent_zero_counts(self):
        sample = reading(START+25)
        del sample.values["sessions"]
        sample.log_times.update(registered=START+15)
        with patch.object(rehearsal.time, "sleep"), patch.object(rehearsal.time, "time", return_value=START+26), \
                patch.object(rehearsal, "marker", return_value=(23, START+20)), \
                patch.object(rehearsal, "poll", return_value=sample), \
                patch.object(rehearsal, "no_session", return_value=START+24) as confirm:
            ticket, negative = rehearsal.wait_for_boot("dnn", START)
            self.assertEqual((ticket, negative["no_session"]), (23, START+24))
            confirm.assert_called_once_with(START+20)
            sample.log_times["upf_session"] = START+23
            with self.assertRaises(repair.Refused):
                rehearsal.wait_for_boot("dnn", START)

    def test_target_only_requires_service_but_cannot_claim_reproduction(self):
        proposal = remediation.demo("tac")
        self.assertEqual(proposal["mode"], "target")
        record = evidence(proposal)
        summary = remediation.verify(proposal, record, START+100)
        self.assertIsNone(summary["warning"])
        record["negative"] = self.record["negative"]
        with self.assertRaises(ValueError):
            remediation.verify(proposal, record, START+100)

    def test_partial_model_or_unexpected_extra_profile(self):
        guest = Mock()
        model = configuration.example_model()
        for result in (dict(error="guest"), dict(model=remediation.example("tac")),
                       dict(model=dict(model, profiles=model["profiles"]*2))):
            with patch.object(rehearsal.configcheck, "collect", return_value=result), self.assertRaises(repair.Refused):
                rehearsal.confirm_model(guest, 123, drift.values(model))

    def test_controller_cleans_up_after_failure_and_never_dispatches(self):
        with patch.object(rehearsal, "Guest") as constructor, patch.object(repair, "send") as send, \
                patch.object(rehearsal, "wait_for_boot", side_effect=TelemetryError):
            guest = constructor.return_value
            with self.assertRaises(TelemetryError):
                rehearsal.exercise(self.plan)
            guest.cleanup.assert_called_once_with()
            send.assert_not_called()
            guest.reset_mock()
            guest.prepare.side_effect = repair.Refused("occupied")
            with self.assertRaises(repair.Refused):
                rehearsal.exercise(self.plan)
            guest.cleanup.assert_not_called()

    def test_mismatched_live_plan_or_cleanup_failure_invalidates_success(self):
        save(self.path, self.record)
        with patch.object(repair, "AUDIT", self.directory/"repairs.jsonl"), \
                patch.object(rehearsal, "exercise", return_value=self.record), \
                patch.object(rehearsal, "current", side_effect=[self.plan, remediation.demo("core")]):
            with self.assertRaises(repair.Refused):
                rehearsal.run("dnn", self.directory)
            self.assertEqual(self.read()["state"], "unverified")
        save(self.path, self.record)
        with patch.object(repair, "AUDIT", self.directory/"repairs.jsonl"), \
                patch.object(rehearsal, "Guest") as constructor, \
                patch.object(rehearsal, "wait_for_boot", side_effect=TelemetryError):
            constructor.return_value.cleanup.side_effect = repair.Refused("ownership changed")
            with self.assertRaisesRegex(repair.Refused, "ownership"):
                rehearsal.run("dnn", self.directory)
            self.assertEqual(self.read()["state"], "unverified")


class DashboardPlan(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.live = dashboard.Live("http://127.0.0.1:9090", Monitor(cloud_lab=True), 5, self.directory)
        self.scan(0, configuration.example_model())
        self.poll(5)
        self.assertEqual(self.poll(10)["remediation"]["state"], "clear")

    def scan(self, offset, model):
        save(self.directory/"config-lab.json", dict(scope="lab", model=model, at=START+offset))

    def poll(self, offset, **values):
        now = START+offset
        with patch.object(dashboard, "poll", return_value=reading(now, **values)), \
                patch.object(dashboard.time, "time", return_value=now):
            self.live.refresh()
        return self.live.latest

    def test_field_specific_incident_and_matching_test_required(self):
        with patch.object(repair, "send") as send, patch.object(rehearsal, "Guest") as guest:
            self.scan(20, remediation.example("dnn"))
            self.assertEqual(self.poll(25)["remediation"]["state"], "hold")
            frame = self.poll(30, sessions=0, n6_success=0)
            plan = frame["remediation"]
            self.assertEqual(plan["state"], "proposed")
            with patch.object(rehearsal.time, "time", return_value=START+30):
                self.assertEqual(plan["id"], rehearsal.current(None, self.directory)["id"])
            self.assertNotIn('"model":', json.dumps(plan))
            journal = remediation.path(self.directory, None)
            save(journal, evidence(remediation.demo("dnn")))
            self.assertEqual(self.poll(100, sessions=0)["remediation"]["state"], "proposed")
            save(journal, evidence(plan))
            passed = self.poll(105, sessions=0)["remediation"]
            self.assertEqual(passed["state"], "review")
            self.assertEqual(passed["rehearsal"]["packets"], [6, 6])
            self.scan(106, remediation.example("dnn"))
            self.assertEqual(self.poll(110, sessions=0)["remediation"]["state"], "review")
            self.assertEqual(self.poll(115, sessions=0, upf=0)["remediation"]["state"], "hold")
            self.assertEqual(self.poll(120)["remediation"]["state"], "hold")
            self.assertEqual(self.poll(125)["remediation"]["state"], "hold")
            self.assertEqual(self.poll(410)["remediation"]["state"], "waiting")
            send.assert_not_called()
            guest.assert_not_called()

    def test_change_after_outage_cannot_qualify(self):
        self.poll(15, sessions=0)
        self.scan(20, remediation.example("dnn"))
        plan = self.poll(25, sessions=0)["remediation"]
        save(remediation.path(self.directory, None), evidence(plan))
        self.assertEqual(self.poll(105, sessions=0)["remediation"]["state"], "hold")

    def test_a_single_link_does_not_cover_two_corrections(self):
        self.scan(20, remediation.example("combined"))
        self.poll(25)
        result = self.poll(30, sessions=0)
        self.assertEqual(len(result["drift"]["correlations"]), 1)
        self.assertEqual(len(result["remediation"]["edits"]), 2)
        self.assertEqual(result["remediation"]["state"], "hold")

    def test_missing_reference_or_changed_scan_blocks_cli(self):
        self.scan(20, remediation.example("dnn"))
        with patch.object(rehearsal.time, "time", return_value=START+25), self.assertRaises(repair.Refused):
            rehearsal.current(None, self.directory)
        with patch.object(rehearsal, "Guest") as guest, patch.object(repair, "AUDIT", self.directory/"repairs.jsonl"):
            with self.assertRaises(repair.Refused):
                rehearsal.run("subscription", self.directory)
            guest.assert_not_called()

    def test_copilot_cannot_control_guests_or_use_stale_or_example_results(self):
        self.scan(20, remediation.example("dnn"))
        self.poll(25)
        frame = self.poll(30, sessions=0)

        def ask(question, source="live", age=0):
            return copilot.answer(frame, question, source=source, now=frame["time"]+age)

        result = ask("Review the repair plan")
        self.assertEqual(result["intent"], "remediation")
        self.assertIn("labtest", json.dumps(result["facts"]))
        self.assertEqual(ask("Run the rehearsal")["intent"], "action")
        self.assertEqual(ask("Deploy the repair plan")["intent"], "action")
        self.assertEqual(ask("Repair plan for IMSI 123456789")["intent"], "private")
        self.assertFalse(ask("Review the repair plan", age=31)["facts"])
        self.assertFalse(ask("Review the repair plan", source="demo")["facts"])
        with self.assertRaises(ValueError):
            dashboard.question_frame(dict(source="live", question="Rehearsal?", remediation={}), frame, START+30)
