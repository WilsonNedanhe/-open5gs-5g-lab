"""Corroborate a new UE's NAS exchange with the isolated core's own counters."""

import time

from .telemetry import TelemetryError, vector

STEPS = ("started", "request", "challenge", "security", "registered", "pdu", "tunnel",
         "first", "second", "release", "restored")
# A guest can report exactly one stop, consistent with the preceding NAS exchange.
# Only these fixed labels and a timestamp can cross the guest boundary.
GUEST_FAILURES = {
    "setup": (None, "started"),
    "auth_reject": ("request", "challenge"),
    "registration_failed": ("request", "challenge", "security"),
    "session_reject": ("registered",),
    "dnn_slice": ("registered",),
    "sm_forwarding": ("registered",),
    "sequence": ("started", "request", "challenge", "security", "registered"),
    "nas_timeout": ("started", "request", "challenge", "security", "registered"),
    "tunnel": ("pdu",),
    "http": ("tunnel", "first"),
    "release": ("second", "release"),
    "original": ("release",),
}
CONTROLLER_FAILURES = ("reject_count", "counters", "service", "dual", "timeout", "inconsistent")
TARGETS = {"open5gs-amf": "core:9091", "open5gs-smf": "core:9092", "open5gs-upf": "core:9093",
           "open5gs-pcf": "core:9094", "corescope-probe": "core:9095"}
METRICS = {
    "fivegs_amffunction_amf_authreq": ("open5gs-amf", "auth"),
    "fivegs_amffunction_amf_authreject": ("open5gs-amf", "reject"),
    "fivegs_amffunction_rm_reginitsucc": ("open5gs-amf", "registrations"),
    "fivegs_smffunction_sm_pdusessioncreationsucc": ("open5gs-smf", "created"),
    "fivegs_upffunction_upf_sessionnbr": ("open5gs-upf", "upf"),
    "corescope_events_published_seconds": ("corescope-probe", "published"),
    "corescope_access_id": ("corescope-probe", "id"),
}
BOOTS = tuple(k for k in TARGETS if k.startswith("open5gs-"))
NAMES = "|".join((*METRICS, "process_start_time_seconds", "corescope_access_seconds"))
QUERY = ('{__name__=~"' + NAMES + '",job=~"open5gs-(amf|upf|smf|pcf)|corescope-probe"}'
         ' and on(job,instance) ((up == 1) and (timestamp(up) >= time()-12))')


def empty():
    return dict(original=0, requested=0, events={}, checks=[], final=0)


def last_step(events):
    # Object key order can change when an archive is serialized.
    return next((k for k in reversed(STEPS) if k in events), None)


def valid_stop(data, row):
    fault = data["failure"]
    if (not isinstance(fault, dict) or set(fault) != {"code", "at"}
            or not isinstance(fault["code"], str) or type(fault["at"]) is not int
            or row["stage"] != "unverified" or row["reason"] != "access"
            or data["final"] or not data["requested"] or row["available"] < 3
            or any(row[k] != 2 for k in ("checks", "temporary", "proofs"))
            or not row["issued"] <= row["frozen"] < row["injected"] <= row["detected"] <= row["applied"]
            <= row["committed"] < row["http_first"] < row["http_second"] < row["final_probe"]
            or not max([data["requested"], *data["events"].values(), *data["checks"]]) <= fault["at"] <= row["updated"]):
        return False
    code = fault["code"]
    if code == "dual":
        return "release" in data["events"] and len(data["checks"]) < 2
    return code in CONTROLLER_FAILURES or last_step(data["events"]) in GUEST_FAILURES.get(code, ())


def sequence(events, start, end):
    """Partial reports must be prefixes of a single ordered registration."""
    if not isinstance(events, dict) or set(events) != set(STEPS[:len(events)]):
        return False
    times = [events[k] for k in STEPS if k in events]
    return (all(type(t) is int and 0 < start <= t <= end for t in times) and times == sorted(times)
            and all(b not in events or events[a] < events[b] for a, b in
                    (("tunnel", "first"), ("first", "second"), ("second", "release"), ("release", "restored"))))


def valid(row):
    data = row["access"]
    if not isinstance(data, dict) or set(data) - {"failure"} != set(empty()):
        return False
    e, checks = data["events"], data["checks"]
    original, requested, final = data["original"], data["requested"], data["final"]
    if (not isinstance(checks, list) or len(checks) > 2
            or any(type(t) is not int or not 0 <= t <= row["updated"] for t in (original, requested, final, *checks))
            or original and not 0 < row["final_probe"] <= original
            or requested and not 0 < original <= requested < row["issued"]+150
            or not sequence(e, requested, row["updated"])
            or checks and ("first" not in e or checks[0] <= e["first"])
            or len(checks) == 2 and ("second" not in e or checks[1] <= max(checks[0], e["second"]))
            or checks and "release" in e and checks[-1] >= e["release"]
            or final and (len(checks) != 2 or "restored" not in e or final <= e["restored"])):
        return False
    if "failure" in data:
        return valid_stop(data, row)
    return row["stage"] != "verified" or final > 0


def parse(rows, scope, ticket, now):
    data, events = {}, {}
    reason = None
    for row in rows:
        labels = row["metric"]
        job, name = labels["job"], labels["__name__"]
        value = float(row["value"][1])
        if (labels["instance"] != TARGETS[job] or not value.is_integer() or not 0 <= value < 2**48):
            raise ValueError
        if name == "corescope_access_seconds":
            step = labels["step"]
            if not value or job != "corescope-probe" or step not in (*STEPS, "failed") or step in events:
                raise ValueError
            if "reason" in labels:
                reason = labels["reason"]
                if step != "failed" or not isinstance(reason, str) or reason not in GUEST_FAILURES:
                    raise ValueError
            events[step] = int(value)
            continue
        if name == "process_start_time_seconds":
            if job not in BOOTS or not value:
                raise ValueError
            key = job
        else:
            expected, key = METRICS[name]
            if expected != job or key == "id" and labels.get("scope") != scope:
                raise ValueError
        if key in data:
            raise ValueError
        data[key] = int(value)
    failed = events.pop("failed", 0)
    if (set(data) != {*BOOTS, *(k for _, k in METRICS.values())} or data["id"] != ticket
            or not 0 <= now-data["published"] <= 12 or not sequence(events, 1, data["published"])
            or failed and not max(events.values(), default=1) <= failed <= data["published"]
            or reason and last_step(events) not in GUEST_FAILURES[reason]):
        raise ValueError
    if reason:
        data["failure"] = reason
    return data, events, failed


def read(url, scope, ticket):
    try:
        return parse(vector(url, QUERY), scope, ticket, time.time())
    except (ValueError, OverflowError, KeyError, TypeError, IndexError) as exc:
        raise TelemetryError("Missing, stale or inconsistent fresh UE evidence") from exc


def baseline(url, scope, ticket):
    data, events, failed = read(url, scope, ticket)
    if events or failed or data["upf"] != 1:
        raise TelemetryError("Expected an unused assurance guest with one UPF session")
    return data


def counter_issue(before, current):
    """An AMF counter alone cannot attribute a rejection to a particular UE."""
    if (any(before[k] != current[k] for k in (*BOOTS, "id"))
            or current["reject"] < before["reject"]
            or current["auth"] < before["auth"] or current["upf"] not in (1, 2)
            or any(current[k]-before[k] not in (0, 1) for k in ("registrations", "created"))):
        return "counters"
    if current["reject"] > before["reject"]:
        return "reject_count"


def changed(before, current):
    if counter_issue(before, current):
        raise TelemetryError("Core restart, rejection or competing UE during assurance")
    return (current["auth"] > before["auth"] and current["registrations"] > before["registrations"]
            and current["created"] > before["created"])
