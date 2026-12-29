"""Run with python3 -m core_agent --demo, --once, or --watch."""

import argparse
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from .history import History
from .memory import DEFAULT_DIR
from .monitor import Monitor
from .telemetry import Snapshot, TelemetryError, poll


def demo():
    """Synthetic snapshots, including a telemetry gap and a repeated scrape."""
    normal = dict(amf=1, smf=1, upf=1, pcf=1, registered=4, sessions=4,
                  reg_requests_5m=4, reg_success_5m=4, rejects_5m=0, reject_samples=60,
                  pdu_requests_5m=4, n3_in_pps=20, n3_out_pps=14)
    for second, changes in (
        (0, {}),
        (10, dict(registered=0, sessions=0, rejects_5m=4, reg_success_5m=0)),
        (20, None),
        (330, {}),
        (340, {}),
        (350, dict(sessions=0, n3_in_pps=0, n3_out_pps=0)),
        (360, dict(n3_out_pps=0)),
        (370, dict(n3_out_pps=0)),
        (380, {}),
        (380, {}),
        (390, {}),
        (400, dict(upf=0)),
        (410, {}),
        (420, {}),
    ):
        values = normal | changes if changes is not None else {}
        yield f"demo +{second}s", Snapshot(values, {key: second + 1 for key in values})


def display(report, as_json):
    if as_json:
        print(json.dumps(report), flush=True)
        return
    print(f"[{report['time']}] {report['status'].upper()}", end="")
    if report["active"]:
        print("  " + ", ".join(f"{k} ({v}/2 recovery checks)" for k, v in report["active"].items()), end="")
    if report["unknown"]:
        print("  Unknown: " + ", ".join(report["unknown"]), end="")
    if report["waiting"]:
        print("  Awaiting positive evidence: " + ", ".join(report["waiting"]), end="")
    print()
    if "error" in report:
        print("  " + report["error"])
    if check := report.get("session_check"):
        print(f"  New PDU session · {check['state']}. {check['detail']}")
    if warning := report.get("forecast"):
        print(f"  Advisory · N3 {warning['direction']} down {warning['drop']}%. "
              f"At the current slope the rate could reach zero in {warning['seconds']} s.")
    memory = report.get("memory", {})
    if memory.get("storage") in ("unavailable", "write_failed"):
        print("  Local incident history unavailable. Monitoring continues in memory.")
    for group in report.get("investigations", []):
        names = ", ".join([group["lead"], *group["related"]])
        print(f"  {names} · {group['level']}. {group['reason']}")
    if report["metrics"]:
        print("  " + "  ".join(f"{k}={v:g}" for k, v in report["metrics"].items()))
    for event in report["events"]:
        if event["event"] == "opened":
            print(f"  OPENED {event['title']}. {event['meaning']}")
            print("  Observed: " + ", ".join(f"{k}={v:g}" for k, v in event["evidence"].items()))
            if finding := event.get("diagnosis"):
                print(f"  {finding['level'].capitalize()} · {finding['title']}. {finding['explanation']}")
                for record in finding["timeline"]:
                    when = datetime.fromtimestamp(record["time"], timezone.utc)
                    print(f"    {when:%H:%M:%S} UTC  {record['source']} · {record['message']}")
            print(f"  First check ({event['prioritized_by']}): {event['first_check']}")
            scope = {"association": "n4", "reachability": "n6"}.get(event["id"])
            outcome = (memory.get("repairs") or {}).get(scope)
            if outcome:
                print(f"  Earlier approvals · {outcome['committed']}/{outcome['approved']} committed. "
                      + outcome["advice"])
            print(f"  Recovery test: {event['recovery']}")
        else:
            print(f"  RECOVERED {event['id']} (2 fresh observations). {event['scope']}")
        print("  Open5GS: " + " ".join(event["sources"]))
    print(flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--history-dir", type=Path, default=DEFAULT_DIR, help="Incident directory for --watch")
    parser.add_argument("--no-history", action="store_true", help="Skip persistent history in --watch")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--demo", action="store_true", help="Replay a synthetic data test")
    mode.add_argument("--once", action="store_true", help="Check a single Prometheus snapshot")
    mode.add_argument("--watch", action="store_true", help="Poll until interrupted")
    parser.add_argument("--prometheus", default=os.getenv("PROMETHEUS_URL", "http://127.0.0.1:9090"))
    parser.add_argument("--interval", type=int, default=10, help="Seconds between polls")
    parser.add_argument("--min-ues", type=int, default=1, help="Registration floor, zero disables")
    parser.add_argument("--expect-data", action="store_true", help="Expect active sessions and bidirectional N3 traffic")
    parser.add_argument("--cloud-lab", action="store_true", help="Check lab N3 traffic, N4 association and UE-to-N6 reachability")
    parser.add_argument("--ai-port", type=int, help="Use a local llama.cpp server on this port")
    parser.add_argument("--json", action="store_true", help="Print one JSON object per poll")
    args = parser.parse_args()
    if args.interval < 1 or args.min_ues < 0:
        parser.error("Use a positive interval and a nonnegative registration floor")
    if args.ai_port is not None and not 1 <= args.ai_port <= 65535:
        parser.error("Invalid local inference port")
    if args.demo and args.cloud_lab:
        parser.error("Cloud lab checks require --once or --watch")
    if args.demo:
        monitor = Monitor(expect_data=True, ai_port=args.ai_port)
        for label, snapshot in demo():
            display({"time": label, **monitor.observe(snapshot)}, args.json)
        return 0
    if (args.expect_data or args.cloud_lab) and not args.min_ues:
        parser.error("A data test requires at least one expected UE")
    url = urlsplit(args.prometheus)
    if url.scheme not in ("http", "https") or not url.hostname or url.username is not None:
        parser.error("Provide an HTTP(S) Prometheus base URL without credentials")

    monitor = Monitor(args.min_ues, args.expect_data, args.ai_port, cloud_lab=args.cloud_lab)
    if args.watch:
        history = History.persistent(monitor, args.prometheus, None if args.no_history else args.history_dir, "watch")
    while True:
        report = {"time": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        try:
            snapshot = poll(args.prometheus, cloud_lab=args.cloud_lab)
        except TelemetryError as exc:
            report["error"] = str(exc)
            snapshot = Snapshot({}, {})
        if args.watch:
            history.observe(snapshot, int(time.time()))
            report.update(history.report)
        else:
            report.update(monitor.observe(snapshot))
        display(report, args.json)
        if args.once:
            if report["status"] == "clear" and report.get("session_check"):
                return {"passed": 0, "failed": 1}.get(report["session_check"]["state"], 2)
            return {"clear": 0, "incident": 1, "unknown": 2}[report["status"]]
        time.sleep(args.interval)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (BrokenPipeError, KeyboardInterrupt):
        pass
