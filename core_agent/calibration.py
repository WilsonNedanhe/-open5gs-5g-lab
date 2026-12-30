"""Forward-only comparison of fixed live warnings and stricter shadow thresholds."""

from statistics import median

from .risk import HORIZON, PROFILES
from .runbooks import FUNCTIONS


SPAN = HORIZON * 60
HALF = 24
BATCH = HALF * 2
KEEP = BATCH * 4
MIN_FAULTS = 4
MIN_CLEAR = 8
FAULTS = ("association", "authentication", "registration", "session", "traffic", "reachability")
EXCLUDED = ("gap", "exercise", "scrape", "uncertain")
# Synthetic comparisons also score scripted scrape failures. Live validation
# excludes them, since a failed scrape cannot prove a service outage.
SCORED = (*FAULTS, *FUNCTIONS, "clear")


def prediction(row, policy):
    return (row["policy"] if policy == "shadow" else policy) in row["votes"]


def metrics(rows, policy):
    counts = dict(tp=0, fp=0, tn=0, fn=0)
    leads = []
    for row in rows:
        if row["outcome"] not in SCORED:
            continue
        fault = row["outcome"] != "clear"
        if prediction(row, policy):
            counts["tp" if fault else "fp"] += 1
            if fault:
                leads.append(row["closed"] - row["start"])
        else:
            counts["fn" if fault else "tn"] += 1
    hits = counts["tp"]
    warned, faults = hits + counts["fp"], hits + counts["fn"]
    return dict(**counts, precision=hits / warned if warned else None,
                recall=hits / faults if faults else None, lead=median(leads) if leads else None)


def supported(rows):
    faults = sum(row["outcome"] != "clear" for row in rows)
    return faults >= MIN_FAULTS and len(rows) - faults >= MIN_CLEAR


def calibrate(rows):
    """Use disjoint batches. Choose on the first half, check once on the second."""
    if len(rows) != BATCH or any(r["outcome"] not in SCORED for r in rows):
        raise ValueError("Expected a complete calibration batch")
    train, check = rows[:HALF], rows[HALF:]
    result = dict(policy="default", candidate=None, reason="insufficient", train=None, check=None,
                  closed=rows[-1]["closed"])

    def impact(data, candidate):
        before, after = metrics(data, "default"), metrics(data, candidate)
        return dict(saved=before["fp"] - after["fp"], lost=before["tp"] - after["tp"])

    if not supported(train):
        return result
    # All stricter votes are subsets of the live rule at the SAME instant.
    options = [(k, impact(train, k)) for k in PROFILES if k != "default"]
    safe = [(k, score) for k, score in options if score["lost"] == 0 and score["saved"] > 0]
    if not safe:
        return dict(result, reason="no_gain")
    name, best = max(safe, key=lambda pair: pair[1]["saved"])
    result.update(candidate=name, train=best)
    if not supported(check):
        return result
    held = impact(check, name)
    result.update(check=held, reason="rejected")
    if held["saved"] > 0 and not held["lost"]:
        result.update(policy=name, reason="accepted")
    return result


def new_state():
    return dict(version=1, last=0, minute=0, completed=0, excluded=0, rows=[], skipped=[], pending=None)


def selection(state):
    """An accepted rule can only apply to later cases. Revert on the first lost hit."""
    offset = state["completed"] % BATCH
    rows = state["rows"]
    if state["completed"] < BATCH:
        return dict(policy="default", candidate=None, reason="collecting", train=None, check=None, closed=None)
    end = len(rows) - offset
    decision = calibrate(rows[end-BATCH:end])
    if decision["policy"] != "default":
        for row in rows[end:]:
            if row["outcome"] != "clear" and row["votes"] and not prediction(row, "shadow"):
                return dict(decision, policy="default", reason="reverted")
    return decision


def issue(state, now, assessment):
    """Freeze both decisions before the first future observation."""
    state["pending"] = dict(start=now, closed=0, policy=selection(state)["policy"],
                            votes=list(assessment["votes"]), signals=list(assessment["persistent"]),
                            outcome="pending")


def finish(state, now, outcome):
    record = dict(state["pending"], closed=now, outcome=outcome)
    if outcome in EXCLUDED:
        state["skipped"] = (state["skipped"] + [record])[-12:]
        state["excluded"] += 1
    elif outcome in SCORED:
        state["rows"] = (state["rows"] + [record])[-KEEP:]
        state["completed"] += 1
    else:
        raise ValueError("Unexpected outcome")
    state["pending"] = None


def comparison(rows):
    return dict(stricter_cases=sum(r["policy"] != "default" for r in rows), lead_unit="seconds",
                baseline=metrics(rows, "default"), shadow=metrics(rows, "shadow"))


def summary(state, storage="memory"):
    rows = state["rows"]
    recent = sorted(rows[-12:] + state["skipped"], key=lambda r: r["closed"], reverse=True)[:12]
    return dict(storage=storage, last=state["last"], horizon=HORIZON, completed=state["completed"],
                scored=len(rows), excluded=state["excluded"], pending=state["pending"], recent=recent,
                **comparison(rows), profiles=PROFILES,
                selection=selection(state), batch=BATCH, progress=state["completed"] % BATCH,
                minimum_faults=MIN_FAULTS, minimum_clear=MIN_CLEAR)
