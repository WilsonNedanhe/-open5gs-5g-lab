"""Deterministic telemetry for isolated, forward-only Open5GS exercises."""

from random import Random
from statistics import median

from . import risk
from .maintenance import HORIZON, assess
from .monitor import Monitor
from .runbooks import FUNCTIONS
from .telemetry import Snapshot


VERSION = 1
ORIGIN = 3600
SIGNALS = (*FUNCTIONS, "n3")
PROFILES = {
    "ramp": "Sustained pressure",
    "noisy": "Uneven pressure",
    "ease": "Early relief",
    "boundary": "Threshold only",
    "sudden": "Abrupt fault",
    "spike": "Single spike",
    "steady": "Steady load",
    "gap": "Missing telemetry",
}


def trace(key, profile, rng):
    """Yield (synthetic minute, signal %, injected fault). Minute 0 ends the prefix."""
    n3 = key == "n3"
    start = 100 if n3 else rng.uniform(30, 39)
    sign = -1 if n3 else 1
    rate = rng.uniform(2.6, 3.6)
    initial = rate if profile in ("ramp", "noisy", "ease", "gap") else 0
    if profile == "boundary":
        initial = rng.uniform(1.6, 3.3)
    onset = rng.randint(10, HORIZON)
    for minute in range(-44, HORIZON + 3):
        delta = initial * max(0, 10 + minute)
        fault = onset <= minute <= HORIZON and profile in ("ramp", "noisy", "sudden")
        jitter = 0.6
        if profile == "noisy" and minute >= -10:
            jitter = 7
        if profile == "spike" and minute == -1:
            delta = 32
        if minute > 0 and profile == "ease":
            delta = initial * max(0, 10 - minute)
        if minute > 0 and profile == "boundary":
            delta = initial * 10 + 3 * minute
        if minute > HORIZON:
            delta = jitter = 0
        value = min(99 if not n3 else 105, max(5, start + sign * delta + rng.uniform(-jitter, jitter)))
        if n3 and fault:
            value = 0
        if profile == "gap" and minute == 5:
            value = None
        yield minute, round(value, 1) if value is not None else None, fault


def history_row(key, minute, value):
    row = {("probe", "ok"): 1, ("probe", "rx"): 100,
           ("probe", "tx"): value if key == "n3" else 100,
           ("probe", "echo"): 1, ("probe", "checked"): ORIGIN + minute * 60,
           ("amf", "registered"): 4, ("smf", "sessions"): 4,
           ("smf", "peers"): 1, ("upf", "peers"): 1}
    for nf in FUNCTIONS:
        row[nf, "boot"] = row[nf, "ok"] = 1
        row[nf, "limit"] = 1000
        row[nf, "open"] = round(value * 10) if nf == key else 32
    return row


def snapshot(key, minute, value, fault):
    if value is None:
        return Snapshot({}, {})
    values = dict(amf=1, smf=1, upf=1, pcf=1, registered=4, sessions=4,
                  rejects_5m=0, n3_in_pps=100, n3_out_pps=value if key == "n3" else 100,
                  smf_peers=1, upf_peers=1, n6_success=1)
    if fault:
        values["n3_out_pps" if key == "n3" else key] = 0
    return Snapshot(values, dict.fromkeys(values, ORIGIN + minute * 60))


def features(item):
    """The learner receives only evidence available at the forecast time."""
    sign = -1 if item["id"] == "n3" else 1
    recent = item["series"][-10:]
    roughness = sum(abs(b - a - item["slope"]) for a, b in zip(recent, recent[1:])) / 9
    return (1, int(item["state"] == "forecast"),
            sign * (item["current"] - item["boundary"]) / 40,
            sign * item["slope"] / 3, min(roughness / 4, 2))


def add_quality(row, stamp, *, timeouts=0, failures=0, latency=.35, observed=None, busy=None):
    row["probe", "timeouts"] = timeouts
    row["probe", "failures"] = failures
    row["probe", "setups"] = 1
    row["probe", "latency"] = latency
    row["probe", "observed"] = stamp if observed is None else observed
    for nf in FUNCTIONS:
        row[nf, "cpu"] = .84 if nf == busy else .08
        row[nf, "rss"] = 32 * risk.MIB


def synthetic_signals(history, item, rng):
    """Add context using observed drift only, before reading the first future sample."""
    recent = item["series"][-10:]
    direction = -1 if item["id"] == "n3" else 1
    pressure = direction * (median(recent[-3:]) - median(recent[:3])) >= 15
    # Deliberately include pressure that subsides and uncorroborated spikes.
    count = rng.choice((0, 1, 2, 2, 3) if pressure else (0, 0, 1))
    signals = rng.sample(list(risk.FAMILIES), count)
    busy = rng.choice(FUNCTIONS)
    rows = history[-7:]
    onset = rng.randint(-3, -1)
    for minute, row in enumerate(rows, -6):
        mark = signals if minute >= onset else ()
        stamp = ORIGIN + minute * 60
        add_quality(row, stamp, timeouts=int("pfcp" in mark), failures=2 * int("registration" in mark),
                    busy=busy if "resources" in mark else None,
                    latency=1.4 if "setup" in mark else .35)
        row["probe", "setups"] = minute + 7
    advisory = risk.assess(rows, ORIGIN)
    return dict(warning=advisory["state"] == "warning", signals=advisory["persistent"], votes=advisory["votes"])


def exercise(key, samples, *, context=None):
    samples = iter(samples)
    history = []
    for minute, value, _ in samples:
        history.append(history_row(key, minute, value))
        if minute == 0:
            break
    item = assess(key, history, ORIGIN)
    inputs = features(item)
    support = synthetic_signals(history, item, context) if context else None
    monitor = Monitor(cloud_lab=True)
    incident = "traffic" if key == "n3" else key
    opened = recovered = crossed = injected = None
    future = []
    complete = True
    for minute, value, fault in samples:
        future.append(value)
        report = monitor.observe(snapshot(key, minute, value, fault))
        if minute != len(future):
            complete = False
        if minute <= HORIZON:
            if fault and injected is None:
                injected = minute
            if value is None or incident in report["unknown"]:
                complete = False
            elif crossed is None and (value <= item["boundary"] if key == "n3" else value >= item["boundary"]):
                crossed = minute
        for event in report["events"]:
            if event["id"] != incident:
                continue
            if event["event"] == "opened" and minute <= HORIZON:
                opened = minute
            if event["event"] == "recovered":
                recovered = minute
    # A detector regression must never become a negative training example.
    complete = complete and len(future) >= HORIZON and opened == injected
    return dict(key=key, title=item["title"], inputs=inputs, incident=incident, support=support,
                forecast=item["state"] == "forecast", boundary=item["boundary"],
                due=(item["due"] - ORIGIN) // 60 if item["due"] else None,
                past=item["series"][-15:], future=future, complete=complete,
                crossed=crossed, opened=opened, injected=injected, recovered=recovered)


def batch(number, split, repeats=1):
    """New seeds for every round and split. All splits use the same scenario families."""
    cases = []
    context = Random(f"support/1/{number}") if split == "test" else None
    for repeat in range(repeats):
        for key in SIGNALS:
            for profile, title in PROFILES.items():
                rng = Random(f"{VERSION}/{number}/{split}/{repeat}/{key}/{profile}")
                case = exercise(key, trace(key, profile, rng), context=context)
                cases.append(dict(case, profile=profile, scenario=title))
    return cases
