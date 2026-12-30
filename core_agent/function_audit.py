"""Isolated walk-forward study and abrupt N3 replay. No live checkpoints."""

import json
from random import Random

from . import function_models as fm, function_study as study, function_validation as fv
from .history import History
from .monitor import Monitor
from .runbooks import FUNCTIONS
from .service_watch import ServiceWatch, archive
from .telemetry import Snapshot


def episode(state, nf, start, score, delay):
    """Publish one forecast, then reveal the subsequent service observations."""
    plan = dict(end=start // 60 * 60, items=[dict(id=nf, score=score)])
    ready = dict(status="clear", prevention={"functions": plan})
    healthy = study.observation(nf, False)
    fv.observe(state, ready, Snapshot(healthy, dict.fromkeys(healthy, start)), start)
    stop = delay*60 if delay else fv.SPAN
    for offset in range(15, stop + 1, 15):
        stamp = start + offset
        v = study.observation(nf, True) if delay and offset == stop else healthy
        fv.observe(state, {"status": "clear"}, Snapshot(v, dict.fromkeys(v, stamp)), stamp)
    return state["functions"][nf]["rows"][-1]


def compare(nf, repeats):
    """Chronological learning with an independent simulation seed and a bounded memory."""
    weights = fm.load_models()[nf]["weights"]
    state = fv.new_state()
    records = []
    for i, (vector, delay) in enumerate(study.cases(nf, "function-validation", repeats)):
        score = fm.probability(weights, vector)
        row = episode(state, nf, 120000 + i*(fv.SPAN+60), score, delay)
        records.append(row)
    return dict(scored=len(records), adjusted=sum(r["learned"] for r in records),
                changed=sum((r["score"] >= .5) != (r["shadow"] >= .5) for r in records),
                baseline=fv.scores(records, "score"), shadow=fv.scores(records, "shadow"))


def packet_trace(start, length=60, interval=5, packets=2):
    """A rectangular one-minute rate over completed packet intervals."""
    previous = [packets] * (60 // interval)
    rx = tx = 100
    for elapsed in range(-2*interval, length+2*interval+1, interval):
        returns = 0 if 0 < elapsed <= length else packets
        rx += packets
        tx += returns
        previous = previous[1:] + [returns]
        v = dict(study.observation("upf", False), n3_rx_total=rx, n3_tx_total=tx,
                 n3_in_pps=packets/interval, n3_out_pps=sum(previous)/60)
        stamp = start + elapsed
        yield elapsed, Snapshot(v, dict.fromkeys(v, stamp))


def detect(length, interval, packets):
    watcher, monitor = ServiceWatch(), Monitor(cloud_lab=True)
    fast = incident = None
    for elapsed, sample in packet_trace(120000, length, interval, packets):
        watch = watcher.update(sample, 120000+elapsed)
        if fast is None and watch["n3"]["state"] == "stall":
            fast = elapsed
        if "traffic" in monitor.observe(sample)["active"] and incident is None:
            incident = elapsed
    return dict(outage_seconds=length, interval=interval, packets=packets,
                stall_seconds=fast, traffic_incident_seconds=incident)


def replay(now):
    """A low UPF score precedes a sudden loss. Detection cannot become a prediction."""
    forecast = fm.assess(study.prefix("upf", now, "abrupt", Random(0)), now)
    score = next(item["score"] for item in forecast["items"] if item["id"] == "upf")
    state = fv.new_state()
    # These prior cases illustrate how only closed examples can change the shadow.
    for i in range(8):
        stamp = now - (8-i)*(fv.SPAN+60)
        if stamp >= 60 and score is not None:
            episode(state, "upf", stamp, score, 1 if i % 3 == 0 else 0)
    observer = History(Monitor(cloud_lab=True))
    watcher = ServiceWatch()
    frames = []
    for elapsed, sample in packet_trace(now):
        stamp = now+elapsed
        watch = watcher.update(sample, stamp)
        frame = observer.observe(sample, stamp)
        if elapsed == 0:
            frame["prevention"] = dict(state="replay", end=now, functions=forecast)
        fv.observe(state, frame, sample, stamp, watch)
        if elapsed in (0, 10, 60, 65, 70):
            result = fv.summary(state, "demo")
            frame["function_validation"] = dict(result, watch=watch, archive=archive(observer.resolved),
                                                elapsed=elapsed)
            frames.append(frame)
    return frames


def main():
    result = dict(synthetic=True, horizon=fm.HORIZON, memory=fv.KEEP,
                  functions={nf: compare(nf, 100) for nf in FUNCTIONS},
                  abrupt=[detect(length, interval, packets) for length, interval, packets in (
                      (60, 5, 2), (60, 5, 1), (60, 10, 4), (5, 5, 2), (15, 5, 2), (0, 5, 2))])
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
