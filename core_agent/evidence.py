"""One bounded Prometheus follow-up per group of newly detected incidents."""

import json
import math
from http.client import HTTPException
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .runbooks import FUNCTIONS
from .telemetry import TelemetryError


# Only fixed, subscriber-free aggregates are admitted to an investigation.
# Each entry specifies a job, metric, PromQL operation and operator-facing label.
METRICS = {
    "gnbs": ("amf", "gnb", "sum", "AMF · connected gNBs"),
    "ran_ues": ("amf", "ran_ue", "sum", "AMF · RAN UE contexts"),
    "auth_attempts": ("amf", "fivegs_amffunction_amf_authreq", "increase", "AMF · auth requests in 5 min"),
    "pdu_success": ("smf", "fivegs_smffunction_sm_pdusessioncreationsucc", "increase", "SMF · PDU successes in 5 min"),
    "smf_state": ("smf", "pfcp_sessions_active", "sum", "SMF · active PFCP sessions"),
    "upf_state": ("upf", "fivegs_upffunction_upf_sessionnbr", "sum", "UPF · sessions"),
    "flows": ("upf", "fivegs_upffunction_upf_qosflows", "sum", "UPF · QoS flows"),
    **{nf + "_restarts": (nf, "process_start_time_seconds", "changes", nf.upper() + " · start time changes in 2 min")
       for nf in ("smf", "upf")},
    **{nf + "_changes": (nf, "up", "changes", nf.upper() + " · scrape state changes in 2 min")
       for nf in FUNCTIONS},
}
ACCESS = ("gnbs", "ran_ues", "auth_attempts")
PATH = ("smf_state", "upf_state", "flows")
PLANS = {
    "registration": ACCESS, "authentication": ACCESS,
    "association": ("smf_restarts", "upf_restarts", *PATH),
    "session": ("pdu_success", *PATH),
    "traffic": PATH, "reachability": PATH,
    **{nf: (nf + "_changes",) for nf in FUNCTIONS},
}


def query(plan):
    """Pin each expression to its failed sample, including on retries."""
    expressions = []
    for index, (key, stamp) in enumerate(plan):
        job, metric, operation, _ = METRICS[key]
        selector = f'{metric}{{job="open5gs-{job}"}}'
        at = f" @ {stamp:.3f}"
        if operation == "sum":
            value = f"sum({selector}{at})"
        else:
            window = "5m" if operation == "increase" else "2m"
            value = f"sum({operation}({selector}[{window}]{at}))"
        if metric != "up":
            # Never treat a failed scrape or a partial NF pool as a zero gauge.
            up = f'up{{job="open5gs-{job}"}}{at}'
            value += f" and (min({up}) == 1) and (count({up}) == count(group by (instance) ({selector}{at})))"
        for suffix, expr in (("", value), ("_ts", f"min(timestamp({selector}{at}))")):
            expressions.append(f'label_replace(({expr}), "signal", "x{index}{suffix}", "", ".*")')
    return " or ".join(expressions)


def parse(payload, plan):
    if payload["status"] != "success" or payload["data"]["resultType"] != "vector":
        raise ValueError("Expected an instant vector")
    allowed = {f"x{i}{suffix}" for i in range(len(plan)) for suffix in ("", "_ts")}
    samples = {}
    for row in payload["data"]["result"]:
        label = row["metric"]["signal"]
        if label not in allowed:
            continue
        if label in samples:
            raise ValueError("Ambiguous evidence")
        samples[label] = float(row["value"][1])
    results = {}
    for index, (key, bound) in enumerate(plan):
        value = samples.get(f"x{index}")
        stamp = samples.get(f"x{index}_ts")
        if (value is None or stamp is None or not math.isfinite(value) or value < 0
                or not 0 < stamp <= bound or bound - stamp > 30):
            continue
        if METRICS[key][2] != "increase" and not value.is_integer():
            continue
        results[key, bound] = (value, stamp)
    return results


def reader(url):
    def collect(plan):
        request = Request(url.rstrip("/") + "/api/v1/query",
                          data=urlencode({"query": query(plan), "timeout": "1s"}).encode())
        try:
            with urlopen(request, timeout=2) as response:
                return parse(json.loads(response.read(65536)), plan)
        except (OSError, HTTPException, KeyError, IndexError, TypeError, ValueError,
                RecursionError, OverflowError) as exc:
            raise TelemetryError("Additional measurements unavailable") from exc
    return collect
