"""Read-only checks shared by the investigator and local approval controller."""

from .labcheck import REQUIRED
from .monitor import Monitor


PEERS = {"smf_peers": "pfcp", "upf_peers": "upf_pfcp"}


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
    if (not trial or scope not in ("n4", "n6") or trial.scope != scope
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
