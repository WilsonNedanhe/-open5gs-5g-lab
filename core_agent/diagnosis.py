"""Correlate metric faults with bounded, classified log evidence."""

# A key has only one timestamp, for its most recent occurrence in this boot.
# Source and display text are local constants, never strings from logs.
EVENTS = {
    "ng_setup": ("gNB", "NG Setup succeeded"),
    "ng_failed": ("gNB", "NG Setup failed"),
    "pfcp_up": ("SMF", "PFCP association established with the UPF"),
    "pfcp_down": ("SMF", "PFCP association or heartbeat lost"),
    "upf_pfcp_up": ("UPF", "PFCP association established with the SMF"),
    "upf_pfcp_down": ("UPF", "PFCP association or heartbeat lost"),
    "n4_isolated": ("N4 lab", "Drill isolated the private PFCP path"),
    "n4_restored": ("N4 lab", "Private PFCP path restored"),
    "registered": ("AMF", "Registration completed"),
    "auth_reject": ("UE", "Authentication rejected"),
    "reg_reject": ("UE", "Registration rejected"),
    "upf_session": ("UPF", "User-plane session added"),
    "pdu_active": ("UE", "PDU session established"),
    "test_start": ("Lab", "New PDU session check started"),
    "pdu_retry": ("UE", "UE retried PDU establishment after timer T3580 expired"),
    "second_pdu": ("UE", "UE accepted a second PDU session"),
    "second_upf": ("UPF", "UPF session count reached two"),
    "test_tunnel": ("Lab", "The second tunnel has an address"),
    "test_echo": ("Lab", "Two echo replies through the new tunnel"),
    "test_complete": ("Lab", "Second session released and original tunnel echo confirmed"),
    "test_failed": ("Lab", "New PDU session check failed"),
    "pdu_reject": ("UE", "PDU session establishment rejected"),
    "echo_disabled": ("N6 host", "Lab drill disabled ICMP replies"),
    "probe_lost": ("Probe", "UE echo failed"),
    "echo_enabled": ("N6 host", "Lab drill restored ICMP replies"),
    "probe_ok": ("Probe", "UE echo succeeded"),
}

ACCESS = ("ng_setup", "ng_failed", "auth_reject", "reg_reject", "registered")
SESSION = ("registered", "pfcp_up", "pfcp_down", "upf_session", "pdu_active", "pdu_reject")
DATA = SESSION + ("echo_disabled", "probe_lost", "echo_enabled", "probe_ok")
SCOPES = {
    "association": ("smf_peers", ("pfcp_up", "pfcp_down", "upf_pfcp_up", "upf_pfcp_down",
                                  "n4_isolated", "n4_restored", "pdu_active", "probe_ok")),
    "registration": ("registered", ACCESS),
    "authentication": ("rejects_5m", ACCESS),
    "session": ("sessions", SESSION),
    "traffic": ("n3_in_pps", DATA),
    "reachability": ("n6_success", DATA),
}


def timeline(times):
    return [
        {"time": times[key], "source": EVENTS[key][0], "message": EVENTS[key][1]}
        for key in sorted((k for k in EVENTS if k in times), key=times.get)
    ]


def diagnose(name, snapshot):
    """Freeze the relevant evidence at detection. No log can change fault state."""
    if name not in SCOPES:
        return None
    signal, scope = SCOPES[name]
    if name == "association" and snapshot.values.get("upf_peers") == 0:
        signal = "upf_peers"
    observed = snapshot.stamps[signal]
    times = {key: t for key, t in snapshot.log_times.items()
             if key in scope and t > 0 and 0 <= observed - t <= 300}
    if not times:
        return None

    def recent(event, cleared_by, seconds=60):
        return (event in times and observed - times[event] <= seconds
                and times[event] > times.get(cleared_by, -1))

    def finding(level, title, explanation):
        return {"level": level, "title": title, "explanation": explanation,
                "observed": observed, "timeline": timeline(times)}

    if name == "association":
        for gauge, prefix in (("smf_peers", "pfcp"), ("upf_peers", "upf_pfcp")):
            lost = prefix + "_down"
            if (snapshot.values.get(gauge) == 0 and recent(lost, prefix + "_up", 105)
                    and recent("n4_isolated", "n4_restored", 105)
                    and times[lost] > times["n4_isolated"]):
                return finding("observed", "Lab isolated the N4 path",
                               "The exercise isolated the PFCP endpoints before peer loss. "
                               "Check the UE echo separately to assess user traffic.")
        if recent("pfcp_down", "pfcp_up") or recent("upf_pfcp_down", "upf_pfcp_up"):
            return finding("corroborated", "PFCP peer loss",
                           "The peer gauges and PFCP logs indicate association loss. The cause remains unconfirmed.")
    window = 105 if snapshot.trial and snapshot.trial.scope == "n6" else 25
    if (name == "reachability" and recent("echo_disabled", "echo_enabled", window)
            and recent("probe_lost", "probe_ok", window)
            and times["probe_lost"] > times["echo_disabled"]):
        return finding("observed", "N6 host suppressed echo replies",
                       "The lab host recorded ICMP suppression before the failed UE probe. "
                       "This explains the missing echo reply. Other data services were not tested.")
    if name in ("registration", "authentication"):
        if recent("auth_reject", "registered", 300) and snapshot.values.get("rejects_5m", 0) > 0:
            return finding("corroborated", "Authentication rejection",
                           "The UE received a rejection and the AMF reject counter increased. "
                           "The underlying provisioning or authentication cause remains unverified.")
        if name == "registration" and recent("reg_reject", "registered"):
            return finding("likely", "Registration rejected by the core",
                           "The UE received a registration reject. Check the NAS cause in the AMF log.")
        if name == "registration" and recent("ng_failed", "ng_setup"):
            return finding("likely", "N2 setup failure",
                           "The gNB reported failed NG Setup. Check PLMN and TAC alignment with the AMF.")
    if name == "session" and recent("pdu_reject", "pdu_active"):
        return finding("likely", "PDU session request rejected",
                       "The UE reported a rejected session request. Check the DNN, slice and subscriber profile.")
    if name in ("session", "traffic", "reachability") and recent("pfcp_down", "pfcp_up"):
        return finding("likely", "N4 association disrupted",
                       "The SMF reported a PFCP problem with the UPF. Verify the N4 path and association state.")
    return finding("inconclusive", "Cause unresolved",
                   "The available events provide context but do not establish why this check failed.")
