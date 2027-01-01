"""Offline examples using the live comparison, incident and verification rules."""

from . import configuration, drift
from .monitor import Monitor
from .telemetry import Snapshot

START = 1_735_732_800


def reading(at, **overrides):
    metrics = dict.fromkeys(drift.MEASUREMENTS, 1)
    metrics.update(rejects_5m=0, n3_rx_total=at-START+100, n3_tx_total=at-START+90)
    metrics.update(overrides)
    return Snapshot(metrics, dict.fromkeys(metrics, at))


def example(case):
    monitor = Monitor(cloud_lab=True)
    tracker = drift.Tracker()
    original = configuration.example_model()
    changed = configuration.example_model()

    def step(offset, model, scanned, **metrics):
        at = START+offset
        sample = reading(at, **metrics)
        return tracker.observe(model, START+scanned, sample, monitor.observe(sample), at)

    step(5, original, 0)
    step(10, original, 0)
    step(115, original, 0)
    if case == "tac":
        changed["gnb"]["tac"] = 22
    elif case == "compatible":
        changed["smf"].append("enterprise")
    else:
        changed["profiles"][0]["dnn"] = "labtest"
    failure = dict(sessions=0, policies=0, n6_success=0)
    if case == "late":
        step(120, original, 0, **failure)
        return step(135, changed, 130, **failure)
    compared = step(125, changed, 120)
    if case == "compatible":
        return compared
    if case == "tac":
        return step(140, changed, 120, registered=0, **failure)
    loss = step(140, changed, 120, **failure)
    if case == "restored":
        step(240, original, 240, **failure)
        step(245, original, 240)
        step(250, original, 240)
        return step(255, original, 240)
    return loss


def examples():
    return {case: dict(example(case), simulated=True, start=START)
            for case in ("dnn", "tac", "compatible", "late", "restored")}
