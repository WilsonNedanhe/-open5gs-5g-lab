"""Coverage for the dashboard's replay, live history and static asset boundary."""

import json
import unittest
from unittest.mock import patch

from core_agent.dashboard import ASSETS, FAULTS, WEB, History, Live, replay
from core_agent.monitor import Monitor
from core_agent.telemetry import Snapshot, TelemetryError


def sample(t, registered=3):
    measurements = dict(amf=1, smf=1, upf=1, pcf=1, registered=registered, rejects_5m=0)
    return Snapshot(measurements, dict.fromkeys(measurements, t))


class DashboardTests(unittest.TestCase):
    def test_each_scenario_starts_active_and_preserves_original_evidence(self):
        for fault in FAULTS:
            with self.subTest(fault=fault):
                frames = replay(fault, 10000)
                opened, verifying, recovered = json.loads(json.dumps(frames, allow_nan=False))
                self.assertEqual(opened["active"], {fault: 0})
                self.assertEqual(verifying["active"], {fault: 1})
                self.assertEqual(recovered["active"], {})
                self.assertEqual(recovered["status"], "clear")
                original = opened["incidents"][0]
                event = recovered["incidents"][0]
                self.assertEqual(event["id"], fault)
                self.assertNotIn("resolved", original)
                self.assertEqual(original["opened"], event["opened"])
                self.assertEqual(original["evidence"], event["evidence"])
                self.assertGreater(event["resolved"], verifying["time"])
                self.assertTrue(event["sources"])
                self.assertTrue(event["after"])

    @patch("core_agent.dashboard.poll")
    def test_telemetry_loss_preserves_live_incident_and_demo_is_isolated(self, poll):
        poll.side_effect = [
            sample(1, 0), sample(2), TelemetryError(), sample(3), sample(3), sample(4)
        ]
        live = Live("http://localhost:9090", Monitor(), 10)
        live.refresh()
        live.refresh()
        self.assertEqual(live.latest["active"], {"registration": 1})
        replay("session", 10000)
        self.assertEqual(poll.call_count, 2)
        self.assertEqual(live.latest["active"], {"registration": 1})
        live.refresh()
        self.assertIn("registration", live.latest["unknown"])
        self.assertEqual(live.latest["active"], {"registration": 0})
        self.assertFalse(live.latest["series"][-1]["metrics"])
        live.refresh()
        live.refresh()
        self.assertEqual(live.latest["active"], {"registration": 1})
        live.refresh()
        self.assertFalse(live.latest["active"])
        self.assertEqual(len(live.latest["incidents"]), 1)
        self.assertEqual(live.latest["incidents"][0]["after"]["registered"], 3)

    def test_history_is_bounded_and_keeps_long_running_faults(self):
        history = History(Monitor())
        for tick in range(1, 231):
            snapshot = sample(tick, 0 if tick % 3 == 0 else 3)
            snapshot.values["pcf"] = 0
            latest = history.observe(snapshot, tick)
        self.assertEqual(len(latest["series"]), 36)
        self.assertEqual(len(history.resolved), 64)
        self.assertEqual(latest["incidents"][0]["id"], "pcf")
        self.assertEqual(latest["incidents"][0]["opened"], 1)

    def test_static_files_are_self_contained(self):
        for name, _ in ASSETS.values():
            self.assertEqual((WEB / name).resolve().parent, WEB.resolve())
            self.assertTrue((WEB / name).is_file())
        self.assertNotIn("/.env", ASSETS)
        self.assertNotIn("/dashboard.py", ASSETS)
