"""Authorize a bounded series of fresh, isolated Open5GS recovery trials."""

import argparse
import json
import os
import secrets
import subprocess
import time

from . import repair, trial_history, trial_results, trials
from .repair import Refused
from .telemetry import TelemetryError
from .validation import save


SECONDS_PER_GUEST = 1200


class Guest:
    """Only a verified, still-owned local project is eligible for automatic cleanup."""

    def __init__(self, scope):
        if scope not in trials.URLS:
            raise Refused("Unsupported lab scope")
        self.scope = scope
        self.project = "corescope-trial-" + scope
        self.owner = secrets.token_hex(16)
        self.env = {k: v for k, v in os.environ.items() if k == "DOCKER_CONFIG"
                    or not k.startswith(("DOCKER_", "COMPOSE_", "LAB_"))}
        self.env.update(LAB_TRIAL_OWNER=self.owner, LAB_CHALLENGE=scope, LAB_PROM_PORT="1909"+scope[-1])

    def command(self, args, timeout, capture=False):
        return subprocess.run(args, cwd=repair.ROOT, env=self.env, stdin=subprocess.DEVNULL,
                              check=True, timeout=timeout, capture_output=capture, text=True).stdout

    def docker(self, *args, timeout=8, capture=True):
        return self.command(["docker", "--host=unix:///var/run/docker.sock", *args], timeout, capture)

    def owned(self):
        for kind, suffixes in (("container", ("-mongo-1", "-core-1", "-prometheus-1")),
                               ("volume", ("_profile", "_subscribers")), ("network", ("_lab", "_monitor"))):
            field = ".Config.Labels" if kind == "container" else ".Labels"
            template = '{{index ' + field + ' "org.corescope.trial"}}'
            labels = self.docker("inspect", "--type=" + kind, "--format", template,
                                 *(self.project + name for name in suffixes))
            if labels.splitlines() != [self.owner]*len(suffixes):
                raise Refused("Trial resource ownership changed. Check the local project")

    def prepare(self, *, assure=False):
        flags = ["--assure"] if assure else []
        self.command(["./cloud-lab/prepare-trial.sh", self.scope, *flags], 160)
        self.owned()

    def cleanup(self):
        self.owned()
        self.docker("compose", "-p", self.project, "-f", "cloud-lab/compose.yaml",
                    "-f", "cloud-lab/trials.yaml", "down", "--volumes", timeout=75, capture=False)


class SeriesApproval(trials.TrialApproval):
    def __init__(self, scope, series):
        super().__init__(scope, series.directory, assure=series.assure)
        self.series = series

    def check(self):
        super().check()
        try:
            self.series.check()
        except Refused:
            self.stop = self.reason = "cancelled" if self.series.cancelled else "expired"
            raise


class Series:
    """The plan exists only in this foreground process. Saved progress grants nothing."""

    def __init__(self, plan, directory, *, assure=False):
        if not 2 <= len(plan) <= 4 or any(s not in trials.URLS for s in plan):
            raise Refused("Specify two to four N4 or N6 trials")
        self.directory = directory
        self.assure = assure
        self.plan = list(plan)
        self.started = int(time.time())
        budget = SECONDS_PER_GUEST * len(plan)
        self.expires = self.started + budget
        self.deadline = time.monotonic() + budget
        self.used = False
        self.id = secrets.randbelow(2**64-1)+1
        self.step = 1
        self.verified = 0
        self.cancelled = False

    def publish(self, stage):
        save(self.directory / "series.json", dict(id=self.id, plan=self.plan, step=self.step, stage=stage,
             started=self.started, updated=int(time.time()), verified=self.verified))

    def check(self):
        if time.monotonic() >= self.deadline or not self.started <= time.time() < self.expires:
            raise Refused("Series window expired")
        try:
            (self.directory / f"stop-series-{self.id}").stat()
        except FileNotFoundError:
            return
        self.cancelled = True
        raise Refused("Series withdrawn")

    def baseline(self):
        self.check()
        self.publish("baseline")

    def ready(self, scope):
        now = time.time()
        latest = trial_results.read(self.directory, now)
        path = trial_history.report(self.directory, now, latest)["paths"][scope]
        if path["hold"] or scope in latest and latest[scope]["stage"] != "verified":
            raise Refused(f"Inspect {scope.upper()} history and verify a standalone trial before repeating")

    def run(self):
        if self.used:
            raise Refused("A series cannot be resumed")
        self.used = True
        for scope in dict.fromkeys(self.plan):
            self.ready(scope)
        try:
            for self.step, scope in enumerate(self.plan, 1):
                self.check()
                self.ready(scope)
                print(f"Trial {self.step}/{len(self.plan)} · {scope.upper()} · preparing fresh guest", flush=True)
                self.publish("provisioning")
                guest = Guest(scope)
                guest.prepare(assure=self.assure)
                trials.preflight(scope, 900, progress=self.baseline)
                self.check()
                guest.owned()
                self.ready(scope)
                self.publish("testing")
                self.check()
                approval = SeriesApproval(scope, self)
                approval.run()
                saved = trial_results.read(self.directory, time.time()).get(scope, {})
                if (approval.stage != "verified" or saved.get("stage") != "verified"
                        or any(saved.get(k) != v for k, v in approval.row.items())):
                    raise Refused("No matching verified outcome. Inspect the trial guest")
                self.verified += 1
                self.publish("cleanup")
                guest.cleanup()
                self.check()
            self.publish("complete")
        except (Exception, KeyboardInterrupt) as exc:
            self.cancelled |= isinstance(exc, KeyboardInterrupt)
            self.publish("cancelled" if self.cancelled else "stopped")
            raise


def cancel(directory):
    try:
        row = trial_history.series(directory, time.time())
    except trial_history.ERRORS as exc:
        raise Refused("No readable series to withdraw") from exc
    if not row or row["stage"] not in trial_history.RUNNING:
        raise Refused("No active series")
    (directory / f"stop-series-{row['id']}").touch(mode=0o600)
    print("Series withdrawal requested. Check for an in-flight decision or remaining guest.")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--run", choices=trials.URLS, nargs="+",
                        help="Authorize 2–4 sequential trials and cleanup of verified guests")
    action.add_argument("--cancel", action="store_true", help="Withdraw the current series")
    parser.add_argument("--assure", action="store_true", help="Require a fresh UE after each recovery")
    args = parser.parse_args()
    if args.assure and not args.run:
        parser.error("--assure requires --run")
    if args.run and not 2 <= len(args.run) <= 4:
        parser.error("Provide two to four scopes in order")
    try:
        if args.run:
            with repair.controller_lock():
                Series(args.run, trials.DIRECTORY, assure=args.assure).run()
        elif args.cancel:
            cancel(trials.DIRECTORY)
        else:
            print(json.dumps(trial_history.report(trials.DIRECTORY, time.time()), indent=2))
    except (OSError, Refused, TelemetryError, subprocess.SubprocessError, KeyboardInterrupt) as exc:
        print("Stopped.", str(exc) or "Interrupted", "Inspect the last guest and local evidence.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
