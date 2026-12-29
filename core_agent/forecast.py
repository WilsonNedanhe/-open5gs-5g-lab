"""Short-horizon, advisory N3 trends for an active bidirectional workload."""

from collections import deque
from statistics import median

KEYS = ("n3_in_pps", "n3_out_pps")


class TrafficTrend:
    """Compare one direction against its baseline while the other stays steady."""

    def __init__(self):
        self.samples = deque(maxlen=12)
        self.warning = None

    def preceding_warning(self, snapshot):
        """Attribute only the next fresh, matching one-way loss to the trend."""
        if not self.warning:
            return None
        previous, _, workload = self.samples[-1]
        values = snapshot.values
        index = 0 if self.warning["direction"] == "ingress" else 1
        if (workload == (values["registered"], values["sessions"])
                and all(0 < snapshot.stamps[k] - t <= 30 for k, t in zip(KEYS, previous))
                and values[KEYS[index]] == 0 and values[KEYS[1-index]] > 0):
            return {"warning": self.warning,
                    "lead_seconds": round(snapshot.stamps[KEYS[index]] - self.warning["since"])}

    def observe(self, snapshot, healthy):
        values = snapshot.values
        if not healthy:
            self.samples.clear()
            self.warning = None
            return None
        stamps = tuple(snapshot.stamps[k] for k in KEYS)
        rates = tuple(values[k] for k in KEYS)
        workload = (values["registered"], values["sessions"])
        if self.samples:
            previous, _, previous_load = self.samples[-1]
            gaps = [a-b for a, b in zip(stamps, previous)]
            if min(gaps) < 0 or max(gaps) > 30 or previous_load != workload:
                self.samples.clear()
                self.warning = None
            elif min(gaps) == 0:
                return self.warning
        self.samples.append((stamps, rates, workload))
        if len(self.samples) < self.samples.maxlen:
            return None

        prior = self.warning
        self.warning = None
        for index, direction in enumerate(("ingress", "egress")):
            series = [v[index] for _, v, _ in self.samples]
            other = [v[1-index] for _, v, _ in self.samples]
            baseline, reference = median(series[:8]), median(other[:8])
            if not all(0.8 * baseline <= x <= 1.2 * baseline for x in series[:8]):
                continue
            if not all(0.8 * reference <= x <= 1.2 * reference for x in other):
                continue
            tail = series[-4:]
            if tail[-1] > baseline / 2 or not all(a > b for a, b in zip(tail, tail[1:])):
                continue
            elapsed = stamps[index] - self.samples[-4][0][index]
            # Extrapolate the recent median slope only for an imminent loss.
            if elapsed < 10:
                continue
            points = list(self.samples)[-4:]
            slope = median((a[1][index] - b[1][index]) / (b[0][index] - a[0][index])
                           for a, b in zip(points, points[1:]))
            eta = tail[-1] / slope
            if eta > 60:
                continue
            self.warning = {
                "direction": direction, "baseline": baseline, "current": tail[-1],
                "drop": round((1 - tail[-1] / baseline) * 100),
                "seconds": max(1, round(eta)), "observed": stamps[index],
                "since": prior["since"] if prior and prior["direction"] == direction else stamps[index],
                "samples": series, "opposite": other,
            }
            break
        return self.warning
