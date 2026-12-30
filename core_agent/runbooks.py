"""Offline summaries of official Open5GS guides, with lab-specific evidence tests."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Guide:
    title: str
    meaning: str
    checks: tuple[str, ...]
    recovery: str
    sources: tuple[str, ...]


DOCS = "https://open5gs.org/open5gs/docs/"
TROUBLE = DOCS + "troubleshoot/01-simple-issues/"
QUICKSTART = DOCS + "guide/01-quickstart/"
METRICS = DOCS + "tutorial/04-metrics-prometheus/"
FUNCTIONS = ("amf", "smf", "upf", "pcf")


def scrape_guide(nf: str) -> Guide:
    return Guide(
        f"{nf.upper()} metrics scrape failed",
        "Prometheus could not scrape this target. The service itself may still be running.",
        (
            f"Check the {nf.upper()} metrics listener, its /metrics path and the Prometheus target address.",
            f"Check the open5gs-{nf}d process and {nf}.log for startup or configuration errors.",
        ),
        "A successful scrape confirms metrics access only. Check service behavior separately.",
        (METRICS, TROUBLE),
    )


GUIDES = {
    **{nf: scrape_guide(nf) for nf in FUNCTIONS},
    "association": Guide(
        "N4 association lost",
        "The SMF or UPF reports zero active PFCP peers. New session control may fail even if existing user traffic still passes.",
        (
            "Compare the SMF and UPF PFCP association and heartbeat logs, then check the configured N4 addresses and UDP port 8805.",
            "Check for a recent peer restart. Verify the active PDU session and UE data path separately.",
        ),
        "Both SMF and UPF report an active PFCP peer on two fresh scrapes. In this lab each has one configured peer.",
        (TROUBLE, METRICS),
    ),
    "registration": Guide(
        "Too few registered UEs",
        "The AMF reports fewer registered UEs than the lab expects. This can also happen if the simulator is idle.",
        (
            "Confirm UERANSIM is running and the gNB has a successful NGAP connection to the AMF over SCTP.",
            "Compare the gNB and AMF PLMN and TAC if NG Setup is rejected.",
            "Check the AMF and UDM logs for authentication failures and confirm test subscriber provisioning.",
        ),
        "The AMF registered count reaches the configured minimum. Confirm the affected UE can register separately.",
        (TROUBLE, QUICKSTART),
    ),
    "authentication": Guide(
        "Recent authentication rejects",
        "The AMF counted authentication rejects. Aggregate counters cannot identify a particular UE or the cause.",
        (
            "Check AMF and UDM logs to establish which side rejected authentication.",
            "Confirm the test subscriber is provisioned and the USIM profile matches the network profile locally.",
        ),
        "A full five-minute window has no rejects, a successful initial registration and at least one registered UE.",
        (TROUBLE, QUICKSTART),
    ),
    "session": Guide(
        "No active PDU sessions",
        "At least one UE is registered but the SMF reports no active sessions during the expected data test.",
        (
            "Check that the UE requested a PDU session and UERANSIM reports successful establishment.",
            "Compare the requested DNN with the subscriber profile and inspect smf.log for a rejection.",
        ),
        "The AMF reports registered UEs and the SMF reports active sessions. Confirm the test UE has a tunnel interface.",
        (TROUBLE, QUICKSTART),
    ),
    "traffic": Guide(
        "Missing N3 traffic during a data test",
        "The SMF has active sessions but N3 counters show no packets in at least one direction.",
        (
            "Confirm the test is sending traffic through the UE tunnel and check the gNB and UPF GTP-U addresses.",
            "For missing replies, inspect forwarding, NAT and firewall rules on the UPF host.",
            "If the simulator shares the UPF host, check network namespace isolation and the return route.",
        ),
        "Both N3 packet rates are positive with an active session. Verify end-to-end reachability separately from the UE tunnel.",
        (TROUBLE, QUICKSTART + "#UEInternet"),
    ),
    "reachability": Guide(
        "UE to N6 echo test failed",
        "The simulated UE received no ICMP reply through its tunnel. A PDU session alone cannot establish reachability.",
        (
            "Confirm the UE has a PDU session and uesimtun0 is up, then inspect both N3 link directions.",
            "Check whether the private N6 host answers ICMP, then verify UPF forwarding and the return route to the UE subnet.",
        ),
        "Two new UE tunnel echo tests reach the private N6 host. This verifies the lab path only.",
        (TROUBLE, QUICKSTART + "#UEInternet"),
    ),
}


# Keep the policy gauge advisory separate from the PCF scrape incident.
GUIDANCE = dict(GUIDES, policy_session=Guide(
    "Policy session count dropped to zero",
    "A PDU session is active while the PCF reports no policy sessions. Check whether this is expected.",
    ("Confirm that the PCF scrape is fresh and the SMF still reports active PDU sessions.",
     "Compare SM policy association requests, responses and releases in pcf.log and smf.log.",
     "Check service discovery and the configured SBI endpoints if requests time out."),
    "Confirm two fresh positive policy counts with a PDU session still active. "
    "Verify a new policy association separately before claiming full service recovery.",
    (METRICS, TROUBLE),
))
