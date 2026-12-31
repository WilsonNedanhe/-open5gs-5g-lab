"""Explain a terminal fresh UE check from validated, non-identifying evidence."""

from dataclasses import asdict, dataclass

from .access import last_step
from .runbooks import METRICS, QUICKSTART, TROUBLE


@dataclass(frozen=True)
class Stage:
    title: str
    path: str
    advice: str
    verify: str


STAGES = {
    "setup": Stage(
        "UE startup", "UERANSIM · gNB",
        "Check the test UE process, isolated radio link and gNB connection to the AMF.",
        "Confirm a new initial registration request from the test UE."),
    "authentication": Stage(
        "Authentication", "AMF · AUSF · UDM",
        "Match the AMF, AUSF and UDM log times. Check the test subscription and USIM settings locally.",
        "Confirm a challenge, security mode command and successful registration with no new AMF rejects."),
    "registration": Stage(
        "Registration", "gNB · AMF",
        "Check the AMF registration result and NGAP connection. Compare the PLMN, TAC and allowed slice.",
        "Confirm initial registration success and one additional registration at the AMF."),
    "session": Stage(
        "PDU session", "AMF · SMF · UPF",
        "Compare the requested DNN and S-NSSAI with the subscription. Check SMF selection, the SMF log and N4 association.",
        "Confirm PDU establishment, one new SMF session and a second active UPF session."),
    "tunnel": Stage(
        "UE tunnel", "UERANSIM · N3",
        "Check the assigned UE address, uesimtun0 and the route to the private host in the fresh namespace.",
        "Verify a distinct address and a private host route through the new tunnel."),
    "http": Stage(
        "Application connectivity", "UE · UPF · N6",
        "Check both N3 directions, UPF forwarding, the N6 return route and the private HTTP listener on port 8089.",
        "Retrieve two distinct replies over the new tunnel while both sessions remain active."),
    "release": Stage(
        "Subscriber release", "UE · AMF · SMF",
        "Check the deregistration request, AMF context release and SMF session removal. Inspect the test tunnel.",
        "Confirm the test tunnel disappears and exactly one registration, session and policy remain."),
    "original": Stage(
        "Original service", "Original UE · N3 · N6",
        "Check the original UE address, PFCP peers, echo and HTTP response. Compare both N3 packet counters.",
        "Confirm original HTTP, a later echo and advancing packets in both directions."),
    "evidence": Stage(
        "Evidence gap", "Prometheus · trial controller",
        "Compare guest and controller timestamps, network function start times and target freshness before retrying.",
        "Require fresh, ordered observations from one guest without a counter reset or competing registration."),
}

# The specific guest observation takes priority over guesses from the last
# successful step. No individual network function is identified as the cause.
SIGNALS = {
    "setup": ("setup", "The guest could not prepare the isolated test UE."),
    "auth_reject": ("authentication", "The test UE received an Authentication Reject."),
    "registration_failed": ("registration", "The UE reported failed initial registration."),
    "session_reject": ("session", "The UE received a PDU Session Establishment Reject after registering."),
    "dnn_slice": ("session", "During PDU setup the AMF reported that the requested DNN was unsupported or outside the subscription for this slice."),
    "sm_forwarding": ("session", "The UE reported a session management forwarding failure after registering."),
    "tunnel": ("tunnel", "PDU setup succeeded but the guest could not verify a distinct tunnel and route."),
    "http": ("http", "The private HTTP check failed on the fresh UE tunnel."),
    "release": ("release", "The guest could not complete deregistration and tunnel removal."),
    "original": ("original", "The original address or HTTP check failed after the fresh tunnel closed."),
    "sequence": ("evidence", "The UE reported NAS events outside the expected order."),
    "reject_count": ("authentication", "The AMF reject counter rose. This aggregate signal cannot identify the affected UE."),
    "counters": ("evidence", "A network function restart, counter reset or competing activity invalidated the comparison."),
    "service": ("original", "The original service checks or their required readings were incomplete."),
    "dual": ("evidence", "Release began before two independent observations confirmed both UEs."),
    "inconsistent": ("evidence", "The guest identity, event order or timestamps were inconsistent."),
    "telemetry": ("evidence", "Fresh, consistent trial telemetry was unavailable."),
}
# An absent event only identifies the next missing checkpoint.
NEXT = {
    None: ("setup", "UE startup"),
    "started": ("setup", "an initial registration request"),
    "request": ("registration", "an authentication challenge after the registration request"),
    "challenge": ("authentication", "a security mode command after the challenge"),
    "security": ("registration", "registration acceptance after security mode"),
    "registered": ("session", "PDU establishment after successful registration"),
    "pdu": ("tunnel", "a distinct tunnel after PDU establishment"),
    "tunnel": ("http", "the first HTTP response on the new tunnel"),
    "first": ("http", "a second HTTP response on the new tunnel"),
    "second": ("release", "a deregistration request after both HTTP replies"),
    "release": ("release", "tunnel removal and original HTTP after deregistration"),
    "restored": ("evidence", "the final single-UE counts, echo and packet movement"),
}


def localize(code, last):
    if code in SIGNALS:
        stage, detail = SIGNALS[code]
        if code == "http":
            detail += " One of two replies passed." if last == "first" else " Neither reply was verified."
        if code == "dnn_slice":
            basis = "AMF warning"
        elif code == "reject_count":
            basis = "Aggregate counter"
        elif stage == "evidence" or code == "service":
            basis = "Inconclusive"
        else:
            basis = "Guest observation"
    else:
        stage, missing = NEXT[last]
        detail = f"No confirmation of {missing}. The cause is unknown."
        basis = "Missing evidence"
    sources = (METRICS, TROUBLE) if stage == "evidence" else (TROUBLE, QUICKSTART)
    if stage in ("tunnel", "http", "original"):
        sources = (TROUBLE, QUICKSTART + "#UEInternet")
    guidance = asdict(STAGES[stage])
    if code == "dnn_slice":
        guidance.update(path="AMF · UDM · SMF",
                        advice="Compare the UE’s requested DNN and S-NSSAI with the allowed subscription and SMF configuration. "
                               "Use a provisioned DNN on a supported slice for the next trial.")
    return dict(stage=stage, basis=basis, detail=detail, sources=sources, **guidance)


def diagnose(row):
    """Only closed, unverified access attempts can produce a finding."""
    data = row.get("access")
    if row["stage"] != "unverified" or not data or not data["requested"]:
        return None
    if row["reason"] not in ("access", "telemetry"):
        return None
    failure = data.get("failure", {})
    code = failure.get("code", row["reason"])
    last = last_step(data["events"])
    return dict(localize(code, last), code=code, at=failure.get("at", row["updated"]),
                last=last, last_at=data["events"].get(last))


def present(rows):
    """Add derived text only to the public view, never to a stored record."""
    return {scope: dict(row, diagnosis=finding) if (finding := diagnose(row)) else row
            for scope, row in rows.items()}


def examples():
    """Read-only teaching cases use the same rules, without simulated trials in history."""
    return [localize(code, last) for code, last in (
        ("auth_reject", "challenge"), ("registration_failed", "security"),
        ("dnn_slice", "registered"), ("tunnel", "pdu"), ("http", "first"),
        ("release", "release"), ("dual", "restored"))]
