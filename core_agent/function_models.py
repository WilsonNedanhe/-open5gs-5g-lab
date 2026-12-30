"""Independent service forecasts. No incident state, online training or controls."""

import json
from functools import lru_cache
from math import exp, isfinite, sqrt
from pathlib import Path
from statistics import median

from .risk import HORIZON, MIB, WINDOW, delta, setup
from .runbooks import FUNCTIONS


MODEL_FILE = Path(__file__).with_name("function_weights.json")
VERSION = 1
MIN_SUPPORT = 30
TARGETS = {
    "amf": ("Registration loss", "The AMF registered UE count reaches zero.", "registration"),
    "smf": ("PDU session loss", "The SMF session count reaches zero while UEs remain registered.", "session"),
    "upf": ("N3 return loss", "N3 egress stops while ingress continues with an active PDU session.", "traffic"),
    "pcf": ("Policy session loss", "The PCF reports zero policy sessions while a PDU session remains active.", "policy_session"),
}
CHECKS = {
    "amf": ("Compare gNB NG Setup and initial registration attempts with AMF and UDM rejects.",
            "A UE retry or a stopped simulator can look like access failure."),
    "smf": ("Compare UE request and accept times with SMF session logs and both PFCP peers.",
            "A delayed UE response or N4 interruption can also slow establishment."),
    "upf": ("Check the gNB and UPF GTP-U paths, then verify the private N6 return route.",
            "Uneven offered traffic or an N6 host problem can also reduce return packets."),
    "pcf": ("Compare SM policy association requests and responses in pcf.log and smf.log. Check policy releases.",
            "A delayed response or a legitimate policy release can change these aggregates."),
}
# Short names and units are part of the model schema. The vector order is
# checked on load so a changed feature cannot silently inherit another weight.
ROLE_KEYS = {"amf": ("failures",), "smf": ("latency", "timeouts"),
             "upf": ("return", "timeouts"), "pcf": ("policy",)}
RESOURCES = ("cpu", "files", "memory")
CAUSES = {
    "failures": "Registration retries may be accumulating on the access path.",
    "latency": "PDU establishment may be slowing down.",
    "timeouts": "A PFCP heartbeat interruption may be affecting N4.",
    "return": "The return path may be losing packets despite steady ingress.",
    "policy": "SM policy association responses may be lagging behind requests.",
    "cpu": "Sustained CPU demand may be delaying processing.",
    "files": "Connection growth may be using up the process file limit.",
    "memory": "Growing resident memory warrants a check for unreleased state.",
}


class Incomplete(ValueError):
    """This forecast cannot be supported by the current measurements."""


def feature(key, title, value, pressure):
    return dict(key=key, title=title, value=value, pressure=min(1., max(0., pressure)))


def process(rows, nf):
    limit = rows[0][nf, "limit"]
    if limit <= 0 or int(limit) != limit or any(
            r[nf, "limit"] != limit or not 0 <= r[nf, "open"] <= limit
            or int(r[nf, "open"]) != r[nf, "open"] or r[nf, "rss"] <= 0 for r in rows):
        raise Incomplete("Process measurements or limits changed.")
    cpu = min(r[nf, "cpu"] for r in rows[-2:])
    files = min(r[nf, "open"] / limit for r in rows[-2:])
    start = rows[0][nf, "rss"] / MIB
    growth = min(r[nf, "rss"] / MIB for r in rows[-2:]) - start
    return [feature("cpu", "CPU · 2 min floor", f"{cpu:.1%}", (cpu - .4) / .5),
            feature("files", "Open files · 2 min floor", f"{files:.1%}", (files - .4) / .5),
            feature("memory", "Memory growth · 5 min", f"{growth:+.1f} MiB", growth / max(16, .25 * start))]


def counter(rows, name):
    n = delta(rows, name)
    if n is None:
        raise Incomplete("A required event counter is missing or reset.")
    return n


def service(rows, nf, end):
    if nf == "amf":
        n = counter(rows, "failures")
        return [feature("failures", "Failed registrations · 5 min", str(n), n / 4)]
    if nf == "pcf":
        if rows[-1]["pcf", "policies"] == 0:
            raise Incomplete("The PCF already reports zero policy sessions. Confirm the count and check releases.")
        if any(r["pcf", "policies"] <= 0 or int(r["pcf", "policies"]) != r["pcf", "policies"] for r in rows):
            raise Incomplete("Waiting for continuous positive policy session counts.")
        counts = []
        for key in ("requests", "successes"):
            values = [r["pcf", key] for r in rows]
            if any(int(v) != v for v in values) or any(b < a for a, b in zip(values, values[1:])):
                raise Incomplete("Policy association counters reset or changed series.")
            counts.append(values[-1] - values[0])
        requested, accepted = counts
        value = f"{requested:g} requests · {accepted:g} successes" if any(counts) else "No activity"
        return [feature("policy", "SM policy associations · 5 min", value, (requested - accepted) / 4)]
    n = counter(rows, "timeouts")
    pfcp = feature("timeouts", "PFCP timeout reports · 5 min", str(n), n / 3)
    if nf == "smf":
        timing = setup(rows, end)
        if not timing["available"] and not timing.get("idle"):
            raise Incomplete("Waiting for a valid paired PDU setup timing.")
        seconds = timing["reading"]
        return [feature("latency", "Latest PDU setup · 5 min", timing["value"],
                        (seconds - .5) / 1.5 if seconds is not None else 0), pfcp]
    rx = [r["probe", "rx"] for r in rows]
    tx = [r["probe", "tx"] for r in rows]
    if min(*rx, *tx) <= 0 or any(abs(x / median(rx) - 1) > .2 for x in rx):
        raise Incomplete("N3 requires positive traffic and steady offered load.")
    ratios = [outgoing / incoming for incoming, outgoing in zip(rx, tx)]
    decline = 1 - max(ratios[-2:]) / median(ratios[:3])
    change = f"{-decline:+.1%}" if abs(decline) >= .0005 else "0.0%"
    return [feature("return", "N3 return ratio change", change, decline / .5), pfcp]


def measurements(nf, rows, end):
    """Use only the six completed readings that precede the forecast."""
    rows = rows[-WINDOW-1:]
    if len(rows) < WINDOW+1:
        raise Incomplete("Waiting for six complete minute readings.")
    last = rows[-1]
    try:
        for offset, r in enumerate(reversed(rows)):
            stamp = end - offset * 60
            if (("probe", "drill") in r or r["probe", "ok"] != 1 or r["probe", "echo"] != 1
                    or not 0 <= stamp - r["probe", "checked"] <= 15
                    or not 0 < r[nf, "boot"] == last[nf, "boot"] <= stamp or r[nf, "ok"] != 1
                    or not 0 < r["amf", "registered"] == last["amf", "registered"]
                    or not 0 < r["smf", "sessions"] == last["smf", "sessions"]
                    or r["smf", "peers"] != 1 or r["upf", "peers"] != 1):
                raise Incomplete("Waiting for a continuous healthy workload after a change or gap.")
        return service(rows, nf, end) + process(rows, nf)
    except KeyError:
        raise Incomplete("Waiting for six complete minute readings.") from None


def probability(weights, vector):
    return 1 / (1 + exp(-sum(w*x for w, x in zip(weights, (1, *vector), strict=True))))


def band(score):
    return min(3, int(score * 4))


def confidence(count, positives, warned):
    """Wilson interval for agreement in a separate synthetic calibration set."""
    if count < MIN_SUPPORT:
        return None
    correct = positives if warned else count - positives
    p, z = correct / count, 1.96
    center = p + z*z / (2*count)
    half = z * sqrt((p*(1-p) + z*z / (4*count)) / count)
    scale = 1 + z*z/count
    return dict(correct=correct, count=count, rate=p, low=max(0., (center-half)/scale),
                high=min(1., (center+half)/scale))


@lru_cache(maxsize=1)
def load_models():
    """Only accept a bounded, versioned numeric model from the installed package."""
    try:
        with MODEL_FILE.open("rb") as stream:
            raw = stream.read(16385)
        if len(raw) > 16384:
            return {}
        data = json.loads(raw)
        if type(data["version"]) is not int or data["version"] != VERSION:
            return {}
        models = data["models"]
        for nf in FUNCTIONS:
            model = models[nf]
            keys = [*ROLE_KEYS[nf], *RESOURCES]
            weights, bins = model["weights"], model["bins"]
            if (model["keys"] != keys or not isinstance(weights, list) or not isinstance(bins, list)
                    or len(weights) != len(keys)+1 or len(bins) != 4
                    or any(type(w) not in (int, float) or not isfinite(w) or abs(w) > 20 for w in weights)
                    or any(w < 0 for w in weights[1:])
                    or any(type(n) is not int or type(p) is not int or not 0 <= p <= n <= 1000000
                           for n, p in bins)):
                return {}
        return models
    except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError):
        return {}


OUTCOME_KEYS = dict(amf="registered", smf="sessions", upf="n3_out_pps", pcf="policies")


def occurred(nf, values):
    """A failure of a prerequisite or missing target is an unknown outcome."""
    if not values or values.get(nf) != 1:
        return None
    key = OUTCOME_KEYS[nf]
    if key not in values or (nf != "amf" and not values.get("registered")):
        return None
    if nf in ("pcf", "upf") and not values.get("sessions"):
        return None
    if nf == "upf" and not values.get("n3_in_pps"):
        return None
    return values[key] == 0


def context(nf, last):
    if nf == "upf":
        return f'{last["probe", "rx"]:.2f} in · {last["probe", "tx"]:.2f} out (pkt/s)'
    key, unit = {"amf": ("registered", "registered UE"), "smf": ("sessions", "PDU session"),
                 "pcf": ("policies", "policy session")}[nf]
    n = last[nf, key]
    return f"{n:g} {unit}" + ("" if n == 1 else "s")


def predict(nf, rows, end, model):
    title, target, guide = TARGETS[nf]
    check, alternative = CHECKS[nf]
    item = dict(id=nf, title=title, target=target, guide=guide, check=check, alternative=alternative,
                state="unavailable", score=None, confidence=None, evidence=[])
    if not model:
        return dict(item, reason="Model unavailable. Check the installed weights.")
    try:
        readings = measurements(nf, rows, end)
    except Incomplete as exc:
        return dict(item, reason=str(exc))
    weights = model["weights"]
    score = probability(weights, [r["pressure"] for r in readings])
    for r, w in zip(readings, weights[1:], strict=True):
        r["contribution"] = round(r["pressure"] * w, 4)
    lead = max(readings, key=lambda r: r["contribution"])
    reason = (CAUSES[lead["key"]] if score >= .25 else
              "No strong warning pattern in these readings. Abrupt changes can still occur.")
    return dict(item, state="elevated" if score >= .5 else "watch" if score >= .25 else "low",
                score=score, confidence=confidence(*model["bins"][band(score)], score >= .5),
                reason=reason, evidence=readings, context=context(nf, rows[-1]))


def assess(rows, end):
    models = load_models()
    items = [predict(nf, rows, end, models.get(nf)) for nf in FUNCTIONS]
    ready = sum(item["score"] is not None for item in items)
    return dict(end=end, horizon=HORIZON, synthetic_training=True, ready=ready,
                state="ready" if ready == len(items) else "partial", items=items)
