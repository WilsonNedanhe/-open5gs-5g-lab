"""Exercise the cloud-only signals and the startup check without Docker."""

import unittest
from unittest.mock import patch

from core_agent.dashboard import Live
from core_agent.labcheck import wait_ready
from core_agent.monitor import Monitor
from core_agent.telemetry import Snapshot, TelemetryError, parse, query


def sample(stamp, **changes):
    values = dict(amf=1, smf=1, upf=1, pcf=1, registered=1, sessions=1, smf_peers=1, upf_peers=1,
                  n3_in_pps=0.45, n3_out_pps=0.44, n6_success=1, rejects_5m=0)
    values.update(changes)
    values = {k: v for k, v in values.items() if v is not None}
    return Snapshot(values, dict.fromkeys(values, stamp))


class CloudLabTests(unittest.TestCase):
    def test_cloud_query_replaces_only_n3_and_adds_probe(self):
        native = query()
        cloud = query(cloud_lab=True)
        self.assertIn("fivegs_ep_n3_gtp", native)
        self.assertNotIn("corescope", native)
        self.assertNotIn("fivegs_ep_n3_gtp", cloud)
        for signal in ("n3_rx_packets_total", "n3_tx_packets_total", "ue_n6_success", "ue_n6_checked_seconds"):
            self.assertIn(f'corescope_{signal}{{job="corescope-probe"}}', cloud)
        self.assertIn('min(up{job="corescope-probe"}) == 1', cloud)
        self.assertIn('up{job="open5gs-upf"}', cloud)

    def test_malformed_or_stale_probe_is_unknown(self):
        for v, stamp in ((1, 50), (0, 101), (2, 100), (-1, 99), ("NaN", 99)):
            rows = [
                {"metric": {"signal": k}, "value": [100, x]}
                for k, x in (("n6_success", v), ("n6_success_ts", stamp))
            ]
            snapshot = parse({"status": "success", "data": {"resultType": "vector", "result": rows}}, 100)
            self.assertEqual(snapshot, Snapshot({}, {}))

    def test_probe_is_independent_of_registration_and_traffic(self):
        failed = sample(1, n6_success=0)
        self.assertEqual(Monitor(expect_data=True).observe(failed)["status"], "clear")
        monitor = Monitor(cloud_lab=True)
        event, = monitor.observe(failed)["events"]
        self.assertEqual(event["id"], "reachability")
        self.assertIn("ICMP", event["first_check"])
        self.assertEqual(event["prioritized_by"], "session_evidence")
        self.assertTrue(event["sources"])
        self.assertEqual(monitor.observe(sample(2))["active"], {"reachability": 1})
        repeated = sample(3)
        repeated.stamps["n6_success"] = 2
        self.assertEqual(monitor.observe(repeated)["active"], {"reachability": 1})
        gap = monitor.observe(sample(4, n6_success=None))
        self.assertIn("reachability", gap["unknown"])
        self.assertEqual(gap["active"], {"reachability": 0})
        self.assertEqual(monitor.observe(sample(5))["active"], {"reachability": 1})
        recovered, = monitor.observe(sample(6))["events"]
        self.assertEqual(recovered["at_open"], {"n6_success": 0, "registered": 1, "sessions": 1})
        self.assertEqual(recovered["evidence"], {"n6_success": 1})

    @patch("core_agent.dashboard.poll")
    def test_live_dashboard_requests_lab_signals_and_retains_evidence(self, poll):
        poll.side_effect = [sample(1, n6_success=0), sample(2), sample(3)]
        live = Live("http://localhost:9090", Monitor(cloud_lab=True), 5)
        for _ in range(3):
            live.refresh()
        poll.assert_called_with(live.url, cloud_lab=True)
        self.assertEqual(live.latest["status"], "clear")
        self.assertEqual(live.latest["incidents"][0]["after"]["n6_success"], 1)

    @patch("core_agent.labcheck.time")
    @patch("core_agent.labcheck.poll")
    def test_readiness_requires_fresh_uninterrupted_observations(self, poll, clock):
        clock.time.return_value = 10
        clock.monotonic.return_value = 0
        repeated = sample(17)
        repeated.stamps["n6_success"] = 16
        poll.side_effect = [
            sample(9), sample(11), TelemetryError(), sample(12), sample(13, sessions=0),
            sample(14), sample(15, n3_in_pps=None), sample(16), repeated, sample(18),
        ]
        with patch("builtins.print"):
            self.assertEqual(wait_ready("http://localhost", 180), sample(18).values)
        self.assertEqual(poll.call_count, 10)

    @patch("core_agent.labcheck.time")
    @patch("core_agent.labcheck.poll", side_effect=TelemetryError("unavailable"))
    def test_readiness_times_out(self, poll, clock):
        clock.monotonic.side_effect = [0, 0, 1, 5]
        with patch("builtins.print"):
            self.assertIsNone(wait_ready("http://localhost", 5))
        clock.sleep.assert_called_once_with(4)
