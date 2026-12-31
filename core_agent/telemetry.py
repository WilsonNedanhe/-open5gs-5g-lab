"""One instant Prometheus query for aggregates and allowlisted event times."""

import json
import math
import time
from dataclasses import dataclass, field
from http.client import HTTPException
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .diagnosis import EVENTS
from .runbooks import FUNCTIONS


@dataclass(frozen=True)
class Trial:
    id: int
    stage: str
    changed: int
    probe_started: int
    scope: str = "n6"
    validate: bool = False

    @property
    def incident(self):
        return "association" if self.scope == "n4" else "reachability"


STAGES = ("pending", "verifying", "committed", "rolled_back", "expired", "rejected")


@dataclass(frozen=True)
class Snapshot:
    values: dict[str, float]
    stamps: dict[str, float]  # actual scrape times, not query evaluation times
    log_times: dict[str, int] = field(default_factory=dict)
    trial: Trial | None = None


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


PFCP_SIGNALS = {
    "smf_peers": ("smf", "pfcp_peers_active", "min({})"),
    "upf_peers": ("upf", "pfcp_peers_active", "min({})"),
}

POLICY_SIGNAL = {"policies": ("pcf", "fivegs_pcffunction_pa_sessionnbr", "sum({})")}

CLOUD_SIGNALS = {
    # Open5GS 2.7.6 exports two unmaintained packet counters. Measure the
    # dedicated UPF-side N3 interface in the guest instead.
    "n3_in_pps": ("corescope_n3_rx_packets_total", "sum(rate({}[1m]))"),
    "n3_out_pps": ("corescope_n3_tx_packets_total", "sum(rate({}[1m]))"),
    "n6_success": ("corescope_ue_n6_success", "min({})"),
    "n3_rx_total": ("corescope_n3_rx_packets_total", "sum({})"),
    "n3_tx_total": ("corescope_n3_tx_packets_total", "sum({})"),
}


def query(cloud_lab: bool = False) -> str:
    parts = []
    signals = SIGNALS | PFCP_SIGNALS | POLICY_SIGNAL if cloud_lab else SIGNALS
    for name, (job, metric, aggregation) in signals.items():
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
            if name in ("n3_rx_total", "n3_tx_total"):
                # A pair of counter deltas must describe one interface on one probe.
                value += (f" and (count(up{job}) == 1)"
                          f" and (count({metric}{job}) == 1)"
                          f" and (count(corescope_ue_n6_checked_seconds{job}) == 1)")
            parts.append(f'label_replace({value}, "signal", "{name}", "", ".*")')
            parts.append(f'label_replace({measured}, "signal", "{name}_ts", "", ".*")')
        # Keep only the fixed event label and the latest receipt time.
        live = f"and on(job, instance) (up{job} == 1)"
        parts.append(f'label_replace(max by(event) (corescope_event_time_seconds{job} {live}), '
                     '"signal", "event", "", ".*")')
        parts.append(f'label_replace(min(corescope_events_published_seconds{job} {live}), '
                     '"signal", "published", "", ".*")')
        # Preserve separate rows so multiple targets or stages fail closed.
        for key in ("repair_id", "repair_stage_seconds", "ue_n6_started_seconds"):
            parts.append(f'label_replace(corescope_{key}{job} {live}, "signal", "{key}", "", ".*")')
    return " or ".join(parts)


class TelemetryError(Exception):
    """A poll failed. Keep open incidents until usable evidence returns."""


def parse(payload: dict, now: float) -> Snapshot:
    if payload["status"] != "success" or payload["data"]["resultType"] != "vector":
        raise ValueError("Expected a successful Prometheus instant vector")
    samples, times = {}, {}
    stage = None
    scope = None
    validate = None
    for row in payload["data"]["result"]:
        label = row["metric"]["signal"]
        if label == "repair_stage_seconds":
            stage = row["metric"].get("stage")
            scope = row["metric"].get("scope", "n6")
            validate = row["metric"].get("validate", "0")
        if label == "event":
            event = row["metric"].get("event")
            if event in EVENTS:
                try:
                    stamp = float(row["value"][1])
                except (ValueError, TypeError, OverflowError, IndexError, KeyError):
                    continue
                if stamp.is_integer() and 0 < stamp <= now:
                    times[event] = int(stamp)
            continue
        if label in samples:
            raise ValueError("Duplicate aggregate")
        samples[label] = float(row["value"][1])

    values, stamps = {}, {}
    for name in SIGNALS | PFCP_SIGNALS | POLICY_SIGNAL | CLOUD_SIGNALS:
        value = samples.get(name)
        stamp = samples.get(name + "_ts")
        if value is None or stamp is None or not 0 <= now - stamp <= 30:
            continue
        if not math.isfinite(value) or value < 0 or (name in (*FUNCTIONS, "n6_success") and value not in (0, 1)):
            continue
        if name in (*PFCP_SIGNALS, "policies", "n3_rx_total", "n3_tx_total") and not value.is_integer():
            continue
        values[name], stamps[name] = value, stamp
    published = samples.get("published", 0)
    trial = None
    if not 0 <= now - published <= 30:
        times.clear()
    elif (stage in STAGES and scope in ("n4", "n6")
          and (validate == "0" or scope == "n4" and validate == "1")):
        ticket = samples.get("repair_id", 0.0)
        changed = samples["repair_stage_seconds"]
        started = samples.get("ue_n6_started_seconds", 0.0)
        if (ticket.is_integer() and 0 < ticket < 2**48
                and started.is_integer() and 0 < started <= stamps.get("n6_success", 0)
                and changed.is_integer() and 0 < changed <= published):
            trial = Trial(int(ticket), stage, int(changed), int(started), scope, validate == "1")
    return Snapshot(values, stamps, {k: t for k, t in times.items() if t <= published}, trial)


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


def vector(url, expression):
    """One bounded instant query for additional evidence in isolated trials."""
    request = Request(url + "/api/v1/query", data=urlencode({"query": expression}).encode())
    try:
        with urlopen(request, timeout=4) as response:
            body = json.loads(response.read(16384))
        if body["status"] != "success" or body.get("warnings") or body["data"]["resultType"] != "vector":
            raise ValueError
        return body["data"]["result"]
    except (HTTPException, OSError, KeyError, ValueError, TypeError, RecursionError) as exc:
        raise TelemetryError("No valid trial evidence from Prometheus") from exc
