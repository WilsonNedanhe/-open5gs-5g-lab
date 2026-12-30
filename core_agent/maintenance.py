"""Advisory capacity and N3 forecasts from completed cloud-lab minutes."""

from math import ceil, isfinite
from statistics import median

from . import function_models, ranges, risk
from .labcheck import REQUIRED
from .runbooks import FUNCTIONS
from .telemetry import TelemetryError


LOOKBACK = 30
HORIZON = 15
ORDER = ("breach", "forecast", "checking", "watch", "pending", "recovered", "stable", "learning")
ACTIONS = {
    "amf": "Compare AMF sockets with connected gNBs and registered UEs. Check amf.log for repeated NGAP connections.",
    "smf": "Compare SMF sockets with PDU sessions and PFCP peers. Check smf.log for repeated connections or session churn.",
    "upf": "Compare UPF sockets with PFCP sessions and N3 traffic. Review upf.log for tunnel or peer churn.",
    "pcf": "Compare PCF sockets with policy sessions. Review pcf.log for repeated SBI connections or failed releases.",
    "n3": "Confirm the offered load with the traffic generator. Compare UPF and gNB GTP-U counters, then check the private N6 return path.",
}


def point(key, row, stamp):
    """A new identity, failed scrape, exercise or missing minute breaks the series."""
    if ("probe", "drill") in row or row.get(("probe", "ok")) != 1:
        return None
    try:
        if key != "n3":
            used, limit, boot = (row[key, field] for field in ranges.PROCESS)
            if (row[key, "ok"] == 1 and 0 <= used <= limit and limit > 0 and boot > 0
                    and int(used) == used and int(limit) == limit):
                return (boot, limit), 100 * used / limit, used
        else:
            rx, tx = row["probe", "rx"], row["probe", "tx"]
            load = row["amf", "registered"], row["smf", "sessions"]
            if (min(*load, rx, tx) > 0 and 0 <= stamp - row["probe", "checked"] <= 15
                    and row["smf", "peers"] == row["upf", "peers"] == row["probe", "echo"] == 1
                    and all(row[nf, "ok"] == 1 for nf in FUNCTIONS)):
                identity = (*load, row["upf", "boot"], row["smf", "boot"])
                ratio = 100 * tx / rx
                if all(v > 0 and int(v) == v for v in identity) and isfinite(ratio) and ratio < 1e12:
                    return identity, ratio, rx
    except KeyError:
        pass
    return None


def consistent(values):
    center = median(values)
    return center > 0 and all(0.8 * center <= x <= 1.2 * center for x in values)


def estimate(key, values, context, episode=None):
    """Compare 20 baseline minutes with the last 10. Never use future points."""
    base, recent = values[-LOOKBACK:-10], values[-10:]
    reference = episode["reference"] if episode else median(base)
    n3 = key == "n3"
    if n3 and not episode and (not consistent(base) or not consistent(context[-LOOKBACK:])):
        return None
    boundary = reference / 2 if n3 else 80
    # Orient both series toward increasing risk. The median pairwise slope
    # (Theil–Sen) limits the influence of a single unusual reading.
    sign = -1 if n3 else 1
    slope = median((b - a) / (j - i) for i, a in enumerate(recent)
                   for j, b in enumerate(recent) if j > i)
    remaining = sign * (boundary - recent[-1])
    moving = sum(sign * (b - a) > 0 for a, b in zip(recent, recent[1:]))
    drift = sign * (recent[-1] - recent[0])
    minutes = None
    if remaining <= 0:
        minutes = 0
    elif (moving >= 7 and drift >= (0.1 * reference if n3 else 5)
          and slope * sign > 0 and remaining <= slope * sign * HORIZON):
        minutes = ceil(remaining / (slope * sign))
    return dict(reference=reference, boundary=boundary, slope=slope, minutes=minutes)


def assess(key, rows, end):
    """Walk forward, freeze the warning boundary and verify improvement separately."""
    values, context = [], []
    identity = previous = episode = closed = fit = None
    n3 = key == "n3"
    for index, row in enumerate(rows):
        stamp = end - (len(rows) - 1 - index) * 60
        sample = point(key, row, stamp)
        if not sample or identity != sample[0]:
            values, context = [], []
            identity = previous = episode = closed = fit = None
        if not sample:
            continue
        identity, value, extra = sample
        values.append(value)
        context.append(extra)
        if len(values) < LOOKBACK:
            continue
        if episode and n3 and not 0.8 * episode["ingress"] <= extra <= 1.2 * episode["ingress"]:
            episode = previous = closed = None
        fit = estimate(key, values, context, episode)
        if not episode and fit and fit["minutes"] is not None and previous and previous["minutes"] is not None:
            episode = dict(since=stamp, boundary=fit["boundary"], reference=fit["reference"],
                           ingress=median(context[-LOOKBACK:]) if n3 else None,
                           predicted=stamp + fit["minutes"] * 60 if fit["minutes"] else None,
                           crossed=None, passes=0)
            closed = None
        previous = fit
        if not episode:
            continue
        reached = value <= episode["boundary"] if n3 else value >= episode["boundary"]
        if reached and not episode["crossed"]:
            episode["crossed"] = stamp
        safe = (value >= 0.8 * episode["reference"] and value >= values[-2] if n3
                else value < 70 and value <= values[-2])
        # A forecast is not a failure. A safe return needs two later readings.
        episode["passes"] = episode["passes"] + 1 if safe and stamp > episode["since"] else 0
        if episode["passes"] == 2:
            closed = dict(episode, cleared=stamp)
            episode = previous = None

    result = dict(id=key, title="N3 return ratio" if n3 else key.upper() + " descriptors",
                  state="learning", samples=len(values), series=[round(v, 3) for v in values],
                  current=round(values[-1], 3) if values else None, action=ACTIONS[key],
                  verify=("Confirm two non-decreasing minutes at or above 80% of the original ratio with steady ingress."
                          if n3 else "Confirm two non-increasing minutes below 70% of the process limit."),
                  baseline=None, boundary=None if n3 else 80, slope=None, due=None, episode=None)
    if values and not n3:
        result.update(used=int(context[-1]), limit=int(identity[1]))
    if fit and len(values) > LOOKBACK:
        result.update(state="pending" if fit["minutes"] is not None else "stable",
                      baseline=round(fit["reference"], 3),
                      boundary=round(fit["boundary"], 3), slope=round(fit["slope"], 3))
    if closed and (end - closed["cleared"] > 300 or (fit and fit["minutes"] is not None)):
        closed = None
    if episode or closed:
        evidence = episode or closed
        result.update(episode=evidence, baseline=round(evidence["reference"], 3),
                      boundary=round(evidence["boundary"], 3))
        if not episode:
            result["state"] = "recovered"
        elif episode["passes"]:
            result["state"] = "checking"
        elif reached:
            result["state"] = "breach"
        elif fit and fit["minutes"]:
            result.update(state="forecast", due=end + fit["minutes"] * 60)
        else:
            result["state"] = "watch"
    return result


def analyze(rows, end):
    items = [assess(key, rows, end) for key in (*FUNCTIONS, "n3")]
    items.sort(key=lambda item: (ORDER.index(item["state"]), item["due"] or 0))
    attention = sum(i["state"] in ("breach", "forecast", "checking", "watch") for i in items)
    ready = sum(i["state"] != "learning" for i in items)
    return dict(state="attention" if attention else "ready" if ready == len(items) else "partial",
                end=end, horizon=HORIZON, required=LOOKBACK + 1, ready=ready, attention=attention, items=items,
                risk=risk.assess(rows, end), functions=function_models.assess(rows, end))


class Maintenance:
    """One range request per completed minute per live observer. No write path."""

    def __init__(self, url):
        self.url = url
        self.cached = None
        self.workload = None

    def observe(self, report, sample, now):
        end = int(now // 60) * 60
        paused = {"state": "paused", "end": end}
        if self.cached is not None and end < self.cached["end"]:
            return paused
        if (report["status"] != "clear" or sample.trial
                or any(not 0 <= now - sample.stamps.get(k, 0) <= 15 for k in REQUIRED)):
            self.cached = paused
            return paused
        if self.cached is None or end != self.cached["end"]:
            try:
                rows = ranges.read(self.url, end)
                self.workload = rows[-1].get(("amf", "registered")), rows[-1].get(("smf", "sessions"))
                self.cached = analyze(rows, end)
            except TelemetryError:
                self.cached = {"state": "unavailable", "end": end}
        # A new workload can arrive before the next historical query.
        if ("items" in self.cached and None not in self.workload
                and self.workload != (sample.values.get("registered"), sample.values.get("sessions"))):
            self.cached = paused
        return self.cached
