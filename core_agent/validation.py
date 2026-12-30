"""Validate live dashboard advisories against later, independently monitored events."""

import argparse
import json
import os
import tempfile
import time
from pathlib import Path

from . import calibration as cal
from .labcheck import REQUIRED
from .memory import Checkpoint, DEFAULT_DIR
from .monitor import Monitor
from .risk import FAMILIES, PROFILES, WINDOW
from .runbooks import FUNCTIONS


MAX_GAP = 20
MAX_SIZE = 128_000
TARGETS = {"registration": ("registered",), "authentication": ("rejects_5m",),
           "association": ("smf_peers", "upf_peers"), "session": ("sessions",),
           "reachability": ("n6_success",), "traffic": ("n3_in_pps", "n3_out_pps")}
EXERCISES = {"n4_isolated": ("n4_restored",), "echo_disabled": ("echo_enabled",),
             "test_start": ("test_complete", "test_failed")}


def filename(checkpoint):
    path = checkpoint.path
    return path.with_name(path.name.replace("incidents-", "validation-"))


def valid(state):
    """Never expose arbitrary stored strings or impossible decisions to the UI."""
    def integer(n):
        return type(n) is int and 0 <= n <= 10**11

    def record(row, outcomes):
        if (not isinstance(row, dict) or set(row) != {"start", "closed", "policy", "votes", "signals", "outcome"}
                or not integer(row["start"]) or not 0 < row["start"] <= state["last"]
                or not integer(row["closed"]) or row["outcome"] not in outcomes
                or not isinstance(row["policy"], str) or row["policy"] not in PROFILES):
            return False
        for key, choices in (("votes", PROFILES), ("signals", FAMILIES)):
            values = row[key]
            if (not isinstance(values, list) or not all(isinstance(x, str) and x in choices for x in values)
                    or len(set(values)) != len(values)):
                return False
        if row["votes"] and ("default" not in row["votes"] or len(row["signals"]) < 2):
            return False
        if row["outcome"] == "pending":
            return not row["closed"]
        if not row["start"] <= row["closed"] <= state["last"]:
            return False
        age = row["closed"] - row["start"]
        if row["outcome"] in cal.FAULTS:
            return 0 < age <= cal.SPAN
        return row["outcome"] != "clear" or age >= cal.SPAN

    if (not isinstance(state, dict) or set(state) != set(cal.new_state())
            or not all(integer(state[k]) for k in ("version", "minute", "last", "completed", "excluded"))
            or state["version"] != 1 or state["minute"] > state["last"]):
        return False
    for key, count, limit, allowed in (("rows", "completed", cal.KEEP, (*cal.FAULTS, "clear")),
                                       ("skipped", "excluded", 12, cal.EXCLUDED)):
        rows = state[key]
        if (not isinstance(rows, list) or len(rows) != min(limit, state[count])
                or not all(record(row, allowed) for row in rows)
                or any(a["closed"] > b["start"] for a, b in zip(rows, rows[1:]))):
            return False
    pending = state["pending"]
    episodes = sorted(state["rows"] + state["skipped"], key=lambda r: r["start"])
    if pending is not None:
        if not record(pending, ("pending",)) or pending["policy"] != cal.selection(state)["policy"]:
            return False
        episodes.append(pending)
    return all(a["closed"] <= b["start"] for a, b in zip(episodes, episodes[1:]))


def read(path):
    with path.open("rb") as stream:
        raw = stream.read(MAX_SIZE + 1)
    if len(raw) > MAX_SIZE or not valid(state := json.loads(raw)):
        raise ValueError("Invalid validation checkpoint")
    return state


def save(path, state):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
        try:
            stream.write(json.dumps(state, separators=(",", ":"), allow_nan=False).encode())
            stream.flush()
            os.fsync(stream.fileno())
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)


def outcome(pending, report, sample, now):
    """A clear label needs full coverage. A positive needs a new service incident."""
    start = pending["start"]
    deadline = start + cal.SPAN
    for event in report["events"]:
        key = event["id"]
        if event["event"] != "opened" or key not in TARGETS:
            continue
        evidence = [sample.stamps[k] for k in TARGETS[key] if k in sample.stamps and
                    (key in ("registration", "authentication") or sample.values.get(k) == 0)]
        if not evidence or not start < int(min(evidence)) <= deadline or now > deadline:
            return "uncertain"
        return key
    if report["status"] != "clear":
        return "uncertain"
    if min(sample.stamps[k] for k in REQUIRED) >= deadline:
        return "clear"
    return None


def exercise_overlap(sample, since):
    """Keep ongoing drills and their signal history out of prospective scores."""
    if sample.trial:
        return True
    # Both five-minute assessments must start after the exercise ended.
    earliest = (since // 60 - WINDOW - 1) * 60
    for marker, endings in EXERCISES.items():
        started = sample.log_times.get(marker, 0)
        ended = max(sample.log_times.get(k, 0) for k in endings)
        if started > ended or (ended and ended >= earliest):
            return True
    return False


def observe(state, report, sample, stamp):
    """One open episode. A warning supersedes an unfinished quiet observation."""
    now = int(stamp)
    if now <= state["last"]:
        return
    previous = state["last"]
    state["last"] = now
    pending = state["pending"]
    reason = None
    if exercise_overlap(sample, pending["start"] if pending else now):
        reason = "exercise"
    elif any(nf in report["active"] for nf in FUNCTIONS):
        reason = "scrape"
    elif (not all(k in sample.values and 0 <= stamp - sample.stamps.get(k, 0) <= 15 for k in REQUIRED)
          or (pending and now - previous > MAX_GAP)):
        reason = "gap"
    risk = (report.get("prevention") or {}).get("risk")
    eligible = False
    if not reason and report["status"] == "clear":
        if not risk or risk["state"] == "learning" or not 0 <= now - risk["end"] < 60:
            reason = "gap"
        else:
            # An idle UE is expected. Missing counters cannot establish a quiet window.
            covered = {s["id"] for s in risk["signals"] if s["available"] or s.get("idle")}
            eligible = risk["state"] == "warning" or covered == FAMILIES.keys()
            if not eligible and not (pending and pending["votes"]):
                reason = "gap"
    if reason:
        if pending:
            cal.finish(state, now, reason)
        return
    if pending:
        result = outcome(pending, report, sample, now)
        if result:
            cal.finish(state, now, result)
            if result != "clear":
                return
    if not eligible or risk["end"] <= state["minute"]:
        return
    warning = risk["state"] == "warning"
    pending = state["pending"]
    if pending and pending["votes"]:
        return
    if not pending or warning:
        # Consume the forecast minute only when issued. The deadline can pass
        # several polls before the last required measurement catches up.
        state["minute"] = risk["end"]
        cal.issue(state, now, risk)


class Validator:
    """Single writer on the dashboard polling thread, separate from live decisions."""

    def __init__(self, checkpoint=None):
        self.path = filename(checkpoint) if checkpoint else None
        self.storage = "local" if self.path else "memory"
        self.state = cal.new_state()
        if self.path:
            try:
                self.state = read(self.path)
            except FileNotFoundError:
                pass
            except (OSError, ValueError, TypeError, RecursionError):
                self.storage = "unavailable"

    def update(self, report, sample, stamp):
        observe(self.state, report, sample, stamp)
        if self.path and self.storage != "unavailable":
            try:
                save(self.path, self.state)
                self.storage = "local"
            except OSError:
                self.storage = "write_failed"
        return cal.summary(self.state, self.storage)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prometheus", default=os.getenv("PROMETHEUS_URL", "http://127.0.0.1:9090"))
    parser.add_argument("--min-ues", type=int, default=1)
    parser.add_argument("--history-dir", type=Path, default=DEFAULT_DIR)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--demo", action="store_true", help="Print four synthetic calibration steps as JSON")
    args = parser.parse_args()
    if args.demo:
        from .validation_demo import replay
        print(json.dumps([frame["validation"] for frame in replay(int(time.time()))], allow_nan=False))
        return
    monitor = Monitor(args.min_ues, cloud_lab=True)
    checkpoint = Checkpoint(args.history_dir, args.prometheus, monitor)
    try:
        state = read(filename(checkpoint))
    except (OSError, ValueError, TypeError, RecursionError):
        parser.error("No readable live validation history for this dashboard source")
    result = cal.summary(state, "local")
    result["stale"] = not 0 <= time.time() - state["last"] <= 30
    if args.json:
        print(json.dumps(result, allow_nan=False))
    else:
        print(f"Live dashboard · {result['scored']} scored · {result['excluded']} excluded"
              + (" · stale" if result["stale"] else ""))
        for key in ("baseline", "shadow"):
            scores = result[key]
            print(f"{key} · {scores['tp']} hits · {scores['fp']} false alarms · {scores['fn']} misses")
        print("Shadow rule · " + PROFILES[result["selection"]["policy"]])


if __name__ == "__main__":
    main()
