"""Explain concurrent failures without merging their recovery criteria."""

from .diagnosis import diagnose, timeline
from .runbooks import GUIDES


def correlate(snapshot, faults):
    """Return a disjoint set of investigations for currently failing checks."""
    if len(faults) < 2:
        return []
    remaining = set(faults)
    times = snapshot.log_times
    groups = []

    def add(lead, related, level, reason, events):
        groups.append({
            "lead": lead, "related": related, "level": level, "reason": reason,
            "timeline": timeline({k: times[k] for k in events if k in times}),
            "first_check": GUIDES[lead].checks[0],
        })
        remaining.difference_update([lead, *related])

    def recent(key, cleared_by, bound, window=60):
        event = times.get(key, 0)
        return event > times.get(cleared_by, 0) and 0 <= bound - event <= window

    if {"authentication", "registration"} <= remaining:
        bound = min(snapshot.stamps["rejects_5m"], snapshot.stamps["registered"])
        if recent("auth_reject", "registered", bound, 300):
            add("authentication", ["registration"], "likely",
                "The UE received an authentication rejection and AMF rejects increased while registrations "
                "were below target. Check authentication first. The counters cannot identify individual UEs.",
                ["auth_reject", "registered"])

    if {"association", "session"} <= remaining:
        for gauge, prefix in (("smf_peers", "pfcp"), ("upf_peers", "upf_pfcp")):
            if snapshot.values[gauge] != 0:
                continue
            loss = prefix + "_down"
            bound = min(snapshot.stamps[gauge], snapshot.stamps["sessions"])
            if (recent(loss, prefix + "_up", bound) and recent("pdu_reject", "pdu_active", bound)
                    and times[loss] < times["pdu_reject"]):
                add("association", ["session"], "likely",
                    "PFCP peer loss preceded a rejected PDU session request while the UE was registered. "
                    "Investigate N4 first, then confirm the rejection cause at the SMF.",
                    [loss, "pdu_reject"])
                break

    # Simultaneous onset alone is insufficient. Keep independent faults visible.
    for name in sorted(remaining):
        finding = diagnose(name, snapshot)
        if finding and finding["level"] != "inconclusive":
            add(name, [], finding["level"], finding["explanation"], [])
            groups[-1]["timeline"] = finding["timeline"]
        else:
            add(name, [], "inconclusive",
                "No event sequence links this failure to another active check. Investigate it separately.", [])
    return groups
