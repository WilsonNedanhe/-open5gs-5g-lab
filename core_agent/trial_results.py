"""Read-only, bounded recovery trial summaries. No command or Docker access."""

import json

from . import access
from .policy_status import ACTIVE, FINISHED, REASONS
from .runbooks import FUNCTIONS


SCOPES = ("n4", "n6")
CLOCKS = ("issued", "updated", "minute", "frozen", "injected", "detected", "stall",
          "applied", "committed", "http_first", "http_second", "final_probe")
COUNTS = ("checks", "temporary", "proofs")
STAGES = (*ACTIVE, *FINISHED, "baseline")


def empty(scope, now):
    return dict(scope=scope, stage="baseline", reason=None, risk=None, available=0,
                scores={}, observed=[], **dict.fromkeys(CLOCKS + COUNTS, 0)) | dict(issued=now, updated=now)


def valid(row, scope):
    if (not isinstance(row, dict) or set(row) - {"access"} != set(empty(scope, 0)) or row["scope"] != scope
            or row["stage"] not in STAGES or row["reason"] not in (None, *REASONS, "http", "baseline", "access")
            or row["risk"] not in (None, "quiet", "partial", "watch", "warning")
            or type(row["available"]) is not int or not 0 <= row["available"] <= 4
            or any(type(row[k]) is not int or not 0 <= row[k] <= 2 for k in COUNTS)
            or any(type(row[k]) is not int or not 0 <= row[k] < 10**11 for k in CLOCKS)
            or not 0 < row["issued"] <= row["updated"]
            or not isinstance(row["observed"], list) or len(row["observed"]) > len(FUNCTIONS)
            or any(nf not in FUNCTIONS for nf in row["observed"])
            or not isinstance(row["scores"], dict) or set(row["scores"]) not in (set(), set(FUNCTIONS))
            or any(type(v) not in (int, float) or not 0 <= v <= 1 for v in row["scores"].values())):
        return False
    if "access" in row and not access.valid(row):
        return False
    if row["frozen"] and (not row["scores"] or not row["risk"] or
                           not 0 <= row["frozen"] - row["minute"] < 60):
        return False
    if row["stage"] == "verified":
        return (all(row[k] == 2 for k in COUNTS) and row["reason"] is None and row["available"] >= 3 and
                row["updated"] - row["issued"] <= 240 and
                row["issued"] <= row["frozen"] < row["injected"] <= row["detected"] <= row["applied"]
                <= row["committed"] < row["http_first"] < row["http_second"] < row["final_probe"] <= row["updated"])
    return True


def previous(directory, scope, issued):
    try:
        with (directory / f"{scope}-previous.json").open("rb") as stream:
            raw = stream.read(513)
        if len(raw) > 512:
            return None
        data = json.loads(raw)
        if (isinstance(data, dict) and set(data) == {"stage", "issued", "updated"}
                and data["stage"] in (*FINISHED, "interrupted")
                and type(data["issued"]) is int and type(data["updated"]) is int
                and 0 < data["issued"] <= data["updated"] <= issued):
            return data
    except (OSError, ValueError, RecursionError):
        pass
    return None


def read(directory, now):
    """Only the newest attempt for each scope, including unsuccessful attempts."""
    results = {}
    for scope in SCOPES:
        try:
            with (directory / f"{scope}.json").open("rb") as stream:
                raw = stream.read(4097)
            row = json.loads(raw)
            # Only a verified outcome requires a final UE measurement.
            if isinstance(row, dict) and row.get("stage") != "verified":
                row.setdefault("final_probe", 0)
            if len(raw) > 4096 or not valid(row, scope):
                raise ValueError
        except FileNotFoundError:
            continue
        except (OSError, ValueError, TypeError, RecursionError):
            results[scope] = dict(scope=scope, stage="unavailable")
            continue
        if row["stage"] in (*ACTIVE, "baseline") and not 0 <= now - row["updated"] <= 30:
            row["stage"] = "interrupted"
        prior = previous(directory, scope, row["issued"])
        if prior:
            row["previous"] = prior
        results[scope] = row
    return results
