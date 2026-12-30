"""Bounded minute observations from the single-guest cloud Prometheus."""

import json
import math
from http.client import HTTPException
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .runbooks import FUNCTIONS
from .telemetry import TelemetryError


MINUTES = 60
JOBS = {"open5gs-" + nf: nf for nf in FUNCTIONS} | {"corescope-probe": "probe"}
PROCESS = ("open", "limit", "boot")
FIELDS = {nf: {"ok", "cpu", "rss", *PROCESS} for nf in FUNCTIONS}
FIELDS["amf"].add("registered")
FIELDS["smf"].update(("sessions", "peers"))
FIELDS["upf"].add("peers")
POLICY = {"policies": "sessionnbr", "requests": "policysmassoreq", "successes": "policysmassosucc"}
FIELDS["pcf"].update(POLICY)
QUALITY = {"timeouts": "pfcp_heartbeat_timeouts_total", "failures": "registration_failures_total",
           "setups": "pdu_setups_total", "latency": "pdu_setup_seconds", "observed": "pdu_setup_observed_seconds"}
FIELDS["probe"] = {"ok", "echo", "checked", "rx", "tx", "drill", *QUALITY}


def query():
    """Keep only the job and instance for matching. Never combine multiple targets."""
    parts = []

    def add(name, expression):
        parts.append(f'label_replace(({expression}), "signal", "{name}", "", ".*")')

    jobs = '{job=~"open5gs-(amf|smf|upf|pcf)"}'
    probe = '{job="corescope-probe"}'
    all_jobs = '{job=~"open5gs-(amf|smf|upf|pcf)|corescope-probe"}'
    up = "up" + all_jobs
    # The cloud lab scrapes every five seconds. Avoid treating Prometheus
    # lookback values or sparse endpoints as a full minute of observations.
    add("ok", f"(min_over_time({up}[1m]) == 1) and (count_over_time({up}[1m]) >= 10)"
              f" and (timestamp({up}) > time() - 15)")
    for name, metric in (("open", "process_open_fds"), ("limit", "process_max_fds"),
                         ("boot", "process_start_time_seconds")):
        selector = metric + jobs
        expr = f"{selector} and (timestamp({selector}) > time() - 15)"
        if name != "open":
            expr += f" and (changes({selector}[1m]) == 0)"
        add(name, expr)
    for name, selector in (("cpu", "process_cpu_seconds_total" + jobs),
                           ("rss", "process_resident_memory_bytes" + jobs),
                           *((k, "corescope_" + metric + probe) for k, metric in QUALITY.items())):
        value = f"rate({selector}[1m])" if name == "cpu" else selector
        expr = (f"{value} and (count_over_time({selector}[1m]) >= 10)"
                f" and (timestamp({selector}) > time() - 15)")
        if name in ("cpu", "timeouts", "failures", "setups"):
            expr += f" and (resets({selector}[1m]) == 0)"
        add(name, expr)
    for key, selector in (
        ("registered", 'fivegs_amffunction_rm_registeredsubnbr{job="open5gs-amf"}'),
        ("sessions", 'fivegs_smffunction_sm_sessionnbr{job="open5gs-smf"}'),
    ):
        add(key, f"sum by (job,instance) ({selector})"
                 f" and (min by (job,instance) (timestamp({selector})) > time() - 15)"
                 f" and (max by (job,instance) (changes({selector}[1m])) == 0)")
    # PCF counters can carry slice labels. Check resets and coverage per
    # series before aggregating, retaining only the target identity.
    for name, suffix in POLICY.items():
        selector = "fivegs_pcffunction_pa_" + suffix + '{job="open5gs-pcf"}'
        check = "changes" if name == "policies" else "resets"
        add(name, f"sum by (job,instance) ({selector})"
                  f" and (min by (job,instance) (count_over_time({selector}[1m])) >= 10)"
                  f" and (min by (job,instance) (timestamp({selector})) > time() - 15)"
                  f" and (max by (job,instance) ({check}({selector}[1m])) == 0)")
    peers = 'pfcp_peers_active{job=~"open5gs-(smf|upf)"}'
    add("peers", f"min_over_time({peers}[1m]) and (timestamp({peers}) > time() - 15)"
                 f" and (changes({peers}[1m]) == 0)")
    echo = "corescope_ue_n6_success" + probe
    add("echo", f"min_over_time({echo}[1m]) and (count_over_time({echo}[1m]) >= 10)")
    add("checked", "corescope_ue_n6_checked_seconds" + probe)
    add("drill", f"present_over_time(corescope_repair_id{probe}[1m])")
    for direction in ("rx", "tx"):
        counter = f"corescope_n3_{direction}_packets_total{probe}"
        add(direction, f"rate({counter}[1m]) and (resets({counter}[1m]) == 0)"
                       f" and (count_over_time({counter}[1m]) >= 10)")
    return " or ".join(parts)


def parse(payload, end, targets=None):
    if (payload["status"] != "success" or payload["data"]["resultType"] != "matrix"
            or payload.get("warnings")):
        raise ValueError("Incomplete historical response")
    rows = [{} for _ in range(MINUTES)]
    if targets is None:
        targets = {}
    seen = set()
    for series in payload["data"]["result"]:
        labels = series["metric"]
        job, key, instance = JOBS[labels["job"]], labels["signal"], labels["instance"]
        if (key not in FIELDS[job] or not isinstance(instance, str) or not instance
                or targets.setdefault(job, instance) != instance
                or (job, key) in seen):
            raise ValueError("Ambiguous historical target")
        seen.add((job, key))
        previous = -1
        for stamp, raw in series["values"]:
            if type(stamp) not in (int, float) or (end - stamp) % 60 != 0:
                raise ValueError("Off-grid historical measurement")
            index = MINUTES - 1 - int((end - stamp) / 60)
            if not previous < index < MINUTES:
                raise ValueError("Unordered historical measurement")
            previous = index
            value = float(raw)
            if not math.isfinite(value) or not 0 <= value <= 2**53:
                raise ValueError("Invalid historical measurement")
            rows[index][job, key] = value
    return rows


def read(url, end, targets=None):
    params = dict(query=query(), start=end - (MINUTES - 1) * 60, end=end, step=60, timeout="2s")
    request = Request(url.rstrip("/") + "/api/v1/query_range", data=urlencode(params).encode())
    try:
        with urlopen(request, timeout=3) as response:
            return parse(json.loads(response.read(262144)), end, targets)
    except (OSError, HTTPException, KeyError, IndexError, TypeError, ValueError, RecursionError, OverflowError) as exc:
        raise TelemetryError("Historical telemetry unavailable") from exc
