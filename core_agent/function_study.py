"""Rebuild the advisory models and run an isolated, reproducible service study."""

import argparse
import json
from random import Random
from statistics import median

from . import drills, function_models as fm
from .runbooks import FUNCTIONS


PROFILES = ("steady", "burst", "resource", "service", "progressive", "relief", "abrupt", "gap")
# Scenario frequencies, including abrupt and benign lookalikes, are lab assumptions.
# Vary the strength of association between process load and service problems.
RESOURCE_CHANCE = dict(amf=.18, smf=.22, upf=.32, pcf=.17)
SERVICE_CHANCE = dict(amf=.63, smf=.58, upf=.68, pcf=.54)


def prefix(nf, end, profile, rng, load=None):
    """Generate only the evidence available at the decision time."""
    stressed = profile in ("progressive", "relief", "resource", "burst", "gap")
    symptomatic = profile in ("progressive", "relief", "service", "burst", "gap")
    cpu, files, memory = [rng.uniform(.4, 1.) if stressed else rng.uniform(0, .18) for _ in range(3)]
    role = rng.uniform(.35, 1.) if symptomatic else rng.uniform(0, .18)
    heartbeat = rng.choice((0, 1, 2, 3)) if symptomatic else 0
    idle = not symptomatic and rng.random() < .6
    if load is not None:
        # A noisy process response accompanies the service-specific stress.
        cpu, files, memory, role = [max(0, min(1, rng.gauss(x, .13))) for x in load]
        heartbeat = round(rng.random() * 3 * role)
        idle = role < .2 and rng.random() < .7
    rows = []
    for i in range(fm.WINDOW + 1):
        minute = i - fm.WINDOW
        stamp = end + minute * 60
        fraction = i / fm.WINDOW if profile != "burst" else int(minute == 0)
        r = drills.history_row("amf", minute, 4)
        r["probe", "checked"] = stamp
        drills.add_quality(r, stamp, failures=round(4*role*fraction) if nf == "amf" else 0,
                           timeouts=round(heartbeat*fraction) if nf in ("smf", "upf") else 0,
                           latency=.35+1.8*role*fraction if nf == "smf" else .35,
                           observed=end-600 if idle else stamp)
        r["probe", "setups"] = 1 if idle else i+1
        r["pcf", "policies"] = 4
        r["pcf", "requests"] = 4 + (round(4*role*fraction) if nf == "pcf" else 0)
        r["pcf", "successes"] = 4
        if nf == "upf":
            r["probe", "tx"] = 100 * (1 - .65*role*fraction)
        r[nf, "cpu"] = .09 + cpu*fraction
        r[nf, "open"] = round(80 + files*910*fraction)
        r[nf, "rss"] = round((32 + 26*memory*fraction) * fm.MIB)
        rows.append(r)
    return rows


def observation(nf, fault):
    values = dict(drills.snapshot("amf", 0, 10, False).values, policies=4)
    if fault:
        values[{"amf": "registered", "smf": "sessions", "upf": "n3_out_pps", "pcf": "policies"}[nf]] = 0
        if nf == "amf":
            values["sessions"] = 0
        if nf in ("amf", "smf"):
            values.update(n3_in_pps=0, n3_out_pps=0)
    return values


def occurred(nf, values):
    """A failure of a prerequisite or missing target is an unknown outcome."""
    if not values or values.get(nf) != 1:
        return None
    key = {"amf": "registered", "smf": "sessions", "upf": "n3_out_pps", "pcf": "policies"}[nf]
    if key not in values or (nf != "amf" and not values.get("registered")):
        return None
    if nf in ("pcf", "upf") and not values.get("sessions"):
        return None
    if nf == "upf" and not values.get("n3_in_pps"):
        return None
    return values[key] == 0


def outcome(nf, future):
    for minute in range(1, fm.HORIZON + 1):
        result = occurred(nf, next(future, None))
        if result is None:
            return None
        if result:
            return minute
    return 0


def challenges(nf, split, repeats):
    for i in range(repeats):
        for profile in PROFILES:
            # Progression and relief have identical prefixes. Only the future differs.
            seed = f"nf/{fm.VERSION}/{nf}/{split}/{i}"
            family = "progressive" if profile == "relief" else profile
            rows = prefix(nf, drills.ORIGIN, profile, Random(f"{seed}/history/{family}"))
            vector = [r["pressure"] for r in fm.measurements(nf, rows, drills.ORIGIN)]
            future = Random(f"{seed}/future/{profile}")
            p = {"progressive": 1, "abrupt": 1, "service": SERVICE_CHANCE[nf],
                 "resource": RESOURCE_CHANCE[nf]}.get(profile, 0)
            onset = future.randint(2, fm.HORIZON) if future.random() < p else None
            values = (None if profile == "gap" and t == 1 else observation(nf, t == onset)
                      for t in range(1, fm.HORIZON + 1))
            delay = outcome(nf, values)
            if delay is not None:
                yield vector, delay


def variable(nf, split, repeats):
    """A varying load can persist, subside or progress beyond a simulated limit."""
    for i in range(repeats):
        seed = f"variable/{fm.VERSION}/{nf}/{split}/{i}"
        past = Random(seed + "/history")
        service = past.random()
        # Service and local process pressure sometimes diverge.
        resources = past.random() if past.random() < .4 else service
        loads = [resources * past.uniform(.5, 1.25) for _ in range(3)] + [service]
        rows = prefix(nf, drills.ORIGIN, "varying", past, loads)
        vector = [r["pressure"] for r in fm.measurements(nf, rows, drills.ORIGIN)]
        future = Random(seed + "/future")
        share = RESOURCE_CHANCE[nf]
        pressure = (1-share)*service + share*resources
        drift = (pressure-.45)*.07
        def advance():
            level = pressure
            for _ in range(fm.HORIZON):
                level = max(0, level + future.gauss(drift, .08))
                yield observation(nf, level >= 1.12)
        yield vector, outcome(nf, advance())


def cases(nf, split, repeats):
    yield from challenges(nf, split, repeats)
    yield from variable(nf, split, repeats * 12)


def fit(nf):
    training = list(cases(nf, "train", 180))
    weights = [0.] * (1 + len(training[0][0]))
    # Project the slopes after each update. More pressure must never lower risk.
    rng = Random(f"nf/{fm.VERSION}/{nf}/order")
    for epoch in range(24):
        rng.shuffle(training)
        step = .06 / (1+epoch*.25)
        for vector, delay in training:
            residual = int(delay > 0) - fm.probability(weights, vector)
            weights[0] += step*residual
            for i, value in enumerate(vector, 1):
                weights[i] = max(0., weights[i] + step*(value*residual - .002*weights[i]))
    weights = [round(w, 8) for w in weights]
    bins = [[0, 0] for _ in range(4)]
    for vector, delay in cases(nf, "calibrate", 120):
        counts = bins[fm.band(fm.probability(weights, vector))]
        counts[0] += 1
        counts[1] += delay > 0
    return dict(keys=[*fm.ROLE_KEYS[nf], *fm.RESOURCES], weights=weights, bins=bins)


def build():
    return dict(version=fm.VERSION, models={nf: fit(nf) for nf in FUNCTIONS})


def benchmark(nf, model, source=cases, repeats=100, split="test"):
    sample = list(source(nf, split, repeats))
    counts = dict(tp=0, fp=0, tn=0, fn=0)
    losses, leads = [], []
    for vector, delay in sample:
        score = fm.probability(model["weights"], vector)
        losses.append((score - int(delay > 0))**2)
        if score >= .5:
            counts["tp" if delay else "fp"] += 1
            if delay:
                leads.append(delay)
        else:
            counts["fn" if delay else "tn"] += 1
    tp = counts["tp"]
    return dict(**counts, scored=len(sample), excluded=repeats,
                precision=tp/(tp+counts["fp"]) if tp+counts["fp"] else None,
                recall=tp/(tp+counts["fn"]), median_lead_minutes=median(leads) if leads else None,
                brier=sum(losses)/len(sample))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--models", action="store_true", help="Print reproducible weights and calibration counts")
    parser.add_argument("--audit", action="store_true", help="Score the fixed models on a separate evaluation seed")
    args = parser.parse_args()
    if args.models:
        result = build()
    else:
        models = fm.load_models()
        if not models:
            parser.error("The packaged model set is unavailable")
        split = "audit" if args.audit else "test"
        result = dict(synthetic=True, version=fm.VERSION, horizon=fm.HORIZON, split=split,
                      functions={nf: benchmark(nf, models[nf], split=split) for nf in FUNCTIONS},
                      challenge_subset={nf: benchmark(nf, models[nf], challenges, split=split) for nf in FUNCTIONS})
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
