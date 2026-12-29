"""Trend detection must remain independent of incident and repair decisions."""

import unittest
from dataclasses import replace

from core_agent.dashboard import replay
from core_agent.monitor import Monitor
from core_agent.telemetry import Snapshot, Trial


RATES = [100] * 8 + [88, 71, 54, 37]


def sample(t, ingress=100, egress=100, **changes):
    values = dict(amf=1, smf=1, upf=1, pcf=1, registered=2, sessions=2, rejects_5m=0,
                  n3_in_pps=ingress, n3_out_pps=egress, smf_peers=1, upf_peers=1, n6_success=1)
    values.update(changes)
    return Snapshot(values, dict.fromkeys(values, t))


def feed(monitor, rates=RATES, interval=5):
    return [monitor.observe(sample(100 + i*interval, egress=v)) for i, v in enumerate(rates)]


class ForecastTests(unittest.TestCase):
    def test_demo_warns_before_real_threshold_and_needs_two_passes(self):
        watch, fault, first, recovered = replay("decline", 1000)
        self.assertEqual(watch["status"], "clear")
        self.assertFalse(watch["incidents"])
        self.assertIsNone(watch["repair"])
        warning = watch["forecast"]
        self.assertEqual((warning["direction"], warning["drop"], warning["seconds"]), ("egress", 63, 11))
        self.assertEqual(fault["active"], {"traffic": 0})
        self.assertIsNone(fault["forecast"])
        self.assertEqual(first["active"], {"traffic": 1})
        self.assertEqual(recovered["status"], "clear")
        incident = recovered["incidents"][0]
        self.assertEqual(incident["lead_seconds"], 5)
        self.assertEqual(incident["warning"], warning)
        self.assertIn("after", incident)

    def test_ingress_requires_distinct_scrapes_and_a_data_workload(self):
        monitor = Monitor(cloud_lab=True)
        for i, rate in enumerate(RATES[:-1]):
            for _ in range(2):
                self.assertIsNone(monitor.observe(sample(100+i*5, ingress=rate))["forecast"])
        result = monitor.observe(sample(155, ingress=37))
        self.assertEqual(result["forecast"]["direction"], "ingress")
        self.assertFalse(result["events"])
        self.assertIsNone(monitor.observe(sample(160))["forecast"])
        self.assertIsNone(feed(Monitor())[-1]["forecast"])

    def test_unsteady_baseline_brief_dip_slow_or_symmetric_fall(self):
        for rates, interval in (([100]*11+[11], 5), ([50]+RATES[1:], 5),
                                (RATES, 2), ([100]*8+[50, 49, 48, 47], 5)):
            with self.subTest(rates=rates, interval=interval):
                rows = feed(Monitor(expect_data=True), rates, interval)
                self.assertFalse(any(row["forecast"] for row in rows))
        monitor = Monitor(expect_data=True)
        for i, rate in enumerate(RATES):
            self.assertIsNone(monitor.observe(sample(100+i*5, rate, rate))["forecast"])

    def test_unknown_change_in_load_stale_data_or_pending_trial_resets_window(self):
        for change in (Snapshot({}, {}), sample(150, sessions=3), sample(195),
                       sample(125), sample(150, pcf=0),
                       replace(sample(150), trial=Trial(1, "pending", 145, 147))):
            with self.subTest(change=change):
                monitor = Monitor(cloud_lab=True)
                feed(monitor, RATES[:-1])
                monitor.observe(change)
                self.assertIsNone(monitor.observe(sample(155, egress=37))["forecast"])

    def test_only_the_next_matching_loss_can_claim_a_warning(self):
        stale = sample(160, egress=0)
        stale.stamps["n3_in_pps"] = 155
        for fault in (sample(160, ingress=0), sample(160, 0, 0), sample(160, egress=0, sessions=1),
                      sample(187, egress=0), stale, sample(160, egress=0, pcf=0)):
            with self.subTest(fault=fault):
                monitor = Monitor(expect_data=True)
                self.assertTrue(feed(monitor)[-1]["forecast"])
                row = monitor.observe(fault)
                event = next(e for e in row["events"] if e["id"] == "traffic")
                self.assertNotIn("warning", event)
