"""One instant Prometheus query. Only aggregate values enter the agent."""

import json
import math
import time
from dataclasses import dataclass
from http.client import HTTPException
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .runbooks import FUNCTIONS


@dataclass(frozen=True)
class Snapshot:
    values: dict[str, float]
    stamps: dict[str, float]  # actual scrape times, not query evaluation times


# Each entry is (lab job suffix, metric, aggregation). Counters use increase
# or rate before summing so individual series resets are handled by Prometheus.
SIGNALS = {
    **{nf: (nf, "up", "min({})") for nf in FUNCTIONS},
    "registered": ("amf", "fivegs_amffunction_rm_registeredsubnbr", "sum({})"),
    "reg_requests_5m": ("amf", "fivegs_amffunction_rm_reginitreq", "sum(increase({}[5m]))"),
    "reg_success_5m": ("amf", "fivegs_amffunction_rm_reginitsucc", "sum(increase({}[5m]))"),
    "rejects_5m": ("amf", "fivegs_amffunction_amf_authreject", "sum(increase({}[5m]))"),
    "reject_samples": ("amf", "fivegs_amffunction_amf_authreject", "min(count_over_time({}[5m]))"),
    "sessions": ("smf", "fivegs_smffunction_sm_sessionnbr", "sum({})"),
    "pdu_requests_5m": ("smf", "fivegs_smffunction_sm_pdusessioncreationreq", "sum(increase({}[5m]))"),
    "n3_in_pps": ("upf", "fivegs_ep_n3_gtp_indatapktn3upf", "sum(rate({}[1m]))"),
    "n3_out_pps": ("upf", "fivegs_ep_n3_gtp_outdatapktn3upf", "sum(rate({}[1m]))"),
}


CLOUD_SIGNALS = {
    # Open5GS 2.7.6 exports two unmaintained packet counters. Measure the
    # dedicated UPF-side N3 interface in the guest instead.
    "n3_in_pps": ("corescope_n3_rx_packets_total", "sum(rate({}[1m]))"),
    "n3_out_pps": ("corescope_n3_tx_packets_total", "sum(rate({}[1m]))"),
    "n6_success": ("corescope_ue_n6_success", "min({})"),
}


def query(cloud_lab: bool = False) -> str:
    parts = []
    for name, (job, metric, aggregation) in SIGNALS.items():
        if cloud_lab and name in CLOUD_SIGNALS:
            continue
        selector = f'{metric}{{job="open5gs-{job}"}}'
        for label, expr in ((name, aggregation.format(selector)),
                            (name + "_ts", f"min(timestamp({selector}))")):
            parts.append(f'label_replace({expr}, "signal", "{label}", "", ".*")')
    if cloud_lab:
        # A running HTTP server may serve a frozen file. Verify measurement
        # time, independently of Prometheus's most recent successful scrape.
        job = '{job="corescope-probe"}'
        measured = f"min(corescope_ue_n6_checked_seconds{job}) and (min(up{job}) == 1)"
        for name, (metric, aggregation) in CLOUD_SIGNALS.items():
            value = aggregation.format(metric + job)
            parts.append(f'label_replace({value}, "signal", "{name}", "", ".*")')
            parts.append(f'label_replace({measured}, "signal", "{name}_ts", "", ".*")')
    return " or ".join(parts)


class TelemetryError(Exception):
    """A poll failed. Keep open incidents until usable evidence returns."""


def parse(payload: dict, now: float) -> Snapshot:
    if payload["status"] != "success" or payload["data"]["resultType"] != "vector":
        raise ValueError("Expected a successful Prometheus instant vector")
    samples = {}
    for row in payload["data"]["result"]:
        label = row["metric"]["signal"]
        if label in samples:
            raise ValueError("Duplicate aggregate")
        samples[label] = float(row["value"][1])

    values, stamps = {}, {}
    for name in (*SIGNALS, "n6_success"):
        value = samples.get(name)
        stamp = samples.get(name + "_ts")
        if value is None or stamp is None or not 0 <= now - stamp <= 30:
            continue
        if not math.isfinite(value) or value < 0 or (name in (*FUNCTIONS, "n6_success") and value not in (0, 1)):
            continue
        values[name], stamps[name] = value, stamp
    return Snapshot(values, stamps)


def poll(base_url: str, *, cloud_lab: bool = False) -> Snapshot:
    request = Request(
        base_url.rstrip("/") + "/api/v1/query",
        data=urlencode({"query": query(cloud_lab)}).encode(),
    )
    try:
        with urlopen(request, timeout=5) as response:
            return parse(json.loads(response.read(65536)), time.time())
    except (OSError, HTTPException, KeyError, IndexError, TypeError, ValueError, OverflowError) as exc:
        raise TelemetryError("Prometheus unavailable or invalid response") from exc
