"""Read-only configuration collector for the three fixed local Compose projects."""

import argparse
import ipaddress
import json
import os
import re
import subprocess
import time

from . import configuration as config
from .configuration import items, require
from .memory import DEFAULT_DIR
from .validation import save


# Keep identifiers and credentials inside the test containers. The two indices
# correspond to the synthetic accounts in cloud-lab/seed.js. Only a boolean
# identity check and the settings used in comparisons leave the UE container.
BOOT = r"""
set -eu
cd /tmp
tr '\000 ' '\n' < /proc/1/cmdline | grep -E '^(LAB_TRIAL|CHALLENGE|ASSURE)='
printf '\n@@gnb\n'
awk '/^(mcc|mnc|tac|slices):/ || /^ +(- +)?(sst|sd):/' gnb.yaml
for nf in amf nssf smf upf; do
    printf '\n@@%s\n' "$nf"
    cpio -i --to-stdout "*etc/open5gs/$nf.yaml" < /guest.cpio 2>/dev/null
done
for ue in ue fresh; do
    if [ "$ue" = fresh ] && [ ! -f fresh.yaml ]; then continue; fi
    printf '\n@@%s\n' "$ue"
    awk -v slot="$ue" '
        /^supi:/ {
            sub(/^["\047]/, "", $2); sub(/["\047]$/, "", $2)
            print "matches: " ($2 == "imsi-99970000000000" (slot=="ue" ? "1" : "2") ? "yes" : "no")
        }
        /^(mcc|mnc|sessions|configured-nssai|default-nssai):/ ||
        /^ +(- +)?(type|apn|slice|sst|sd):/ { print }
    ' "$ue.yaml"
done
"""

# Never retrieve the security document, the subscriber identifier or an object ID.
SUBSCRIPTIONS = """
const fields = {_id:0, subscriber_status:1, "slice.sst":1, "slice.sd":1,
                "slice.session.name":1, "slice.session.type":1};
print(JSON.stringify(["999700000000001", "999700000000002"].slice(0, COUNT)
    .map(imsi => db.subscribers.find({imsi}, fields).limit(2).toArray())));
"""


def docker(*args):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("DOCKER_", "COMPOSE_"))}
    result = subprocess.run(["docker", "--host=unix:///var/run/docker.sock", *args], env=env,
                            stdin=subprocess.DEVNULL, capture_output=True, timeout=10, check=True)
    require(0 < len(result.stdout) <= 65536)
    return result.stdout.decode()


def load_yaml(raw):
    import yaml

    # BaseLoader preserves leading zeroes in MCC/MNC and never constructs objects.
    class Unique(yaml.BaseLoader):
        def construct_mapping(self, node, deep=False):
            value = super().construct_mapping(node, deep)
            require(len(value) == len(node.value))
            return value

    try:
        require(len(raw) < 16384)
        require(not any(isinstance(event, yaml.events.AliasEvent) or getattr(event, "anchor", None)
                        for event in yaml.parse(raw, Loader=Unique)))
        result = yaml.load(raw, Loader=Unique)
        require(isinstance(result, dict))
        return result
    except yaml.YAMLError:
        raise ValueError("Invalid configuration") from None


def decimal(value):
    require(type(value) in (str, int) and re.fullmatch(r"[0-9]{1,8}", str(value)))
    return int(value)


def plmn(fields):
    return config.plmn(fields["mcc"] + "-" + fields["mnc"])


def snssai(fields, *, ran=False):
    sst = str(decimal(fields["sst"]))
    if "sd" not in fields:
        return config.slice_id(sst)
    sd = fields["sd"]
    # UERANSIM uses an integer. Open5GS configuration and MongoDB use hex strings.
    if ran or type(sd) is int:
        value = int(sd, 16) if isinstance(sd, str) and re.fullmatch("0x[0-9a-fA-F]{1,6}", sd) else decimal(sd)
    else:
        require(re.fullmatch("[0-9a-fA-F]{1,6}", sd))
        value = int(sd, 16)
    return config.slice_id(f"{sst}-{value:06X}")


def dnns(nf):
    return [config.network(pool["dnn"].lower()) for pool in items(nf["session"])
            if ipaddress.ip_network(pool["subnet"], strict=False).version == 4]


def profile(ue, records):
    require(ue["matches"] in ("yes", "no") and len(items(ue["sessions"])) == 1)
    session = ue["sessions"][0]
    require(session["type"] == "IPv4" and len(items(records, 0)) <= 1)
    status = "missing"
    allowed = []
    if records:
        subscriber = records[0]
        status = "active" if decimal(subscriber["subscriber_status"]) == 0 else "barred"
        for sl in items(subscriber["slice"]):
            for entry in items(sl["session"]):
                if decimal(entry["type"]) in (1, 3):
                    allowed.append([snssai(sl), config.network(entry["name"].lower())])
    return dict(identity=ue["matches"] == "yes", status=status, plmn=plmn(ue),
                slice=snssai(session["slice"], ran=True), dnn=config.network(session["apn"].lower()),
                configured=[snssai(v, ran=True) for v in items(ue["configured-nssai"])],
                default=[snssai(v, ran=True) for v in items(ue["default-nssai"])], allowed=allowed)


def project(files, subscribers):
    gnb, amf = files["gnb"], files["amf"]["amf"]
    nsi = files["nssf"]["nssf"]["sbi"]["client"]["nsi"]
    names = ["ue", "fresh"] if "fresh" in files else ["ue"]
    require(len(items(subscribers)) == len(names))
    return dict(
        gnb=dict(plmn=plmn(gnb), tac=decimal(gnb["tac"]),
                 slices=[snssai(v, ran=True) for v in items(gnb["slices"])]),
        guami=[plmn(v["plmn_id"]) for v in items(amf["guami"])],
        tai=[[plmn(v["plmn_id"]), decimal(v["tac"])] for v in items(amf["tai"])],
        support=[[plmn(v["plmn_id"]), snssai(sn)] for v in items(amf["plmn_support"])
                 for sn in items(v["s_nssai"])],
        nssf=[snssai(v["s_nssai"]) for v in items(nsi)],
        smf=dnns(files["smf"]["smf"]), upf=dnns(files["upf"]["upf"]),
        profiles=[profile(files[name], records) for name, records in zip(names, subscribers)],
    )


def boot_files(raw, scope, ticket, assure):
    header, *chunks = raw.split("\n@@")
    lines = header.strip().splitlines()
    meta = dict(line.split("=", 1) for line in lines)
    require(len(meta) == len(lines) and set(meta) in ({"LAB_TRIAL","CHALLENGE"}, {"LAB_TRIAL","CHALLENGE","ASSURE"}))
    require(meta["CHALLENGE"] == ("0" if scope == "lab" else scope))
    identity = int(meta["LAB_TRIAL"])
    require(0 <= identity < 2**48 and (scope == "lab" or identity > 0) and (ticket is None or ticket == identity))
    require(meta.get("ASSURE","0") in ("0","1"))
    names = {"gnb", "amf", "nssf", "smf", "upf", "ue"}
    if meta.get("ASSURE") == "1":
        require(scope != "lab")
        names.add("fresh")
    require(not assure or "fresh" in names)
    sections = dict(chunk.split("\n", 1) for chunk in chunks)
    require(len(chunks) == len(names) and set(sections) == names)
    return {name: load_yaml(content) for name, content in sections.items()}


def collect(scope, ticket=None, assure=False):
    require(scope in config.SCOPES)
    prefix = "corescope-lab" if scope == "lab" else "corescope-trial-" + scope
    core, mongo = prefix+"-core-1", prefix+"-mongo-1"

    def generation():
        fmt = '{{.Id}} {{.State.StartedAt}} {{.State.Running}} {{index .Config.Labels "com.docker.compose.project"}}'
        lines = docker("inspect", "--type=container", "--format", fmt, core, mongo).splitlines()
        require(len(lines) == 2 and all(line.endswith(" true "+prefix) for line in lines))
        return lines

    error = "docker"
    try:
        before = generation()
        error = "guest"
        raw = docker("exec", "--user", "65534:65534", core, "sh", "-c", BOOT)
        files = boot_files(raw, scope, ticket, assure)
        error = "database"
        query = SUBSCRIPTIONS.replace("COUNT", "2" if "fresh" in files else "1")
        records = json.loads(docker("exec", "--user", "mongodb", "--env", "HOME=/tmp",
                                   "--env", "MONGOSH_DISABLE_TELEMETRY=1", mongo, "mongosh", "--quiet", "--norc",
                                   "mongodb://127.0.0.1:27017/open5gs", "--eval", query))
        error = "guest"
        require(before == generation())
        error = "format"
        data = project(files, records)
        config.validate(data, scope)
        require(len(json.dumps(data)) < config.LIMIT-256)
        return dict(model=data)
    except ImportError:
        return dict(error="yaml")
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        # Never echo subprocess output, YAML exceptions or raw records.
        return dict(error=error)


def scan(scope, directory=DEFAULT_DIR, *, ticket=None, assure=False):
    evidence = collect(scope, ticket, assure)
    at = int(time.time())
    record = dict(scope=scope, at=at, **evidence)
    save(directory / f"config-{scope}.json", record)
    if "error" in record:
        return config.unavailable(scope, record["error"], at)
    return config.report(record["model"], scope, at)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--scope", choices=config.SCOPES, default="lab")
    args = parser.parse_args()
    try:
        result = scan(args.scope)
    except OSError:
        result = config.unavailable(args.scope, "record", None)
    print(json.dumps(result, indent=2))
    return 0 if result["state"] == "ready" else 1


if __name__ == "__main__":
    raise SystemExit(main())
