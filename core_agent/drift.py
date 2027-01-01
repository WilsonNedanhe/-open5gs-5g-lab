"""Read-only change tracking for the ordinary, single-UE Open5GS lab."""

import json
from copy import deepcopy

from . import configuration as config
from .configuration import require
from .labcheck import REQUIRED
from .runbooks import GUIDES, QUICKSTART, TROUBLE
from .service_watch import TOTALS
from .validation import exercise_overlap, save

KEEP = 12
MAX_GAP = 30
MEASUREMENTS = (*REQUIRED, "policies", *TOTALS)
# The subscription's slice and data network must stay paired.
FIELDS = {
    "ue.identity": ("UE identity match", "subscriber"),
    "ue.status": ("UDR subscriber status", "subscriber"),
    "ue.plmn": ("UE PLMN", "plmn"),
    "gnb.plmn": ("gNB PLMN", "plmn"),
    "guami": ("AMF GUAMI PLMNs", "plmn"),
    "gnb.tac": ("gNB tracking area code", "tac"),
    "tai": ("AMF tracking areas", "tac"),
    "ue.slice": ("UE session S-NSSAI", "slice"),
    "ue.configured": ("UE configured NSSAI", "slice"),
    "ue.default": ("UE default NSSAI", "slice"),
    "gnb.slices": ("gNB slices", "slice"),
    "support": ("AMF PLMN and slice support", "slice"),
    "nssf": ("NSSF slices", "slice"),
    "ue.allowed": ("UDR slice and DNN pairs", "dnn"),
    "ue.dnn": ("UE session APN", "dnn"),
    "smf": ("SMF IPv4 DNNs", "dnn"),
    "upf": ("UPF IPv4 DNNs", "dnn"),
}
# A falling session gauge does not explain an N4 peer failure or an N6 outage.
PROCEDURES = {
    "registration": ("registered", ("subscriber", "plmn", "tac"), ("ng_failed", "reg_reject")),
    "authentication": ("rejects_5m", ("subscriber",), ("auth_reject",)),
    "session": ("sessions", ("slice", "dnn"), ("pdu_reject",)),
}
MESSAGES = {
    "waiting": "Collect a fresh main lab comparison to start tracking settings.",
    "learning": "Waiting for matching settings and two independent healthy service checks.",
    "clear": "The latest settings agree with the verified reference.",
    "changed": "Review the changes against the verified reference before considering a rollback.",
    "checking": "The reference settings are back. Waiting for two healthy service checks.",
    "restored": "The reference settings returned and passed two independent service checks.",
    "stale": "No current configuration comparison. Earlier observations remain in the history.",
    "unavailable": "Drift history could not be validated or saved. Inspect the local checkpoint.",
    "paused": "Tracking is paused during a lab exercise and its observation window.",
}


def owner(model, field):
    if field.startswith("ue."):
        return model["profiles"][0]
    if field.startswith("gnb."):
        return model["gnb"]
    return model


def values(model):
    """Order and duplicate advertisements have no effect on membership."""
    result = {}
    for field in FIELDS:
        value = owner(model, field)[field.split(".")[-1]]
        if isinstance(value, list):
            value = config.show(" / ".join(map(str, x)) if isinstance(x, list) else x for x in value)
        if type(value) is bool:
            value = "Matched" if value else "Different"
        result[field] = str(value)
    return result


def mismatches(model):
    rows = config.compare(model, model["profiles"][0], 0)["checks"]
    return {r["id"] for r in rows if r["state"] == "mismatch"}


def changed_fields(reference, current):
    """Retest one setting at a time in memory. Never apply the proposed value."""
    before, after = values(reference), values(current)
    faults = mismatches(current)
    changed = {}
    for field, (label, check) in FIELDS.items():
        if before[field] == after[field]:
            continue
        candidate = deepcopy(current)
        key = field.split(".")[-1]
        owner(candidate, field)[key] = owner(reference, field)[key]
        rows = config.compare(candidate, candidate["profiles"][0], 0)["checks"]
        fixed = [row["id"] for row in rows if row["id"] in faults and row["state"] == "match"]
        if any(row["state"] == "mismatch" and row["id"] not in faults for row in rows):
            fixed = []
        if fixed and field in ("ue.status", "ue.identity", "ue.allowed"):
            advice = "Check the approved test subscription and seed before restoring access. Verify authorization first."
        elif fixed:
            advice = f"If unintended, review restoring {label} to {before[field]} and repeat the comparison."
        elif faults:
            advice = "Review related changes together. Restoring this field alone does not resolve the mismatch safely."
        else:
            advice = "The settings remain compatible. Confirm the intended change with the operator."
        changed[field] = dict(field=field, label=label, before=before[field], after=after[field],
                              fixes=fixed, advice=advice, verify=config.CHECKS[fixed[0] if fixed else check][2])
    return changed


def first_seen(versions, index, field):
    """Return the last differing scan and first scan of this exact value, or no reliable interval."""
    value = values(versions[index]["model"])[field]
    while index > 0:
        row, prior = versions[index], versions[index-1]
        if row["gap"]:
            return None
        if values(prior["model"])[field] != value:
            return prior["last"], row["at"]
        index -= 1
    return None


def related(changes, event):
    checks = PROCEDURES[event["id"]][1]
    return [item for item in changes if item["since"] and
            0 < event["sample"] - item["since"] <= config.MAX_AGE and
            item["since"] < event["evidence"] and set(checks).intersection(item["fixes"])]


def changes_at(base, versions, index):
    changes = changed_fields(base["model"], versions[index]["model"])
    for field, change in changes.items():
        earlier, since = first_seen(versions, index, field) or (None, None)
        change.update(earlier=earlier, since=since)
    return list(changes.values())


def describe(state, data=None, at=None, passes=0):
    result = dict(state=state, message=MESSAGES[state], at=at, passes=passes,
                  baseline=None, changes=[], history=[], correlations=[], sources=[TROUBLE, QUICKSTART])
    if not data:
        return result
    base, versions = data["base"], data["versions"]
    model = base["model"]
    settings = [dict(label=row["label"], value=row["actual"]) for row in
                config.compare(model, model["profiles"][0], 0)["checks"]]
    result["baseline"] = dict(at=base["at"], checks=base["checks"], settings=settings)
    for i in reversed(range(len(versions))):
        row = versions[i]
        changes = changes_at(base, versions, i)
        if i == len(versions)-1 and state in ("changed", "clear", "restored", "checking"):
            result["changes"] = changes
        for event in reversed(row["events"]):
            fields = related(changes, event)
            if fields:
                result["correlations"].append(dict(event, title=GUIDES[event["id"]].title, fields=fields))
        if i:
            before = values(versions[i-1]["model"])
            after = values(row["model"])
            delta = [dict(label=FIELDS[k][0], before=before[k], after=after[k]) for k in FIELDS
                     if before[k] != after[k]]
            if delta:
                result["history"].append(dict(at=row["at"], gap=row["gap"], changes=delta,
                                              restored=not changes, checks=row["checks"]))
    return result


def valid_time(value, now):
    return type(value) is int and 0 < value <= now


def validate(data, now):
    """Only allow typed evidence. Labels, corrections and correlations are derived again on read."""
    require(set(data) == {"base", "versions"} and isinstance(data["versions"], list)
            and 1 <= len(data["versions"]) <= KEEP)
    base = data["base"]
    require(set(base) == {"at", "checks", "model"} and valid_time(base["at"], now))
    require(config.report(base["model"], "lab", base["at"])["state"] == "ready")
    previous = base["at"] - 1
    for i, row in enumerate([base, *data["versions"]]):
        checks = row["checks"]
        if checks or not i:
            require(isinstance(checks, list) and len(checks) == 2 and all(valid_time(t, now) for t in checks))
            require(row["at"] < checks[0] < checks[1] and checks[1]-checks[0] <= MAX_GAP)
            require(values(row["model"]) == values(base["model"]))
        if not i:
            continue
        require(set(row) == {"at", "last", "checks", "model", "events", "gap"})
        require(valid_time(row["at"], now) and valid_time(row["last"], now))
        require(previous < row["at"] <= row["last"] and type(row["gap"]) is bool)
        require(row["gap"] or row["at"]-previous <= config.MAX_AGE or i == 1)
        require(isinstance(checks, list) and len(row["events"]) <= 8 and isinstance(row["events"], list))
        config.validate(row["model"], "lab")
        if row["at"] == base["at"]:
            require(checks == base["checks"] and not row["gap"])
        else:
            require(row["at"] >= base["checks"][1])
        require(not checks or not row["events"] and checks[-1] <= row["last"]+config.MAX_AGE)
        for event in row["events"]:
            require(set(event) == {"id", "opened", "sample", "healthy", "evidence"})
            require(event["id"] in PROCEDURES and all(valid_time(t, now) for k,t in event.items() if k != "id"))
            require(row["at"] < event["evidence"] <= event["sample"] <= event["opened"])
            require(event["healthy"] < event["evidence"] and event["opened"]-event["healthy"] <= MAX_GAP)
        previous = row["last"]


def healthy(snapshot, report, now):
    v, stamps = snapshot.values, snapshot.stamps
    return (report["status"] == "clear" and not report["unknown"] and not report["waiting"]
            and all(k in v and 0 <= now-stamps.get(k, 0) <= 15 for k in MEASUREMENTS)
            and all(v[k] == 1 for k in ("amf", "smf", "upf", "pcf", "registered", "sessions",
                                        "policies", "smf_peers", "upf_peers", "n6_success"))
            and v["rejects_5m"] == 0 and min(v["n3_in_pps"], v["n3_out_pps"]) > 0
            and stamps[TOTALS[0]] == stamps[TOTALS[1]])


class Tracker:
    """A pinned, verified reference and bounded versions for one dashboard source."""

    def __init__(self, checkpoint=None):
        self.path = None
        if checkpoint:
            self.path = checkpoint.path.with_name(checkpoint.path.name.replace("incidents-", "drift-v1-"))
        self.data = self.first = self.previous = None
        self.loaded = self.broken = self.gap = False

    def load(self, now):
        self.loaded = True
        if self.path:
            try:
                with self.path.open("rb") as stream:
                    raw = stream.read(512_001)
                require(len(raw) <= 512_000)
                data = json.loads(raw)
                validate(data, now)
                self.data = data
            except FileNotFoundError:
                pass
            except (KeyError, TypeError, AttributeError, ValueError, RecursionError, OSError, IndexError):
                self.broken = True

    def confirm(self, sample, now, at, model):
        scan = (at, values(model))
        if min(sample.stamps[k] for k in MEASUREMENTS) <= at:
            self.first = None
            return []
        if self.first:
            start, prior, prior_scan = self.first
            if (scan == prior_scan and at < start < now and now-start <= MAX_GAP and
                    all(sample.stamps[k] > prior.stamps[k] for k in MEASUREMENTS) and
                    all(sample.values[k] > prior.values[k] for k in TOTALS)):
                self.first = None
                return [start, now]
            if (scan == prior_scan and at < start and 0 <= now-start <= MAX_GAP
                    and all(sample.stamps[k] >= prior.stamps[k] for k in MEASUREMENTS)
                    and all(sample.values[k] >= prior.values[k] for k in TOTALS)):
                return []
        self.first = (now, sample, scan)
        return []

    def correlate(self, report, sample, now):
        if not self.previous:
            return False
        rows = self.data["versions"]
        changed = False
        for event in report["events"]:
            name = event["id"]
            if event["event"] != "opened" or name not in PROCEDURES:
                continue
            signal, _, markers = PROCEDURES[name]
            previous = int(self.previous.stamps[signal])
            observed = int(sample.stamps[signal])
            if not (previous < observed <= now and now-previous <= MAX_GAP):
                continue
            logs = [sample.log_times[k] for k in markers if previous < sample.log_times.get(k, 0) <= observed]
            # A five-minute reject rate has no precise onset without an actual UE event.
            if name == "authentication" and not logs:
                continue
            record = dict(id=name, opened=now, healthy=previous, sample=observed,
                          evidence=min(logs, default=observed))
            if rows[-1]["at"] >= record["evidence"]:
                continue
            if related(changes_at(self.data["base"], rows, len(rows)-1), record):
                rows[-1]["events"] = (rows[-1]["events"] + [record])[-8:]
                changed = True
        return changed

    def observe(self, model, at, sample, report, stamp):
        now = int(stamp)
        if not self.loaded:
            self.load(now)
        if self.broken:
            return describe("unavailable")
        rows = self.data["versions"] if self.data else []
        last = rows[-1] if rows else None
        paused = exercise_overlap(sample, now)
        if (paused or not model or not valid_time(at, now) or now-at > config.MAX_AGE or
                last and last["last"] < at < self.data["base"]["checks"][1] or
                last and (at < last["last"] or at == last["last"] and
                          (self.gap or values(model) != values(last["model"])))):
            self.previous = self.first = None
            self.gap = True
            return describe("paused" if paused else "stale" if last else "waiting", self.data)
        ok = healthy(sample, report, stamp)
        dirty = False
        if not ok:
            self.first = None
        if not self.data:
            if not ok or config.report(model, "lab", at)["state"] != "ready":
                self.first = None
                return describe("learning", at=at)
            checks = self.confirm(sample, now, at, model)
            if not checks:
                return describe("learning", at=at, passes=int(bool(self.first)))
            base = dict(at=at, checks=checks, model=model)
            last = dict(base, last=at, events=[], gap=False)
            rows = [last]
            self.data = dict(base=base, versions=rows)
            dirty = True
        elif at > last["last"]:
            gap = self.gap or at-last["last"] > config.MAX_AGE
            if gap or values(model) != values(last["model"]):
                self.first = None
                last = dict(at=at, last=at, model=model, gap=gap, checks=[], events=[])
                rows.append(last)
                del rows[:-KEEP]
            else:
                last["last"] = at
            dirty = True
        self.gap = False
        same = values(model) == values(self.data["base"]["model"])
        if not same:
            state = "changed"
            dirty |= self.correlate(report, sample, now)
        else:
            if not last["checks"] and ok:
                last["checks"] = self.confirm(sample, now, at, model)
                dirty |= bool(last["checks"])
            restored = len(rows) > 1 and values(rows[-2]["model"]) != values(model)
            state = "checking" if not last["checks"] else "restored" if restored else "clear"
        self.previous = sample if ok else None
        if dirty and self.path:
            try:
                save(self.path, self.data)
            except OSError:
                self.broken = True
                return describe("unavailable")
        return describe(state, self.data, at, len(last["checks"]) or int(bool(self.first)))
