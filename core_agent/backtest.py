"""Replay up to 12 hours of cloud lab history, one minute at a time."""

import argparse
import json
import os
import time
from statistics import median
from urllib.parse import urlsplit

from . import ranges
from .maintenance import HORIZON, assess
from .runbooks import FUNCTIONS
from .telemetry import TelemetryError


def score(key, rows, end):
    """Score the first forecast per watch against the next 15 observed minutes."""
    counts = dict(assessed=0, forecasts=0, crossed=0, elapsed=0, incomplete=0, median_lead_min=None)
    leads = []
    pending = None
    watching = False
    for index in range(len(rows)):
        stamp = end - 60 * (len(rows) - 1 - index)
        # The estimator cannot see any data beyond this decision time.
        prefix = rows[max(0, index + 1 - ranges.MINUTES):index + 1]
        item = assess(key, prefix, stamp)
        state = item["state"]
        if state != "learning":
            counts["assessed"] += 1
        if pending:
            start, threshold = pending
            if state == "learning":
                counts["incomplete"] += 1
                pending = None
            elif (item["current"] <= threshold if key == "n3" else item["current"] >= threshold):
                counts["crossed"] += 1
                leads.append(index - start)
                pending = None
            elif index - start >= HORIZON:
                counts["elapsed"] += 1
                pending = None
        if state in ("stable", "learning", "recovered"):
            watching = False
        elif state == "forecast" and not watching and not pending:
            watching = True
            pending = index, item["episode"]["boundary"]
            counts["forecasts"] += 1
    if pending:
        counts["incomplete"] += 1
    if leads:
        counts["median_lead_min"] = median(leads)
    return counts


def replay(url, hours, end):
    targets, rows = {}, []
    for offset in reversed(range(hours)):
        rows.extend(ranges.read(url, end - offset * 3600, targets))
    return {"end": end, "minutes": len(rows), "horizon": HORIZON,
            "signals": {key: score(key, rows, end) for key in (*FUNCTIONS, "n3")}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hours", type=int, choices=range(1, 13), default=6)
    parser.add_argument("--prometheus", default=os.getenv("PROMETHEUS_URL", "http://127.0.0.1:9090"))
    args = parser.parse_args()
    url = urlsplit(args.prometheus)
    if url.scheme not in ("http", "https") or not url.hostname or url.username is not None:
        parser.error("Use an HTTP(S) Prometheus URL without credentials")
    try:
        result = replay(args.prometheus, args.hours, int(time.time() // 60) * 60)
    except TelemetryError as exc:
        print(str(exc))
        return 1
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
