"""Train and evaluate an isolated fault-risk model on synthetic telemetry only."""

import argparse
import json
import logging
import os
import tempfile
import time
from math import exp
from pathlib import Path
from random import Random
from statistics import median

from . import calibration as cal
from .drills import PROFILES, VERSION, batch
from .maintenance import HORIZON
from .memory import DEFAULT_DIR


INITIAL = [-1.4, 2.8, 0, 0, 0]
WINDOW = 12
CHECKPOINT = "simulation.json"


def probability(weights, case):
    return 1 / (1 + exp(-sum(w * x for w, x in zip(weights, case["inputs"]))))


def learn(weights, cases, number):
    """One shuffled SGD pass per round. No scenario identity or future signal as input."""
    examples = [case for case in cases if case["complete"]]
    Random(f"{VERSION}/{number}/order").shuffle(examples)
    for case in examples:
        error = int(case["opened"] is not None) - probability(weights, case)
        weights = [max(-8, min(8, w + 0.08 * (error * x - 0.005 * w)))
                   for w, x in zip(weights, case["inputs"])]
    return weights, len(examples)


def score(cases, weights=None):
    """Score the planning threshold or the distinct binary fault outcome."""
    if weights is None:
        return summarize(cases, "crossed", lambda case: int(case["forecast"]))
    return summarize(cases, "opened", lambda case: probability(weights, case))


def summarize(cases, target, predict):
    counts = dict(tp=0, fp=0, tn=0, fn=0)
    leads, losses = [], []
    for case in cases:
        if not case["complete"]:
            continue
        risk = predict(case)
        actual = case[target] is not None
        if risk >= 0.5:
            counts["tp" if actual else "fp"] += 1
        else:
            counts["fn" if actual else "tn"] += 1
        losses.append((risk - actual) ** 2)
        if actual and risk >= 0.5:
            leads.append(case[target])
    tp = counts["tp"]
    warnings, positives = tp + counts["fp"], tp + counts["fn"]
    return dict(**counts, scored=len(losses), excluded=len(cases) - len(losses),
                precision=tp / warnings if warnings else None, recall=tp / positives if positives else None,
                lead=median(leads) if leads else None, brier=sum(losses) / len(losses) if losses else None)


def qualifies(prior, candidate):
    return (prior["brier"] is not None and candidate["brier"] is not None
            and candidate["brier"] < prior["brier"] and candidate["fp"] <= prior["fp"]
            and candidate["fn"] <= prior["fn"])


def combined(cases):
    """Evaluate the union of warnings, which is a decision rather than a probability."""
    result = summarize(cases, "opened", lambda c: int(c["risk"] >= .5 or c["support"]["warning"]))
    del result["brier"]
    return result


def evaluate(number, weights):
    cases = batch(number, "test")
    results = dict(fault=score(cases, weights), initial=score(cases, INITIAL), threshold=score(cases), cases=[],
                   injected=sum(c["injected"] is not None for c in cases),
                   detected=sum(c["opened"] is not None for c in cases),
                   verified=sum(c["recovered"] is not None for c in cases))
    for case in cases:
        public = {k: v for k, v in case.items() if k != "inputs"}
        results["cases"].append(dict(public, risk=probability(weights, case),
                                     initial_risk=probability(INITIAL, case)))
    results["combined"] = combined(results["cases"])
    return results


def advance(state, now):
    number = state["round"] + 1
    online, trained = learn(state["online"], batch(number, "train", 2), number)
    validation = batch(number, "validation")
    before, after = score(validation, state["selected"]), score(validation, online)
    accepted = qualifies(before, after)
    selected = online if accepted else state["selected"]
    # Generate the test split only after selection. Never optimize against test results.
    results = evaluate(number, selected)
    entry = dict(round=number, accepted=accepted, brier=results["fault"]["brier"],
                 prior=before["brier"], candidate=after["brier"],
                 misses=after["fn"] - before["fn"], false_alarms=after["fp"] - before["fp"])
    updated = dict(version=VERSION, round=number, updated=now, trained=state["trained"] + trained,
                   online=online, selected=selected, history=(state["history"] + [entry])[-WINDOW:])
    return updated, results


def initial_state():
    return dict(round=0, updated=0, trained=0, online=INITIAL, selected=INITIAL, history=[])


def shadow_benchmark(cases):
    """Walk forward in test order. The learned model always retains its vote."""
    state = cal.new_state()
    archive = []
    for index, case in enumerate(cases, 1):
        if not case["complete"]:
            continue
        now = index * (cal.SPAN + 60)
        support = case["support"]
        votes = list(cal.PROFILES) if case["risk"] >= .5 else support["votes"]
        cal.issue(state, now, dict(votes=votes, persistent=support["signals"]))
        delay = case["opened"]
        cal.finish(state, now + (delay or HORIZON) * 60, case["incident"] if delay else "clear")
        archive.append(state["rows"][-1])
    return cal.comparison(archive)


def benchmark(rounds):
    """Repeat from scratch in memory. Pair each prediction with the frozen initial model."""
    state = initial_state()
    tests = []
    accepted = injected = detected = verified = 0
    for number in range(1, rounds + 1):
        state, result = advance(state, number)
        accepted += state["history"][-1]["accepted"]
        tests.extend(result["cases"])
        injected += result["injected"]
        detected += result["detected"]
        verified += result["verified"]

    def compare(cases):
        return dict(initial=summarize(cases, "opened", lambda c: c["initial_risk"]),
                    fault=summarize(cases, "opened", lambda c: c["risk"]), combined=combined(cases))

    return dict(version=VERSION, synthetic=True, rounds=rounds, accepted=accepted,
                trained=state["trained"], injected=injected, detected=detected, verified=verified,
                threshold=score(tests), **compare(tests), calibration=shadow_benchmark(tests),
                profiles={name: compare([c for c in tests if c["profile"] == name]) for name in PROFILES})


def valid(state):
    """Only numeric model parameters and a bounded score history may be restored."""
    def integer(value):
        return type(value) is int and 0 <= value <= 10**12

    def within(value, low, high):
        return type(value) in (int, float) and low <= value <= high

    if (not isinstance(state, dict)
            or set(state) != {"version", "round", "trained", "updated", "online", "selected", "history"}
            or not all(integer(state[k]) for k in ("version", "round", "trained", "updated"))
            or state["version"] != VERSION or not state["round"] or not state["updated"]):
        return False
    for key in ("online", "selected"):
        weights = state[key]
        if (not isinstance(weights, list) or len(weights) != len(INITIAL)
                or not all(within(w, -8, 8) for w in weights)):
            return False
    history = state["history"]
    if not isinstance(history, list) or len(history) != min(WINDOW, state["round"]):
        return False
    for offset, entry in enumerate(reversed(history)):
        if (not isinstance(entry, dict)
                or set(entry) != {"round", "accepted", "brier", "prior", "candidate", "misses", "false_alarms"}
                or not integer(entry["round"]) or entry["round"] != state["round"] - offset
                or type(entry["accepted"]) is not bool
                or not all(within(entry[k], 0, 1) for k in ("brier", "prior", "candidate"))
                or not all(type(entry[k]) is int and abs(entry[k]) <= 40 for k in ("misses", "false_alarms"))):
            return False
    return True


def restore(path):
    try:
        with path.open("rb") as stream:
            data = stream.read(16385)
    except FileNotFoundError:
        return initial_state()
    if len(data) > 16384 or not valid(state := json.loads(data)):
        raise ValueError("Invalid simulation checkpoint")
    return state


def save(path, state):
    if not valid(state):
        raise ValueError("Incomplete simulation round")
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        name = Path(tmp.name)
        try:
            tmp.write(json.dumps(state, allow_nan=False).encode())
            tmp.flush()
            os.fsync(tmp.fileno())
            os.replace(name, path)
        finally:
            name.unlink(missing_ok=True)


def run(directory, rounds=0, *, interval=0, now=None):
    """CLI batches and scheduled updates serialize on one local lock."""
    path = directory / CHECKPOINT
    results = None
    if rounds or interval:
        try:
            import fcntl
        except ImportError as exc:
            raise OSError("Training requires POSIX file locking") from exc
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        with (directory / "simulation.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            state = restore(path)
            stamp = int(time.time()) if now is None else now
            if interval and (not state["round"] or stamp >= state["updated"] + interval):
                rounds = 1
            for _ in range(rounds):
                state, results = advance(state, stamp)
                save(path, state)
    else:
        state = restore(path)
    if not state["round"]:
        return {"status": "empty", "interval": interval}
    return dict(status="ready", interval=interval, horizon=HORIZON,
                **{k: state[k] for k in ("round", "updated", "trained", "history")},
                **(results or evaluate(state["round"], state["selected"])))


class Simulations:
    """Serve immutable snapshots. Only the background worker can start a round."""

    def __init__(self, directory, interval):
        self.directory, self.interval = directory, interval
        self.latest = {"status": "loading" if directory else "disabled"}
        self.modified = None

    def refresh(self):
        if not self.directory:
            return
        try:
            path = self.directory / CHECKPOINT
            modified = path.stat().st_mtime_ns if path.exists() else 0
            if modified == self.modified and (not self.interval or
                    time.time() < self.latest.get("updated", 0) + self.interval):
                return
            self.latest = run(self.directory, interval=self.interval)
            self.modified = modified
        except (OSError, ValueError, RecursionError):
            logging.exception("Simulation checkpoint unavailable")
            self.modified = None
            self.latest = {"status": "unavailable"}

    def run(self):
        while self.directory:
            self.refresh()
            time.sleep(15)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--history-dir", type=Path, default=DEFAULT_DIR)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--rounds", type=int, default=0, help="Train 1–100 rounds, or 0 for read-only results")
    mode.add_argument("--benchmark", type=int, help="Compare 1–100 rounds from scratch, without disk access")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    if not 0 <= args.rounds <= 100:
        parser.error("Use 0–100 rounds")
    if args.benchmark is not None:
        if not 1 <= args.benchmark <= 100:
            parser.error("Use 1–100 benchmark rounds")
        print(json.dumps(benchmark(args.benchmark), allow_nan=False, indent=2))
        return
    try:
        report = run(args.history_dir, args.rounds)
    except (OSError, ValueError, RecursionError):
        parser.error("Cannot use simulation checkpoint. Inspect the local history directory.")
    if args.json:
        print(json.dumps(report, allow_nan=False))
    elif report["status"] == "empty":
        print("No simulations yet. Use --rounds 1 to train.")
    else:
        print(f"Synthetic round {report['round']} · {report['trained']} training examples")
        for key in ("threshold", "fault", "combined"):
            s = report[key]
            print(f"{key} · {s['tp']} hits · {s['fn']} misses · {s['fp']} false alarms · "
                  f"{s['tn']} correct negatives · {s['excluded']} excluded")
        print(f"{report['verified']} verified recoveries · test fault Brier score {report['fault']['brier']:.4f}")


if __name__ == "__main__":
    main()
