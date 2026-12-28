"""Serve the read-only CoreScope dashboard and its isolated demo lab."""

import argparse
import json
import os
import threading
import time
from collections import deque
from dataclasses import asdict, replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .diagnosis import diagnose
from .monitor import Monitor
from .runbooks import GUIDES
from .telemetry import Snapshot, TelemetryError, poll


WEB = Path(__file__).parent / "web"
ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/dashboard.css": ("dashboard.css", "text/css"),
    "/app.js": ("app.js", "text/javascript"),
    "/topology.js": ("topology.js", "text/javascript"),
    "/inter.woff2": ("inter.woff2", "font/woff2"),
    "/logo.svg": ("logo.svg", "image/svg+xml"),
}


class History:
    """One observer per source. Browser visits must never count as scrapes."""

    def __init__(self, monitor):
        self.monitor = monitor
        self.series = deque(maxlen=36)
        self.opened = {}
        self.resolved = deque(maxlen=64)
        self.n4_opening = None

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
        report = self.monitor.observe(snapshot)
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
        return {
            "time": stamp, "series": list(self.series),
            "incidents": incidents + list(self.resolved),
            "timeline": report["timeline"],
            "repair": trial,
            "session_check": report["session_check"],
            "investigations": report["investigations"],
            "active": report["active"], "unknown": report["unknown"],
            "waiting": report["waiting"], "status": report["status"],
        }


FAULTS = {
    "authentication": {"rejects_5m": 6},
    "registration": {"registered": 0, "sessions": 0, "n3_in_pps": 0, "n3_out_pps": 0},
    "session": {"sessions": 0, "n3_in_pps": 0, "n3_out_pps": 0},
    "traffic": {"n3_out_pps": 0},
    "upf": {"upf": 0},
    "pcf": {"pcf": 0},
}

MULTIPLE = {
    "access": "Authentication rejects and low registration",
    "n4_session": "N4 loss followed by a session rejection",
    "n4_echo": "Separate N4 and N6 faults",
}

# Event times relative to a simulated observation, independent of live logs.
DEMO_LOGS = {
    "access": {"ng_setup": 50, "auth_reject": 15},
    "n4_session": {"registered": 80, "pfcp_down": 25, "upf_pfcp_down": 24, "pdu_reject": 10},
    "n4_echo": {"n4_isolated": 48, "pfcp_down": 35, "upf_pfcp_down": 34,
                "echo_disabled": 18, "probe_lost": 12},
    "registration": {"ng_failed": 12},
    "authentication": {"ng_setup": 40, "auth_reject": 8},
    "session": {"registered": 32, "pdu_reject": 9},
    "traffic": {"pfcp_up": 75, "pdu_active": 55, "pfcp_down": 15},
}


def replay(fault, now):
    """Use real monitor transitions on synthetic data. Recovery advances virtual time."""
    paired = fault in ("n4_session", "n4_echo")
    history = History(Monitor(expect_data=True, cloud_lab=paired))
    # Earlier faults provide resolved examples without mutating the live monitor.
    previous = {1: "registration", 5: "session", 11: "traffic", 21: "pcf"}
    ues = [12, 13, 14, 13, 14, 15, 14, 14, 16, 17, 17, 16, 17, 18, 18, 17, 17, 18,
           19, 19, 21, 22, 20, 21, 20, 22, 23, 22, 22, 21, 22, 23, 22, 24, 23, 24]
    sessions = [9, 10, 12, 11, 12, 13, 12, 10, 10, 11, 12, 11, 12, 12, 13, 13, 15, 14,
                15, 13, 13, 12, 13, 14, 15, 17, 16, 15, 14, 15, 15, 16, 16, 18, 17, 18]
    traffic = [680, 540, 590, 630, 670, 740, 705, 640, 750, 820, 740, 710, 815, 730, 725, 815,
               843, 1070, 1040, 942, 985, 862, 790, 810, 934, 960, 1090, 1180, 960, 1000,
               980, 1014, 1150, 1100, 1218, 1284]

    def frame(index, stamp, problem=None):
        values = dict(amf=1, smf=1, upf=1, pcf=1, registered=ues[index],
                      sessions=sessions[index], reg_requests_5m=12, reg_success_5m=6,
                      reject_samples=60, rejects_5m=0, pdu_requests_5m=7,
                      n3_in_pps=traffic[index] // 2, n3_out_pps=traffic[index] - traffic[index] // 2)
        if paired:
            values.update(smf_peers=1, upf_peers=1, n6_success=1)
        if problem == "access":
            values.update(FAULTS["registration"], rejects_5m=6)
        elif problem == "n4_session":
            values.update(FAULTS["session"], smf_peers=0, upf_peers=0)
            del values["n6_success"]
        elif problem == "n4_echo":
            values.update(smf_peers=0, upf_peers=0, n6_success=0)
        elif problem:
            values.update(FAULTS[problem])
        if problem == "upf":
            del values["n3_in_pps"], values["n3_out_pps"]
        times = {key: stamp - age for key, age in DEMO_LOGS.get(problem, {}).items()}
        return history.observe(Snapshot(values, dict.fromkeys(values, stamp), times), stamp)

    # Paired events describe one ordered sequence. Inject it once so a replay
    # cannot manufacture additional losses or rejections after detection.
    onset = 35 if fault in MULTIPLE else 32
    for i in range(len(ues)):
        current = frame(i, now - (35 - i) * 60, fault if i >= onset else previous.get(i))
    return [current, frame(-1, now + 320), frame(-1, now + 330)]


class Live:
    def __init__(self, url, monitor, interval):
        self.url = url
        self.history = History(monitor)
        self.interval = interval
        self.latest = None

    def refresh(self):
        try:
            snapshot = poll(self.url, cloud_lab=self.history.monitor.cloud_lab)
        except TelemetryError:
            snapshot = Snapshot({}, {})
        self.latest = self.history.observe(snapshot, int(time.time()))

    def run(self):
        while True:
            self.refresh()
            time.sleep(self.interval)


class Handler(BaseHTTPRequestHandler):
    def respond(self, status, mime, body):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; object-src 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        target = urlsplit(self.path)
        if target.path in ASSETS:
            name, mime = ASSETS[target.path]
            return self.respond(200, mime, (WEB / name).read_bytes())

        live = self.server.live
        if target.path == "/api/config":
            data = {
                "guides": {name: asdict(guide) for name, guide in GUIDES.items()},
                "cloudLab": live.history.monitor.cloud_lab,
                "interval": live.interval, "expectData": live.history.monitor.expect_data,
                "minUEs": live.history.monitor.min_ues, "model": bool(live.history.monitor.ai_port),
                "faults": list(FAULTS),
                "multiple": MULTIPLE,
            }
        elif target.path == "/api/demo":
            fault = parse_qs(target.query).get("fault", ["authentication"])[0]
            if fault not in FAULTS and fault not in MULTIPLE:
                return self.respond(400, "text/plain", b"Unknown demo scenario")
            data = replay(fault, int(time.time()))
        elif target.path == "/api/live":
            data = live.latest
        else:
            return self.respond(404, "text/plain", b"Not found")
        self.respond(200, "application/json", json.dumps(data, allow_nan=False).encode())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=3100)
    parser.add_argument("--prometheus", default=os.getenv("PROMETHEUS_URL", "http://127.0.0.1:9090"))
    parser.add_argument("--interval", type=int, default=10)
    parser.add_argument("--min-ues", type=int, default=1)
    parser.add_argument("--expect-data", action="store_true")
    parser.add_argument("--cloud-lab", action="store_true", help="Start in live mode with the cloud lab N3, N4 and N6 checks")
    parser.add_argument("--ai-port", type=int)
    args = parser.parse_args()
    url = urlsplit(args.prometheus)
    if url.scheme not in ("http", "https") or not url.hostname or url.username is not None:
        parser.error("Provide an HTTP(S) Prometheus base URL without credentials")
    if args.interval < 1 or args.min_ues < int(args.expect_data or args.cloud_lab):
        parser.error("Invalid poll interval or registration floor")
    if args.ai_port is not None and not 1 <= args.ai_port <= 65535:
        parser.error("Invalid local model port")
    monitor = Monitor(args.min_ues, args.expect_data, args.ai_port, cloud_lab=args.cloud_lab)
    with ThreadingHTTPServer((args.host, args.port), Handler) as server:
        server.live = Live(args.prometheus, monitor, args.interval)
        threading.Thread(target=server.live.run, daemon=True).start()
        print(f"CoreScope listening on {args.host}:{args.port}", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
