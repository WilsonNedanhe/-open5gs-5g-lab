"""Read-only, bounded history of disposable lab exercises. No live training data."""

import json
from collections import Counter
from statistics import median

from . import access_faults, trial_results
from .policy_status import FINISHED

LIMIT = 32
CLOSED = (*FINISHED, "interrupted")
RUNNING = {"provisioning": 200, "baseline": 45, "testing": 245, "cleanup": 110}
ADVICE = {
    "configuration": "Review the guest configuration and verify every required UE profile before another trial.",
    "unconfirmed": "Compare the guest acknowledgements with the controller journal. Check serial delivery before retrying.",
    "access": "Check the new UE authentication, session and HTTP evidence, then verify release and original service.",
    "unverified": "Check both HTTP replies through the UE, then the later echo and the N3 packet counters.",
    "rolled_back": "Review the tentative service readings and guest rollback before another repair.",
    "interrupted": "Inspect the guest state and the last journal entry before starting a fresh guest.",
    "telemetry": "Restore fresh probe and Prometheus readings before another trial.",
    "duplicate": "Check for another controller and prepare an unused guest.",
    "storage": "Check journal permissions and free space before another trial.",
    "cancelled": "Confirm the guest state and obtain fresh authorization.",
    "expired": "Review readiness and command timing against the original approval window.",
    "baseline": "Check the UE, both PFCP peers and all four forecasts on a fresh guest.",
}


def load(path, limit):
    with path.open("rb") as stream:
        data = stream.read(limit+1)
    if len(data) > limit:
        raise ValueError("Oversized trial record")
    return json.loads(data)


def closed(row, scope, now):
    if not isinstance(row, dict) or row.get("stage") not in CLOSED:
        return False
    # An interrupted entry was an active snapshot when its controller stopped.
    check = dict(row, stage="baseline") if row["stage"] == "interrupted" else row
    if not trial_results.valid(check, scope) or row["updated"] > now:
        return False
    times = [row[k] for k in ("issued", "frozen", "injected", "detected", "applied",
                             "committed", "http_first", "http_second", "final_probe", "updated") if row[k]]
    return (times == sorted(times) and (not row["injected"] or 0 < row["frozen"] < row["injected"])
            and (not row["detected"] or row["injected"] > 0)
            and (not row["applied"] or row["detected"] > 0)
            and (not row["committed"] or row["applied"] > 0))


def records(directory, scope, now, current):
    """Merge the last snapshot once, including during an atomic archive rotation."""
    try:
        rows = load(directory / f"{scope}-history.json", LIMIT*4096)
    except FileNotFoundError:
        rows = []
    if (not isinstance(rows, list) or len(rows) > LIMIT
            or not all(closed(r, scope, now) for r in rows)
            or any(a["updated"] >= b["issued"] for a, b in zip(rows, rows[1:]))):
        raise ValueError("Inconsistent history")
    if current:
        row = {k: v for k, v in current.items() if k != "previous"}
        if row["stage"] == "unavailable" or row["updated"] > now:
            raise ValueError("Unreadable latest trial")
        if rows and row == rows[-1]:
            return rows
        if rows and rows[-1]["updated"] >= row["issued"]:
            raise ValueError("Overlapping attempts")
        if row["stage"] in CLOSED:
            if not closed(row, scope, now):
                raise ValueError("Inconsistent outcome")
            rows.append(row)
    return rows[-LIMIT:]


def describe(rows):
    injected = [r for r in rows if r["injected"]]
    good = [r for r in injected if r["stage"] == "verified"]
    # Keep legacy repair timings comparable when a second UE is also required.
    def duration(row):
        return (row["access"]["original"] if "access" in row else row["updated"]) - row["injected"]

    durations = [duration(r) for r in good]
    fresh = [r for r in injected if r.get("access", {}).get("requested")]
    counts = Counter(r["stage"] for r in injected)
    failures = [r for r in rows if r["stage"] != "verified"]
    findings = {r["issued"]: access_faults.diagnose(r) for r in failures}

    def signature(row):
        finding = findings[row["issued"]]
        if finding:
            return finding["stage"], finding["code"]
        return row["stage"], row["reason"]

    last = failures[-1] if failures else None
    lesson = None
    if last:
        key = last["stage"] if last["stage"] in ADVICE else last["reason"]
        if last["reason"] == "access":
            key = "access"
        lesson = dict(stage=last["stage"], reason=last["reason"], updated=last["updated"],
                      occurrences=sum(signature(r) == signature(last) for r in failures),
                      advice=ADVICE.get(key, "Review the preflight, fault evidence and approval window."))
        if finding := findings[last["issued"]]:
            lesson.update(advice=f'{finding["title"]} · {finding["detail"]} {finding["advice"]}')
    return dict(attempts=len(rows), injected=len(injected), verified=len(good),
                excluded=len(rows)-len(injected), counts=dict(counts),
                fresh_attempts=len(fresh), fresh_verified=sum(r["stage"] == "verified" for r in fresh),
                median_seconds=median(durations) if durations else None,
                slowest_seconds=max(durations, default=None),
                streak=sum(1 for r in good if not last or r["issued"] > last["updated"]),
                hold=bool(rows and rows[-1]["stage"] != "verified"), lesson=lesson,
                timeline=[dict(stage=r["stage"], reason=r["reason"], at=r["updated"],
                               finding=f["detail"] if (f := findings.get(r["issued"])) else None,
                               injected=bool(r["injected"]),
                               seconds=duration(r) if r["stage"] == "verified" else None,
                               assurance_seconds=r["updated"]-r["injected"]
                               if "access" in r and r["stage"] == "verified" else None)
                          for r in reversed(rows)])


def series(directory, now):
    """Load private local progress, including the identifier needed for withdrawal."""
    try:
        row = load(directory / "series.json", 1024)
    except FileNotFoundError:
        return None
    if (not isinstance(row, dict) or set(row) != {"id", "plan", "step", "verified", "stage", "started", "updated"}
            or not isinstance(row["plan"], list) or not 2 <= len(row["plan"]) <= 4
            or any(s not in trial_results.SCOPES for s in row["plan"])
            or row["stage"] not in (*RUNNING, "complete", "stopped", "cancelled")
            or any(type(row[k]) is not int for k in ("id", "step", "verified", "started", "updated"))
            or not 0 < row["id"] < 2**64 or not 0 < row["started"] <= row["updated"] <= now
            or not 1 <= row["step"] <= len(row["plan"])
            or row["verified"] not in (row["step"]-1, row["step"])
            or row["stage"] in ("provisioning", "baseline", "testing") and row["verified"] != row["step"]-1
            or row["stage"] == "cleanup" and row["verified"] != row["step"]
            or row["stage"] == "complete" and row["verified"] != len(row["plan"])):
        raise ValueError("Invalid series")
    if row["stage"] in RUNNING and now-row["updated"] > RUNNING[row["stage"]]:
        row["stage"] = "interrupted"
    return row


ERRORS = (OSError, TypeError, ValueError, RecursionError, KeyError)


def report(directory, now, latest=None):
    if latest is None:
        latest = trial_results.read(directory, now)
    paths = {}
    verified = []
    for scope in trial_results.SCOPES:
        try:
            rows = records(directory, scope, now, latest.get(scope))
            paths[scope] = describe(rows)
            verified.extend((r["issued"], r["updated"], scope) for r in rows if r["stage"] == "verified")
        except ERRORS:
            paths[scope] = dict(unavailable=True, hold=True)
    try:
        progress = series(directory, now)
        if progress:
            progress.pop("id")
            # A progress counter alone cannot establish that a repair succeeded.
            # The series holds the controller lock, so these checks must be ordered.
            runs = [(a, b, scope) for a, b, scope in sorted(verified)
                    if progress["started"] <= a and b <= progress["updated"]]
            expected = progress["plan"][:progress["verified"]]
            if ([scope for _, _, scope in runs[:len(expected)]] != expected
                    or progress["stage"] == "complete" and len(runs) != len(expected)
                    or any(a[1] >= b[0] for a, b in zip(runs, runs[1:]))):
                raise ValueError("Series lacks matching verified trials")
    except ERRORS:
        progress = {"stage": "unavailable"}
    return dict(paths=paths, series=progress, limit=LIMIT)
