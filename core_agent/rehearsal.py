"""Validate a proposed configuration on fresh disposable guests, never the main lab."""

import argparse
import json
import subprocess
import sys
import time
from contextlib import contextmanager

from . import configcheck, configuration, drift, remediation, repair, trials
from .memory import Checkpoint, DEFAULT_DIR
from .monitor import Monitor
from .repair import Refused
from .resilience import Guest
from .telemetry import TelemetryError, poll, vector
from .validation import save

URL = trials.URLS["n6"]


@contextmanager
def isolated(mode):
    guest = Guest("n6")
    guest.env["LAB_REHEARSAL"] = mode
    guest.prepare()
    try:
        yield guest
    finally:
        guest.cleanup()  # Rechecks ownership of every project resource.


def marker(name):
    query = ('corescope_rehearsal_' + name + '_seconds{job="corescope-probe"}'
             ' and on(job,instance) ((up == 1) and (timestamp(up) >= time()-12))')
    try:
        row, = vector(URL, query)
        labels = row["metric"]
        ticket, stamp = int(labels["trial"]), float(row["value"][1])
        if not (labels["instance"] == "core:9095" and 0 < ticket < 2**48
                and stamp.is_integer() and 0 < stamp <= time.time()):
            raise ValueError
        return ticket, int(stamp)
    except (KeyError, TypeError, ValueError, IndexError, OverflowError) as exc:
        raise TelemetryError("Missing or ambiguous rehearsal marker") from exc


def confirm_model(guest, ticket, expected):
    guest.owned()
    model = configcheck.collect("n6", ticket=ticket).get("model")
    if not model or len(model["profiles"]) != 1 or drift.values(model) != expected:
        raise Refused("The isolated boot profile or subscription differs from the plan")


def no_session(warning):
    """The SMF session series may not exist until its first successful creation."""
    stamps = []
    for name, job, port in (("fivegs_upffunction_upf_sessionnbr", "open5gs-upf", 9093),
                            ("corescope_pdu_setups_total", "corescope-probe", 9095)):
        series = name + '{job="' + job + '"}'
        query = ('timestamp(' + series + ' == 0) and on(job,instance) (up == 1)'
                 ' and on() (count(' + series + ') == 1)')
        try:
            row, = vector(URL, query)
            stamp = float(row["value"][1])
            if (row["metric"]["instance"] != f"core:{port}" or not warning < stamp
                    or not 0 <= time.time()-stamp <= 12):
                raise ValueError
            stamps.append(stamp)
        except (KeyError, TypeError, IndexError, ValueError, OverflowError) as exc:
            raise TelemetryError("No confirmed zero-session reading") from exc
    return min(stamps)


def wait_for_boot(mode, started):
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        time.sleep(2)
        try:
            if mode == "dnn":
                ticket, warning = marker("warning")
                sample = poll(URL, cloud_lab=True)
                logs = sample.log_times
                if sample.trial or "upf_session" in logs or "pdu_active" in logs:
                    raise Refused("Unexpected session on the negative control")
                keys = ("registered", "rejects_5m", "smf_peers", "upf_peers")
                if (started <= logs.get("registered", 0) <= warning
                        and all(warning < sample.stamps.get(k, 0) and time.time()-sample.stamps[k] <= 12 for k in keys)
                        and [sample.values[k] for k in keys] == [1, 0, 1, 1]
                        and sample.values.get("sessions") in (0, None)):
                    return ticket, dict(registered=logs["registered"], warning=warning,
                                        no_session=no_session(warning))
            else:
                ticket, second = marker("confirmed")
                try:
                    proof, sample = trials.baseline("n6", ticket)
                except Refused:
                    continue
                logs = sample.log_times
                first = proof["baseline_seconds"]
                if (started <= logs.get("registered", 0) <= logs.get("pdu_active", 0)
                        <= first < second <= proof["published"] and started <= logs.get("upf_session", 0) <= first):
                    return ticket, dict(registered=logs["registered"], pdu=logs["pdu_active"],
                                        upf=logs["upf_session"], http=[first, second])
        except TelemetryError:
            continue
    raise Refused("Timed out waiting for fresh " + ("DNN failure" if mode == "dnn" else "service and HTTP") + " evidence")


def observations(ticket, checked, first_http):
    samples = []
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        time.sleep(3)
        proof, sample = trials.baseline("n6", ticket)
        if proof["baseline_seconds"] != first_http:
            raise Refused("The guest HTTP evidence changed")
        row = dict(at=time.time(), published=proof["published"],
                   values={k: sample.values[k] for k in drift.MEASUREMENTS},
                   stamps={k: sample.stamps[k] for k in drift.MEASUREMENTS})
        if min(row["stamps"].values()) <= checked or row["published"] <= checked:
            continue
        if samples:
            previous = samples[0]
            if any(row["values"][k] < previous["values"][k] for k in drift.TOTALS):
                raise Refused("Guest traffic counters reset")
            if not remediation.advanced(previous, row):
                continue
        samples.append(row)
        if len(samples) == 2:
            return samples
    raise Refused("Two independent service observations were unavailable")


def exercise(plan):
    started = int(time.time())
    negative = None
    if plan["mode"] == "pair":
        print("Checking the labtest DNN in a disposable guest.", file=sys.stderr, flush=True)
        with isolated("dnn") as guest:
            ticket, negative = wait_for_boot("dnn", started)
            confirm_model(guest, ticket, drift.values(remediation.example("dnn")))
    print("Checking the proposed settings in a fresh guest.", file=sys.stderr, flush=True)
    boot = int(time.time())
    with isolated("target") as guest:
        ticket, target = wait_for_boot("target", boot)
        expected = drift.values(configuration.example_model())
        confirm_model(guest, ticket, expected)
        checked = time.time()
        samples = observations(ticket, checked, target["http"][0])
        confirm_model(guest, ticket, expected)
    return dict(plan=plan["id"], started=started, negative=negative, boot=boot,
                target=target, checked=checked, samples=samples, finished=int(time.time()))


def current(case, directory):
    if case:
        return remediation.demo(case)
    now = time.time()
    checkpoint = Checkpoint(directory, "http://127.0.0.1:9090", Monitor(cloud_lab=True))
    tracker = drift.Tracker(checkpoint)
    tracker.load(now)
    reports, model = configuration.read_with_model(directory, now)
    if not tracker.data or not model:
        raise Refused("A verified reference and fresh main lab scan are required")
    last = tracker.data["versions"][-1]
    if reports["lab"]["at"] != last["last"] or drift.values(model) != drift.values(last["model"]):
        raise Refused("Wait for the dashboard to observe the latest scan")
    return remediation.plan(tracker.data["base"], last)


def run(case, directory):
    with repair.controller_lock():
        proposal = current(case, directory)
        if not proposal.get("mode"):
            raise Refused("No eligible plan for this isolated template")
        path = remediation.path(directory, case)
        # Invalidate any prior success before starting. A failed cleanup cannot pass.
        save(path, dict(plan=proposal["id"], started=int(time.time())))
        result = exercise(proposal)
        if current(case, directory).get("id") != proposal["id"]:
            raise Refused("The proposed change is no longer current")
        summary = remediation.verify(proposal, result, time.time())
        save(path, result)
        return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--example", choices=remediation.CASES)
    parser.add_argument("--run", action="store_true", help="Boot and remove the isolated verification guest(s)")
    args = parser.parse_args()
    try:
        output = run(args.example, DEFAULT_DIR) if args.run else current(args.example, DEFAULT_DIR)
        print(json.dumps(output, indent=2))
    except Refused as exc:
        parser.exit(1, str(exc) + "\n")
    except (OSError, subprocess.SubprocessError, ValueError, TelemetryError):
        parser.exit(1, "Rehearsal unverified. Inspect the local trial project and telemetry.\n")


if __name__ == "__main__":
    main()
