"""Preapprove one future, time-limited repair in the disposable Open5GS lab."""

import argparse
import json
import os
import secrets
import time

from . import repair
from .evidence import reader
from .history import History
from .labcheck import REQUIRED
from .monitor import Monitor
from .policy_status import latest, summary
from .preflight import associated, eligible
from .repair import Refused
from .telemetry import TelemetryError


def cancel(directory):
    try:
        row = latest(directory)
    except (ValueError, KeyError, OSError, RecursionError, TypeError) as exc:
        raise Refused("No readable policy to cancel") from exc
    if row["stage"] not in ("armed", "observing", "applying", "verifying"):
        raise Refused("No pending approval. Check the latest guest outcome")
    (directory / f"cancel-{row['id']}").touch(mode=0o600)
    print("Withdrawal requested. Check the controller for guest confirmation.")


def evidence_matches(url, sample, scope):
    """Recompute the diagnosis with independent, event-time follow-up queries."""
    if not eligible(sample, time.time(), scope):
        return False
    observer = History(Monitor(cloud_lab=True), collect=reader(url))
    # Prometheus stamps have subsecond precision. Never round the preflight
    # clock down past a measurement that arrived during this second.
    report = observer.observe(sample, time.time())
    plan = report["recommendation"]
    if not plan or plan["id"] != sample.trial.id:
        return False
    readings = observer.investigator.pending[sample.trial.incident].readings
    now = time.time()
    return (sample.trial.probe_started > sample.trial.changed
            and readings["smf_state"][0] == readings["upf_state"][0] == 1
            and readings["flows"][0] >= 1
            and all(0 <= now - measured <= 12 for _, measured in readings.values()))


class Approval:
    """Never restore a grant from disk. Only this foreground process can use it."""

    channel = None

    def __init__(self, url, scope, window):
        self.url = url
        self.scope = scope
        self.directory = repair.AUDIT.parent
        self.id = secrets.randbits(48)
        self.issued = int(time.time())
        self.expires = self.issued + window
        self.deadline = time.monotonic() + window
        self.stage = None
        self.trial = None
        self.last = None
        self.checks = self.proofs = 0
        self.stop = "blocked"
        self.reason = None

    def record(self, stage, sample=None):
        now = int(time.time())
        row = dict(id=self.id, stage=stage, scope=self.scope, time=now, issued=self.issued,
                   expires=self.expires, trial=self.trial.id if self.trial else 0,
                   checks=self.checks, proofs=self.proofs)
        if self.reason:
            row["reason"] = self.reason
        if sample:
            row["probe"] = sample.trial.probe_started
            row["stamps"] = {key: sample.stamps[key] for key in REQUIRED}
        with (self.directory / "policy.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(row, allow_nan=False) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        if stage != self.stage or sample:
            print(f"{self.scope.upper()} · {stage} · checks {self.checks}/2 · post-commit {self.proofs}/2", flush=True)
        self.stage, self.updated = stage, now

    def check(self):
        if not self.issued <= time.time() < self.expires or time.monotonic() >= self.deadline:
            self.stop = self.reason = "expired"
            raise Refused("Approval expired")
        try:
            (self.directory / f"cancel-{self.id}").stat()
        except FileNotFoundError:
            return
        self.stop = self.reason = "cancelled"
        raise Refused("Approval withdrawn")

    def matches(self, sample):
        t = sample.trial
        return (t and t.id == self.trial.id and t.changed == self.trial.changed
                and t.scope == self.scope and t.stage == "pending" and not t.validate)

    def poll(self):
        return repair.poll(self.url, cloud_lab=True)

    def wait(self):
        if self.stage != "armed":
            self.record("armed")
        while True:
            self.check()
            try:
                sample = self.poll()
            except TelemetryError:
                if self.trial:
                    raise
            else:
                t = sample.trial
                if not self.trial and t and t.changed > self.issued:
                    self.trial = t
                    self.record("observing")
                if self.trial:
                    if not self.matches(sample) or time.time() >= t.changed + 55:
                        self.reason = "trial"
                        raise Refused("Trial outside the approved scope or decision window")
                    if not eligible(sample, time.time(), self.scope):
                        if self.last:
                            raise Refused("Fault evidence changed or became incomplete")
                    elif not self.last or repair.advanced(sample, self.last):
                        if not evidence_matches(self.url, sample, self.scope):
                            raise Refused("Investigation incomplete or competing cause detected")
                        self.check()
                        self.checks += 1
                        self.last = sample
                        self.record("observing", sample)
                        if self.checks == 2:
                            return
            if time.time() - self.updated >= 8:
                self.record(self.stage)
            time.sleep(1)

    def claim(self, sample):
        """Recheck at the actuator boundary and consume the ticket before any write."""
        self.check()
        if (self.checks != 2 or not self.matches(sample)
                or sample.trial.probe_started < self.last.trial.probe_started
                or any(sample.stamps[k] < self.last.stamps[k] for k in REQUIRED)
                or not evidence_matches(self.url, sample, self.scope)
                or not eligible(sample, time.time(), self.scope)):
            raise Refused("Final evidence check failed")
        try:
            with (self.directory / f"claimed-{self.trial.id}").open("x") as stream:
                stream.write(str(self.id))
                stream.flush()
                os.fsync(stream.fileno())
        except FileExistsError as exc:
            self.reason = "duplicate"
            raise Refused("This trial was already claimed") from exc
        self.record("applying")

    def confirm_service(self, committed):
        """Verify service again after the guest commit, independent of tentative passes."""
        self.record("confirming")
        baseline = max(time.time(), committed.trial.changed)
        deadline = time.monotonic() + 25
        previous = None
        while time.monotonic() < deadline:
            sample = repair.current(self.url, self.trial.id, self.scope)
            t = sample.trial
            if t.stage != "committed" or t.changed != committed.trial.changed or t.validate:
                raise Refused("Committed trial changed")
            if t.probe_started > baseline and all(sample.stamps.get(k, 0) > baseline for k in REQUIRED):
                if (Monitor(cloud_lab=True).observe(sample)["status"] != "clear"
                        or sample.values["registered"] != 1 or sample.values["sessions"] != 1
                        or not associated(sample)
                        or any(not 0 <= time.time() - sample.stamps[k] <= 12 for k in REQUIRED)):
                    raise Refused("Post-commit service checks failed")
                if previous is None or repair.advanced(sample, previous):
                    self.proofs += 1
                    self.record("verified" if self.proofs == 2 else "confirming", sample)
                    if self.proofs == 2:
                        return
                    previous = sample
            elif previous:
                raise Refused("Incomplete post-commit evidence")
            time.sleep(1)
        raise Refused("Post-commit checks timed out")

    def failure(self, exc, fallback):
        if isinstance(exc, repair.ConfigurationBlocked):
            self.reason = "configuration"
        elif isinstance(exc, TelemetryError):
            self.reason = "telemetry"
        elif isinstance(exc, KeyboardInterrupt):
            self.reason = "cancelled"
        elif isinstance(exc, OSError):
            self.reason = "storage"
        elif not self.reason:
            self.reason = fallback

    def run(self):
        try:
            self.wait()
            committed = repair.execute(self.url, self.trial.id, scope=self.scope, policy=self)
            self.confirm_service(committed)
        except (Refused, TelemetryError, OSError, KeyboardInterrupt) as exc:
            if self.stage == "confirming":
                self.failure(exc, "service")
                self.record("unverified")
            elif self.stage in ("applying", "verifying", "committing"):
                self.failure(exc, "ack")
                self.record("unconfirmed")
            elif self.stage != "rolled_back":
                self.failure(exc, "evidence")
                self.record("cancelled" if isinstance(exc, KeyboardInterrupt) else self.stop)
            raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--preapprove", choices=repair.CHANNELS, help="Run once for a new repair exercise")
    action.add_argument("--cancel", action="store_true", help="Withdraw the current approval before commit")
    parser.add_argument("--window", type=int, default=180, help="Approval lifetime in seconds (1–300)")
    args = parser.parse_args()
    try:
        port = int(os.getenv("LAB_PROM_PORT", "9090")) if args.preapprove else 9090
    except ValueError:
        parser.error("LAB_PROM_PORT must be a local port number")
    if not 1 <= port <= 65535 or not 1 <= args.window <= 300:
        parser.error("Use a valid local port and a window from 1 to 300 seconds")
    try:
        if args.cancel:
            cancel(repair.AUDIT.parent)
        elif args.preapprove:
            with repair.controller_lock():
                Approval(f"http://127.0.0.1:{port}", args.preapprove, args.window).run()
        else:
            print(json.dumps(summary(repair.AUDIT.parent, int(time.time()))))
        return 0
    except (Refused, TelemetryError, OSError, KeyboardInterrupt) as exc:
        print(f"Stopped. {str(exc) or 'Interrupted'}. Check the latest guest and policy state.")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
