"""Derive minimal advisory changes and check isolated service evidence on read."""

import hashlib
import json
import math
from copy import deepcopy
from itertools import combinations

from . import configuration as config, drift
from .configuration import require
from .monitor import Monitor
from .telemetry import Snapshot

CASES = ("dnn", "tac", "combined", "core", "subscription", "compatible")
MAX_EDITS = 3
LIFETIME = 900
PROTECTED = {"ue.status", "ue.identity", "ue.allowed"}
IMPACT = {
    "UE": "One test device may need to register again and establish a new session.",
    "Cell": "A gNB change may interrupt registration for every device on this cell.",
    "Core": "Shared core settings can affect other cells, slices or sessions. Schedule a maintenance window.",
}


def example(case):
    require(case in CASES)
    model = config.example_model()
    if case in ("dnn", "combined"):
        model["profiles"][0]["dnn"] = "labtest"
    if case in ("tac", "combined"):
        model["gnb"]["tac"] = 22
    if case == "core":
        model["smf"] = ["enterprise"]
    if case == "subscription":
        model["profiles"][0]["status"] = "barred"
    if case == "compatible":
        model["smf"].append("enterprise")
    return model


def demo(case):
    return plan(dict(model=config.example_model(), checks=[0, 0]),
                dict(model=example(case), at=0), case)


def smallest(reference, current, fields):
    """Stop at the first size with a full pass. Two solutions are ambiguous."""
    for count in range(1, min(len(fields), MAX_EDITS) + 1):
        found = []
        for keys in combinations(fields, count):
            candidate = deepcopy(current)
            for field in keys:
                key = field.split(".")[-1]
                drift.owner(candidate, field)[key] = deepcopy(drift.owner(reference, field)[key])
            if config.report(candidate, "lab", 0)["state"] == "ready":
                found.append((keys, candidate))
                if len(found) == 2:
                    break
        if found:
            return found
    return []


def plan(base, latest, case=None):
    reference, current = base["model"], latest["model"]
    require(config.report(reference, "lab", 0)["state"] == "ready")
    report = config.report(current, "lab", 0)
    before, intended = drift.values(current), drift.values(reference)
    fields = [k for k in before if before[k] != intended[k]]
    result = dict(matched=report["matched"], total=report["total"], differences=len(fields),
                  sources=report["sources"], edits=[], simulated=bool(case))
    if not fields:
        return dict(result, state="clear", message="All five configuration checks match the verified reference.")
    if PROTECTED.intersection(fields):
        return dict(result, state="manual", message="Confirm identity, access and the approved subscription with its owner. No access changes are proposed.")
    if report["state"] == "ready":
        return dict(result, state="compatible", message="The changed settings are compatible. Confirm the intended change with the operator.")
    candidates = smallest(reference, current, fields)
    if len(candidates) != 1:
        reason = ("Several equally small corrections pass." if candidates else
                  "No correction of up to three fields passes every check.")
        return dict(result, state="manual", message=reason + " Review the full configuration with the operator.")
    keys, candidate = candidates[0]
    after = drift.values(candidate)
    for field in keys:
        result["edits"].append(dict(field=field, label=drift.FIELDS[field][0],
                                    before=before[field], after=after[field]))
    scope = "Core" if any("." not in k for k in keys) else "Cell" if any(k.startswith("gnb.") for k in keys) else "UE"
    mode = None
    if after == drift.values(config.example_model()):
        mode = "pair" if before == drift.values(example("dnn")) else "target"
    # Bind each result to its source, pinned reference, change period and complete profiles.
    inputs = [case or "lab", base["checks"], latest["at"], intended, before, after]
    key = hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()
    return dict(result, id=key, scope=scope, impact=IMPACT[scope], mode=mode,
                state="proposed", message="The smallest correction passes all five checks in memory.",
                verify=[row["verify"] for row in report["profiles"][0]["checks"] if row["state"] != "match"],
                rollback="If service regresses, stop the rollout, restore the saved pre-change settings and repeat the service checks.")


def path(directory, case):
    require(case is None or case in CASES)
    return directory / ("rehearsal-" + ("example-" + case if case else "lab") + ".json")


def advanced(previous, row):
    return (row["published"] > previous["published"]
            and all(row["stamps"][k] > previous["stamps"][k] for k in drift.MEASUREMENTS)
            and all(row["values"][k] > previous["values"][k] for k in drift.TOTALS))


def numeric(value):
    return type(value) in (int, float) and math.isfinite(value) and value > 0


def verify(proposal, record, now):
    """Derive a bounded summary from raw measurements. Never accept a stored verdict."""
    require(set(record) == {"plan", "started", "negative", "boot", "target", "checked", "samples", "finished"})
    require(proposal["mode"] in ("pair", "target") and record["plan"] == proposal["id"])
    start, boot, checked, end = (record[k] for k in ("started", "boot", "checked", "finished"))
    require(all(numeric(t) for t in (start, boot, checked, end)) and start <= boot < checked <= end <= now
            and end-start <= 900 and now-end <= LIFETIME)
    negative = record["negative"]
    if proposal["mode"] == "pair":
        require(set(negative) == {"registered", "warning", "no_session"} and all(map(numeric, negative.values())))
        require(start <= negative["registered"] <= negative["warning"] < negative["no_session"] <= boot)
    else:
        require(negative is None)
    target = record["target"]
    require(set(target) == {"registered", "pdu", "upf", "http"})
    first, second = target["http"]
    require(all(map(numeric, [target["registered"], target["pdu"], target["upf"], first, second])))
    require(boot <= target["registered"] <= target["pdu"] <= first < second <= checked
            and boot <= target["upf"] <= first and second-first >= 6)
    a, b = record["samples"]
    for row in (a, b):
        require(set(row) == {"at", "published", "stamps", "values"})
        at, published = row["at"], row["published"]
        require(numeric(at) and numeric(published) and checked < published <= at <= end and at-published <= 12)
        stamps, values = row["stamps"], row["values"]
        require(set(stamps) == set(values) == set(drift.MEASUREMENTS))
        require(all(numeric(t) and checked < t <= at and at-t <= 12 for t in stamps.values()))
        require(all(type(v) in (int, float) and math.isfinite(v) and v >= 0 for v in values.values()))
        require(all(float(values[k]).is_integer() for k in drift.TOTALS))
        sample = Snapshot(values, stamps)
        require(drift.healthy(sample, Monitor(cloud_lab=True).observe(sample), at))
    require(0 < b["at"]-a["at"] <= drift.MAX_GAP and advanced(a, b))
    return dict(state="passed", finished=end, expires=end+LIFETIME,
                warning=negative["warning"] if negative else None, http=[first, second],
                checks=[a["at"], b["at"]], packets=[int(b["values"][k]-a["values"][k]) for k in drift.TOTALS])


def read(proposal, directory, now, case=None):
    if not proposal.get("mode"):
        return dict(state="unsupported")
    try:
        with path(directory, case).open("rb") as stream:
            raw = stream.read(16385)
        require(len(raw) <= 16384)
        return verify(proposal, json.loads(raw), now)
    except FileNotFoundError:
        return dict(state="pending")
    except (ValueError, KeyError, TypeError, AttributeError, IndexError, OSError, RecursionError, OverflowError):
        return dict(state="unverified")


def linked_fields(frame, latest, now):
    """Only an ongoing failure in this exact change period can support a recommendation."""
    affected = set()
    active = frame["active"]
    metrics = frame["series"][-1]["metrics"]
    stamps = frame["sample_times"]
    # An absent registration blocks session checks. No PDU session blocks traffic.
    blocked = set()
    if metrics.get("registered") == 0:
        blocked.update(("session", "traffic"))
    elif metrics.get("sessions") == 0:
        blocked.add("traffic")
    if (set(frame["unknown"]) - blocked or frame["waiting"]
            or set(active) - {"registration", "session", "reachability", "traffic"}
            or any(not 0 <= now-stamps.get(k, 0) <= 15 for k in ("registered", "rejects_5m"))):
        return affected
    for key in ("amf", "smf", "upf", "pcf", "smf_peers", "upf_peers"):
        if metrics.get(key) != 1 or not 0 <= now-stamps.get(key, 0) <= 15:
            return affected
    opened = {(item["id"], item["opened"]) for item in frame["incidents"] if "resolved" not in item}
    for event in frame["drift"]["correlations"]:
        name = event["id"]
        signal = drift.PROCEDURES[name][0]
        if (event["sample"] > latest["at"] and (name, event["opened"]) in opened and name not in blocked
                and active.get(name) == 0 and metrics.get(signal) == 0
                and 0 <= now-stamps.get(signal, 0) <= 15):
            affected.update(field["field"] for field in event["fields"])
    return affected


def live(data, frame, directory, now):
    result = frame["drift"]
    state = result["state"]
    if not data or state not in ("clear", "changed", "restored"):
        return dict(state="waiting", message=result["message"], edits=[], sources=result["sources"])
    latest = data["versions"][-1]
    proposal = plan(data["base"], latest)
    proposal["at"] = latest["last"]
    if not proposal["edits"]:
        return proposal
    proof = read(proposal, directory, now)
    proposal["rehearsal"] = proof
    linked = linked_fields(frame, latest, now)
    if not all(edit["field"] in linked for edit in proposal["edits"]):
        proposal.update(state="hold", message="Keep this plan on hold. Current fault evidence does not support every change.")
    elif proof["state"] == "passed":
        proposal.update(state="review", message="An active fault matches the earlier changes. The isolated test passed. Review with the operator before deployment.")
    return proposal
