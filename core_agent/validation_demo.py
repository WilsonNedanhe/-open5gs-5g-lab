"""A deterministic example of selecting, evaluating and withdrawing a shadow rule."""

from . import calibration as cal, drills, risk
from .history import History
from .monitor import Monitor
from .telemetry import Snapshot


def advisory(latency):
    rows = []
    for minute in range(-6, 1):
        row = drills.history_row("smf", minute, 18)
        stressed = minute >= -1 and latency > 1
        drills.add_quality(row, drills.ORIGIN + minute * 60, timeouts=int(stressed),
                           latency=latency if stressed else .25)
        row["probe", "setups"] = minute + 7
        rows.append(row)
    return risk.assess(rows, drills.ORIGIN)


def replay(now):
    """Fixed histories exercise the gate, including one later counterexample."""
    state = cal.new_state()
    history = History(Monitor(cloud_lab=True))
    frames = []
    plans = [advisory(v) for v in (1.8, .25, 1.2, .25)]
    normal = drills.snapshot("smf", 0, 18, False).values

    def observe(stamp, loss=False):
        values = dict(normal, smf_peers=0, upf_peers=0) if loss else normal
        return history.observe(Snapshot(values, dict.fromkeys(values, stamp)), stamp)

    # The first displayed frame is the end of the first 24-case block.
    for index in range(61):
        stop = now + (index + 1 - cal.HALF) * 1200
        start = stop - 1200
        position = 2 if index == 60 else index % 4
        cal.issue(state, start, plans[position])
        loss = position == 0 or index == 60
        frame = observe(start + (420 if loss else cal.SPAN), loss)
        if loss:
            observe(stop - 120)
        cal.finish(state, frame["time"], next(iter(frame["active"]), "clear"))
        frame = observe(stop)
        state["last"] = stop
        if index + 1 in (24, 48, 60, 61):
            frame["validation"] = cal.summary(state, "demo")
            frames.append(frame)
    return frames
