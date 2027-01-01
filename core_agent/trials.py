"""Run one explicitly authorized trial against a separate disposable Open5GS guest."""

import argparse
import json
import time

from . import access, access_faults, autonomy, function_models, ranges, repair, risk, trial_history, trial_results
from .labcheck import REQUIRED
from .memory import DEFAULT_DIR
from .monitor import Monitor
from .preflight import associated
from .repair import Refused
from .runbooks import FUNCTIONS
from .service_watch import ReturnWatch, TOTALS
from .telemetry import TelemetryError, poll, vector
from .validation import save


DIRECTORY = DEFAULT_DIR / "trials"
URLS = {"n4": "http://127.0.0.1:19094", "n6": "http://127.0.0.1:19096"}
MEASUREMENTS = (*REQUIRED, *TOTALS, "policies")
FIELDS = ("id", "baseline_seconds", "first_seconds", "second_seconds", "failed")


def parse_witness(rows, scope, now):
    """Reject mixed guest identities, ambiguous probes and old publications."""
    data = {}
    names = {"corescope_challenge_" + k: k for k in FIELDS}
    names["corescope_events_published_seconds"] = "published"
    for row in rows:
        metric = row["metric"]
        name = names[metric["__name__"]]
        value = float(row["value"][1])
        if (name in data or not value.is_integer() or not 0 <= value < 2**48
                or metric["instance"] != "core:9095"
                or name == "id" and metric.get("scope") != scope):
            raise ValueError
        data[name] = int(value)
    if (set(data) != set(names.values()) or not data["id"] or not 0 <= now-data["published"] <= 12
            or not 0 < data["baseline_seconds"] <= data["published"] or data["failed"] not in (0, 1)
            or max(data["first_seconds"], data["second_seconds"]) > data["published"]):
        raise ValueError
    return data


def witness(scope):
    names = "corescope_challenge_(" + "|".join(FIELDS) + ")|corescope_events_published_seconds"
    query = ('{job="corescope-probe",__name__=~"' + names + '"}'
             ' and on(job,instance) (up{job="corescope-probe"} == 1)')
    try:
        return parse_witness(vector(URLS[scope], query), scope, time.time())
    except (KeyError, IndexError, ValueError, TypeError, OverflowError) as exc:
        raise TelemetryError("No fresh, unambiguous HTTP witness for this trial") from exc


def core_counts(data):
    return {k: data[k] for k in ("auth", "reject", "registrations", "created", "upf")}


def service_up(sample, now):
    v = sample.values
    return (all(k in v and 0 <= now-sample.stamps.get(k, 0) <= 12 for k in MEASUREMENTS)
            and sample.stamps[TOTALS[0]] == sample.stamps[TOTALS[1]]
            and associated(sample)
            and Monitor(cloud_lab=True).observe(sample)["status"] == "clear")


def healthy(sample, now):
    return service_up(sample, now) and all(sample.values[k] == 1 for k in ("registered", "sessions", "policies"))


def baseline(scope, ticket=None):
    proof = witness(scope)
    sample = poll(URLS[scope], cloud_lab=True)
    if (proof["failed"] or proof["first_seconds"] or proof["second_seconds"]
            or ticket is not None and proof["id"] != ticket or sample.trial
            or not healthy(sample, time.time())):
        raise Refused("Trial needs one unused guest, working HTTP and a healthy single-UE baseline")
    return proof, sample


def forecast(scope, baseline_time):
    end = int(time.time() // 60)*60
    rows = ranges.read(URLS[scope], end)
    plan = function_models.assess(rows, end)
    combined = risk.assess(rows, end)
    if (baseline_time > end - (risk.WINDOW+1)*60 or plan["ready"] != len(FUNCTIONS)
            or not risk.contiguous(rows[-risk.WINDOW-2:-1], end-60)
            or combined["state"] == "learning" or combined["available"] < 3):
        raise Refused("Wait for seven complete healthy minute readings and four function forecasts")
    return dict(minute=end, risk=combined["state"], available=combined["available"],
                scores={item["id"]: item["score"] for item in plan["items"]})


class TrialApproval(autonomy.Approval):
    """Use the existing one-use controller with a fixed trial-only channel and journal."""

    def __init__(self, scope, directory, *, assure=False):
        super().__init__(URLS[scope], scope, 150)
        self.directory = directory
        self.channel = self
        self.path = directory / f"{scope}.json"
        self.row = trial_results.empty(scope, self.issued)
        if assure:
            self.row["access"] = access.empty()
        self.ticket = None
        self.n3 = ReturnWatch()
        self.last_proof = None

    def publish(self):
        self.row["updated"] = int(time.time())
        if not trial_results.valid(self.row, self.scope):
            raise Refused("Inconsistent trial evidence")
        save(self.path, self.row)

    def audit(self, ticket, event, **details):
        repair.audit(ticket, event, path=self.directory / "repairs.jsonl", **details)
        if event == "verification_pass":
            self.row["temporary"] += 1
            self.publish()

    def send(self, ticket, action, scope):
        if ticket != self.ticket or scope != self.scope:
            raise Refused("Trial identity changed")
        if action == "assure" and (self.stage != "confirming" or self.proofs != 2
                                   or not self.row.get("access", {}).get("requested")):
            raise Refused("The original tunnel must be verified before launching a fresh UE")
        repair.send(ticket, action, scope, challenge=True)

    def record(self, stage, sample=None):
        # A policy pass still needs an independent application check.
        if stage == "verified" and sample:
            stage = "confirming"
        super().record(stage, sample)
        r = self.row
        r.update(stage=stage, reason=self.reason, checks=self.checks, proofs=self.proofs)
        if self.trial and self.trial.id == self.ticket:
            r["injected"] = self.trial.changed
        if stage == "observing" and sample and not r["detected"]:
            r["detected"] = int(time.time())
            r["observed"] = [nf for nf in FUNCTIONS if function_models.occurred(nf, sample.values)]
        if stage == "applying":
            r["applied"] = int(time.time())
        if stage == "confirming" and sample:
            self.last_proof = sample
        self.publish()
        if finding := access_faults.diagnose(r):
            print(f'Fresh UE · {finding["title"]} · {finding["basis"]}\n{finding["detail"]}\n'
                  f'{finding["advice"]}\n{finding["verify"]}', flush=True)

    def matches(self, sample):
        return (super().matches(sample) and sample.trial.id == self.ticket
                and sample.trial.changed > self.row["frozen"])

    def poll(self):
        sample = super().poll()
        if sample.trial and self.matches_pending(sample):
            result = self.n3.update(sample, time.time())
            if result["state"] == "stall" and not self.row["stall"]:
                self.row["stall"] = int(result["detected"])
        return sample

    def matches_pending(self, sample):
        v = sample.values
        return (sample.trial.id == self.ticket and sample.trial.scope == self.scope
                and sample.trial.stage == "pending" and v.get("registered") == v.get("sessions") == 1)

    def run(self):
        # Rotate outside the approval failure handler so an unreadable file is never replaced.
        # Keep the preceding attempt visible when a fresh guest supersedes it.
        last = trial_results.read(self.directory, self.issued).get(self.scope)
        try:
            history = trial_history.records(self.directory, self.scope, self.issued, last)
        except trial_history.ERRORS as exc:
            raise Refused("Inspect the unreadable trial history before starting") from exc
        if ((last and last["stage"] not in trial_history.CLOSED)
                or (history and history[-1]["updated"] >= self.issued)):
            raise Refused("Check the preceding controller and guest before starting")
        if history:
            save(self.directory / f"{self.scope}-history.json", history)
        if last and last.get("injected"):
            save(self.directory / f"{self.scope}-previous.json",
                 dict(stage=last["stage"], issued=last["issued"], updated=last["updated"]))
        super().run()

    def wait(self):
        self.reason = "baseline"
        self.publish()
        try:
            first, previous = baseline(self.scope)
        except (Refused, TelemetryError):
            # A misconfigured original UE may never reach the first healthy sample.
            repair.check_configuration(self.scope, directory=self.directory.parent, assure="access" in self.row)
            raise
        self.ticket = first["id"]
        repair.check_configuration(self.scope, self.ticket, directory=self.directory.parent, assure="access" in self.row)
        self.check()
        if "access" in self.row:
            access.baseline(self.url, self.scope, self.ticket)
        self.n3.update(previous, time.time())
        deadline = time.monotonic()+30
        while self.n3.latest["state"] != "flowing":
            self.check()
            if time.monotonic() >= deadline:
                raise Refused("Could not verify two fresh bidirectional packet intervals")
            time.sleep(1)
            _, sample = baseline(self.scope, self.ticket)
            if all(sample.stamps[k] > previous.stamps[k] for k in MEASUREMENTS):
                self.n3.update(sample, time.time())
                previous = sample
        plan = forecast(self.scope, first["baseline_seconds"])
        frozen = int(time.time())
        if not 0 <= frozen-plan["minute"] < 60:
            raise Refused("Forecast minute changed, repeat the preflight")
        self.row.update(**plan, frozen=frozen)
        self.publish()
        self.audit(self.ticket, "frozen", **plan, frozen=frozen)
        # Guest event times use whole seconds. Keep the forecast strictly earlier.
        time.sleep(3)
        baseline(self.scope, self.ticket)
        self.check()
        self.reason = None
        self.audit(self.ticket, "begin_requested", scope=self.scope)
        self.check()
        self.record("armed")
        self.check()
        self.send(self.ticket, "begin", self.scope)
        super().wait()

    def confirm_service(self, committed):
        self.row["committed"] = committed.trial.changed
        super().confirm_service(committed)
        self.reason = "http"
        deadline = time.monotonic()+22
        while time.monotonic() < deadline:
            proof = witness(self.scope)
            first, second = proof["first_seconds"], proof["second_seconds"]
            if (proof["id"] != self.ticket or proof["failed"]
                    or first and first <= self.row["committed"]
                    or second and (not first or second <= first)):
                raise Refused("Trial HTTP response failed or was out of order")
            self.row.update(http_first=first, http_second=second)
            self.publish()
            current = repair.current(self.url, self.ticket, self.scope)
            if (current.trial.stage != "committed" or current.trial.changed != self.row["committed"]
                    or current.trial.validate or not healthy(current, time.time())):
                self.reason = "service"
                raise Refused("Service changed during the independent HTTP check")
            if (second and current.trial.probe_started > second
                    and repair.advanced(current, self.last_proof)
                    and all(current.values[k] > self.last_proof.values.get(k, float("inf")) for k in TOTALS)):
                self.audit(self.ticket, "http_verified", first=first, second=second,
                           final_probe=current.trial.probe_started)
                self.row["final_probe"] = current.trial.probe_started
                if "access" in self.row:
                    try:
                        self.confirm_access(current)
                    except Refused:
                        if not self.reason:
                            self.reason = "access"
                        raise
                self.reason = None
                self.record("verified")
                return
            time.sleep(1)
        raise Refused("Missing HTTP confirmations or fresh bidirectional packet evidence")

    def confirm_access(self, original):
        """Only launch the fresh UE after independently confirming the original tunnel."""
        state = self.row["access"]

        def stop(code, message, at=None):
            # Persist only a bounded code and clock in the final unverified record.
            # The presentation layer derives advice from these validated fields.
            if code:
                state["failure"] = dict(code=code, at=at if at is not None else int(time.time()))
            raise Refused(message)

        state["original"] = int(time.time())
        self.reason = None
        before = access.baseline(self.url, self.scope, self.ticket)
        self.check()
        state["requested"] = int(time.time())
        self.publish()
        self.audit(self.ticket, "access_requested", before=core_counts(before))
        self.check()
        self.send(self.ticket, "assure", self.scope)
        deadline = time.monotonic()+120
        last = original
        while time.monotonic() < deadline:
            data, events, failed = access.read(self.url, self.scope, self.ticket)
            if (not access.sequence(events, state["requested"], data["published"])
                    or failed and failed < max([state["requested"], *state["checks"]])
                    or any(events.get(k) != t for k, t in state["events"].items())):
                stop("inconsistent", "Fresh UE evidence changed or predates authorization")
            if state["checks"] and "release" in events and events["release"] <= state["checks"][-1]:
                stop("inconsistent", "Fresh UE release overlaps the two-UE evidence")
            state["events"] = events
            self.publish()
            issue = access.counter_issue(before, data)
            if issue == "counters":
                stop(issue, "Core restart, reset or competing activity during assurance")
            if failed:
                stop(data.get("failure"), "The guest could not complete the fresh UE check", failed)
            if issue:
                stop(issue, "AMF authentication rejects increased during assurance")
            accepted = access.changed(before, data)
            current = repair.current(self.url, self.ticket, self.scope)
            t = current.trial
            if t.stage != "committed" or t.changed != self.row["committed"] or t.validate:
                stop("inconsistent", "The committed guest changed during assurance")
            if not service_up(current, time.time()):
                stop("service", "Could not confirm original service during assurance")
            if time.time()-self.updated >= 8:
                self.record("confirming")
            checks = state["checks"]
            if "release" in events and len(checks) != 2:
                stop("dual", "No two independent observations of both UEs before release")
            if len(checks) < 2:
                after = events.get(("first", "second")[len(checks)])
                count = 2
            else:
                after = events.get("restored")
                count = 1
            if (after and accepted and data["upf"] == count
                    and t.probe_started > max(after, last.trial.probe_started)
                    and all(current.values[k] == count for k in ("registered", "sessions", "policies"))
                    and all(current.stamps[k] > max(after, last.stamps[k]) for k in MEASUREMENTS)
                    and all(current.values[k] > last.values[k] for k in TOTALS)):
                self.audit(self.ticket, "access_dual" if count == 2 else "access_restored",
                           core=core_counts(data), probe=t.probe_started, stamps=current.stamps,
                           values={k: current.values[k] for k in MEASUREMENTS})
                if count == 1:
                    state["final"] = t.probe_started
                    self.publish()
                    return
                checks.append(t.probe_started)
                last = current
                self.publish()
            time.sleep(1)
        stop("timeout", "Fresh UE registration, service or release could not be verified")


def preflight(scope, wait, *, progress=None):
    """Waiting is read-only. No grant or controller lock is acquired."""
    deadline = time.monotonic() + wait
    checked = None
    next_scan = 0
    while True:
        if progress:
            progress()
        try:
            proof, _ = baseline(scope)
            if proof["id"] != checked or time.monotonic() >= next_scan:
                repair.check_configuration(scope, proof["id"])
                checked = proof["id"]
                next_scan = time.monotonic() + 120
            return forecast(scope, proof["baseline_seconds"])
        except repair.ConfigurationBlocked:
            raise
        except (Refused, TelemetryError):
            # Check for a provisioning error while registration is still pending.
            # A missing container or database is normal during early guest boot.
            if checked is None and time.monotonic() >= next_scan:
                repair.check_configuration(scope, starting=True)
                next_scan = time.monotonic() + 30
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise
            time.sleep(min(remaining, 10))


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--check", choices=URLS, help="Read-only preflight")
    actions.add_argument("--run", choices=URLS, help="Authorize one isolated exercise and its bounded repair")
    actions.add_argument("--cancel", action="store_true", help="Withdraw the current trial approval before commit")
    parser.add_argument("--wait", type=int, metavar="SECONDS", help="Wait up to 900 seconds with --check")
    parser.add_argument("--assure", action="store_true", help="Also verify a fresh UE after recovery")
    args = parser.parse_args()
    if args.assure and not args.run:
        parser.error("--assure requires --run on a prepared assurance guest")
    if args.wait is not None and (not args.check or not 1 <= args.wait <= 900):
        parser.error("--wait requires --check and a value from 1 to 900")
    try:
        if args.check:
            print(json.dumps(preflight(args.check, args.wait or 0)))
        elif args.run:
            with repair.controller_lock():
                DIRECTORY.mkdir(mode=0o700, parents=True, exist_ok=True)
                TrialApproval(args.run, DIRECTORY, assure=args.assure).run()
        elif args.cancel:
            autonomy.cancel(DIRECTORY)
        else:
            print(json.dumps(access_faults.present(trial_results.read(DIRECTORY, time.time())), indent=2))
    except (Refused, OSError, TelemetryError, KeyboardInterrupt) as exc:
        print("Trial stopped.", (str(exc) or "Interrupted").rstrip(".") + ". Check the guest and saved evidence.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
