# Open5GS 5G Lab

## About

This project is a hands-on private 5G lab for learning how a standalone 5G
network is assembled, tested, and observed. It combines an Open5GS core with
UERANSIM simulated radio devices and a Prometheus/Grafana monitoring stack, so
you can follow subscriber registration, PDU sessions, QoS flows, traffic, and
core health in one place.

It is intended for students, network engineers, and researchers who want a
repeatable environment for experimenting with 5G core operations without
dedicated radio hardware. The deployment is local and test-focused; use
authorized spectrum and test credentials if you connect real equipment.


## What is included

- Open5GS standalone 5G deployment definitions
- UERANSIM gNB and UE configuration
- Prometheus scraping for AMF, SMF, UPF, and the UE inventory exporter
- Grafana dashboard with core health, registration, PDU sessions, QoS flows, traffic, resource usage, filters, and subscriber inventory
- Grafana alert rules for core health and registered UE availability
- Mailpit for local alert delivery testing
- A subscriber inventory exporter that never exposes authentication keys
- A read-only 5G monitor with Open5GS troubleshooting references and recovery checks
- [Configuration checks](core_agent/README.md#configuration-checks) for the test subscriber, PLMN, tracking area, slice and DNN
- [Repair plans](core_agent/README.md#repair-plans) with impact estimates, isolated Open5GS verification and rollback guidance
- A separate [automatic repair controller](cloud-lab/REPAIR.md#preapprove-one-automatic-repair) for preapproved N4 or N6 lab exercises
- An [isolated cloud lab](cloud-lab/README.md) with live Open5GS telemetry and a UE-to-N6 test

## Start the cloud lab

On an x86-64 Linux Docker host with AVX, Compose and Python 3.10+, run

```bash
./cloud-lab/up.sh
python3 -m core_agent.dashboard --cloud-lab --interval 5
```

Open [CoreScope](http://127.0.0.1:3100) to see the live session, N3 traffic,
SMF–UPF association on N4 and the private N6 echo result. Select **N4** to
compare both peer counts with the UE's connectivity. Choose **Event timeline** below the topology
to follow setup, registration and data delivery. Open an incident to see
[which events support its diagnosis](core_agent/README.md#event-correlation).
The startup check waits for two fresh passes.
The [cloud lab guide](cloud-lab/README.md) covers resources, an optional
recovery drill and shutdown. This deployment runs separately from the
original lab below.

Open **[Telecom copilot](http://127.0.0.1:3100/#copilot)** to ask about
the selected source. Try “Is the core healthy?” or open an incident and
select **Ask Copilot**. Follow up with “What evidence supports that?” and
“Was recovery verified?” Answers include timestamps, saved evidence and
Open5GS references. The [copilot guide](core_agent/README.md#telecom-copilot)
explains the optional local model and the read-only question API.

Open **Forecasts → Validation → [Configuration](http://127.0.0.1:3100/#configuration)**
to compare a UE with the serving network. Five simulated examples are
available offline. To inspect a running cloud lab, install the reader and
run a local comparison from the repository root.

```bash
python3 -m pip install -r cloud-lab/requirements.txt
python3 -m core_agent.configcheck
```

For recurring checks, add `--config-interval 120` to the dashboard command
above. A fresh comparison is required for controlled repairs and trials
even when scheduled checks are off.

Open **Forecasts → Validation → [Drift](http://127.0.0.1:3100/#drift)**
to compare the main lab with its verified settings. Try the **DNN** and
**Late scan** examples to see how timing affects an investigation.
Ask the copilot “What changed before the last session failure?” The
[drift guide](core_agent/README.md#configuration-drift) explains how
CoreScope checks proposed corrections and verifies a return to the reference.

Open **Forecasts → Validation → [Repair plans](http://127.0.0.1:3100/#remediation)**
or ask “Review the repair plan.” Try **Two faults** to see a joint tracking
area and DNN correction. Use `python3 -m core_agent.rehearsal --example dnn`
to inspect a proposal offline. The [operator guide](core_agent/README.md#repair-plans)
explains how to reproduce the mismatch and verify the correction on disposable
guests. CoreScope leaves main lab configuration and subscriptions unchanged.

For an operator-approved, reversible change in the disposable guest, see
the [controlled N4 and N6 repair exercises](cloud-lab/REPAIR.md). The standard
deployment stays read-only.

An operator can also [preapprove one automatic lab repair](cloud-lab/REPAIR.md#preapprove-one-automatic-repair).
The agent checks the diagnosis twice, applies one permitted action and
requests rollback if tentative verification fails. After the guest commits,
two new observations must confirm service. Open **Incidents → Automatic
repairs** to review progress or ask the copilot “Is automation armed?”

To see how CoreScope [investigates a fault](core_agent/README.md#root-cause-investigation),
choose **Demo lab → Simulate fault → Investigate a failed UE echo**.
Compare the possible causes, then choose **Review next observation**.
The agent uses a delayed host event to explain why the echo failed even
though both peers still had session state. Select **Review incident** to
step through the two independent recovery checks.

Choose **Demo lab → Simulate fault → Concurrent faults** to compare a
possible shared cause with separate failures. The agent checks event order
and tracks recovery for every incident. The [new-session exercise](cloud-lab/REPAIR.md#verify-a-new-session-after-n4-repair)
also tests whether the lab can establish another PDU session after N4 recovers.

Open **Incidents → Recovery history** to review recovery times and previous
N4 and N6 repair outcomes. CoreScope keeps live incidents across restarts and
requires two fresh observations to close a restored incident. Try **Demo lab →
Simulate fault → Declining traffic before a fault** to inspect an
[N3 early warning](core_agent/README.md#n3-early-warnings) before simulating
loss and recovery.

Open **[Forecasts](http://127.0.0.1:3100/#forecasts)** for the
[predictive maintenance view](core_agent/README.md#predictive-maintenance).
CoreScope uses an hour of cloud lab history to project file descriptor
pressure and falling N3 return traffic up to 15 minutes ahead. Try the
two isolated replays, or run `python3 -m core_agent.backtest --hours 6`
to evaluate how many earlier warnings reached their thresholds.
Forecasts provide preventive checks and cannot authorize a repair.

Open **Forecasts → [Fault risk](http://127.0.0.1:3100/#risk)** to review
[combined warnings](core_agent/README.md#multi-signal-fault-risk) from PFCP
heartbeat timeouts, failed registrations, PDU setup timing and process
load. The N4 and registration replays demonstrate how a warning can
precede a fault and how the agent verifies recovery.

Open **Forecasts → [Functions](http://127.0.0.1:3100/#functions)** for
[15-minute service forecasts](core_agent/README.md#function-forecasts)
for the AMF, SMF, UPF and PCF. Select a function to inspect the evidence
and Open5GS checks. Each model uses live telemetry and weights trained
on simulated data. Use **Replay a prediction** to see the original score
beside later observations. The forecasts are advisory.

Open **Forecasts → [Validation](http://127.0.0.1:3100/#validation)** to
see how many warnings preceded a monitored service fault within 15 minutes.
CoreScope compares [stricter thresholds](core_agent/README.md#prediction-validation)
in parallel while keeping the existing alerts and repair rules in place.
Try **Replay calibration** to see a proposed threshold withdrawn after a
missed fault. Run `python3 -m core_agent.validation --json` to inspect the
cloud dashboard's saved results.

Choose **Validation → [By function](http://127.0.0.1:3100/#outcomes)**
to compare AMF, SMF, UPF and PCF forecasts with subsequent measurements.
CoreScope tests a [history adjustment](core_agent/README.md#function-validation)
in shadow mode. Select **Replay N3 outage** to see an abrupt loss of return
traffic, a missed prediction and two recovery checks. Ask the copilot
“Review UPF outcomes” or inspect the saved results with
`python3 -m core_agent.function_validation --json`.

Use **Validation → [Recovery trials](http://127.0.0.1:3100/#trials)**
to review the forecast, diagnosis and recovery evidence for each isolated
N4 or N6 test. The [trial guide](cloud-lab/TRIALS.md) explains how to
prepare a second guest, authorize a single exercise and verify private
HTTP responses from the UE after repair.

For repeat testing, [authorize a local series](cloud-lab/TRIALS.md#repeat-recovery-trials)
on fresh guests. Review verified recoveries, uncertain outcomes, rollbacks
and timing by path with `python3 -m core_agent.resilience` or ask the
copilot “Review N4 recovery reliability”.

[Fresh UE assurance](cloud-lab/TRIALS.md#verify-service-for-a-fresh-ue)
also checks whether a second simulated device can authenticate, register,
establish a new PDU session and retrieve two HTTP responses after repair.
It then releases that device and rechecks the original UE.
If the check stops, CoreScope [localizes the failure](cloud-lab/TRIALS.md#locate-a-subscriber-failure)
and shows the last event, recommended Open5GS checks and recovery criteria.
Open **Recovery trials → Explore subscriber faults** to inspect seven
examples without starting a guest.

Open **Forecasts → [Simulation lab](http://127.0.0.1:3100/#simulations)**
to examine synthetic faults, compare predictions with monitor events and
review recovery evidence. Run `python3 -m core_agent.simulation --rounds 6`
on Linux or add `--simulation-interval 900` to the dashboard command for
ongoing training. The [simulation guide](core_agent/README.md#simulation-lab)
explains the validation checks and offline benchmark. Learning is isolated
from live monitoring and repair decisions.

## Architecture

```mermaid
flowchart LR
    UE[UERANSIM UEs] --> GNB[UERANSIM gNB]
    GNB --> AMF[Open5GS AMF]
    AMF --> SMF[Open5GS SMF]
    SMF --> UPF[Open5GS UPF]
    UPF --> DATA[(Data network)]
    AMF --> PROM[Prometheus]
    SMF --> PROM
    UPF --> PROM
    MONGO[(Open5GS MongoDB)] --> EXP[UE inventory exporter]
    EXP --> PROM
    PROM --> GRAF[Grafana]
    PROM --> AGENT[5G incident agent]
    GRAF --> MAIL[Mailpit]
```

## Try the 5G agent

Launch the **CoreScope** web dashboard with Python 3.10 or newer.

```bash
python3 -m core_agent.dashboard
```

Open [CoreScope](http://127.0.0.1:3100) and select **Simulate fault** to
investigate an incident. Use **Simulate recovery** and **Confirm next sample**
to see the two checks that verify recovery. The **Demo lab** menu also lets
you switch to live Prometheus data. See the [dashboard guide](core_agent/README.md#corescope-dashboard)
for connection settings and the scope of each view.

From the repository root, replay a simulated fault sequence with Python 3.10 or newer.
The demo works offline, including in a cloud workspace without a running 5G core.

```bash
python3 -m core_agent --demo
```

The agent explains each incident, links the relevant Open5GS documentation
and waits for two fresh observations before reporting recovery. With the lab's
Prometheus running, use `python3 -m core_agent --watch`. See the
[agent guide](core_agent/README.md) for optional local AI triage, data tests,
verification criteria and limits.

## Prerequisites

- Windows with WSL2 and Ubuntu 22.04
- Docker Desktop with WSL integration enabled
- Open5GS and MongoDB
- UERANSIM gNB and UE binaries
- `mongosh` available in WSL for the inventory exporter

## Start observability

From the repository directory:

```bash
cp .env.example .env
# Fill in the deployment values required by your local Open5GS setup.
docker compose -f observability-compose.yml up -d
```

The observability compose file starts:

| Service | Address |
|---|---|
| Grafana | http://127.0.0.1:3000 |
| Prometheus | http://127.0.0.1:9090 |
| Mailpit inbox | http://127.0.0.1:8025 |
| Mailpit SMTP | 127.0.0.1:1025 |

Start the Open5GS core with the deployment method used by your host, then start the gNB and UE processes with the matching PLMN, TAC, S-NSSAI, and DNN values.

A multi-UE test can use the lab's configured UERANSIM runner:

```bash
nr-gnb -c ~/ueransim-run/gnb.yaml
nr-ue -c ~/ueransim-run/ue.yaml -i 999700000000101 -n 20 -l
```

The exact gNB and UE paths may differ on another machine.

## Grafana dashboard

Open the [Open5GS Overview dashboard](http://127.0.0.1:3000/d/ad5hc8h/open5gs-overview). It refreshes every 10 seconds and includes:

- AMF, SMF, UPF, and PCF health
- Registered UEs and active PDU sessions
- Registration and PDU session success rates
- Authentication rejects
- UPF packet traffic and QoS flows
- AMF CPU and memory
- PLMN, S-NSSAI, and DNN filters
- Provisioned UE inventory

The dashboard uses the Prometheus datasource UID configured in
`grafana/datasources/prometheus_open5gs.yml`.

## Alerts and email testing

Alert rules are provisioned from `grafana/alerting/open5gs-alerts.yml`. Grafana sends test messages to Mailpit through the internal `mailpit:1025` SMTP endpoint.

To test delivery:

1. Open Grafana Alerting and create or edit an Email contact point.
2. Click **Test**.
3. Open http://127.0.0.1:8025 and confirm the message.

Mailpit is a local sink; it does not deliver messages to real email addresses.

## UE inventory exporter

The exporter reads subscriber metadata from Open5GS MongoDB and serves Prometheus metrics on 127.0.0.1:9100.

```bash
/home/wealsy23/5g-observability/ue-exporter/start-exporter.sh
```

For another checkout, run the equivalent `ue-exporter/start-exporter.sh` path. The startup script is idempotent, writes a PID file, and appends logs locally. The WSL user startup hook restores it when an interactive shell opens.

Exported metrics include:

- `open5gs_subscriber_total`
- `open5gs_subscriber_info{imsi,imei_sv,sst,dnn,subscriber_status}`

K, OPC, and other authentication secrets are never exported.

## Safe configuration

- Copy `.env.example` to `.env` and keep the populated file local.
- Private keys, environment files, backups, swap files, and subscriber exports are ignored by Git.
- Do not commit Open5GS subscriber credentials or private keys.
- Replace the local Mailpit sink with a real SMTP service only through environment-backed settings.

## Troubleshooting

If a Grafana health panel shows **DOWN**, verify the Prometheus queries directly:

```promql
up{job="open5gs-amf"}
up{job="open5gs-smf"}
up{job="open5gs-upf"}
```

Each healthy target should return `1`. Refresh the dashboard after Grafana restarts.

If the subscriber inventory is empty, check that MongoDB is reachable from the exporter, then run the exporter startup script and open:

```
http://127.0.0.1:9100/metrics
```

For provisioning changes, restart the observability stack:

```bash
docker compose -f observability-compose.yml up -d
```
