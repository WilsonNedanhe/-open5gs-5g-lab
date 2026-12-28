"""Plan or approve one reversible repair in the local N6 exercise."""

import argparse
import json
import os
import subprocess
import time
from pathlib import Path

from .labcheck import REQUIRED
from .monitor import Monitor
from .telemetry import TelemetryError, poll


ROOT = Path(__file__).resolve().parents[1]
AUDIT = ROOT / ".corescope" / "repairs.jsonl"
ACTIONS = ("apply", "commit", "rollback", "reject")


class Refused(Exception):
    """No action is authorized or the outcome cannot be confirmed."""


def eligible(snapshot, now):
    """Only one fresh, diagnosed fault in the single-UE exercise qualifies."""
    trial = snapshot.trial
    if not trial or trial.stage != "pending" or not 0 <= now - trial.changed < 55:
        return False
    if any(not 0 <= now - snapshot.stamps.get(k, 0) <= 12 for k in REQUIRED):
        return False
    if snapshot.values.get("registered") != 1 or snapshot.values.get("sessions") != 1:
        return False
    times = snapshot.log_times
    if times.get("pfcp_down", 0) >= times.get("pfcp_up", 0):
        return False
    if abs(times.get("echo_disabled", 0) - trial.changed) > 2:
        return False
    report = Monitor(cloud_lab=True).observe(snapshot)
    return (report["active"] == {"reachability": 0} and not report["unknown"]
            and report["events"][0].get("diagnosis", {}).get("level") == "observed")


def audit(ticket, event, **details):
    AUDIT.parent.mkdir(exist_ok=True, mode=0o700)
    row = dict(time=int(time.time()), trial=ticket, event=event, **details)
    with AUDIT.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(row) + "\n")
        stream.flush()
        os.fsync(stream.fileno())
    print(f"Trial {ticket} · {event}", flush=True)


def send(ticket, action):
    """Fixed local Docker socket, service, unprivileged user and FIFO only."""
    if type(ticket) is not int or not 0 < ticket < 2**48 or action not in ACTIONS:
        raise Refused("Invalid exercise command")
    cmd = ["docker", "--host=unix:///var/run/docker.sock", "compose", "-f",
           str(ROOT / "cloud-lab/compose.yaml"), "exec", "-T", "--user", "65534:65534",
           "core", "timeout", "2", "sh", "-c",
           'test -p /tmp/n6.in && printf "%s %s\\n" "$1" "$2" > /tmp/n6.in',
           "n6", action, str(ticket)]
    env = {k: v for k, v in os.environ.items() if not k.startswith(("DOCKER_", "COMPOSE_"))}
    try:
        subprocess.run(cmd, stdin=subprocess.DEVNULL, env=env,
                       check=True, timeout=5, capture_output=True)
    except (OSError, subprocess.SubprocessError) as exc:
        raise Refused("Local guest command was not acknowledged") from exc


def current(url, ticket):
    snapshot = poll(url, cloud_lab=True)
    if not snapshot.trial or snapshot.trial.id != ticket:
        raise Refused("No matching live repair drill")
    return snapshot


def await_stage(url, ticket, expected):
    deadline = time.monotonic() + 16
    while time.monotonic() < deadline:
        snapshot = current(url, ticket)
        if snapshot.trial.stage == expected:
            audit(ticket, expected, guest_time=snapshot.trial.changed)
            return
        if snapshot.trial.stage not in ("pending", "verifying"):
            audit(ticket, snapshot.trial.stage, guest_time=snapshot.trial.changed)
            raise Refused("Guest reports " + snapshot.trial.stage)
        time.sleep(1)
    audit(ticket, "unconfirmed", expected=expected)
    raise Refused(f"Guest did not confirm {expected}")


def verify(url, ticket, started):
    deadline = time.monotonic() + 22
    previous = None
    while time.monotonic() < deadline:
        snapshot = current(url, ticket)
        trial = snapshot.trial
        if trial.stage not in ("pending", "verifying"):
            raise Refused("Unexpected guest state " + trial.stage)
        if trial.stage == "verifying":
            baseline = max(started, trial.changed)
            # A request sent before the change may time out after it.
            if trial.probe_started > baseline and all(snapshot.stamps.get(k, 0) > baseline for k in REQUIRED):
                report = Monitor(cloud_lab=True).observe(snapshot)
                if (report["status"] != "clear" or snapshot.values["registered"] != 1
                        or snapshot.values["sessions"] != 1
                        or snapshot.log_times.get("pfcp_down", 0) >= snapshot.log_times.get("pfcp_up", 0)):
                    raise Refused("Post-change checks failed")
                if previous is None or all(snapshot.stamps[k] > previous[k] for k in REQUIRED):
                    audit(ticket, "verification_pass", stamps={k: snapshot.stamps[k] for k in REQUIRED})
                    if previous is not None:
                        return
                    previous = snapshot.stamps
            elif previous is not None:
                raise Refused("Incomplete post-change evidence")
        time.sleep(1)
    raise Refused("Two fresh checks did not arrive in time")


def execute(url, ticket, reject=False):
    snapshot = current(url, ticket)
    if snapshot.trial.stage != "pending":
        raise Refused("This exercise no longer accepts a decision")
    if reject:
        audit(ticket, "reject_requested")
        send(ticket, "reject")
        await_stage(url, ticket, "rejected")
        return
    if not eligible(snapshot, time.time()):
        raise Refused("Preflight failed or approval window closed")
    audit(ticket, "approved", before={"icmp_echo_ignore_all": 1}, after={"icmp_echo_ignore_all": 0},
          failed_probe=snapshot.stamps["n6_success"])
    send(ticket, "apply")
    try:
        verify(url, ticket, time.time())
    except (Refused, TelemetryError, OSError, KeyboardInterrupt):
        send(ticket, "rollback")
        audit(ticket, "rollback_requested")
        await_stage(url, ticket, "rolled_back")
        raise
    audit(ticket, "commit_requested")
    send(ticket, "commit")
    await_stage(url, ticket, "committed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    choice = parser.add_mutually_exclusive_group()
    choice.add_argument("--approve", type=int, metavar="ID", help="Approve this specific pending trial")
    choice.add_argument("--reject", type=int, metavar="ID", help="Decline this specific pending trial")
    choice.add_argument("--wait", type=int, metavar="SECONDS", help="Wait for an eligible plan without acting")
    parser.add_argument("--port", type=int, default=os.getenv("LAB_PROM_PORT", "9090"))
    args = parser.parse_args()
    if not 1 <= args.port <= 65535 or (args.wait is not None and args.wait < 1):
        parser.error("Use a valid local port and positive wait time")
    url = f"http://127.0.0.1:{args.port}"
    try:
        if args.approve is not None or args.reject is not None:
            ticket = args.reject if args.reject is not None else args.approve
            execute(url, ticket, reject=args.reject is not None)
            return 0
        deadline = time.monotonic() + (args.wait or 0)
        while True:
            snap = poll(url, cloud_lab=True)
            if eligible(snap, time.time()):
                print("Plan only. Enable ICMP replies inside the guest's private N6 host. "
                      "Two fresh health checks must pass or the guest reverts within 35 seconds.")
                for decision in ("approve", "reject"):
                    print(f"python3 -m core_agent.repair --port {args.port} --{decision} {snap.trial.id}")
                return 0
            if time.monotonic() >= deadline:
                raise Refused("No eligible N6 repair. No action taken.")
            time.sleep(1)
    except (Refused, TelemetryError, OSError, KeyboardInterrupt) as exc:
        reason = str(exc).rstrip(".") or "Interrupted"
        print(f"Stopped. {reason}. Check the guest state before retrying.")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
