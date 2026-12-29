"""Local incident checkpoints and read-only summaries of controlled lab outcomes."""

import hashlib
import json
import math
import os
import tempfile
from dataclasses import asdict
from pathlib import Path
from statistics import median

from .evidence import PLANS
from .labcheck import REQUIRED
from .monitor import Incident
from .runbooks import GUIDES
from .telemetry import PFCP_SIGNALS, SIGNALS, STAGES


DEFAULT_DIR = Path(__file__).resolve().parents[1] / ".corescope"
SIGNAL_NAMES = {*SIGNALS, *PFCP_SIGNALS, "n6_success"}


def _check_content(value):
    # Checkpoints are private to the service account. Reject damaged content
    # and markup before returning any stored data to the dashboard.
    if isinstance(value, dict):
        for key, child in value.items():
            _check_content(key)
            _check_content(child)
    elif isinstance(value, list):
        for child in value:
            _check_content(child)
    elif isinstance(value, str):
        if any(c in value for c in '<>"&'):
            raise ValueError("Unexpected markup")
    elif isinstance(value, float) and not math.isfinite(value):
        raise ValueError("Non-finite value")


def _restore(item, resolved):
    name = item["id"]
    if (name not in GUIDES or type(item["opened"]) is not int or item["opened"] <= 0
            or resolved != ("resolved" in item)):
        raise ValueError("Invalid incident")
    if resolved and (type(item["resolved"]) is not int or item["resolved"] < item["opened"]
                     or set(item["confirmed_at"]) != set(item["after"])):
        raise ValueError("Invalid resolution")
    for key in ("evidence", "after", "confirmed_at"):
        if key != "evidence" and not resolved:
            continue
        if not item[key] or not all(k in SIGNAL_NAMES | {"minimum_ues"} and type(v) in (float, int)
                                    and 0 <= v < 1e308 for k, v in item[key].items()):
            raise ValueError("Invalid evidence")
    for field in ("diagnosis", "follow_up", "investigation", "session_check"):
        if field in item and not isinstance(item[field]["timeline"], list):
            raise ValueError("Invalid timeline")
    if "investigation" in item:
        group = item["investigation"]
        if not all(k in GUIDES for k in [group["lead"], *group["related"]]):
            raise ValueError("Invalid investigation")
    if "root_cause" in item:
        result = item["root_cause"]
        if (not isinstance(result["candidates"], list) or not 2 <= len(result["candidates"]) <= 5
                or not isinstance(result["checks"], list) or len(result["checks"]) != len(PLANS[name])
                or type(result["observed"]) not in (int, float) or type(result["updated"]) is not int
                or result["leading"] not in (None, result["candidates"][0]["title"])
                or not isinstance(result["next_check"], str)
                or result["attempts"] not in (0, 1, 2)):
            raise ValueError("Invalid root-cause investigation")
        for candidate in result["candidates"]:
            if (candidate["level"] not in ("observed", "supported", "mixed", "possible", "weakened")
                    or not isinstance(candidate["support"], list) or not isinstance(candidate["against"], list)
                    or not isinstance(candidate["title"], str) or not isinstance(candidate["check"], str)):
                raise ValueError("Invalid candidate")
        for check in result["checks"]:
            if not isinstance(check["label"], str) or (check["value"] is not None
                    and (type(check["value"]) not in (float, int) or type(check["time"]) not in (float, int)
                         or not 0 <= result["observed"] - check["time"] <= 30)):
                raise ValueError("Invalid follow-up measurement")
    if "repair" in item:
        repair = item["repair"]
        if (repair["scope"] not in ("n4", "n6") or repair["stage"] not in STAGES
                or type(repair["id"]) is not int or not 0 < repair["id"] < 2**48):
            raise ValueError("Invalid repair")
    guide = GUIDES[name]
    # Reference URLs, copy and suggested checks always come from the local guides.
    item.update(asdict(guide))
    if item.get("first_check") not in guide.checks:
        item.update(first_check=guide.checks[0], prioritized_by="runbook")
    return item


class Checkpoint:
    """One bounded, atomically replaced file per source, workload and reader."""

    def __init__(self, directory, url, monitor, reader="dashboard"):
        profile = [url.rstrip("/"), monitor.cloud_lab, monitor.min_ues, monitor.expect_data, reader]
        key = hashlib.sha256(json.dumps(profile).encode()).hexdigest()[:24]
        self.path = Path(directory) / f"incidents-{key}.json"
        self.state = "local"
        self.previous = None

    def restore(self, history, now):
        try:
            with self.path.open("rb") as stream:
                raw = stream.read(2_000_001)
            if len(raw) > 2_000_000:
                raise ValueError("Oversized checkpoint")
            data = json.loads(raw)
            _check_content(data)
            if data["version"] != 1 or len(data["resolved"]) > history.resolved.maxlen:
                raise ValueError("Unknown checkpoint")
            resolved = [_restore(item, True) for item in data["resolved"]]
            opened, active = {}, {}
            for record in data["open"]:
                item = _restore(record["incident"], False)
                name, hold = item["id"], record["hold"]
                if name in opened or (hold is not None and type(hold) is not int):
                    raise ValueError("Invalid active record")
                opened[name] = item
                # Never replay prior measurements as fresh recovery evidence.
                active[name] = Incident(item["evidence"], dict.fromkeys(SIGNAL_NAMES, now),
                                        verifying_since=hold)
            history.resolved.extend(resolved)
            history.opened.update(opened)
            history.monitor.active.update(active)
            self.previous = raw
        except FileNotFoundError:
            return
        except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
            # Preserve unreadable files for inspection rather than replacing them.
            self.state = "unavailable"

    def save(self, history):
        if self.state == "unavailable":
            return
        data = {
            "version": 1, "resolved": list(history.resolved),
            "open": [{"incident": item, "hold": history.monitor.active[name].verifying_since}
                     for name, item in history.opened.items()],
        }
        tmp = None
        try:
            raw = json.dumps(data, allow_nan=False, separators=(",", ":")).encode()
            if raw == self.previous:
                return
            self.path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=self.path.parent, delete=False) as stream:
                tmp = Path(stream.name)
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(tmp, self.path)
            self.previous = raw
            self.state = "local"
        except (OSError, ValueError):
            self.state = "write_failed"
            if tmp:
                try:
                    tmp.unlink(missing_ok=True)
                except OSError:
                    pass


def _independent_checks(scope, checks):
    if len(checks) != 2 or not all(isinstance(row, dict) for row in checks):
        return False
    first, second = checks
    # The original N6 controller predates the two PFCP metrics.
    required = set(REQUIRED)
    if scope == "n6" and not (set(first) & set(PFCP_SIGNALS)):
        required.difference_update(PFCP_SIGNALS)
    return (required <= first.keys() == second.keys()
            and all(type(first[k]) in (int, float) and type(second[k]) in (int, float)
                    and 0 < first[k] < second[k] < 1e308 for k in required))


def repair_outcomes(path, exclude=None):
    """Count only acknowledged decisions from the most recent local approvals."""
    try:
        with Path(path).open("rb") as stream:
            size = stream.seek(0, os.SEEK_END)
            if size > 2_000_000:
                stream.seek(-2_000_000, os.SEEK_END)
                stream.readline()
            else:
                stream.seek(0)
            rows = stream.read().splitlines()
    except FileNotFoundError:
        return {}
    except OSError:
        return None
    trials = {}
    for line in rows:
        try:
            row = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if not isinstance(row, dict):
            continue
        ticket, event, when = row.get("trial"), row.get("event"), row.get("time")
        if (type(ticket) is not int or not 0 < ticket < 2**48 or ticket == exclude
                or type(when) is not int or when < 1 or not isinstance(event, str)):
            continue
        if event == "approved" and ticket not in trials:
            scope = row.get("scope")
            if scope is None and row.get("before") == {"icmp_echo_ignore_all": 1}:
                scope = "n6"  # Original N6-only audit format.
            if scope in ("n4", "n6"):
                trials[ticket] = (scope, scope == "n4" and row.get("validate") is True, when, [], [])
        elif ticket in trials:
            _, _, start, events, checks = trials[ticket]
            if when >= start:
                events.append(event)
                if event == "verification_pass":
                    checks.append(row.get("stamps"))

    summaries = {}
    accepted = ["verification_pass", "verification_pass", "commit_requested", "committed"]
    for scope, validate, _, events, checks in list(trials.values())[-100:]:
        counts = summaries.setdefault(scope, dict(approved=0, committed=0, rolled_back=0,
                                                  unconfirmed=0, passed=0, failed=0, incomplete=0))
        counts["approved"] += 1
        if (events[:4] == accepted and "rolled_back" not in events
                and _independent_checks(scope, checks)):
            counts["committed"] += 1
            if validate:
                if events[4:] == ["second_session_seen", "session_verified"]:
                    counts["passed"] += 1
                elif "session_failed" in events[4:]:
                    counts["failed"] += 1
                else:
                    counts["incomplete"] += 1
        elif (events[-2:] == ["rollback_requested", "rolled_back"]
              and events[:-2] in ([], accepted[:1], accepted[:2], accepted[:3])):
            counts["rolled_back"] += 1
        else:
            counts["unconfirmed"] += 1
    return summaries


def lessons(history, audit, trial):
    """History informs operator guidance only. Never authorize an action here."""
    outcomes = repair_outcomes(audit, trial.id if trial else None) if audit else {}
    for scope, counts in (outcomes or {}).items():
        if counts["failed"] or counts["incomplete"]:
            counts["advice"] = ("A past N4 commit lacked a successful session test. Verify a fresh PDU "
                                "session, its tunnel replies and cleanup before declaring service restored.")
        elif counts["rolled_back"] or counts["unconfirmed"]:
            counts["advice"] = ("Earlier approvals include rollback or missing confirmation. Review the "
                                "guest acknowledgement and both fresh health checks before another trial.")
        elif scope == "n4" and not counts["passed"]:
            counts["advice"] = "Past N4 commits verified the association. A new PDU session still needs a separate test."
        else:
            counts["advice"] = "Review current evidence independently. Previous commits cannot authorize another change."
    durations = {}
    for item in history.resolved:
        durations.setdefault(item["id"], []).append(item["resolved"] - item["opened"])
    recurring = {key: {"count": len(rows), "median_seconds": median(rows)}
                 for key, rows in durations.items()}
    return {"storage": history.checkpoint.state if history.checkpoint else "memory",
            "recovered": len(history.resolved), "by_fault": recurring, "repairs": outcomes}
