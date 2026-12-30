"""Score independent 15-minute forecasts against subsequent service measurements."""

import argparse
import json
import os
import time
from pathlib import Path
from statistics import median

from . import function_models as fm
from .memory import Checkpoint, DEFAULT_DIR
from .monitor import Monitor
from .runbooks import FUNCTIONS
from .validation import MAX_GAP, MAX_SIZE, exercise_overlap, save


SPAN = fm.HORIZON * 60
KEEP = 96
PRIOR = 8
MIN_CASES = 8
MIN_EACH = 2
REASONS = ("gap", "scrape", "dependency", "exercise", "timing")
NEEDED = {
    "amf": ("amf", "registered"),
    "smf": ("amf", "registered", "smf", "sessions"),
    "upf": ("amf", "registered", "smf", "sessions", "upf", "n3_in_pps", "n3_out_pps"),
    "pcf": ("amf", "registered", "smf", "sessions", "pcf", "policies"),
}


def new_state():
    return dict(version=1, model=fm.VERSION, last=0,
                functions={nf: dict(minute=0, pending=None, completed=0, rows=[],
                                    excluded=dict.fromkeys(REASONS, 0)) for nf in FUNCTIONS})


def learn(rows, score):
    """Shrink the observed event rate toward this forecast. Use only earlier outcomes."""
    matched = [r for r in rows if fm.band(r["score"]) == fm.band(score)]
    n = len(matched)
    faults = sum(r["fault"] for r in matched)
    ready = n >= MIN_CASES and min(faults, n - faults) >= MIN_EACH
    adjusted = (PRIOR * score + faults) / (PRIOR + n) if ready else score
    return dict(samples=n, faults=faults, learned=ready, shadow=adjusted)


def scores(rows, key):
    tp = fp = fn = tn = 0
    lead, errors = [], []
    for r in rows:
        errors.append((r[key] - r["fault"])**2)
        if r[key] >= .5:
            if r["fault"]:
                tp += 1
                lead.append(r["closed"] - r["start"])
            else:
                fp += 1
        elif r["fault"]:
            fn += 1
        else:
            tn += 1
    return dict(tp=tp, fp=fp, fn=fn, tn=tn, precision=tp/(tp+fp) if tp+fp else None,
                recall=tp/(tp+fn) if tp+fn else None, lead_seconds=median(lead) if lead else None,
                brier=sum(errors)/len(errors) if errors else None)


def summary(state, storage="memory"):
    items = {}
    for nf, channel in state["functions"].items():
        rows = channel["rows"]
        items[nf] = dict(target=fm.TARGETS[nf][1], scored=len(rows), completed=channel["completed"], pending=channel["pending"],
                         excluded=channel["excluded"].copy(), recent=rows[-4:][::-1],
                         adapted=sum(r["learned"] for r in rows),
                         baseline=scores(rows, "score"), shadow=scores(rows, "shadow"))
    return dict(last=state["last"], horizon=fm.HORIZON, storage=storage, items=items,
                minimum=MIN_CASES, each=MIN_EACH, keep=KEEP, prior=PRIOR)


def coverage(nf, sample, stamp):
    keys = NEEDED[nf]
    # A failed scrape commonly removes the associated service gauge.
    if any(k in FUNCTIONS and sample.values.get(k) == 0
           and 0 <= stamp - sample.stamps.get(k, 0) <= 15 for k in keys):
        return "scrape"
    if any(k not in sample.values or not 0 <= stamp - sample.stamps.get(k, 0) <= 15 for k in keys):
        return "gap"
    if fm.occurred(nf, sample.values) is None:
        return "dependency"
    return None


def observe(state, report, sample, stamp, watch=None):
    """Freeze each decision at issuance and close it once. Never backfill an alert."""
    now = int(stamp)
    previous = state["last"]
    if now <= previous:
        return
    state["last"] = now
    plan = (report.get("prevention") or {}).get("functions") or {}
    forecasts = {item["id"]: item["score"] for item in plan.get("items", [])}
    minute = plan.get("end", 0)
    for nf, channel in state["functions"].items():
        pending = channel["pending"]
        reason = coverage(nf, sample, stamp)
        if exercise_overlap(sample, pending["start"] if pending else now):
            reason = "exercise"
        elif pending and now - previous > MAX_GAP:
            reason = "gap"
        if reason:
            if pending:
                channel["excluded"][reason] += 1
                channel["pending"] = None
            continue
        fault = fm.occurred(nf, sample.values)
        if pending:
            start = pending["start"]
            deadline = start + SPAN
            if fault and (int(min(sample.stamps[k] for k in NEEDED[nf])) <= start
                          or sample.stamps[fm.OUTCOME_KEYS[nf]] > deadline or now > deadline):
                channel["excluded"]["timing"] += 1
                channel["pending"] = None
                continue
            if fault or min(sample.stamps[k] for k in NEEDED[nf]) >= deadline:
                row = dict(pending, fault=fault, closed=now)
                channel["rows"] = (channel["rows"] + [row])[-KEEP:]
                channel["completed"] += 1
                channel["pending"] = pending = None
        if watch and (watch["targets"][nf]["state"] != "clear" or
                      nf == "upf" and watch["n3"]["state"] in ("stall", "watch", "checking")):
            continue
        score = forecasts.get(nf)
        if (fault or report["status"] != "clear" or score is None or minute <= channel["minute"]
                or not 0 <= now - minute < 60):
            continue
        # A first elevated reading replaces an incomplete negative control.
        if pending and (pending["score"] >= .5 or score < .5):
            continue
        channel["minute"] = minute
        channel["pending"] = dict(start=now, score=score, **learn(channel["rows"], score))


def valid(state):
    """Only allow numeric history and fixed keys from the same model version."""
    def integer(n):
        return type(n) is int and 0 <= n <= 10**11

    def record(r, closed):
        fields = {"score", "start", "samples", "faults", "learned", "shadow"}
        if closed:
            fields.update(("closed", "fault"))
        if (not isinstance(r, dict) or set(r) != fields
                or any(not integer(r[k]) for k in ("start", "samples", "faults"))
                or not 0 < r["start"] <= state["last"] or not r["faults"] <= r["samples"] <= KEEP
                or type(r["learned"]) is not bool
                or any(type(r[k]) not in (int, float) or not 0 <= r[k] <= 1 for k in ("score", "shadow"))):
            return False
        n, faults, score = r["samples"], r["faults"], r["score"]
        learned = n >= MIN_CASES and min(faults, n-faults) >= MIN_EACH
        if r["learned"] != learned or r["shadow"] != ((PRIOR*score+faults)/(PRIOR+n) if learned else score):
            return False
        if not closed:
            return state["last"] - r["start"] <= SPAN + 15
        if (not integer(r["closed"]) or not r["start"] < r["closed"] <= state["last"]
                or type(r["fault"]) is not bool):
            return False
        age = r["closed"] - r["start"]
        return age <= SPAN if r["fault"] else SPAN <= age <= SPAN + 15 + MAX_GAP

    if (not isinstance(state, dict) or set(state) != set(new_state())
            or any(not integer(state[k]) for k in ("version", "model", "last"))
            or state["version"] != 1 or state["model"] != fm.VERSION
            or not isinstance(state["functions"], dict) or set(state["functions"]) != set(FUNCTIONS)):
        return False
    for channel in state["functions"].values():
        if (not isinstance(channel, dict) or set(channel) != {"minute", "pending", "completed", "rows", "excluded"}
                or not integer(channel["minute"]) or channel["minute"] > state["last"]
                or not integer(channel["completed"]) or not isinstance(channel["excluded"], dict)
                or set(channel["excluded"]) != set(REASONS)
                or not all(integer(v) for v in channel["excluded"].values())):
            return False
        rows, pending = channel["rows"], channel["pending"]
        if (not isinstance(rows, list) or len(rows) != min(KEEP, channel["completed"])
                or not all(record(r, True) for r in rows)
                or any(a["closed"] > b["start"] for a,b in zip(rows, rows[1:]))):
            return False
        if pending is not None and (not record(pending, False) or (rows and pending["start"] < rows[-1]["closed"])
                or pending != dict(start=pending["start"], score=pending["score"], **learn(rows, pending["score"]))):
            return False
    return True


def filename(checkpoint):
    path = checkpoint.path
    return path.with_name(path.name.replace("incidents-", f"functions-v{fm.VERSION}-"))


def read(path):
    with path.open("rb") as stream:
        raw = stream.read(MAX_SIZE + 1)
    if len(raw) > MAX_SIZE or not valid(state := json.loads(raw)):
        raise ValueError("Invalid function history")
    return state


class Observer:
    def __init__(self, checkpoint=None):
        self.path = filename(checkpoint) if checkpoint else None
        self.storage = "local" if self.path else "memory"
        self.state = new_state()
        if self.path:
            try:
                self.state = read(self.path)
            except FileNotFoundError:
                pass
            except (OSError, ValueError, RecursionError):
                self.storage = "unavailable"

    def update(self, report, sample, stamp, watch=None):
        observe(self.state, report, sample, stamp, watch)
        if self.path and self.storage != "unavailable":
            try:
                save(self.path, self.state)
                self.storage = "local"
            except OSError:
                self.storage = "write_failed"
        return summary(self.state, self.storage)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--history-dir", type=Path, default=DEFAULT_DIR)
    parser.add_argument("--prometheus", default=os.getenv("PROMETHEUS_URL", "http://127.0.0.1:9090"))
    parser.add_argument("--min-ues", type=int, default=1)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    checkpoint = Checkpoint(args.history_dir, args.prometheus, Monitor(args.min_ues, cloud_lab=True))
    try:
        result = summary(read(filename(checkpoint)), "local")
    except (OSError, ValueError, RecursionError):
        parser.error("No readable function validation history for this dashboard source")
    result["stale"] = not 0 <= time.time() - result["last"] <= 30
    if args.json:
        print(json.dumps(result, allow_nan=False))
        return
    print("Function validation · " + ("stale" if result["stale"] else "current"))
    for nf, item in result["items"].items():
        scores = item["baseline"]
        print(f"{nf.upper()} · {item['scored']} scored · {sum(item['excluded'].values())} excluded · "
              f"{scores['tp']} hits · {scores['fp']} false alarms · {scores['fn']} misses")


if __name__ == "__main__":
    main()
