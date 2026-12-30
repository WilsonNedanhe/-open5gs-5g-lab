"""Read-only service observations and a short-window N3 return-path detector."""

from statistics import median

from . import function_models as fm
from .diagnosis import EVENTS
from .function_validation import NEEDED, coverage
from .runbooks import FUNCTIONS
from .validation import EXERCISES, MAX_GAP, exercise_overlap


TOTALS = ("n3_rx_total", "n3_tx_total")
MIN_SECONDS = 10
MIN_PACKETS = 3
INCIDENTS = {"registration": "amf", "session": "smf", "traffic": "upf"}
DRILL_MESSAGES = {EVENTS[k][1] for k in EXERCISES}


def exercise_record(record):
    if record.get("repair"):
        return True
    for key in ("diagnosis", "investigation", "follow_up"):
        detail = record.get(key)
        timeline = detail.get("timeline") if isinstance(detail, dict) else None
        if isinstance(timeline, list) and any(
                isinstance(e, dict) and isinstance(e.get("message"), str)
                and e["message"] in DRILL_MESSAGES for e in timeline):
            return True
    return False


def archive(resolved):
    """Older incidents have no paired prediction. Summarize them separately."""
    times = {nf: [] for nf in FUNCTIONS}
    drills = dict.fromkeys(FUNCTIONS, 0)
    for r in resolved:
        nf = INCIDENTS.get(r["id"])
        if not nf or fm.occurred(nf, r["evidence"]) is not True:
            continue
        if exercise_record(r):
            drills[nf] += 1
        else:
            times[nf].append(r["resolved"] - r["opened"])
    return {nf: dict(matches=len(values), exercises=drills[nf],
                     median_recovery=median(values) if values else None)
            for nf, values in times.items()}


class ReturnWatch:
    """Compare distinct, paired guest counter measurements, never polling frequency."""

    def __init__(self):
        self.reset()

    def reset(self, state="waiting", point=None):
        self.previous = point
        self.bilateral = 0
        self.since = self.first = None
        self.steps = self.packets = 0
        self.latest = dict(state=state)
        return self.latest

    def update(self, sample, now):
        v, t = sample.values, sample.stamps
        if (any(k not in v or not 0 <= now-t.get(k, 0) <= 15 for k in TOTALS)
                or t[TOTALS[0]] != t[TOTALS[1]]):
            return self.reset("unavailable")
        stamp = t[TOTALS[0]]
        current = (stamp, v["n3_rx_total"], v["n3_tx_total"], (v["registered"], v["sessions"]))
        if self.previous is None:
            return self.reset(point=current)
        before, rx, tx, load = self.previous
        if stamp < before:
            return self.reset("unavailable")
        if stamp == before:
            if current != self.previous:
                return self.reset("unavailable")
            return self.latest
        incoming, outgoing = current[1]-rx, current[2]-tx
        if not 0 < stamp-before <= MAX_GAP or current[3] != load or min(incoming, outgoing) < 0:
            return self.reset(point=current)
        self.previous = current
        if incoming <= 0:
            return self.reset("idle", current)
        if outgoing:
            self.bilateral += 1
            self.since = None
            self.packets = self.steps = 0
            if self.first is not None and self.bilateral < 2:
                self.latest = dict(state="checking", detected=self.first)
            else:
                self.first = None
                self.latest = dict(state="flowing" if self.bilateral >= 2 else "waiting")
        elif self.bilateral >= 2 or self.since is not None or self.first is not None:
            self.bilateral = 0
            if self.since is None:
                self.since = before
            self.steps += 1
            self.packets += int(incoming)
            elapsed = stamp - self.since
            if self.steps >= 2 and self.packets >= MIN_PACKETS and elapsed >= MIN_SECONDS:
                if self.first is None:
                    self.first = stamp
            self.latest = dict(state="stall" if self.first is not None else "watch", packets=self.packets,
                               since=self.since, seconds=elapsed, detected=self.first)
        else:
            return self.reset(point=current)
        return self.latest


class ServiceWatch:
    """Point observations are separate from forecast outcomes and incident recovery."""

    def __init__(self):
        self.n3 = ReturnWatch()
        self.last = {}
        self.states = {}

    def update(self, sample, now):
        exercise = exercise_overlap(sample, int(now))
        for nf, keys in NEEDED.items():
            reason = "exercise" if exercise else coverage(nf, sample, now)
            if reason:
                self.states[nf] = dict(state=reason)
                self.last.pop(nf, None)
                if nf == "upf":
                    self.n3.reset("unavailable")
                continue
            if nf == "upf":
                self.n3.update(sample, now)
            stamps = tuple(sample.stamps[k] for k in keys)
            previous = self.last.get(nf)
            if previous and any(t < before or t-before > MAX_GAP for t, before in zip(stamps, previous)):
                self.states.pop(nf, None)
                previous = None
            old = self.states.get(nf, {})
            if fm.occurred(nf, sample.values):
                self.states[nf] = dict(state="observed", detected=old.get("detected", int(now)))
            elif previous and any(t <= before for t, before in zip(stamps, previous)):
                continue
            elif old.get("state") == "observed":
                self.states[nf] = dict(state="checking", detected=old["detected"])
            else:
                self.states[nf] = dict(state="clear")
            self.last[nf] = stamps
        return dict(targets=self.states.copy(), n3=self.n3.latest)
