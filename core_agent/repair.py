"""Plan or approve one reversible repair in an isolated N4 or N6 exercise."""

import argparse
import json
import os
import subprocess
import time
from pathlib import Path

from .labcheck import REQUIRED
from .monitor import Monitor
from .session_check import session_check
from .telemetry import TelemetryError, poll


ROOT = Path(__file__).resolve().parents[1]
AUDIT = ROOT / ".corescope" / "repairs.jsonl"
ACTIONS = ("apply", "commit", "rollback", "reject")
CHANNELS = {"n4": "/tmp/n4.in", "n6": "/tmp/n6.in"}
PEERS = {"smf_peers": "pfcp", "upf_peers": "upf_pfcp"}


class Refused(Exception):
    """No action is authorized or the outcome cannot be confirmed."""


def associated(snapshot):
    return all(snapshot.values.get(gauge) == 1 and
               snapshot.log_times.get(prefix + "_up", 0) > snapshot.log_times.get(prefix + "_down", 0)
               for gauge, prefix in PEERS.items())


def isolated(snapshot):
    times = snapshot.log_times
    isolation = times.get("n4_isolated", 0)
    if abs(isolation - snapshot.trial.changed) > 2 or isolation <= times.get("n4_restored", 0):
        return False
    for gauge, prefix in PEERS.items():
        lost = times.get(prefix + "_down", 0)
        if (snapshot.values.get(gauge) != 0 or not 0 < times.get(prefix + "_up", 0) <= isolation
                or not isolation < lost <= snapshot.stamps[gauge] or snapshot.trial.probe_started <= lost):
            return False
    return True


def eligible(snapshot, now, scope="n6"):
    """Only one fresh, diagnosed fault in the single-UE exercise qualifies."""
    trial = snapshot.trial
    if (not trial or scope not in CHANNELS or trial.scope != scope
            or trial.stage != "pending" or not 0 <= now - trial.changed < 55):
        return False
    if any(not 0 <= now - snapshot.stamps.get(k, 0) <= 12 for k in REQUIRED):
        return False
    if snapshot.values.get("registered") != 1 or snapshot.values.get("sessions") != 1:
        return False
    if scope == "n4":
        if not isolated(snapshot):
            return False
    elif not associated(snapshot) or abs(snapshot.log_times.get("echo_disabled", 0) - trial.changed) > 2:
        return False
    report = Monitor(cloud_lab=True).observe(snapshot)
    return (report["active"] == {trial.incident: 0} and not report["unknown"]
            and report["events"][0].get("diagnosis", {}).get("level") == "observed")


def audit(ticket, event, **details):
    AUDIT.parent.mkdir(exist_ok=True, mode=0o700)
    row = dict(time=int(time.time()), trial=ticket, event=event, **details)
    with AUDIT.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(row) + "\n")
        stream.flush()
        os.fsync(stream.fileno())
    print(f"Trial {ticket} · {event}", flush=True)


def send(ticket, action, scope):
    """Fixed local Docker socket, service, unprivileged user and FIFO only."""
    if type(ticket) is not int or not 0 < ticket < 2**48 or action not in ACTIONS or scope not in CHANNELS:
        raise Refused("Invalid exercise command")
    cmd = ["docker", "--host=unix:///var/run/docker.sock", "compose", "-f",
           str(ROOT / "cloud-lab/compose.yaml"), "exec", "-T", "--user", "65534:65534",
           "core", "timeout", "2", "sh", "-c",
           'test -p "$1" && printf "%s %s\\n" "$2" "$3" > "$1"',
           "repair", CHANNELS[scope], action, str(ticket)]
    env = {k: v for k, v in os.environ.items() if not k.startswith(("DOCKER_", "COMPOSE_"))}
    try:
        subprocess.run(cmd, stdin=subprocess.DEVNULL, env=env,
                       check=True, timeout=5, capture_output=True)
    except (OSError, subprocess.SubprocessError) as exc:
        raise Refused("Local guest command was not acknowledged") from exc


def current(url, ticket, scope):
    snapshot = poll(url, cloud_lab=True)
    if not snapshot.trial or snapshot.trial.id != ticket or snapshot.trial.scope != scope:
        raise Refused("No matching live repair drill")
    return snapshot


def await_stage(url, ticket, scope, expected):
    deadline = time.monotonic() + 16
    while time.monotonic() < deadline:
        snapshot = current(url, ticket, scope)
        if snapshot.trial.stage == expected:
            audit(ticket, expected, guest_time=snapshot.trial.changed)
            return
        if snapshot.trial.stage not in ("pending", "verifying"):
            audit(ticket, snapshot.trial.stage, guest_time=snapshot.trial.changed)
            raise Refused("Guest reports " + snapshot.trial.stage)
        time.sleep(1)
    audit(ticket, "unconfirmed", expected=expected)
    raise Refused(f"Guest did not confirm {expected}")


def reconnected(snapshot, baseline):
    """Allow time for PFCP retries, then require observations after both peers returned."""
    times = snapshot.log_times
    restored = times.get("n4_restored", 0)
    if not associated(snapshot) or abs(restored - snapshot.trial.changed) > 2:
        return False
    for prefix in PEERS.values():
        if not 0 < times.get(prefix + "_down", 0) < restored <= times[prefix + "_up"]:
            return False
        baseline = max(baseline, times[prefix + "_up"])
    return (snapshot.trial.probe_started > baseline
            and all(snapshot.stamps[k] > baseline for k in REQUIRED))


def verify(url, ticket, scope, started):
    deadline = time.monotonic() + (25 if scope == "n4" else 22)
    previous = None
    while time.monotonic() < deadline:
        snapshot = current(url, ticket, scope)
        trial = snapshot.trial
        if trial.stage not in ("pending", "verifying"):
            raise Refused("Unexpected guest state " + trial.stage)
        if trial.stage == "verifying":
            baseline = max(started, trial.changed)
            # A request sent before the change may time out after it.
            if trial.probe_started > baseline and all(snapshot.stamps.get(k, 0) > baseline for k in REQUIRED):
                report = Monitor(cloud_lab=True).observe(snapshot)
                if (report["unknown"] or snapshot.values["registered"] != 1
                        or snapshot.values["sessions"] != 1 or set(report["active"]) - {"association"}):
                    raise Refused("Post-change checks failed")
                ready = reconnected(snapshot, baseline) if scope == "n4" else associated(snapshot)
                if not ready:
                    if previous is not None or scope != "n4":
                        raise Refused("PFCP association checks failed")
                    time.sleep(1)
                    continue
                if previous is None or (trial.probe_started > previous.trial.probe_started
                                        and all(snapshot.stamps[k] > previous.stamps[k] for k in REQUIRED)):
                    audit(ticket, "verification_pass", stamps={k: snapshot.stamps[k] for k in REQUIRED})
                    if previous is not None:
                        return
                    previous = snapshot
            elif previous is not None:
                raise Refused("Incomplete post-change evidence")
        time.sleep(1)
    raise Refused("Two fresh checks did not arrive in time")


def verify_session(url, ticket):
    """The association is already committed. A later test failure cannot undo it."""
    deadline = time.monotonic() + 130
    second_seen = False
    while time.monotonic() < deadline:
        snapshot = current(url, ticket, "n4")
        check = session_check(snapshot)
        if not check:
            raise Refused("N4 committed but the session check is unavailable")
        if check["state"] == "failed":
            audit(ticket, "session_failed")
            raise Refused("N4 committed. " + check["detail"])
        requested = snapshot.log_times.get("test_start", 0)
        if (not second_seen and requested > snapshot.trial.changed
                and snapshot.values.get("smf") == 1 and snapshot.values.get("sessions") == 2
                and snapshot.stamps["sessions"] > requested):
            second_seen = True
            audit(ticket, "second_session_seen", observed=snapshot.stamps["sessions"])
        if check["state"] == "passed":
            finished = snapshot.log_times["test_complete"]
            if (snapshot.trial.probe_started > finished
                    and all(snapshot.stamps.get(k, 0) > finished for k in REQUIRED)
                    and snapshot.values["sessions"] == snapshot.values["registered"] == 1
                    and associated(snapshot) and Monitor(cloud_lab=True).observe(snapshot)["status"] == "clear"):
                if not second_seen:
                    audit(ticket, "session_unconfirmed")
                    raise Refused("N4 committed. The SMF scrape missed the second session")
                audit(ticket, "session_verified", completed=finished, probe=snapshot.trial.probe_started)
                return
        time.sleep(1)
    audit(ticket, "session_unconfirmed")
    raise Refused("N4 committed but the new session and cleanup could not be verified")


def execute(url, ticket, reject=False, scope="n6"):
    snapshot = current(url, ticket, scope)
    if snapshot.trial.stage != "pending":
        raise Refused("This exercise no longer accepts a decision")
    if reject:
        audit(ticket, "reject_requested", scope=scope)
        send(ticket, "reject", scope)
        await_stage(url, ticket, scope, "rejected")
        return
    if not eligible(snapshot, time.time(), scope):
        raise Refused("Preflight failed or approval window closed")
    if scope == "n4":
        audit(ticket, "approved", scope=scope, validate=snapshot.trial.validate, before={"pfcp_addresses": "isolated"},
              after={"pfcp_addresses": "restored"}, peer_loss={k: snapshot.stamps[k] for k in PEERS})
    else:
        audit(ticket, "approved", scope=scope, before={"icmp_echo_ignore_all": 1},
              after={"icmp_echo_ignore_all": 0}, failed_probe=snapshot.stamps["n6_success"])
    send(ticket, "apply", scope)
    try:
        verify(url, ticket, scope, time.time())
    except (Refused, TelemetryError, OSError, KeyboardInterrupt):
        send(ticket, "rollback", scope)
        audit(ticket, "rollback_requested")
        await_stage(url, ticket, scope, "rolled_back")
        raise
    audit(ticket, "commit_requested")
    send(ticket, "commit", scope)
    await_stage(url, ticket, scope, "committed")
    if snapshot.trial.validate:
        verify_session(url, ticket)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scope", choices=CHANNELS, default="n6", help="Which exercise to review (default n6)")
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
            execute(url, ticket, reject=args.reject is not None, scope=args.scope)
            return 0
        deadline = time.monotonic() + (args.wait or 0)
        while True:
            snap = poll(url, cloud_lab=True)
            if eligible(snap, time.time(), args.scope):
                action = ("Restore the two private N4 addresses and wait for SMF and UPF to reassociate."
                          if args.scope == "n4" else "Enable ICMP replies inside the guest's private N6 host.")
                print(f"Plan only. {action} Two fresh health checks must pass or the guest reverts within 35 seconds.")
                if snap.trial.validate:
                    print("After commit the guest will request, probe and release one additional PDU session.")
                for decision in ("approve", "reject"):
                    print(f"python3 -m core_agent.repair --scope {args.scope} --port {args.port} "
                          f"--{decision} {snap.trial.id}")
                return 0
            if time.monotonic() >= deadline:
                raise Refused(f"No eligible {args.scope.upper()} repair. No action taken.")
            time.sleep(1)
    except (Refused, TelemetryError, OSError, KeyboardInterrupt) as exc:
        reason = str(exc).rstrip(".") or "Interrupted"
        print(f"Stopped. {reason}. Check the guest state before retrying.")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
