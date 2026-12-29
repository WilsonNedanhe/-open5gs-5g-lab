"""Shared incident lifecycle for the dashboard, offline replays and CLI watcher."""

import os
import time
from collections import deque
from dataclasses import replace
from pathlib import Path

from .diagnosis import diagnose
from .memory import Checkpoint, lessons


class History:
    """One observer per source. Browser visits must never count as scrapes."""

    def __init__(self, monitor, checkpoint=None, audit=None):
        self.monitor = monitor
        self.series = deque(maxlen=36)
        self.opened = {}
        self.resolved = deque(maxlen=64)
        self.n4_opening = None
        self.checkpoint = checkpoint
        self.audit = audit
        self.report = None
        if checkpoint:
            checkpoint.restore(self, time.time())

    @classmethod
    def persistent(cls, monitor, url, directory, reader="dashboard"):
        if directory is None:
            return cls(monitor)
        port = os.getenv("LAB_PROM_PORT", "9090")
        local = url.rstrip("/") in (f"http://127.0.0.1:{port}", f"http://localhost:{port}")
        audit = Path(directory) / "repairs.jsonl" if monitor.cloud_lab and local else None
        return cls(monitor, Checkpoint(directory, url, monitor, reader), audit)

    def _late_pfcp_logs(self, snapshot, stamp):
        # The guest log exporter and the two NF endpoints scrape independently.
        # Keep the original finding and correlate only messages already present
        # at the time of the failed gauge measurement.
        incident = self.opened.get("association")
        if not incident or stamp - incident["opened"] > 30:
            self.n4_opening = None
            return
        finding = diagnose("association", replace(self.n4_opening, log_times=snapshot.log_times))
        prior = incident.get("follow_up") or incident.get("diagnosis")
        if not finding or finding["level"] == "inconclusive" or finding == prior:
            return
        self.opened["association"] = {**incident, "follow_up": finding, "updated": stamp}
        if finding["level"] == "observed":
            self.n4_opening = None

    def observe(self, snapshot, stamp):
        self.report = report = self.monitor.observe(snapshot)
        if self.n4_opening:
            self._late_pfcp_logs(snapshot, stamp)
        for event in report["events"]:
            name = event["id"]
            if event["event"] == "opened":
                self.opened[name] = {**event, "opened": stamp}
                if name == "association" and event.get("diagnosis", {}).get("level") != "observed":
                    self.n4_opening = snapshot
                if snapshot.trial and name == snapshot.trial.incident:
                    self.opened[name]["repair"] = report["repair"]
            else:
                if name == "association":
                    self.n4_opening = None
                self.resolved.appendleft({
                    **self.opened.pop(name), "resolved": stamp,
                    "after": event["evidence"], "confirmed_at": event["confirmed_at"],
                })
        trial = report["repair"]
        incident = self.opened.get(snapshot.trial.incident) if snapshot.trial else None
        if trial and incident and incident.get("repair", {}).get("id") == trial["id"]:
            self.opened[snapshot.trial.incident] = {**incident, "repair": trial}
        if report["session_check"]:
            if incident and incident.get("repair", {}).get("id") == trial["id"]:
                self.opened["association"] = {**self.opened["association"], "session_check": report["session_check"]}
            else:
                for index, item in enumerate(self.resolved):
                    if item.get("repair", {}).get("id") == trial["id"]:
                        self.resolved[index] = {**item, "session_check": report["session_check"]}
                        break
        for group in report["investigations"]:
            for name in [group["lead"], *group["related"]]:
                self.opened[name] = {**self.opened[name], "investigation": group}
        self.series.append({
            "time": stamp, "metrics": snapshot.values, "count": len(self.opened),
        })
        incidents = sorted(self.opened.values(), key=lambda item: -item["opened"])
        if self.checkpoint:
            self.checkpoint.save(self)
        report["memory"] = lessons(self, self.audit, snapshot.trial)
        return {
            "time": stamp, "series": list(self.series),
            "incidents": incidents + list(self.resolved),
            "timeline": report["timeline"],
            "repair": trial,
            "session_check": report["session_check"],
            "investigations": report["investigations"],
            "forecast": report["forecast"], "memory": report["memory"],
            "active": report["active"], "unknown": report["unknown"],
            "waiting": report["waiting"], "status": report["status"],
        }
