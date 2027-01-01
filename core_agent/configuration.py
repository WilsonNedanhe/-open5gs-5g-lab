"""Pure checks for the single-PLMN, IPv4, non-roaming Open5GS cloud lab.

The snapshot contains network settings only. Revalidate it and derive every
message locally before publishing it. Stored verdicts never authorize a repair.
"""

import json
import re

from .runbooks import QUICKSTART, TROUBLE

SCOPES = ("lab", "n4", "n6")
MAX_AGE = 300
LIMIT = 32768
ERRORS = {
    "docker": "Check the local Docker socket and the selected lab containers.",
    "guest": "Check the guest boot, trial identity and generated UERANSIM files.",
    "database": "Check local MongoDB readiness and the test subscriber seed.",
    "yaml": "Install the configuration reader dependency from cloud-lab/requirements.txt.",
    "format": "Check the lab YAML and subscriber schema. Expected one IPv4 session per UE and explicit DNNs.",
    "record": "The saved comparison could not be validated. Collect a new snapshot.",
}
CHECKS = {
    "subscriber": ("Subscriber profile", "UE · UDR", "Confirm the test subscriber is active and a fresh registration succeeds."),
    "plmn": ("PLMN", "UE · gNB · AMF", "Confirm NG setup and initial registration on the intended PLMN."),
    "tac": ("Tracking area", "gNB · AMF", "Confirm NG setup and registration on the intended tracking area."),
    "slice": ("Network slice", "UE · gNB · AMF · NSSF · UDR", "Confirm the requested S-NSSAI is allowed and a new PDU session succeeds."),
    "dnn": ("Data network", "UE · UDR · SMF · UPF", "Confirm a fresh PDU session, a distinct tunnel and two private HTTP replies."),
}


def require(value):
    if not value:
        raise ValueError("Unsupported lab configuration")


def number(value, low, high):
    require(type(value) is int and low <= value <= high)
    return value


def plmn(value):
    require(isinstance(value, str) and re.fullmatch(r"[0-9]{3}-[0-9]{2,3}", value))
    return value


def slice_id(value):
    require(isinstance(value, str) and re.fullmatch(r"[1-9][0-9]{0,2}(?:-[0-9A-F]{6})?", value))
    require(int(value.split("-")[0]) <= 255 and not value.endswith("-FFFFFF"))
    return value


def network(value):
    require(isinstance(value, str) and 1 <= len(value) <= 100 and not re.search(r"[0-9]{8}", value))
    require(all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) for label in value.split(".")))
    return value


def items(values, minimum=1):
    require(isinstance(values, list) and minimum <= len(values) <= 32)
    return values


def validate(model, scope):
    require(scope in SCOPES and set(model) == {"gnb", "guami", "tai", "support", "nssf", "smf", "upf", "profiles"})
    gnb = model["gnb"]
    require(set(gnb) == {"plmn", "tac", "slices"})
    plmn(gnb["plmn"])
    number(gnb["tac"], 1, 0xfffffe)
    for value in items(model["guami"]):
        plmn(value)
    for value, area in items(model["tai"]):
        plmn(value)
        number(area, 1, 0xfffffe)
    for value, sn in items(model["support"]):
        plmn(value)
        slice_id(sn)
    for values in (gnb["slices"], model["nssf"]):
        for sn in items(values):
            slice_id(sn)
    for value in items(model["smf"]) + items(model["upf"]):
        network(value)
    profiles = items(model["profiles"])
    require(len(profiles) == 1 or len(profiles) == 2 and scope != "lab")
    for ue in profiles:
        require(set(ue) == {"identity", "status", "plmn", "slice", "configured", "default", "dnn", "allowed"})
        require(type(ue["identity"]) is bool and ue["status"] in ("active", "barred", "missing"))
        plmn(ue["plmn"])
        network(ue["dnn"])
        slice_id(ue["slice"])
        for sn in items(ue["configured"]) + items(ue["default"]):
            slice_id(sn)
        for sn, name in items(ue["allowed"], 0):
            slice_id(sn)
            network(name)
        require(ue["status"] != "missing" or not ue["allowed"])


def show(values):
    return ", ".join(map(str, sorted(set(values)))) or "None"


def compare(model, ue, index):
    rows = []

    def add(key, actual, expected, issue="", unknown=False):
        label, path, verify = CHECKS[key]
        state = "unknown" if unknown else "mismatch" if issue else "match"
        rows.append(dict(id=key, label=label, path=path, actual=actual, expected=expected,
                         state=state, correction=issue, verify=verify))

    gnb = model["gnb"]
    profile = "Fresh UE" if index else "Original UE"
    status = ue["status"]
    issue = []
    if not ue["identity"]:
        issue.append("Regenerate the UE profile from the matching lab seed.")
    if status != "active":
        issue.append("Check the test subscription in MongoDB and confirm that service is authorized.")
    add("subscriber", ("Matched" if ue["identity"] else "Different") + " identity · " + status,
        "Matched identity · active", " ".join(issue))

    supported = {p for p, _ in model["support"]} & set(model["guami"]) & {p for p, _ in model["tai"]}
    cell = gnb["plmn"]
    issue = ""
    if not supported:
        issue = "Align amf.guami, amf.tai and amf.plmn_support on the intended PLMN."
    elif cell not in supported or ue["plmn"] != cell:
        targets = [cell] if cell in supported else supported
        issue = f"Align the UE and gNB mcc and mnc with the AMF PLMN ({show(targets)}). Preserve the MNC digit count."
    add("plmn", f'UE {ue["plmn"]} · gNB {cell}', "AMF " + show(supported), issue)

    areas = [area for p, area in model["tai"] if p == cell]
    issue = "" if gnb["tac"] in areas else (
        f'Set gNB tac to a served value ({show(areas)}) for PLMN {cell}, or correct amf.tai.' if areas
        else "Resolve the gNB and AMF PLMN mismatch before comparing the tracking area.")
    add("tac", f'gNB {gnb["tac"]}', "AMF " + show(areas), issue, not areas)

    requested = ue["slice"]
    subscribed = {sn for sn, _ in ue["allowed"]}
    sources = {"UE configured NSSAI": ue["configured"], "UE default NSSAI": ue["default"],
               "gNB": gnb["slices"], "AMF": [sn for p, sn in model["support"] if p == cell],
               "NSSF": model["nssf"], "subscription": subscribed}
    missing = [name for name, values in sources.items() if requested not in values]
    common = set.intersection(*(set(v) for v in sources.values()))
    issue = ""
    if missing:
        issue = f'S-NSSAI {requested} is absent from {", ".join(missing)}. '
        issue += (f"Use a common slice ({show(common)}) in the UE session." if common else
                  "Compare SST and SD across the advertised and subscribed slices.")
    add("slice", f"UE {requested}", "Common " + show(common), issue, status == "missing" or not sources["AMF"])

    dnn = ue["dnn"]
    allowed = {name for sn, name in ue["allowed"] if sn == requested}
    served = allowed & set(model["smf"]) & set(model["upf"])
    if requested not in subscribed:
        add("dnn", dnn, "No matching subscription slice",
            "Resolve the subscription and requested slice before selecting a DNN.", True)
    else:
        missing = [name for name, values in (("subscription", allowed), ("SMF", model["smf"]),
                                             ("UPF", model["upf"])) if dnn not in values]
        issue = ""
        if missing:
            issue = f'DNN {dnn} is absent from {", ".join(missing)} for this request. '
            issue += (f"Use {show(served)} in the UE session apn for S-NSSAI {requested}." if served else
                      "Check the subscribed session name and the SMF and UPF IPv4 session DNNs.")
        add("dnn", "UE " + dnn, "Common " + show(served), issue)

    return dict(profile=profile, checks=rows)


def report(model, scope, at):
    validate(model, scope)
    profiles = [compare(model, ue, i) for i, ue in enumerate(model["profiles"])]
    rows = [row for profile in profiles for row in profile["checks"]]
    matches = sum(row["state"] == "match" for row in rows)
    return dict(scope=scope, at=at, profiles=profiles, matched=matches, total=len(rows),
                state="ready" if matches == len(rows) else "blocked", sources=[TROUBLE, QUICKSTART])


def unavailable(scope, error, at):
    return dict(scope=scope, state="unavailable", at=at, error=error, advice=ERRORS[error])


def read(directory, now):
    return read_with_model(directory, now)[0]


def read_with_model(directory, now):
    """Return the validated main-lab input from the same read as its public report."""
    result = {}
    lab = None
    for scope in SCOPES:
        try:
            with (directory / f"config-{scope}.json").open("rb") as stream:
                raw = stream.read(LIMIT+1)
            require(len(raw) <= LIMIT)
            record = json.loads(raw)
            require(record["scope"] == scope and type(record["at"]) is int and 0 < record["at"] <= now)
            at = record["at"]
            if now-at > MAX_AGE:
                result[scope] = dict(scope=scope, state="stale", at=at)
            elif set(record) == {"scope", "at", "error"}:
                result[scope] = unavailable(scope, record["error"], at)
            else:
                require(set(record) == {"scope", "at", "model"})
                result[scope] = report(record["model"], scope, at)
                if scope == "lab":
                    lab = record["model"]
        except FileNotFoundError:
            continue
        except (ValueError, TypeError, KeyError, OSError, RecursionError, AttributeError):
            result[scope] = unavailable(scope, "record", None)
    return result, lab


def example_model():
    base = dict(gnb=dict(plmn="999-70", tac=1, slices=["1"]),
                guami=["999-70"], tai=[["999-70", 1]], support=[["999-70", "1"]],
                nssf=["1"], smf=["internet"], upf=["internet"])
    ue = dict(identity=True, status="active", plmn="999-70", slice="1", configured=["1"],
              default=["1"], dnn="internet", allowed=[["1","internet"]])
    return dict(base, profiles=[ue])


def examples():
    """Synthetic settings use the same comparisons without reading a lab or saving results."""
    base = example_model()
    ue = base["profiles"][0]
    cases = {
        "dnn": dict(base, profiles=[dict(ue, dnn="labtest")]),
        "slice": dict(base, profiles=[dict(ue, slice="1-000123")]),
        "plmn": dict(base, profiles=[dict(ue, plmn="999-070")]),
        "tac": dict(base, profiles=[ue], gnb=dict(base["gnb"], tac=22)),
        "subscriber": dict(base, profiles=[dict(ue, status="barred")]),
    }
    return {key: dict(report(model, "lab", None), scope="example") for key, model in cases.items()}
