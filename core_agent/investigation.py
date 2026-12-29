"""Compare fault explanations without modifying the monitor or issuing repairs."""

from dataclasses import dataclass, field, replace

from .diagnosis import SCOPES, diagnose
from .evidence import METRICS, PLANS
from .preflight import eligible
from .runbooks import FUNCTIONS, GUIDES
from .telemetry import Snapshot, TelemetryError


ORDER = ("observed", "supported", "mixed", "possible", "weakened")


def trigger(name, snapshot):
    if name == "association" and snapshot.values.get("upf_peers") == 0:
        return "upf_peers"
    if name == "traffic" and snapshot.values.get("n3_out_pps") == 0:
        return "n3_out_pps"
    return name if name in FUNCTIONS else SCOPES[name][0]


def compare(name, opening, readings):
    """A tie, no support or contradictory evidence cannot select a cause."""
    bound = opening.stamps[trigger(name, opening)]
    v = {key: value for key, value in opening.values.items()
         if key in opening.stamps and 0 <= bound - opening.stamps[key] <= 30}
    v.update({k: value for k, (value, _) in readings.items()})
    times = opening.log_times
    guide = GUIDES[name]
    candidates = []

    def recent(event, cleared, window=60):
        stamp = times.get(event, 0)
        return stamp > times.get(cleared, 0) and 0 <= bound - stamp <= window

    def add(title, check, support=(), against=(), observed=False, symptom=False):
        pro = [reason for reason in support if reason]
        con = [reason for reason in against if reason]
        if pro and con:
            level = "mixed"
        elif pro:
            level = "observed" if observed else "supported"
        else:
            level = "weakened" if con else "possible"
        candidates.append(dict(title=title, level=level, support=pro, against=con, check=check, symptom=symptom))

    if name in FUNCTIONS:
        others = [v.get(nf) for nf in FUNCTIONS if nf != name]
        isolated = all(x == 1 for x in others)
        shared = 0 in others
        add("Isolated metrics endpoint failure", guide.checks[0],
            [isolated and "The other three network functions were reachable."],
            [shared and "Another network function also failed its scrape."])
        add("Shared scrape path interruption", "Compare the scrape targets and their common network path.",
            [shared and "Several Open5GS scrapes failed together."],
            [isolated and "The other three scrape targets responded."])
        add("Intermittent target availability", guide.checks[1],
            [v.get(name + "_changes", 0) >= 2 and "Scrape status changed repeatedly in two minutes."])
    elif name in ("registration", "authentication"):
        rejected = recent("auth_reject", "registered", 300)
        add("Authentication rejection", GUIDES["authentication"].checks[0],
            [rejected and "The UE logged an authentication rejection.",
             v.get("rejects_5m", 0) > 0 and "The AMF counted rejects in the last five minutes."],
            [v.get("rejects_5m") == 0 and "No AMF rejects were measured in this window.",
             times.get("auth_reject") and recent("registered", "auth_reject", 300)
             and "A registration succeeded after the latest recorded rejection."])
        add("N2 access interruption", GUIDES["registration"].checks[1],
            [recent("ng_failed", "ng_setup") and "The gNB reported failed NG Setup.",
             v.get("gnbs") == 0 and "The AMF saw no connected gNB."],
            [v.get("gnbs", 0) > 0 and "The AMF still saw a connected gNB.",
             recent("ng_setup", "ng_failed") and "The latest NG Setup succeeded."])
        if name == "registration":
            add("No recent UE registration attempt", GUIDES[name].checks[0],
                [v.get("reg_requests_5m") == 0 and v.get("ran_ues") == 0
                 and "No initial registration increase or RAN UE context was observed."],
                [v.get("reg_requests_5m", 0) > 0 and "The AMF saw initial registration requests.",
                 v.get("auth_attempts", 0) > 0 and "The AMF issued authentication requests."])
        else:
            add("Earlier rejects remain in the rolling window",
                "Compare timestamps of UE rejects and successful registrations before changing a profile.",
                [times.get("auth_reject") and recent("registered", "auth_reject", 300)
                 and "The latest registration followed the rejection.",
                 v.get("auth_attempts") == 0 and "No new authentication request increase was measured."],
                [rejected and "The latest UE reject has no later recorded registration."])
    elif name == "association":
        finding = diagnose(name, opening)
        isolated = finding and finding["level"] == "observed"
        add("Private N4 path isolated", guide.checks[0],
            [isolated and finding["explanation"]], observed=True)
        add("SMF or UPF restart", guide.checks[1],
            [v.get(nf + "_restarts", 0) > 0 and f"{nf.upper()} process start time changed in two minutes."
             for nf in ("smf", "upf")],
            [v.get("smf_restarts") == v.get("upf_restarts") == 0
             and "Neither peer showed a start time change in the available samples."])
        add("PFCP transport or heartbeat failure", guide.checks[0],
            [recent("pfcp_down", "pfcp_up", 105) and "The SMF logged peer loss.",
             recent("upf_pfcp_down", "upf_pfcp_up", 105) and "The UPF logged peer loss."], symptom=True)
    elif name == "session":
        rejected = recent("pdu_reject", "pdu_active")
        lost = any(rejected and v.get(gauge) == 0 and recent(prefix + "_down", prefix + "_up")
                   and times[prefix + "_down"] < times["pdu_reject"]
                   for gauge, prefix in (("smf_peers", "pfcp"), ("upf_peers", "upf_pfcp")))
        add("N4 loss during session setup", GUIDES["association"].checks[0],
            [lost and "A zero peer count agrees with PFCP loss before the failed setup."],
            [v.get("smf_peers", 0) > 0 and v.get("upf_peers", 0) > 0 and "Both PFCP peers were active."])
        add("Session request rejected", guide.checks[1],
            [rejected and "The UE reported a PDU session rejection."],
            [lost and "Earlier PFCP loss could explain the rejection. Check N4 before subscriber settings."])
        add("No recent PDU session request", guide.checks[0],
            [v.get("pdu_requests_5m") == 0 and "The SMF request counter showed no increase."],
            [(rejected or v.get("pdu_requests_5m", 0) > 0) and "There is evidence of a session request.",
             v.get("pdu_success", 0) > 0 and "Session creation succeeded within five minutes."])
    else:
        if name == "reachability":
            finding = diagnose(name, opening)
            confirmed = finding and finding["level"] == "observed"
            add("N6 host suppressed echo replies", guide.checks[1],
                [confirmed and finding["explanation"]],
                [recent("echo_enabled", "echo_disabled") and "The host had already restored ICMP replies."],
                observed=True)
        up, down = v.get("n3_in_pps"), v.get("n3_out_pps")
        add("Uplink traffic absent at the UPF", GUIDES["traffic"].checks[0],
            [up == 0 and "The N3 ingress rate was zero."],
            [up and "The N3 ingress counter was advancing."])
        add("Return path interruption", GUIDES["traffic"].checks[1],
            [up and down == 0 and "N3 packets arrived at the UPF without outbound traffic."],
            [down and "N3 egress was active over the rate window. A specific echo may still fail."])
    if name in ("traffic", "reachability", "session"):
        smf, upf = v.get("smf_state"), v.get("upf_state")
        add("SMF and UPF session state disagree",
            "Compare the affected PFCP session on both peers before considering a session rebuild.",
            [smf == 0 and upf and "Only the UPF reported session state.",
             smf and upf == 0 and "Only the SMF reported session state.",
             smf and upf and smf != upf and "Session counts differ. Verify the aggregation scope on both peers.",
             smf and v.get("flows") == 0 and "The SMF has a session but the UPF reports zero QoS flows."],
            [smf and upf and v.get("flows")
             and "Both peers have session state and the UPF reports QoS flows. These are aggregate counts."])

    candidates.sort(key=lambda item: ORDER.index(item["level"]))
    first, second = candidates[:2]
    leading = first["level"] in ("observed", "supported") and first["level"] != second["level"]
    return {
        "observed": bound, "candidates": candidates,
        "leading": first["title"] if leading else None,
        "next_check": first["check"] if leading else guide.checks[0],
    }


@dataclass
class Inquiry:
    opening: Snapshot
    signal: str
    attempts: int = 0
    readings: dict = field(default_factory=dict)

    @property
    def bound(self):
        return self.opening.stamps[self.signal]

    def merge_events(self, name, snapshot):
        # An exporter may publish a relevant event one scrape late. Never
        # attribute an event which happened after the failed measurement.
        if name not in SCOPES:
            return False
        times = dict(self.opening.log_times)
        for key in SCOPES[name][1]:
            t = snapshot.log_times.get(key, 0)
            if 0 <= self.bound - t <= 300 and t > times.get(key, 0):
                times[key] = t
        if times == self.opening.log_times:
            return False
        self.opening = replace(self.opening, log_times=times)
        return True

    def result(self, name, stamp):
        result = compare(name, self.opening, self.readings)
        result["updated"] = stamp
        result["attempts"] = self.attempts
        result["checks"] = []
        for key in PLANS[name]:
            value, measured = self.readings.get(key, (None, None))
            result["checks"].append({"label": METRICS[key][3], "value": value, "time": measured})
        return result


class Investigator:
    """Keep a short evidence collection window independent of recovery checks."""

    def __init__(self, collect=None):
        self.collect = collect
        self.pending = {}

    def update(self, opened, snapshot, report, observed_at):
        stamp = int(observed_at)
        fresh, changed, requests = set(), set(), {}
        for event in report["events"]:
            if event["event"] == "opened":
                name = event["id"]
                key = trigger(name, snapshot)
                bound = snapshot.stamps[key]
                times = {k: t for k, t in snapshot.log_times.items() if 0 < t <= bound}
                self.pending[name] = Inquiry(replace(snapshot, log_times=times), key)
                fresh.add(name)
                changed.add(name)

        for name, inquiry in list(self.pending.items()):
            if name not in opened or stamp - opened[name]["opened"] > 30:
                del self.pending[name]
                continue
            if inquiry.merge_events(name, snapshot):
                finding = diagnose(name, inquiry.opening)
                if finding and finding != opened[name].get("diagnosis"):
                    opened[name] = {**opened[name], "follow_up": finding, "updated": stamp}
                changed.add(name)
            retry = (inquiry.attempts == 1 and len(inquiry.readings) < len(PLANS[name])
                     and snapshot.stamps.get(inquiry.signal, 0) > inquiry.bound
                     and report["active"].get(name) == 0 and name not in report["unknown"]
                     and name not in report["waiting"])
            if self.collect and (name in fresh or retry):
                requests[name] = [(key, inquiry.bound) for key in PLANS[name] if key not in inquiry.readings]

        if requests:
            plan = sorted({entry for entries in requests.values() for entry in entries})
            try:
                results = self.collect(plan)
            except TelemetryError:
                results = {}
            for name, keys in requests.items():
                inquiry = self.pending[name]
                inquiry.attempts += 1
                for key in keys:
                    if key in results:
                        inquiry.readings[key[0]] = results[key]
                changed.add(name)
        for name in changed:
            result = self.pending[name].result(name, stamp)
            prior = opened[name].get("root_cause")
            if prior:
                result["initial_leading"] = prior.get("initial_leading", prior["leading"])
            opened[name] = {**opened[name], "root_cause": result}
        report["root_causes"] = {name: item["root_cause"] for name, item in opened.items()
                                 if "root_cause" in item}
        report["updated_causes"] = sorted(changed)
        report["recommendation"] = recommendation(snapshot, report, opened, observed_at)


def recommendation(snapshot, report, opened, now):
    """An advisory expires with the live trial and is never saved as permission."""
    trial = snapshot.trial
    if not trial or trial.stage != "pending" or report["active"] != {trial.incident: 0}:
        return None
    item = opened[trial.incident]
    result = item.get("root_cause")
    if (item.get("repair", {}).get("id") != trial.id or not result or not result["leading"]
            or result["candidates"][0]["level"] != "observed"
            or any(check["value"] is None for check in result["checks"])
            or any(c["level"] in ("mixed", "supported") and not c.get("symptom")
                   for c in result["candidates"][1:])
            or not eligible(snapshot, now, trial.scope)):
        return None
    action = ("Restore the isolated PFCP path" if trial.scope == "n4"
              else "Re-enable echo replies on the private N6 host")
    return {"id": trial.id, "incident": trial.incident, "action": action,
            "expires": trial.changed + 55, "verification": GUIDES[trial.incident].recovery}
