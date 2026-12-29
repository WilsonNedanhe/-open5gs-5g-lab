"""Shared incident lifecycle for the dashboard, offline replays and CLI watcher."""

import os
import time
from collections import deque
from pathlib import Path

from .investigation import Investigator
from .memory import Checkpoint, lessons
from .policy_status import summary as policy_summary


class History:
    """One observer per source. Browser visits must never count as scrapes."""

    def __init__(self, monitor, checkpoint=None, audit=None, collect=None):
        self.monitor = monitor
        self.series = deque(maxlen=36)
        self.opened = {}
        self.resolved = deque(maxlen=64)
        self.investigator = Investigator(collect)
        self.checkpoint = checkpoint
        self.audit = audit
        self.maintenance = None
        self.report = None
        if checkpoint:
            checkpoint.restore(self, time.time())

    @classmethod
    def persistent(cls, monitor, url, directory, reader="dashboard", collect=None):
        if directory is None:
            return cls(monitor, collect=collect)
        port = os.getenv("LAB_PROM_PORT", "9090")
        local = url.rstrip("/") in (f"http://127.0.0.1:{port}", f"http://localhost:{port}")
        audit = Path(directory) / "repairs.jsonl" if monitor.cloud_lab and local else None
        return cls(monitor, Checkpoint(directory, url, monitor, reader), audit, collect)

    def observe(self, snapshot, stamp):
        observed_at, stamp = stamp, int(stamp)
        self.report = report = self.monitor.observe(snapshot)
        for event in report["events"]:
            name = event["id"]
            if event["event"] == "opened":
                self.opened[name] = {**event, "opened": stamp}
                if snapshot.trial and name == snapshot.trial.incident:
                    self.opened[name]["repair"] = report["repair"]
        # Delayed evidence can arrive on the second passing poll. Include
        # it in the saved investigation before archiving a recovery.
        self.investigator.update(self.opened, snapshot, report, observed_at)
        for event in report["events"]:
            if event["event"] == "recovered":
                name = event["id"]
                self.investigator.pending.pop(name, None)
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
        report["policy"] = policy_summary(self.audit.parent, stamp) if self.audit else None
        if self.maintenance:
            report["prevention"] = self.maintenance.observe(report, snapshot, observed_at)
        return {
            "prevention": report.get("prevention"),
            "time": stamp, "series": list(self.series), "sample_times": snapshot.stamps,
            "incidents": incidents + list(self.resolved),
            "timeline": report["timeline"],
            "repair": trial,
            "policy": report["policy"],
            "recommendation": report["recommendation"],
            "session_check": report["session_check"],
            "investigations": report["investigations"],
            "forecast": report["forecast"], "memory": report["memory"],
            "active": report["active"], "unknown": report["unknown"],
            "waiting": report["waiting"], "status": report["status"],
        }
