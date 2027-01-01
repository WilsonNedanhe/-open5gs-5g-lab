"""Read only the last, bounded, public summary of a local policy run."""

import json
import os


ACTIVE = ("armed", "observing", "applying", "verifying", "committing", "confirming")
FINISHED = ("verified", "rolled_back", "cancelled", "expired", "blocked", "unconfirmed", "unverified")

REASONS = {
    "configuration": "The guest configuration check failed or was unavailable. Review Configuration before retrying.",
    "cancelled": "The operator withdrew approval.",
    "expired": "The approval window closed.",
    "evidence": "The measurements did not establish a single eligible fault.",
    "duplicate": "A controller already claimed this exercise.",
    "trial": "The trial changed or fell outside the approved scope.",
    "telemetry": "The local telemetry source became unavailable.",
    "storage": "The controller could not save its decision.",
    "verification": "Tentative service checks or authorization did not pass.",
    "ack": "The guest outcome could not be confirmed.",
    "service": "Post-commit checks did not establish service recovery.",
}


def latest(directory):
    with (directory / "policy.jsonl").open("rb") as stream:
        size = stream.seek(0, os.SEEK_END)
        stream.seek(max(0, size - 4096))
        tail = stream.read(4096)
    if not tail.endswith(b"\n"):
        raise ValueError("Incomplete policy record")
    row = json.loads(tail.splitlines()[-1])
    if (not isinstance(row, dict) or row["scope"] not in ("n4", "n6")
            or row["stage"] not in ACTIVE + FINISHED
            or any(type(row[k]) is not int or not 0 <= row[k] < 2**48
                   for k in ("id", "issued", "expires", "time", "trial", "checks", "proofs"))
            or not 0 < row["expires"] - row["issued"] <= 300
            or row["checks"] > 2 or row["proofs"] > 2
            or row["stage"] == "verified" and not (row["trial"] and row["checks"] == row["proofs"] == 2)):
        raise ValueError("Invalid policy record")
    return row


def summary(directory, now):
    try:
        row = latest(directory)
    except FileNotFoundError:
        return {"stage": "off"}
    except (ValueError, KeyError, OSError, RecursionError, TypeError):
        return {"stage": "unavailable"}
    result = {k: row[k] for k in ("stage", "scope", "issued", "expires", "time", "trial", "checks", "proofs")}
    reason = row.get("reason")
    if isinstance(reason, str) and reason in REASONS:
        result["reason"] = REASONS[reason]
    if row["stage"] in ACTIVE and (not 0 <= now - row["time"] <= 20
                                   or row["stage"] in ("armed", "observing") and now >= row["expires"]):
        result["stage"] = "interrupted"
    return result
