# CoreScope cloud lab

Run a standalone 5G core, one simulated gNB and one simulated UE on a
Linux Docker host. The core runs real Open5GS processes. UERANSIM simulates
the radio. The UE tests a private data host inside the lab. This test covers
neither physical radio coverage nor public Internet access.

## Start and verify

Run from the repository root. Use x86-64 Linux with AVX for MongoDB, Python
3.10+, Docker with BuildKit, and Compose v2.20.2+ with support for health
check start intervals. This was tested with rootless Docker Engine 29.9.2,
Compose 2.40.3, 4 vCPUs and 16 GB RAM. Budget at least 15 GB of free disk
for the first build, especially with Docker's VFS storage driver. The first
build downloads images and Debian packages. Later builds reuse the cache.

```bash
./cloud-lab/up.sh
python3 -m core_agent.dashboard --cloud-lab --interval 5
```

Open [CoreScope](http://127.0.0.1:3100). The live dashboard is read-only.
Click **N4** to compare SMF and UPF peer counts, **UE → N6** to inspect
the test path, or **Incidents** to compare
opening and recovery evidence. The [local history](../core_agent/README.md#incident-history)
retains open incidents and the latest 64 recoveries. After a dashboard
restart, each open incident needs two fresh passing measurements.
Demo simulations run separately and never write to the live history.
Open an incident and choose **Root-cause investigation** for the ranked
explanations and [follow-up readings](../core_agent/README.md#root-cause-investigation).
Older records created before this feature keep their original evidence.

The script runs `docker compose -f cloud-lab/compose.yaml up -d --build`,
then waits up to 180 seconds for two complete observations. Both must follow
the start of the check. Each required timestamp must advance. The check
requires four successful Open5GS scrapes, an active PFCP peer at both
SMF and UPF, a registered UE, an active session,
no observed authentication rejects in the available five-minute window,
positive N3 rates in both directions and a working UE-to-N6 probe. Missing
measurements or a failed poll interrupt the sequence. A timeout exits with
code 1 and leaves the lab running for diagnosis.

To inspect an existing lab or wait longer on a slow host, run

```bash
python3 -m core_agent --once --cloud-lab --json
python3 -m core_agent.labcheck --timeout 300
docker compose -f cloud-lab/compose.yaml ps -a
docker compose -f cloud-lab/compose.yaml logs --tail 80 core
```

If port 9090 is occupied, export `LAB_PROM_PORT=19090` and
`PROMETHEUS_URL=http://127.0.0.1:19090` before starting both the lab and
the agent. Only Prometheus publishes a Docker port, bound to host loopback.
Keep the dashboard on loopback or behind an authenticated private proxy.

## Check the cloud lab configuration

Use a Python environment on the trusted Docker host with access to
`/var/run/docker.sock`. Install the reader before running a repair or trial.

```bash
python3 -m pip install -r cloud-lab/requirements.txt
python3 -m core_agent.configcheck --scope lab
```

To check every two minutes, start the dashboard with
`--cloud-lab --interval 5 --config-interval 120` on the default local
Prometheus endpoint. Open **Forecasts → Validation → Configuration**.
See [configuration checks](../core_agent/README.md#configuration-checks)
for the source fields, supported profiles and limitations.

The same local scan feeds **Forecasts → Validation → Drift**. Leave the
dashboard running while the UE passes two independent service checks.
The first verified configuration becomes a fixed reference for this lab.
Review changes and their timing before deciding whether to revert a
setting. CoreScope never writes the proposed values. The ordinary
dashboard keeps a separate [drift history](../core_agent/README.md#configuration-drift)
from trial guest comparisons.

## Rehearse a configuration change

After building the lab images and installing the configuration reader,
run the following from the repository root. The first command only plans.
The second boots two disposable guests in sequence.

```bash
python3 -m core_agent.rehearsal --example dnn
python3 -m core_agent.rehearsal --example dnn --run
```

Keep the `corescope-trial-n6` project and loopback port 19096 free.
The rehearsal uses fresh profiles, subscriber storage and networks for
each boot. It omits the serial repair channel. The first guest requests
`labtest` on the test slice. A fresh guest then requests `internet`.
Only the fixed test values enter guest startup. Each guest is removed
after ownership checks. If startup or cleanup fails, inspect the trial
project before retrying. See [Repair plans](../core_agent/README.md#repair-plans)
for the checks, supported settings and operator review limits.

## Inspect events

Open **Event timeline** below the topology. On a healthy boot expect NG
Setup, PFCP association, registration, a UPF session, PDU session acceptance
and UE echo success. CoreScope shows the most recent occurrence of each
recognized message in this boot. It records time to the nearest second.
Rows in the same second cannot establish ordering. Use
`python3 -m core_agent --once --cloud-lab --json` for the same timeline.

The [guest classifier](events.sh) matches log formats from the pinned
Open5GS and UERANSIM releases. It forwards the console to Docker as before
and writes one timestamp per recognized event in guest memory. The
`corescope-probe` job scrapes `corescope_event_time_seconds{event="..."}`
and `corescope_events_published_seconds`. The only event labels come from a
fixed list. Prometheus and the dashboard receive no raw log lines from the
classifier. Keep Docker logs private because they can contain subscriber
identifiers. Recheck the message patterns when upgrading either release.

## Fault risk measurements

The [Fault risk view](../core_agent/README.md#multi-signal-fault-risk)
uses the same five-second scrapes. The guest classifier exposes the
following aggregate measurements alongside the existing event timestamps.
They have no subscriber, address or free-text labels.

| Metric | Source |
| --- | --- |
| `corescope_pfcp_heartbeat_timeouts_total` | Explicit SMF or UPF reports of a missing PFCP heartbeat. Generic de-associations do not increment it. |
| `corescope_registration_failures_total` | UERANSIM initial registration failures |
| `corescope_pdu_setups_total` | Count of measured PDU session request and accept pairs |
| `corescope_pdu_setup_seconds` | Duration of the latest pair from the UE's millisecond log timestamps |
| `corescope_pdu_setup_observed_seconds` | Guest time when that accept was classified |

Only the disposable single-UE lab uses this pairing. A missing request,
overlap, retransmission, rejection, day change, invalid clock or interval
outside (0, 60] seconds prevents a new duration. The last measured
duration ages out after five minutes. The process measurements come
from native CPU, resident memory and descriptor metrics.

For an existing lab, the guest reads the updated scripts at its next boot.
Restarting only the disposable core interrupts the simulated UE session.
Use normal mode outside any repair exercise, then verify the UE reconnects.

```bash
docker compose -f cloud-lab/compose.yaml restart core
python3 -m core_agent.labcheck --timeout 180
```

## What the measurements cover

| Segment | Implementation | Evidence |
| --- | --- | --- |
| Access | UERANSIM 3.2.7 with PLMN 999/70, TAC 1, SST 1 and DNN `internet` | gNB completes NG Setup with AMF over N2/SCTP |
| Core | Open5GS 2.7.6 with NRF, SCP, AUSF, UDM, UDR, PCF, BSF, NSSF, UPF, SMF and AMF | AMF registration and SMF session gauges, authentication counters, four metrics endpoints |
| N3 | Dedicated veth pair between the gNB and UPF sides, separate from N2 | One-minute rates from RX and TX packet counters on the UPF side |
| N4 | One SMF and one UPF using PFCP over UDP 8805 | Native `pfcp_peers_active` on each function, with separate association and heartbeat events |
| Data path | UE namespace → `uesimtun0` → gNB → N3/GTP-U → UPF → `ogstun` → private N6 host at `192.0.2.2` | ICMP echo result and measurement time, sampled by Prometheus every five seconds |

The UE network namespace has no default route. The gNB and data host also
have separate namespaces. This prevents a local kernel shortcut between the
UE and the data host. After the first tunnel gets an IPv4 address, the lab
sends one echo request, waits for a reply or timeout, sleeps two seconds
and repeats. A missing probe is unknown. Each recovery needs two new successful
observations. A stale file served over HTTP cannot confirm recovery.

The native N3 packet increments are disabled in
[Open5GS v2.7.6 gtp-path.c](https://github.com/open5gs/open5gs/blob/v2.7.6/src/upf/gtp-path.c).
Cloud mode measures interface packets, including any control packets on that
link. The rate is aggregate and may remain positive briefly after a failure.
The UE echo checks the data path independently. Other agent modes retain
their original Open5GS counter queries. See the [agent runbooks](../core_agent/README.md#how-to-interpret-an-incident)
and [Open5GS troubleshooting guide](https://open5gs.org/open5gs/docs/troubleshoot/01-simple-issues/).

## Isolated recovery trials

To keep the ordinary guest running while testing a separate guest, follow
the [N4 and N6 trial guide](TRIALS.md). It covers forecast capture,
single-use approval, independent UE HTTP checks and disposal of trial data.

## Optional recovery drill

This short drill restores replies automatically. To test operator approval,
verification and rollback, use the [controlled repair exercises](REPAIR.md).
An optional [one-use preapproval](REPAIR.md#preapprove-one-automatic-repair)
allows automatic remediation of a single future N4 or N6 exercise.
`LAB_N4_DRILL=warmup` gives the guest time to establish a clean restart
history before the fault. No approval is granted by the boot mode alone.
Choose N4 to isolate session control while the existing UE can keep passing
traffic, or N6 to suppress echo replies on the private data host.
The [N4 validation variant](REPAIR.md#verify-a-new-session-after-n4-repair)
also requests, probes and releases a second PDU session after commit.

Start with a working lab and leave CoreScope open in live mode. This command
**recreates the lab guest**. Expect a short metrics interruption during boot.

```bash
LAB_N6_DRILL=1 docker compose -f cloud-lab/compose.yaml up -d --no-deps --force-recreate core
```

After 12 successful pings, the private data host ignores echo requests for
25 seconds. Registration and the PDU session should remain active. Look for
**UE to N6 echo test failed**, then **Verifying** and **Recovered**. Open
the incident and check that the N6 host disabled replies before the probe
failed. The explanation should identify the lab drill when both events
were available at detection or classified in time for the follow-up.
Compare the SMF PFCP session count with UPF sessions and QoS flows.
These three aggregates can stay positive throughout a failed echo.
The timer
in the test fixture restores replies. The agent observes the result and
never changes network configuration. The drill repeats on each boot of
that container. Return to normal operation by running

```bash
./cloud-lab/up.sh
```

To test persistence, restart only the dashboard while the probe is failing.
Use the same Prometheus URL, workload options and history directory. Confirm
that the detection time and failed probe are unchanged. After two fresh
successful probes, **Incidents → Recovery history** includes the elapsed time.
This timed exercise does not count as an approved repair.

## Isolation, troubleshooting and shutdown

- A software-emulated Linux guest provides SCTP, TUN and network namespaces.
  QEMU uses two virtual CPUs and 1536 MiB of RAM. The core container runs
  as UID 65534 with all capabilities dropped. No KVM, privileged container,
  host kernel module change or host TUN device is required.
- Images are pinned by digest. The Debian kernel and QEMU packages follow
  Bookworm updates at build time. MongoDB 7.0.14 and Prometheus 3.5.0
  run outside the guest. Only the metrics collector also joins the monitor
  network. This deployment uses a separate Compose project and leaves the
  original lab's configuration and subscriber database untouched.
- The seed service should exit with code 0. It creates a single test profile
  with random authentication material and reuses the saved subscriber on
  subsequent starts. Protect the `subscribers` and `profile` volumes. Core
  logs can include test identifiers. Never use production subscriber data.
- If startup stalls, inspect the [Prometheus targets](http://127.0.0.1:9090/targets)
  and core logs. Look for successful NG Setup, initial registration,
  PDU session establishment and `LAB: UE to N6 echo success=1`. The lab
  and agent assume synchronized clocks. An old or future probe timestamp
  makes the result unknown. Rerun the startup script after a workspace wake
  if the containers did not resume.
- Stop the dashboard with Ctrl+C. Stop the lab with the following command.
  It preserves the subscriber and profile volumes. Adding `--volumes` would
  delete the saved test subscriber and credentials.

```bash
docker compose -f cloud-lab/compose.yaml down
```
