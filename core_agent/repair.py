"""Plan or approve one reversible repair in an isolated N4 or N6 exercise."""

import argparse
import json
import os
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path

from .labcheck import REQUIRED
from .monitor import Monitor
from .preflight import PEERS, associated, eligible
from .session_check import session_check
from .telemetry import TelemetryError, poll


ROOT = Path(__file__).resolve().parents[1]
AUDIT = ROOT / ".corescope" / "repairs.jsonl"
ACTIONS = ("apply", "commit", "rollback", "reject")
CHANNELS = {"n4": "/tmp/n4.in", "n6": "/tmp/n6.in"}


class Refused(Exception):
    """No action is authorized or the outcome cannot be confirmed."""


class ConfigurationBlocked(Refused):
    """The selected guest's configuration could not be verified."""


def check_configuration(target, ticket=None, *, directory=None, assure=False, starting=False):
    from .configcheck import scan

    result = scan(target, directory or AUDIT.parent, ticket=ticket, assure=assure)
    if result["state"] == "ready" or (starting and result["state"] == "unavailable"):
        return
    details = [f'{p["profile"]} · {row["label"]} · {row["correction"]}'
               for p in result.get("profiles", ()) for row in p["checks"] if row["state"] != "match"]
    raise ConfigurationBlocked("Configuration check stopped the exercise. " +
                               (" ".join(details) or result["advice"]))


@contextmanager
def controller_lock():
    """Only one local operator or policy may control the disposable guest."""
    import fcntl

    AUDIT.parent.mkdir(exist_ok=True, mode=0o700)
    with (AUDIT.parent / "controller.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise Refused("Another lab controller is active") from exc
        yield


def audit(ticket, event, *, path=None, **details):
    path = path or AUDIT
    path.parent.mkdir(exist_ok=True, mode=0o700)
    row = dict(time=int(time.time()), trial=ticket, event=event, **details)
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(row) + "\n")
        stream.flush()
        os.fsync(stream.fileno())
    print(f"Trial {ticket} · {event}", flush=True)


def send(ticket, action, scope, *, challenge=False):
    """Fixed local Docker socket, service, unprivileged user and FIFO only."""
    actions = (*ACTIONS, "begin", "assure") if challenge else ACTIONS
    if type(ticket) is not int or not 0 < ticket < 2**48 or action not in actions or scope not in CHANNELS:
        raise Refused("Invalid exercise command")
    cmd = ["docker", "--host=unix:///var/run/docker.sock", "compose"]
    if challenge:
        cmd.extend(["-p", "corescope-trial-" + scope])
    cmd.extend(["-f", str(ROOT / "cloud-lab/compose.yaml"), "exec", "-T", "--user",
                "65534:65534", "core", "timeout", "2", "sh", "-c"])
    if challenge:
        # Keep the pipe open and pace short chunks into the emulated serial
        # receiver. The guest validates the complete, newline-delimited frame.
        digits = str(ticket)
        cmd.extend(['test -p "$1" && { printf "%s " "$2"; shift 2; '
                    'for chunk do sleep 0.08; printf "%s" "$chunk"; done; printf "\\n"; } > "$1"',
                    "trial", CHANNELS[scope], action, *(digits[i:i+5] for i in range(0, len(digits), 5))])
    else:
        cmd.extend(['test -p "$1" && printf "%s %s\\n" "$2" "$3" > "$1"',
                    "repair", CHANNELS[scope], action, str(ticket)])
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


def await_stage(url, ticket, scope, expected, journal=None):
    journal = journal or audit
    deadline = time.monotonic() + 16
    while time.monotonic() < deadline:
        snapshot = current(url, ticket, scope)
        if snapshot.trial.stage == expected:
            journal(ticket, expected, guest_time=snapshot.trial.changed)
            return snapshot
        if snapshot.trial.stage not in ("pending", "verifying"):
            journal(ticket, snapshot.trial.stage, guest_time=snapshot.trial.changed)
            raise Refused("Guest reports " + snapshot.trial.stage)
        time.sleep(1)
    journal(ticket, "unconfirmed", expected=expected)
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


def advanced(snapshot, previous):
    return (snapshot.trial.probe_started > previous.trial.probe_started
            and all(snapshot.stamps[k] > previous.stamps[k] for k in REQUIRED))


def verify(url, ticket, scope, started, policy=None, journal=None):
    journal = journal or audit
    deadline = time.monotonic() + (25 if scope == "n4" else 22)
    previous = None
    while time.monotonic() < deadline:
        snapshot = current(url, ticket, scope)
        trial = snapshot.trial
        if policy:
            policy.check()
            if time.time() - policy.updated >= 8:
                policy.record("verifying")
            if trial.validate:
                raise Refused("Unexpected session validation mode")
        if trial.stage not in ("pending", "verifying"):
            raise Refused("Unexpected guest state " + trial.stage)
        if trial.stage == "verifying":
            baseline = max(started, trial.changed)
            # A request sent before the change may time out after it.
            if trial.probe_started > baseline and all(snapshot.stamps.get(k, 0) > baseline for k in REQUIRED):
                if policy and any(not 0 <= time.time() - snapshot.stamps[k] <= 12 for k in REQUIRED):
                    raise Refused("Stale verification evidence")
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
                if previous is None or advanced(snapshot, previous):
                    journal(ticket, "verification_pass", stamps={k: snapshot.stamps[k] for k in REQUIRED})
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


def execute(url, ticket, reject=False, scope="n6", *, policy=None):
    channel = policy.channel if policy else None
    dispatch = channel.send if channel else send
    journal = channel.audit if channel else audit
    if not reject:
        # Inspect before taking the final live sample. Never use a cached verdict.
        if channel:
            check_configuration(scope, ticket, directory=channel.directory.parent, assure="access" in channel.row)
        else:
            check_configuration("lab", ticket)
    snapshot = current(url, ticket, scope)
    if snapshot.trial.stage != "pending":
        raise Refused("This exercise no longer accepts a decision")
    if reject:
        journal(ticket, "reject_requested", scope=scope)
        dispatch(ticket, "reject", scope)
        await_stage(url, ticket, scope, "rejected", journal)
        return
    if not eligible(snapshot, time.time(), scope):
        raise Refused("Preflight failed or approval window closed")
    if policy:
        policy.claim(snapshot)
    source = {"policy": policy.id} if policy else {}
    if scope == "n4":
        journal(ticket, "approved", scope=scope, **source, validate=snapshot.trial.validate, before={"pfcp_addresses": "isolated"},
              after={"pfcp_addresses": "restored"}, peer_loss={k: snapshot.stamps[k] for k in PEERS})
    else:
        journal(ticket, "approved", scope=scope, **source, before={"icmp_echo_ignore_all": 1},
              after={"icmp_echo_ignore_all": 0}, failed_probe=snapshot.stamps["n6_success"])
    if policy:
        policy.check()
    try:
        dispatch(ticket, "apply", scope)
        if policy:
            policy.record("verifying")
        verify(url, ticket, scope, time.time(), policy, journal)
        if policy:
            policy.record("committing")
            policy.check()
        journal(ticket, "commit_requested")
        if policy:
            policy.check()
    except (Refused, TelemetryError, OSError, KeyboardInterrupt) as exc:
        dispatch(ticket, "rollback", scope)
        journal(ticket, "rollback_requested")
        await_stage(url, ticket, scope, "rolled_back", journal)
        if policy:
            policy.failure(exc, "verification")
            policy.record("rolled_back")
        raise
    dispatch(ticket, "commit", scope)
    confirmed = await_stage(url, ticket, scope, "committed", journal)
    if snapshot.trial.validate:
        verify_session(url, ticket)
    return confirmed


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
            with controller_lock():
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
