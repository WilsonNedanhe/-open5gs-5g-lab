"""Configuration comparisons, local collection, repair guard and read-only presentation."""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core_agent import configcheck, configuration, copilot, dashboard, repair


def settings():
    ue = dict(identity=True, status="active", plmn="999-70", slice="1", configured=["1"],
              default=["1"], dnn="internet", allowed=[["1", "internet"]])
    return dict(gnb=dict(plmn="999-70", tac=1, slices=["1"]), guami=["999-70"],
                tai=[["999-70", 1]], support=[["999-70", "1"]], nssf=["1"],
                smf=["internet"], upf=["internet"], profiles=[ue])


class Comparison(unittest.TestCase):
    def setUp(self):
        self.model = settings()
        self.ue = self.model["profiles"][0]

    def rows(self):
        result = configuration.report(self.model, "lab", 1)
        return {r["id"]: r for r in result["profiles"][0]["checks"]}

    def test_matching_settings_and_separate_examples(self):
        self.assertEqual([r["state"] for r in self.rows().values()], ["match"]*5)
        examples = configuration.examples()
        self.assertEqual(set(examples), set(configuration.CHECKS))
        for key, result in examples.items():
            self.assertEqual(result["scope"], "example")
            rows = result["profiles"][0]["checks"]
            self.assertEqual([r["id"] for r in rows if r["state"] == "mismatch"], [key])

    def test_second_ue_does_not_inherit_first_ue_access(self):
        self.model["profiles"].append(dict(self.ue, dnn="labtest"))
        result = configuration.report(self.model, "n6", 1)
        self.assertEqual((result["state"], result["matched"], result["total"]), ("blocked", 9, 10))
        self.assertIn("Use internet", result["profiles"][1]["checks"][-1]["correction"])
        with self.assertRaises(ValueError):
            self.rows()

    def test_dnn_must_be_allowed_on_the_requested_slice_and_both_core_functions(self):
        self.ue["allowed"] = [["2", "internet"], ["1", "corp"]]
        row = self.rows()["dnn"]
        self.assertEqual(row["state"], "mismatch")
        self.assertIn("subscription", row["correction"])
        self.assertIn("None", row["expected"])
        self.model["upf"] = ["corp"]
        self.assertIn("UPF", self.rows()["dnn"]["correction"])
        self.model["smf"] = ["corp"]
        self.assertIn("Use corp", self.rows()["dnn"]["correction"])

    def test_tai_and_slice_are_plmn_specific(self):
        self.model.update(tai=[["999-070", 1], ["999-70", 8]], support=[["999-070", "1"], ["999-70", "2"]])
        rows = self.rows()
        self.assertEqual(rows["tac"]["expected"], "AMF 8")
        self.assertIn("AMF", rows["slice"]["correction"])
        self.model["guami"] = ["001-01"]
        self.assertIn("amf.guami", self.rows()["plmn"]["correction"])
        self.model["gnb"]["plmn"] = "001-01"
        self.assertEqual(self.rows()["tac"]["state"], "unknown")

    def test_missing_subscription_does_not_assert_a_dnn_fault(self):
        self.ue.update(status="missing", allowed=[])
        rows = self.rows()
        self.assertEqual(rows["subscriber"]["state"], "mismatch")
        self.assertEqual([rows[k]["state"] for k in ("slice", "dnn")], ["unknown", "unknown"])
        self.ue.update(status="active", identity=False)
        self.assertIn("Regenerate", self.rows()["subscriber"]["correction"])

    def test_sd_presence_and_ran_conversion(self):
        self.model["nssf"] = ["1-000123"]
        self.assertIn("NSSF", self.rows()["slice"]["correction"])
        expected = configcheck.snssai(dict(sst=1, sd="000123"))
        self.assertEqual(expected, "1-000123")
        for value in ("291", "0x123", 291):
            self.assertEqual(configcheck.snssai(dict(sst="1", sd=value), ran=True), expected)
        for value in ("FFFFFF", "1000000", -1):
            with self.assertRaises(ValueError):
                configcheck.snssai(dict(sst=1, sd=value))

    def test_saved_results_are_recomputed_bounded_and_expire(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = root / "config-lab.json"
            def read():
                return configuration.read(root, 401)["lab"]
            record = dict(scope="lab", model=self.model, at=101)
            path.write_text(json.dumps(record))
            self.assertEqual(read()["state"], "ready")
            self.assertEqual(configuration.read(root, 402)["lab"]["state"], "stale")
            for invalid in (dict(record, at=402), dict(record, scope="n4"), dict(record, verdict="ready"),
                            dict(record, model=None), dict(record, model=dict(self.model, smf=["<script>"])),
                            dict(record, model=dict(self.model, upf=["imsi-1234567890"]))):
                path.write_text(json.dumps(invalid))
                self.assertEqual(read(), configuration.unavailable("lab", "record", None))
            path.write_bytes(b" " * configuration.LIMIT + json.dumps(record).encode())
            self.assertEqual(read()["state"], "unavailable")
            path.write_text("{")
            self.assertNotIn("profiles", read())


class Collector(unittest.TestCase):
    def setUp(self):
        self.generation = "one start true corescope-trial-n6\ntwo start true corescope-trial-n6"
        fields = dict(mcc="999", mnc="70")
        sl = dict(sst=1)
        ue = dict(fields, matches="yes", sessions=[dict(type="IPv4", apn="InTerNet", slice=sl)],
                  **{"configured-nssai": [sl], "default-nssai": [sl]})
        pools = [dict(dnn="INTERNET", subnet="10.45.0.1/16"), dict(subnet="2001:db8::/64")]
        files = dict(ue=ue, fresh=ue, gnb=dict(fields, tac=1, slices=[sl]),
                     amf=dict(amf=dict(guami=[dict(plmn_id=fields)], tai=[dict(plmn_id=fields, tac=1)],
                                       plmn_support=[dict(plmn_id=fields, s_nssai=[sl])])),
                     nssf=dict(nssf=dict(sbi=dict(client=dict(nsi=[dict(s_nssai=sl)])))),
                     smf=dict(smf=dict(session=pools)), upf=dict(upf=dict(session=pools)))
        self.boot = "LAB_TRIAL=42\nCHALLENGE=n6\nASSURE=1\n" + "".join(
            "\n@@" + name + "\n" + json.dumps(data) for name, data in files.items())
        self.subscriber = dict(subscriber_status=0, slice=[dict(sst=1, session=[dict(name="INTERNET", type=3)])])
        self.records = json.dumps([[self.subscriber], [self.subscriber]])

    def test_collect_two_profiles_from_the_selected_guest(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(configcheck, "docker", side_effect=[
                self.generation, self.boot, self.records, self.generation]) as docker:
            result = configcheck.scan("n6", Path(folder), ticket=42, assure=True)
            self.assertEqual(result["matched"], 10)
            data = json.loads((Path(folder)/"config-n6.json").read_text())
            self.assertEqual(data["model"]["profiles"], settings()["profiles"]*2)
            self.assertNotIn("imsi", json.dumps(data))
            self.assertNotIn("security", docker.call_args_list[2].args[-1])
            self.assertIn("65534:65534", docker.call_args_list[1].args)
            self.assertIn("corescope-trial-n6-core-1", docker.call_args_list[1].args)

    def test_bad_source_never_exposes_raw_output(self):
        for replies, error in (
            ([self.generation.replace("true", "false")], "docker"),
            ([self.generation, self.boot.replace("=42", "=43")], "guest"),
            ([self.generation, self.boot.replace("ASSURE=1", "ASSURE=0")], "guest"),
            ([self.generation, self.boot, "private error"], "database"),
            ([self.generation, self.boot, self.records, self.generation.replace("one", "changed")], "guest"),
            ([self.generation, self.boot, json.dumps([[self.subscriber]*2, []]), self.generation], "format"),
            ([subprocess.TimeoutExpired("private error", 10)], "docker"),
        ):
            with self.subTest(error=error), patch.object(configcheck, "docker", side_effect=replies):
                self.assertEqual(configcheck.collect("n6", 42, True), {"error": error})

    def test_fixed_docker_socket_and_no_user_target(self):
        with patch.dict(os.environ, DOCKER_HOST="tcp://other", COMPOSE_PROJECT_NAME="another"), \
                patch.object(subprocess, "run") as run:
            with self.assertRaises(ValueError):
                configcheck.collect("other")
            run.assert_not_called()
            run.return_value.stdout = b"safe"
            configcheck.docker("inspect")
            self.assertIn("--host=unix:///var/run/docker.sock", run.call_args.args[0])
            self.assertFalse(any(k.startswith(("DOCKER_", "COMPOSE_")) for k in run.call_args.kwargs["env"]))

    def test_yaml_preserves_mnc_and_rejects_ambiguous_documents(self):
        self.assertEqual(configcheck.load_yaml("mnc: 070")["mnc"], "070")
        for bad in ("x: 1\nx: 2", "x: &a 42\ny: *a", "x: [", "a: " + "x"*16384):
            with self.assertRaises(ValueError):
                configcheck.load_yaml(bad)


class GuardAndPresentation(unittest.TestCase):
    def test_cli_only_returns_success_for_a_ready_scan(self):
        for result, expected in ((configuration.report(settings(), "lab", 42), 0),
                                 (configuration.examples()["dnn"], 1),
                                 (configuration.unavailable("lab", "database", 42), 1)):
            with patch("sys.argv", ["configcheck"]), patch("builtins.print"), \
                    patch.object(configcheck, "scan", return_value=result) as scan:
                self.assertEqual(configcheck.main(), expected)
                scan.assert_called_once_with("lab")

    def test_scheduled_reader_requires_local_cloud_history_and_bounded_interval(self):
        default = ["dashboard", "--cloud-lab", "--config-interval", "120"]
        for args in (default + ["--no-history"], default + ["--prometheus", "http://other:9090"],
                     ["dashboard", "--config-interval", "120"], [*default[:-1], "59"], [*default[:-1], "241"]):
            with self.subTest(args=args), patch("sys.argv", args), patch("sys.stderr"), \
                    patch.object(dashboard, "ThreadingHTTPServer") as server, self.assertRaises(SystemExit):
                dashboard.main()
            server.assert_not_called()

    def test_worker_selects_only_the_main_lab_and_continues_after_an_io_error(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, LAB_PROM_PORT="9090"):
            monitor = dashboard.Monitor(cloud_lab=True)
            live = dashboard.Live("http://127.0.0.1:9090", monitor, 5, Path(folder))
            with patch.object(configcheck, "scan", side_effect=[OSError(), {}]) as scan, \
                    patch.object(dashboard.time, "sleep", side_effect=[None, StopIteration]) as sleep, \
                    patch("builtins.print"), self.assertRaises(StopIteration):
                live.compare_settings(120)
            self.assertEqual([c.args for c in scan.call_args_list], [("lab", Path(folder))]*2)
            self.assertEqual([c.args for c in sleep.call_args_list], [(120,)]*2)

    def test_repair_requires_a_new_successful_comparison(self):
        for result in (configuration.examples()["slice"], configuration.unavailable("lab", "docker", 100)):
            with patch.object(configcheck, "scan", return_value=result) as scan, \
                    patch.object(repair, "send") as send, patch.object(repair, "current") as current, \
                    self.assertRaises(repair.ConfigurationBlocked):
                repair.execute("http://127.0.0.1:9090", 42)
            scan.assert_called_once_with("lab", repair.AUDIT.parent, ticket=42, assure=False)
            send.assert_not_called()
            current.assert_not_called()

    def test_only_boot_wait_can_tolerate_unavailable(self):
        with patch.object(configcheck, "scan", return_value=configuration.unavailable("n6", "guest", 100)):
            repair.check_configuration("n6", starting=True)
            with self.assertRaises(repair.ConfigurationBlocked):
                repair.check_configuration("n6")

    def test_copilot_uses_only_current_server_evidence_for_requested_scope(self):
        frame = dashboard.replay("abrupt", 10000)[0]
        now = frame["time"]
        frame["configuration"] = dict(n6=dict(configuration.examples()["dnn"], scope="n6", at=now))
        def ask(question, source="live"):
            return copilot.answer(frame, question, source=source, now=now)
        self.assertIn("Use internet", json.dumps(ask("Review N6 configuration")["facts"]))
        self.assertEqual(ask("Review N4 configuration")["facts"], [])
        self.assertEqual(ask("Review N6 configuration", "demo")["facts"], [])
        self.assertEqual(ask("Change the N6 configuration")["intent"], "action")
        frame["configuration"]["n6"]["at"] = now - 301
        self.assertEqual(ask("Review N6 configuration")["facts"], [])
        with self.assertRaises(ValueError):
            dashboard.question_frame(dict(source="live", question="Check DNN", configuration={}), frame, now)
