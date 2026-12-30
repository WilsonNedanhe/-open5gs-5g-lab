"""Optional end-to-end check using a local Prometheus binary and synthetic NFs."""

import os
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from core_agent import ranges
from core_agent.evidence import METRICS, reader
from core_agent.monitor import Monitor
from core_agent.telemetry import TelemetryError, poll


PROMETHEUS = os.getenv("PROMETHEUS_BIN") or shutil.which("prometheus")


class Targets(BaseHTTPRequestHandler):
    def do_GET(self):
        count = self.server.registered
        duplicate = 'corescope_n3_rx_packets_total{extra="1"} 4\n' if self.server.duplicate_rx else ''
        bodies = {
            "/amf": (
                f'fivegs_amffunction_rm_registeredsubnbr{{plmnid="test"}} {count}\n'
                f'ran_ue {count}\n'
                'gnb 1\n'
                'fivegs_amffunction_amf_authreq 4\n'
                'fivegs_amffunction_rm_reginitreq 4\n'
                'fivegs_amffunction_rm_reginitsucc 4\n'
                'fivegs_amffunction_amf_authreject 0\n'
            ),
            "/smf": (
                'pfcp_peers_active 1\n'
                f'process_cpu_seconds_total {time.monotonic():.3f}\n'
                'process_resident_memory_bytes 123456\n'
                'process_open_fds 35\n'
                'process_max_fds 1024\n'
                'pfcp_sessions_active 4\n'
                'process_start_time_seconds 10\n'
                'fivegs_smffunction_sm_pdusessioncreationsucc 4\n'
                'fivegs_smffunction_sm_sessionnbr 4\n'
                'fivegs_smffunction_sm_pdusessioncreationreq 4\n'
            ),
            "/upf": (
                'pfcp_peers_active 1\n'
                'process_start_time_seconds 12\n'
                'fivegs_upffunction_upf_sessionnbr 4\n'
                'fivegs_upffunction_upf_qosflows 6\n'
                f'fivegs_ep_n3_gtp_indatapktn3upf {time.monotonic():.3f}\n'
                f'fivegs_ep_n3_gtp_outdatapktn3upf {time.monotonic():.3f}\n'
            ),
            "/pcf": (
                'process_start_time_seconds 1\n'
                'fivegs_pcffunction_pa_sessionnbr 4\n'
                'fivegs_pcffunction_pa_policysmassoreq{slice="a"} 3\n'
                'fivegs_pcffunction_pa_policysmassoreq{slice="b"} 2\n'
                'fivegs_pcffunction_pa_policysmassosucc 4\n'
            ),
            "/probe": (
                f'corescope_n3_rx_packets_total {int(time.monotonic()*100)}\n'
                f'corescope_n3_tx_packets_total {int(time.monotonic()*100)}\n'
                f'{duplicate}'
                'corescope_pfcp_heartbeat_timeouts_total 1\n'
                'corescope_registration_failures_total 2\n'
                'corescope_pdu_setups_total 3\n'
                'corescope_pdu_setup_seconds 0.567\n'
                f'corescope_pdu_setup_observed_seconds {self.server.measured}\n'
                'corescope_ue_n6_success 1\n'
                f'corescope_ue_n6_checked_seconds {self.server.measured}\n'
                f'corescope_ue_n6_started_seconds {self.server.measured - 1}\n'
                'corescope_repair_id 13579\n'
                f'corescope_repair_stage_seconds{{stage="verifying",scope="n4"}} {self.server.measured - 5}\n'
                f'corescope_events_published_seconds {self.server.measured}\n'
                f'corescope_event_time_seconds{{event="registered"}} {self.server.measured - 3}\n'
                f'corescope_event_time_seconds{{event="untrusted"}} {self.server.measured}\n'
            ),
        }
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; version=0.0.4")
        self.end_headers()
        self.wfile.write(bodies[self.path].encode())

    def log_message(self, *args):
        pass


@unittest.skipUnless(PROMETHEUS, "set PROMETHEUS_BIN to test real PromQL")
class PrometheusIntegration(unittest.TestCase):
    def test_registration_loss_and_recovery(self):
        with tempfile.TemporaryDirectory() as work, ThreadingHTTPServer(("127.0.0.1", 0), Targets) as targets:
            targets.duplicate_rx = False
            targets.registered = 0
            targets.measured = int(time.time()) - 2
            threading.Thread(target=targets.serve_forever, daemon=True).start()
            config = Path(work) / "prometheus.yml"
            config.write_text(
                "global:\n  scrape_interval: 250ms\n  scrape_timeout: 200ms\nscrape_configs:\n"
                + "".join(
                    f"  - job_name: open5gs-{nf}\n    metrics_path: /{nf}\n"
                    f"    static_configs:\n      - targets: ['127.0.0.1:{targets.server_port}']\n"
                    for nf in ("amf", "smf", "upf", "pcf")
                )
                + "  - job_name: corescope-probe\n    metrics_path: /probe\n"
                + f"    static_configs:\n      - targets: ['127.0.0.1:{targets.server_port}']\n"
            )
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                address = "127.0.0.1:" + str(sock.getsockname()[1])
            process = subprocess.Popen([
                PROMETHEUS, f"--config.file={config}", f"--storage.tsdb.path={work}/tsdb",
                f"--web.listen-address={address}", "--log.level=error",
            ], cwd=work)
            try:
                agent = Monitor(expect_data=True)
                events = []
                deadline = time.monotonic() + 20
                while time.monotonic() < deadline:
                    time.sleep(0.1)
                    self.assertIsNone(process.poll(), "Prometheus stopped early")
                    try:
                        snapshot = poll("http://" + address)
                        report = agent.observe(snapshot)
                    except TelemetryError:
                        continue
                    events.extend((e["id"], e["event"]) for e in report["events"])
                    if "registration" in report["active"]:
                        if targets.registered == 0:
                            opening = snapshot.stamps["registered"]
                        targets.registered = 4
                    if events and report["status"] == "clear":
                        break
                self.assertEqual(events, [("registration", "opened"), ("registration", "recovered")])
                self.assertEqual(report["status"], "clear")
                self.assertGreater(report["metrics"]["n3_out_pps"], 0)
                self.assertNotIn("n6_success", report["metrics"])

                # Re-query after recovery. Both the original and current
                # measurements must remain distinct in a single batch.
                bound = snapshot.stamps["registered"]
                plan = [(key, snapshot.stamps[nf]) for key, (nf, *_) in METRICS.items()]
                results = reader("http://" + address)(plan + [("ran_ues", opening)])
                self.assertEqual(len(results), len(plan)+1)
                self.assertEqual(results["ran_ues", opening], (0, opening))
                self.assertEqual(results["ran_ues", bound], (4, bound))
                self.assertEqual(results["flows", snapshot.stamps["upf"]][0], 6)

                # A new scrape of an unchanged probe file must preserve its
                # original measurement time, including for the N3 counters.
                cloud = poll("http://" + address, cloud_lab=True)
                self.assertEqual(cloud.values["n6_success"], 1)
                self.assertEqual(cloud.log_times, {"registered": targets.measured - 3})
                self.assertEqual(cloud.values["upf_peers"], 1)
                self.assertEqual(cloud.values["smf_peers"], 1)
                self.assertEqual(cloud.trial.scope, "n4")
                self.assertEqual(cloud.trial.id, 13579)
                self.assertEqual(cloud.trial.stage, "verifying")
                self.assertEqual(cloud.trial.probe_started, targets.measured - 1)
                self.assertEqual(cloud.values["policies"], 4)
                probe = ("n6_success", "n3_in_pps", "n3_out_pps", "n3_rx_total", "n3_tx_total")
                for key in probe:
                    self.assertGreater(cloud.values[key], 0)
                    self.assertEqual(cloud.stamps[key], targets.measured)
                # Validate the exact range query against actual Prometheus.
                # The fixture starts mid-second. Wait until ten actual scrapes
                # are available at a whole-second range evaluation time.
                deadline = time.monotonic() + 7
                while True:
                    row = ranges.read("http://" + address, int(time.time()))[-1]
                    if row.get(("probe", "ok")) == row.get(("smf", "ok")) == 1:
                        break
                    self.assertLess(time.monotonic(), deadline, row)
                    time.sleep(0.25)
                self.assertEqual(row["probe", "timeouts"], 1)
                self.assertEqual(row["probe", "failures"], 2)
                self.assertEqual(row["probe", "setups"], 3)
                self.assertEqual(row["probe", "latency"], .567)
                self.assertEqual(row["probe", "observed"], targets.measured)
                self.assertEqual(row["smf", "rss"], 123456)
                self.assertGreater(row["smf", "cpu"], 0)
                self.assertEqual(row["smf", "open"], 35)
                self.assertEqual([row["pcf", k] for k in ranges.POLICY], [4, 5, 4])
                self.assertEqual(row["smf", "limit"], 1024)
                self.assertEqual(row["probe", "drill"], 1)
                self.assertEqual(row["probe", "checked"], targets.measured)
                # An extra counter series makes the rapid check ambiguous.
                targets.duplicate_rx = True
                deadline = time.monotonic() + 4
                while "n3_rx_total" in cloud.values and time.monotonic() < deadline:
                    time.sleep(0.1)
                    cloud = poll("http://" + address, cloud_lab=True)
                self.assertNotIn("n3_rx_total", cloud.values)
                self.assertIn("n3_tx_total", cloud.values)
                self.assertEqual(cloud.values["n6_success"], 1)
                targets.measured -= 60
                deadline = time.monotonic() + 4
                while "n6_success" in cloud.values and time.monotonic() < deadline:
                    time.sleep(0.1)
                    cloud = poll("http://" + address, cloud_lab=True)
                self.assertEqual(cloud.values["upf"], 1)
                self.assertFalse(cloud.log_times)
                self.assertIsNone(cloud.trial)
                self.assertTrue(set(probe).isdisjoint(cloud.values))
            finally:
                process.terminate()
                process.wait(timeout=5)
                targets.shutdown()
