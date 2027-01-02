"""Serve the read-only CoreScope dashboard and its isolated demo lab."""

import argparse
import json
import os
import threading
import time
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from random import Random
from urllib.parse import parse_qs, urlsplit

from . import access_faults, configuration, drift, drift_demo, drills, function_audit, function_models, function_study
from . import remediation, risk, trial_history, trial_results, validation_demo
from .copilot import TOPICS, answer
from .evidence import reader
from .function_validation import Observer
from .history import History
from .maintenance import Maintenance, analyze
from .memory import DEFAULT_DIR
from .monitor import Monitor
from .runbooks import FUNCTIONS, GUIDANCE
from .service_watch import ServiceWatch, archive
from .simulation import Simulations
from .validation import Validator
from .telemetry import Snapshot, TelemetryError, poll


WEB = Path(__file__).parent / "web"
ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/dashboard.css": ("dashboard.css", "text/css"),
    "/app.js": ("app.js", "text/javascript"),
    "/maintenance.js": ("maintenance.js", "text/javascript"),
    "/validation.js": ("validation.js", "text/javascript"),
    "/risk.js": ("risk.js", "text/javascript"),
    "/trials.js": ("trials.js", "text/javascript"),
    "/configuration.js": ("configuration.js", "text/javascript"),
    "/drift.js": ("drift.js", "text/javascript"),
    "/remediation.js": ("remediation.js", "text/javascript"),
    "/outcomes.js": ("outcomes.js", "text/javascript"),
    "/functions.js": ("functions.js", "text/javascript"),
    "/simulations.js": ("simulations.js", "text/javascript"),
    "/copilot.js": ("copilot.js", "text/javascript"),
    "/topology.js": ("topology.js", "text/javascript"),
    "/inter.woff2": ("inter.woff2", "font/woff2"),
    "/logo.svg": ("logo.svg", "image/svg+xml"),
}


FAULTS = {
    "authentication": {"rejects_5m": 6},
    "registration": {"registered": 0, "sessions": 0, "n3_in_pps": 0, "n3_out_pps": 0},
    "session": {"sessions": 0, "n3_in_pps": 0, "n3_out_pps": 0},
    "traffic": {"n3_out_pps": 0},
    "upf": {"upf": 0},
    "pcf": {"pcf": 0},
}

PREVENTION = ("capacity", "return_path")
RISK = ("risk_n4", "risk_access")
FUNCTION_REPLAYS = {"predict_" + nf: nf for nf in FUNCTIONS}

MULTIPLE = {
    "access": "Authentication rejects and low registration",
    "n4_session": "N4 loss followed by a session rejection",
    "n4_echo": "Separate N4 and N6 faults",
}

SCENARIOS = (*FAULTS, *MULTIPLE, *PREVENTION, *RISK, *FUNCTION_REPLAYS, "abrupt", "calibration", "decline", "investigate")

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
    if fault == "abrupt":
        return function_audit.replay(now)
    if fault in FUNCTION_REPLAYS:
        return function_replay(FUNCTION_REPLAYS[fault], now)
    if fault == "calibration":
        return validation_demo.replay(now)
    if fault in RISK:
        return risk_replay(fault, now)
    if fault in PREVENTION:
        return maintenance_replay(fault, now)
    if fault == "investigate":
        return investigation_replay(now)
    if fault == "decline":
        return decline_replay(now)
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


def investigation_replay(now):
    """Classified N6 evidence arrives one poll after an ambiguous echo loss."""
    fixtures = {"smf_state": 1, "upf_state": 1, "flows": 1}

    def collect(plan):
        return {(key, bound): (fixtures[key], bound - 2) for key, bound in plan}

    history = History(Monitor(cloud_lab=True), collect=collect)
    frames = []
    for index in range(4):
        stamp = now + index * 5
        values = dict(amf=1, smf=1, upf=1, pcf=1, registered=1, sessions=1,
                      rejects_5m=0, n3_in_pps=0.5, n3_out_pps=0.4, smf_peers=1, upf_peers=1,
                      n6_success=int(index >= 2))
        events = {"registered": now-74, "pdu_active": now-62, "probe_lost": now-3}
        if index:
            events["echo_disabled"] = now-8
        if index >= 2:
            events.update(echo_enabled=now+8, probe_ok=stamp)
        frames.append(history.observe(Snapshot(values, dict.fromkeys(values, stamp), events), stamp))
    return frames


def decline_replay(now):
    """An explicit warning phase precedes a synthetic one-way traffic fault."""
    history = History(Monitor(expect_data=True))
    frames = []
    for i, rate in enumerate([100, 98, 101, 103, 99, 97, 101, 100, 88, 71, 54, 37, 0, 99, 101]):
        stamp = now + (i - 11) * 5
        values = dict(amf=1, smf=1, upf=1, pcf=1, registered=4, sessions=4,
                      rejects_5m=0, n3_in_pps=103, n3_out_pps=rate)
        result = history.observe(Snapshot(values, dict.fromkeys(values, stamp)), stamp)
        if i >= 11:
            frames.append(result)
    return frames


def function_replay(nf, now):
    """Freeze the forecast before running the four-step simulated service trace."""
    history = History(Monitor(cloud_lab=True))
    rows = function_study.prefix(nf, now, "varying", Random(0), [.92, .94, .55, .95])
    forecast = function_models.assess(rows, now)
    frames = []
    passes = 0
    for minute in (0, 5, 6, 7):
        stamp = now + minute * 60
        values = function_study.observation(nf, minute == 5)
        if not minute:
            values["n3_out_pps"] = rows[-1]["probe", "tx"]
        failed = function_study.occurred(nf, values)
        passes = passes + 1 if minute and failed is False else 0
        frame = history.observe(Snapshot(values, dict.fromkeys(values, stamp)), stamp)
        frame["prevention"] = dict(state="replay", end=stamp, functions=forecast,
                                   trace=dict(nf=nf, failed=failed, passes=passes, minute=minute))
        frames.append(frame)
    return frames


def risk_replay(scenario, now):
    """Advance the same monitor from advisory to incident to independent recovery."""
    history = History(Monitor(cloud_lab=True))
    n4 = scenario == "risk_n4"
    frames, rows = [], []
    for minute in range(-12, 9):
        stamp = now + minute * 60
        row = drills.history_row("smf", minute, 12)
        row["probe", "checked"] = stamp
        raised = minute >= 0
        drills.add_quality(row, stamp, timeouts=int(n4 and raised), failures=2 * int(not n4 and raised),
                           latency=1.45 if n4 and raised else .32,
                           observed=now + 60 * min(minute, 1) if raised else now - 720,
                           busy="amf" if not n4 and -1 <= minute <= 1 else None)
        row["probe", "setups"] = 1 + int(raised) + int(minute > 0)
        values = drills.snapshot("smf", minute, 12, False).values
        if minute == 6:
            if n4:
                values.update(smf_peers=0, upf_peers=0)
                row["smf", "peers"] = row["upf", "peers"] = 0
            else:
                values.update(registered=0, sessions=0, n3_in_pps=0, n3_out_pps=0)
                row["amf", "registered"] = row["smf", "sessions"] = 0
        frame = history.observe(Snapshot(values, dict.fromkeys(values, stamp)), stamp)
        rows.append(row)
        if minute in (0, 1, 6, 7, 8):
            frame["prevention"] = dict(state="paused", end=stamp)
            if frame["status"] == "clear":
                frame["prevention"] = dict(state="replay", end=stamp, risk=risk.assess(rows, stamp))
            frames.append(frame)
    return frames


def maintenance_replay(scenario, now):
    """Independent synthetic minutes. The estimator sees only the current prefix."""
    history = History(Monitor(cloud_lab=True))
    frames, rows = [], []
    for minute in range(-59, 10):
        stamp = now + minute * 60
        ramp = max(0, minute + 10)
        used = 360 + 26 * ramp if scenario == "capacity" else 36
        tx = 100 - 3 * ramp if scenario == "return_path" else 100
        if minute >= 8:
            used, tx = 36, 100
        values = dict(amf=1, smf=1, upf=1, pcf=1, registered=4, sessions=4,
                      rejects_5m=0, n3_in_pps=100, n3_out_pps=tx, smf_peers=1, upf_peers=1, n6_success=1)
        row = {("probe", "ok"): 1, ("probe", "rx"): 100, ("probe", "tx"): tx,
               ("probe", "echo"): 1, ("probe", "checked"): stamp,
               ("amf", "registered"): 4, ("smf", "sessions"): 4,
               ("smf", "peers"): 1, ("upf", "peers"): 1}
        for nf in FUNCTIONS:
            row[nf, "boot"] = row[nf, "ok"] = 1
            row[nf, "limit"] = 1000
            row[nf, "open"] = used if nf == "smf" else 32
        rows.append(row)
        frame = history.observe(Snapshot(values, dict.fromkeys(values, stamp)), stamp)
        if minute in (0, 7, 8, 9):
            frame["prevention"] = analyze(rows[-60:], stamp)
            frames.append(frame)
    return frames


class Live:
    def __init__(self, url, monitor, interval, directory=None, collect=None):
        self.url = url
        self.history = History.persistent(monitor, url, directory, collect=collect)
        self.interval = interval
        self.validation = Validator(self.history.checkpoint) if monitor.cloud_lab else None
        self.service_watch = ServiceWatch() if monitor.cloud_lab else None
        self.outcomes = Observer(self.history.checkpoint) if monitor.cloud_lab else None
        self.drift = drift.Tracker(self.history.checkpoint) if self.history.audit else None
        self.latest = None

    def refresh(self):
        try:
            snapshot = poll(self.url, cloud_lab=self.history.monitor.cloud_lab)
        except TelemetryError:
            snapshot = Snapshot({}, {})
        stamp = time.time()
        frame = self.history.observe(snapshot, stamp)
        if self.validation:
            if self.history.audit:
                directory = self.history.audit.parent / "trials"
                frame["configuration"], model = configuration.read_with_model(directory.parent, stamp)
                at = frame["configuration"].get("lab", {}).get("at")
                frame["drift"] = self.drift.observe(model, at, snapshot, self.history.report, stamp)
                frame["remediation"] = remediation.live(self.drift.data, frame, directory.parent, stamp)
                frame["exampleRehearsals"] = {
                    case: remediation.read(remediation.demo(case), directory.parent, stamp, case)
                    for case in remediation.CASES
                }
                trials = trial_results.read(directory, stamp)
                frame["resilience"] = trial_history.report(directory, stamp, trials)
                frame["trials"] = access_faults.present(trials)
            frame["validation"] = self.validation.update(self.history.report, snapshot, stamp)
            watch = self.service_watch.update(snapshot, stamp)
            observed = self.outcomes.update(self.history.report, snapshot, stamp, watch)
            frame["function_validation"] = dict(observed, watch=watch, archive=archive(self.history.resolved))
        self.latest = frame

    def run(self):
        while True:
            self.refresh()
            time.sleep(self.interval)

    def compare_settings(self, interval):
        """Optional fixed local scan, independent of page visits and telemetry polls."""
        from .configcheck import scan

        while True:
            try:
                scan("lab", self.history.audit.parent)
            except OSError:
                print("Configuration snapshot could not be saved.", flush=True)
            time.sleep(interval)


def question_frame(request, current, now):
    """Resolve a trusted server observation. Never accept metrics from a client."""
    if not isinstance(request, dict):
        raise ValueError
    source = request.get("source")
    question = request.get("question")
    allowed = {"source", "question", "focus"}
    if source == "demo":
        allowed.update(("scenario", "step", "start"))
    if (source not in ("live", "demo") or request.keys() - allowed
            or not isinstance(question, str) or not 1 <= len(question.strip()) <= 360):
        raise ValueError
    question.strip().encode("utf-8")
    focus = request.get("focus", {})
    if (not isinstance(focus, dict) or focus.keys() - {"topic", "opened"}
            or (focus and focus.get("topic") not in TOPICS)
            or ("opened" in focus and (type(focus["opened"]) is not int or focus["topic"] == "core"))):
        raise ValueError
    if source == "demo":
        scenario, step, start = (request.get(k) for k in ("scenario", "step", "start"))
        if (scenario not in SCENARIOS
                or type(step) is not int or type(start) is not int or not 0 < start <= now + 30):
            raise ValueError
        frames = replay(scenario, start)
        if not 0 <= step < len(frames):
            raise ValueError
        current = frames[step]
    return current, question.strip(), focus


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

    def do_POST(self):
        if self.path != "/api/ask":
            return self.respond(404, "text/plain", b"Not found")
        if self.headers.get_content_type() != "application/json":
            return self.respond(415, "text/plain", b"Expected JSON")
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 4096:
                return self.respond(413, "text/plain", b"Invalid question size")
            self.connection.settimeout(10)
            request = json.loads(self.rfile.read(size))
            now = int(time.time())
            frame, question, focus = question_frame(request, self.server.live.latest, now)
        except (ValueError, RecursionError, TimeoutError):
            return self.respond(400, "text/plain", b"Invalid question or source")
        if frame is None:
            return self.respond(503, "text/plain", b"Waiting for telemetry")
        result = answer(frame, question, source=request["source"], now=now, focus=focus,
                        port=self.server.copilot_port, simulation=self.server.simulations.latest)
        self.respond(200, "application/json", json.dumps(result, allow_nan=False).encode())

    def do_GET(self):
        target = urlsplit(self.path)
        if target.path in ASSETS:
            name, mime = ASSETS[target.path]
            return self.respond(200, mime, (WEB / name).read_bytes())

        live = self.server.live
        if target.path == "/api/config":
            data = {
                "guides": {name: asdict(guide) for name, guide in GUIDANCE.items()},
                "accessExamples": access_faults.examples(),
                "configurationExamples": configuration.examples(),
                "driftExamples": drift_demo.examples(),
                "remediationExamples": {case: remediation.demo(case) for case in remediation.CASES},
                "cloudLab": live.history.monitor.cloud_lab,
                "interval": live.interval, "expectData": live.history.monitor.expect_data,
                "minUEs": live.history.monitor.min_ues, "model": bool(live.history.monitor.ai_port),
                "copilotModel": bool(self.server.copilot_port),
                "faults": list(FAULTS),
                "multiple": MULTIPLE,
            }
        elif target.path == "/api/demo":
            fault = parse_qs(target.query).get("fault", ["authentication"])[0]
            if fault not in SCENARIOS:
                return self.respond(400, "text/plain", b"Unknown demo scenario")
            data = replay(fault, int(time.time()))
        elif target.path == "/api/live":
            data = live.latest
        elif target.path == "/api/simulations":
            data = self.server.simulations.latest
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
    parser.add_argument("--copilot-port", type=int, help="Local llama.cpp port for classifying dashboard questions")
    parser.add_argument("--history-dir", type=Path, default=DEFAULT_DIR, help="Local incident directory")
    parser.add_argument("--no-history", action="store_true", help="Keep incidents in memory only and skip the audit")
    parser.add_argument("--simulation-interval", type=int, default=0,
                        help="Seconds between synthetic training rounds (minimum 60, default off)")
    parser.add_argument("--config-interval", type=int, default=0,
                        help="Compare the ordinary local lab settings every 60–240 seconds (default off)")
    args = parser.parse_args()
    url = urlsplit(args.prometheus)
    if url.scheme not in ("http", "https") or not url.hostname or url.username is not None:
        parser.error("Provide an HTTP(S) Prometheus base URL without credentials")
    if args.interval < 1 or args.min_ues < int(args.expect_data or args.cloud_lab):
        parser.error("Invalid poll interval or registration floor")
    if args.simulation_interval and (args.simulation_interval < 60 or args.no_history):
        parser.error("Scheduled simulations require history and at least 60 seconds between rounds")
    if any(port is not None and not 1 <= port <= 65535 for port in (args.ai_port, args.copilot_port)):
        parser.error("Invalid local model port")
    monitor = Monitor(args.min_ues, args.expect_data, args.ai_port, cloud_lab=args.cloud_lab)
    if args.config_interval and (not 60 <= args.config_interval <= 240 or not args.cloud_lab or args.no_history
                                 or args.prometheus.rstrip("/") not in ("http://127.0.0.1:9090", "http://localhost:9090")
                                 or os.getenv("LAB_PROM_PORT", "9090") != "9090"):
        parser.error("Configuration scans require the local cloud lab on port 9090, history and a 60–240 s interval")
    with ThreadingHTTPServer((args.host, args.port), Handler) as server:
        server.copilot_port = args.copilot_port
        server.simulations = Simulations(None if args.no_history else args.history_dir, args.simulation_interval)
        threading.Thread(target=server.simulations.run, daemon=True).start()
        server.live = Live(args.prometheus, monitor, args.interval, None if args.no_history else args.history_dir,
                           collect=reader(args.prometheus))
        if args.cloud_lab:
            server.live.history.maintenance = Maintenance(args.prometheus)
        if args.config_interval:
            threading.Thread(target=server.live.compare_settings, args=(args.config_interval,), daemon=True).start()
        threading.Thread(target=server.live.run, daemon=True).start()
        print(f"CoreScope listening on {args.host}:{args.port}", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
