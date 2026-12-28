"""Detect scoped faults and require positive, independent evidence of recovery."""

from dataclasses import asdict, dataclass, field

from .diagnosis import diagnose, timeline
from .model import prioritize
from .runbooks import FUNCTIONS, GUIDES
from .telemetry import Snapshot


@dataclass
class Incident:
    evidence: dict[str, float]
    last_seen: dict[str, float] = field(default_factory=dict)
    confirmations: int = 0
    verifying_since: int | None = None


class Monitor:
    def __init__(self, min_ues: int = 1, expect_data: bool = False,
                 ai_port: int | None = None, *, cloud_lab: bool = False):
        self.min_ues = min_ues
        self.cloud_lab = cloud_lab
        self.expect_data = expect_data or cloud_lab
        self.ai_port = ai_port
        self.active: dict[str, Incident] = {}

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
        events, unknown, waiting = [], [], []
        for name, status, keys in self._checks(snapshot.values):
            incident = self.active.get(name)
            if status in ("unknown", "blocked"):
                unknown.append(name)
            if status == "waiting":
                waiting.append(name)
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
            if name == "reachability" and self.cloud_lab:
                trial = snapshot.trial
                if trial and trial.stage in ("pending", "verifying"):
                    incident.verifying_since = trial.changed
                if incident.verifying_since and status == "pass":
                    # A fresh NG Setup in this single-UE lab also permits
                    # independent recovery after a complete guest restart.
                    rebooted = snapshot.log_times.get("ng_setup", 0) > incident.verifying_since
                    finished = trial and trial.stage not in ("pending", "verifying")
                    if not (finished and trial.probe_started > trial.changed or not trial and rebooted):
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

        return {
            "status": "incident" if self.active else "unknown" if unknown else "clear",
            "active": {name: i.confirmations for name, i in self.active.items()},
            "unknown": unknown,
            "waiting": waiting,
            "metrics": snapshot.values,
            "timeline": timeline(snapshot.log_times),
            "repair": asdict(snapshot.trial) if snapshot.trial else None,
            "events": events,
        }
