"""Wait for two complete, independent observations of a working cloud lab."""

import argparse
import os
import time
from urllib.parse import urlsplit

from .monitor import Monitor
from .runbooks import FUNCTIONS
from .telemetry import TelemetryError, poll


REQUIRED = (*FUNCTIONS, "smf_peers", "upf_peers", "registered", "sessions", "rejects_5m",
            "n3_in_pps", "n3_out_pps", "n6_success")


def wait_ready(url, timeout):
    deadline = time.monotonic() + timeout
    # Ignore scrapes from a previous guest, even if still in the freshness window.
    start = time.time()
    previous = None
    message = ""
    while time.monotonic() < deadline:
        try:
            snapshot = poll(url, cloud_lab=True)
        except TelemetryError as exc:
            previous = None
            reason = str(exc)
        else:
            # Evaluate current readiness independently of incident history.
            report = Monitor(cloud_lab=True).observe(snapshot)
            if report["status"] != "clear":
                previous = None
                reason = "Pending checks: " + ", ".join([*report["active"], *report["unknown"]])
            elif report["session_check"] and report["session_check"]["state"] != "passed":
                previous = None
                reason = "New PDU session check · " + report["session_check"]["state"]
            elif any(snapshot.stamps[key] <= start for key in REQUIRED):
                previous = None
                reason = "Waiting for new lab measurements"
            elif previous is None:
                previous = snapshot.stamps
                reason = "First pass complete, waiting for independent measurements"
            elif all(snapshot.stamps[key] > previous[key] for key in REQUIRED):
                return snapshot.values
            else:
                reason = "Waiting for all measurements to advance"
        if reason != message:
            print(reason, flush=True)
            message = reason
        time.sleep(max(0, min(5, deadline - time.monotonic())))
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prometheus", default=os.getenv("PROMETHEUS_URL", "http://127.0.0.1:9090"))
    parser.add_argument("--timeout", type=int, default=180, help="Seconds to wait for readiness")
    args = parser.parse_args()
    url = urlsplit(args.prometheus)
    if url.scheme not in ("http", "https") or not url.hostname or url.username is not None:
        parser.error("Provide an HTTP(S) Prometheus base URL without credentials")
    if args.timeout < 1:
        parser.error("Use a positive timeout")
    values = wait_ready(args.prometheus, args.timeout)
    if values is None:
        print("Lab readiness timed out. Check the Compose services and Prometheus targets.")
        return 1
    print("Lab ready after two fresh checks. " + "  ".join(f"{k}={values[k]:g}" for k in REQUIRED))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
