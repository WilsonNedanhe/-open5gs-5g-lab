"""Explainable 15-minute risk advisory for the single-UE lab. No live actions."""

from .runbooks import FUNCTIONS


WINDOW = 5
HORIZON = 15
MIB = 1024 * 1024
# Each alternative tightens just one condition. None can add a live warning.
PROFILES = {
    "default": "Current rule",
    "pfcp": "2 heartbeat timeouts",
    "registration": "3 registration failures",
    "setup": "1.5 s PDU setup",
    "fresh": "2 fresh signals",
    "three": "3 persistent signals",
}
RAISED = {"pfcp": 2, "registration": 3, "setup": 1.5}
FAMILIES = {
    "pfcp": ("PFCP heartbeat", "association", "Check the SMF and UPF heartbeat logs and both N4 peer gauges."),
    "registration": ("Registration", "registration", "Compare initial registration failures with AMF rejects and NGAP events."),
    "setup": ("PDU setup", "session", "Compare the UE request and accept times with SMF and UPF session events."),
    "resources": ("Process load", "smf", "Check process CPU time, resident memory and open files against the workload."),
}


def signal(key, value, detail, alert=False, available=True, guide=None, reading=None):
    title, default, action = FAMILIES[key]
    return dict(id=key, title=title, value=value, detail=detail, alert=alert, available=available,
                guide=guide or default, action=action, reading=reading)


def contiguous(rows, end):
    """Never carry evidence across a guest restart, gap or controlled exercise."""
    if len(rows) < WINDOW + 1:
        return False
    for index, row in enumerate(rows):
        now = end - (len(rows) - 1 - index) * 60
        if (("probe", "drill") in row or row.get(("probe", "ok")) != 1
                or not 0 <= now - row.get(("probe", "checked"), -1) <= 15
                or row.get(("probe", "echo")) != 1):
            return False
        for nf in FUNCTIONS:
            boot = row.get((nf, "boot"), 0)
            if row.get((nf, "ok")) != 1 or not 0 < boot <= now or boot != rows[-1].get((nf, "boot")):
                return False
    last = rows[-1]
    return (last.get(("smf", "peers")) == last.get(("upf", "peers")) == 1
            and min(last.get(("amf", "registered"), 0), last.get(("smf", "sessions"), 0)) > 0)


def delta(rows, key):
    samples = [row.get(("probe", key)) for row in rows]
    if (any(v is None or v < 0 or int(v) != v for v in samples)
            or any(a > b for a, b in zip(samples, samples[1:]))):
        return None
    return int(samples[-1] - samples[0])


def setup(rows, end):
    row = rows[-1]
    latency, observed = row.get(("probe", "latency")), row.get(("probe", "observed"))
    count = delta(rows, "setups")
    if count is None or not row.get(("probe", "setups")):
        return signal("setup", "No sample", "Waiting for a paired request and accept.", available=False)
    if (observed is None or latency is None or not 0 < latency <= 60 or not 0 < observed <= end
            or int(observed) != observed):
        return signal("setup", "Unavailable", "No valid setup timing.", available=False)
    value = f"{latency * 1000:.0f} ms"
    if end - observed >= WINDOW * 60:
        return dict(signal("setup", "Idle", f"Last pair took {value} · outside the 5 min window.",
                           available=False), idle=True)
    return signal("setup", value, f"Latest request to accept · {end - int(observed)} s ago. Watch at 1 s.",
                  latency >= 1, reading=latency)


def resources(rows):
    """Several process symptoms still count as only one source of evidence."""
    peak = 0
    complete = True
    reasons, processes = [], []
    for nf in FUNCTIONS:
        try:
            cpu = [row[nf, "cpu"] for row in rows[-2:]]
            rss = [row[nf, "rss"] / MIB for row in rows]
            limit = rows[-1][nf, "limit"]
            if (min(rss) <= 0 or limit <= 0 or any(row[nf, "limit"] != limit
                    or not 0 <= row[nf, "open"] <= limit for row in rows[-2:])):
                complete = False
                continue
            fds = [row[nf, "open"] / limit for row in rows[-2:]]
        except KeyError:
            complete = False
            continue
        processes.append(dict(nf=nf.upper(), cpu=round(100 * cpu[-1], 2), memory=round(rss[-1], 1),
                              growth=round(rss[-1] - rss[0], 1), files=round(100 * fds[-1], 1)))
        peak = max(peak, cpu[-1])
        if min(cpu) >= .75:
            reasons.append((nf, f"{nf.upper()} CPU ≥75% of a core for 2 min"))
        if min(fds) >= .8:
            reasons.append((nf, f"{nf.upper()} descriptors ≥80% for 2 min"))
        if min(rss[-2:]) - rss[0] >= max(16, .25 * rss[0]):
            reasons.append((nf, f"{nf.upper()} resident memory up {rss[-1] - rss[0]:.0f} MiB"))
    if reasons:
        result = signal("resources", "Elevated", " · ".join(message for _, message in reasons),
                        True, guide=reasons[0][0])
    elif not complete:
        result = signal("resources", "Incomplete", "Missing process measurements.", available=False)
    else:
        result = signal("resources", f"{100 * peak:.1f}% CPU", "Peak CPU use across four functions. "
                        "No sustained memory or file pressure.")
    return dict(result, processes=processes)


def window(rows, end):
    if not contiguous(rows, end):
        return []
    signals = []
    for key, counter, threshold, label in (
            ("pfcp", "timeouts", 1, "timeout reports"),
            ("registration", "failures", 2, "failed initial registrations")):
        n = delta(rows, counter)
        if n is None:
            signals.append(signal(key, "Unavailable", "Counter missing or reset.", available=False))
        else:
            signals.append(signal(key, str(n), f"{label.capitalize()} in 5 min. Watch at {threshold}.", n >= threshold, reading=n))
    return signals + [setup(rows, end), resources(rows)]


def votes(previous, current, persistent, fresh):
    """Replay stricter rules using exactly the two windows available at issue."""
    if len(persistent) < 2 or not fresh:
        return []
    passed = ["default"]
    for key, limit in RAISED.items():
        retained = set(persistent)
        if key in retained and any(s["reading"] < limit for s in previous + current if s["id"] == key):
            retained.remove(key)
        if len(retained) >= 2 and retained.intersection(fresh):
            passed.append(key)
    if len(fresh) >= 2:
        passed.append("fresh")
    if len(persistent) >= 3:
        passed.append("three")
    return passed


def assess(rows, end):
    current = window(rows[-WINDOW-1:], end)
    earlier = [window(rows[-WINDOW-1-offset:-offset], end - offset * 60)
               for offset in range(6, 0, -1)] if current else [[]]
    previous = earlier[-1]
    for index, entry in enumerate(current):
        entry["trend"] = [int(group[index]["alert"]) if group and group[index]["available"] else None
                          for group in [*earlier, current]]
    active = [s["id"] for s in current if s["alert"]]
    persistent = [s["id"] for s in previous if s["alert"] and s["id"] in active]
    available = sum(s["available"] for s in current)
    # A rolling counter can stay elevated for five minutes after a single event.
    # At least one of the persistent sources must provide new corroboration.
    counters = {"pfcp": "timeouts", "registration": "failures", "setup": "setups"}
    fresh = [key for key in persistent if key == "resources" or delta(rows[-2:], counters[key])]
    if "setup" in fresh and rows[-1]["probe", "observed"] <= rows[-2]["probe", "observed"]:
        fresh.remove("setup")
    if not current:
        state, message = "learning", "Waiting for six continuous minute readings from the same healthy guest."
    elif len(persistent) >= 2 and fresh:
        state, message = "warning", "Multiple signals persisted across two readings. Review the next 15 minutes."
    elif len(persistent) >= 2:
        state, message = "watch", "The same events are still in the window. Waiting for new evidence."
    elif active:
        state, message = "watch", "Watch for two different signals to persist across consecutive readings."
    elif available < len(FAMILIES):
        state, message = "partial", "No combined warning on the available signals. Some evidence is missing or idle."
    else:
        state, message = "quiet", "No combined warning in the latest five minutes."
    return dict(state=state, message=message, end=end, horizon=HORIZON, available=available,
                active=active, persistent=persistent, fresh=fresh, signals=current,
                votes=votes(previous, current, persistent, fresh))
