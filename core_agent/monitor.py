"""Detect scoped faults and require positive, independent evidence of recovery."""

from dataclasses import asdict, dataclass, field

from .correlation import correlate
from .diagnosis import diagnose, timeline
from .forecast import TrafficTrend
from .model import prioritize
from .runbooks import FUNCTIONS, GUIDES
from .session_check import session_check
from .telemetry import Snapshot


@dataclass
class Incident:
    evidence: dict[str, float]
    last_seen: dict[str, float] = field(default_factory=dict)
    confirmations: int = 0
    verifying_since: int | None = None


def trial_finished(snapshot, trial, since, keys):
    if not trial:
        # An independent guest boot can also restore service.
        return snapshot.log_times.get("ng_setup", 0) > since
    if trial.stage in ("pending", "verifying"):
        return False
    baseline = trial.changed
    if trial.scope == "n4" and trial.stage != "committed":
        # After rollback PFCP gauges can still show one peer until the
        # heartbeat timeout. Wait for the exercise timer to restore N4.
        restored = snapshot.log_times.get("n4_restored", 0)
        if restored <= max(baseline, snapshot.log_times.get("n4_isolated", 0)):
            return False
        baseline = restored
    return trial.probe_started > baseline and all(snapshot.stamps[k] > baseline for k in keys)


class Monitor:
    def __init__(self, min_ues: int = 1, expect_data: bool = False,
                 ai_port: int | None = None, *, cloud_lab: bool = False):
        self.min_ues = min_ues
        self.cloud_lab = cloud_lab
        self.expect_data = expect_data or cloud_lab
        self.ai_port = ai_port
        self.active: dict[str, Incident] = {}
        self.trend = TrafficTrend()

    def _checks(self, values):
        """Yield (incident name, status, evidence keys). A blocked check cannot clear."""
        for nf in FUNCTIONS:
            if nf not in values:
                yield nf, "unknown", ()
            else:
                yield nf, "pass" if values[nf] else "fault", (nf,)

        amf = values.get("amf") == 1
        registered = values.get("registered") if amf else None
        if self.min_ues:
            if registered is None:
                yield "registration", "unknown", ()
            else:
                status = "fault" if registered < self.min_ues else "pass"
                yield "registration", status, ("amf", "registered")

        # Silence after rejects is inconclusive until registrations actually resume.
        auth = ("amf", "rejects_5m")
        if not amf or "rejects_5m" not in values:
            yield "authentication", "unknown", ()
        elif values["rejects_5m"] > 0:
            yield "authentication", "fault", auth
        elif "authentication" in self.active:
            keys = auth + ("registered", "reg_success_5m", "reject_samples")
            if not all(key in values for key in keys):
                yield "authentication", "unknown", ()
            elif registered and values["reg_success_5m"] > 0 and values["reject_samples"] >= 60:
                yield "authentication", "pass", keys
            else:
                yield "authentication", "waiting", ()

        if not self.expect_data:
            return
        if self.cloud_lab:
            peers = ("smf", "upf", "smf_peers", "upf_peers")
            if (not values.get("smf") or not values.get("upf")
                    or not all(k in values for k in peers)):
                yield "association", "unknown", ()
            else:
                connected = values["smf_peers"] > 0 and values["upf_peers"] > 0
                yield "association", "pass" if connected else "fault", peers
            if "n6_success" not in values:
                yield "reachability", "unknown", ()
            else:
                yield "reachability", "pass" if values["n6_success"] else "fault", ("n6_success",)
        session = ("amf", "registered", "smf", "sessions")
        sessions = values.get("sessions") if values.get("smf") == 1 else None
        if not registered or sessions is None:
            yield "session", "blocked" if registered == 0 else "unknown", ()
        else:
            yield "session", "pass" if sessions else "fault", session

        traffic = session + ("upf", "n3_in_pps", "n3_out_pps")
        if not registered or not sessions:
            yield "traffic", "blocked", ()
        elif values.get("upf") != 1 or not all(key in values for key in traffic):
            yield "traffic", "unknown", ()
        else:
            moving = values["n3_in_pps"] > 0 and values["n3_out_pps"] > 0
            yield "traffic", "pass" if moving else "fault", traffic

    def _open(self, name, values, evidence):
        guide = GUIDES[name]
        index, method = 0, "runbook"
        # Prefer direct evidence over a model's ranking of plausible causes.
        if name == "registration" and values.get("rejects_5m", 0) > 0:
            index, method = 2, "authentication_evidence"
        elif (name == "reachability" and values.get("amf") and values.get("smf")
              and values.get("registered") and values.get("sessions")):
            # Keep the control-plane context without requiring it as proof
            # that a subsequent echo received a reply.
            evidence.update(registered=values["registered"], sessions=values["sessions"])
            index, method = 1, "session_evidence"
        elif self.ai_port:
            try:
                index = prioritize(guide, values, self.ai_port)
                method = "local_model"
            except ValueError:
                method = "runbook_fallback"
        return {
            "event": "opened", "id": name, **asdict(guide),
            "evidence": evidence,
            "first_check": guide.checks[index], "prioritized_by": method,
        }

    def observe(self, snapshot: Snapshot) -> dict:
        events, unknown, waiting, faults = [], [], [], []
        for name, status, keys in self._checks(snapshot.values):
            incident = self.active.get(name)
            if status in ("unknown", "blocked"):
                unknown.append(name)
            if status == "waiting":
                waiting.append(name)
            if status == "fault":
                faults.append(name)
            if status == "fault" and incident is None:
                evidence = {k: snapshot.values[k] for k in keys}
                if name == "registration":
                    evidence["minimum_ues"] = self.min_ues
                incident = self.active[name] = Incident(evidence)
                opened = self._open(name, snapshot.values, evidence)
                finding = diagnose(name, snapshot)
                if finding:
                    opened["diagnosis"] = finding
                events.append(opened)
            if incident is None:
                continue

            # A temporary improvement can disappear on watchdog rollback.
            # The controller verifies on new observations independently.
            if name in ("reachability", "association") and self.cloud_lab:
                trial = snapshot.trial
                if trial and trial.incident != name:
                    trial = None
                if trial and trial.stage != "committed":
                    incident.verifying_since = trial.changed
                if incident.verifying_since and status == "pass":
                    if not trial_finished(snapshot, trial, incident.verifying_since, keys):
                        waiting.append(name)
                        incident.confirmations = 0
                        continue
                    incident.verifying_since = None

            if status != "pass":
                incident.confirmations = 0
                for key in keys:
                    incident.last_seen[key] = max(incident.last_seen.get(key, 0), snapshot.stamps[key])
                continue

            # A faster poll, a lagging target or a replay must not verify recovery.
            if any(snapshot.stamps[k] <= incident.last_seen.get(k, 0) for k in keys):
                continue
            incident.last_seen = {k: snapshot.stamps[k] for k in keys}
            incident.confirmations += 1
            if incident.confirmations == 2:
                guide = GUIDES[name]
                events.append({
                    "event": "recovered", "id": name, "scope": guide.recovery,
                    "at_open": incident.evidence,
                    "evidence": {k: snapshot.values[k] for k in keys},
                    "confirmed_at": incident.last_seen,
                    "sources": guide.sources,
                })
                del self.active[name]

        # Forecasting never participates in fault, recovery or approval decisions.
        usable = (self.expect_data and not unknown and not waiting
                  and not (snapshot.trial and snapshot.trial.stage in ("pending", "verifying")))
        if usable and faults == ["traffic"]:
            for event in events:
                if event["id"] == "traffic" and event["event"] == "opened":
                    event.update(self.trend.preceding_warning(snapshot) or {})
        return {
            "status": "incident" if self.active else "unknown" if unknown else "clear",
            "forecast": self.trend.observe(snapshot, usable and not self.active),
            "active": {name: i.confirmations for name, i in self.active.items()},
            "unknown": unknown,
            "waiting": waiting,
            "metrics": snapshot.values,
            "timeline": timeline(snapshot.log_times),
            "repair": asdict(snapshot.trial) if snapshot.trial else None,
            "session_check": session_check(snapshot),
            "investigations": correlate(snapshot, faults),
            "events": events,
        }
