# Operator-approved lab repairs

A local operator can authorize one temporary change for one incident in a
disposable guest. Select one exercise per boot. The dashboard stays read-only.
The ordinary cloud lab, the short N6 drill and the demo have no repair
channel. The optional language model has no role in approval or execution.

| Exercise | Injected fault | Only permitted change |
| --- | --- | --- |
| N4 | Remove the two guest addresses dedicated to PFCP. The SMF and UPF lose contact. | Restore those addresses and let Open5GS reassociate. Both functions keep running. |
| N6 | Suppress ICMP echo replies on the private data host. | Enable echo replies in that host's network namespace. |

Use a trusted Linux Docker host with the local socket at
`/var/run/docker.sock`. The operator needs permission to use Docker.
A separate virtual serial channel for the chosen exercise accepts a fixed
verb and the boot's random numeric trial ID. Access to Docker controls
authorization. Keep the socket private.

## Start one exercise

Follow the [cloud lab setup](README.md) first. Leave the dashboard running with
`--cloud-lab --interval 5`. Run commands from the repository root. Each
exercise **recreates the lab guest** and briefly interrupts its scrapes.
The fault starts after 12 successful UE probes. The planner waits for an
eligible incident without making changes.

### N4 association

```bash
LAB_N4_DRILL=repair LAB_N6_DRILL=0 docker compose -f cloud-lab/compose.yaml up -d --no-deps --force-recreate core
python3 -m core_agent.repair --scope n4 --wait 180
```

This boot alone assigns `198.18.0.13/32` and `198.18.0.14/32` to PFCP on
the guest loopback. A private guest link keeps traffic to that test subnet
inside the guest during isolation. The drill leaves N3 and N6 unchanged.

Open **N4** in CoreScope. Watch for both peer counts to fall from one to
zero after missed heartbeats. An existing PDU session may continue forwarding
packets. The planner requires a successful UE probe that began after both
peer losses. If the UE also loses connectivity, investigate the wider fault.

### N6 echo

```bash
LAB_N6_DRILL=repair LAB_N4_DRILL=0 docker compose -f cloud-lab/compose.yaml up -d --no-deps --force-recreate core
python3 -m core_agent.repair --scope n6 --wait 180
```

Watch **UE → N6** for a failed probe. The planner requires a recorded
suppression followed by a failed echo, with PFCP still associated on both
sides. The default CLI scope is `n6` for existing workflows.

## Review and verify

1. Inspect **Review plan** in CoreScope. Use one of the two commands printed
   by the planner to approve or reject the specific scope and trial ID.
   The controller accepts approvals for 55 seconds from fault injection.
   The guest closes decisions at 60 seconds. Heartbeat detection uses part of
   this window. Plans are unavailable until the required evidence arrives.
2. Check the outcome in **Incidents** and the local audit file
   `.corescope/repairs.jsonl`. Read the guest's latest `repair` state with
   `python3 -m core_agent --once --cloud-lab --json`. A successful approval
   requires guest acknowledgement of the commit. A failed command or lost
   telemetry leaves the outcome unconfirmed until a fresh observation arrives.
3. Return to normal mode to remove the command channel. A restart with
   either exercise still enabled creates a fresh trial.

   ```bash
   LAB_N4_DRILL=0 LAB_N6_DRILL=0 ./cloud-lab/up.sh
   ```

For a custom Prometheus port, export `LAB_PROM_PORT` as described in the
[setup guide](README.md). The controller uses local loopback.

## Verification and rollback rules

- The controller checks the plan again at approval. It requires a matching
  pending exercise and fault, one registered UE, one session, four healthy
  scrapes, traffic in both N3 directions and no additional or unknown faults.
  Required measurements must be at most 12 seconds old.
- For N4 both gauges must read zero. Both peer loss events must follow this
  boot's isolation. The guest independently checks its addresses and both
  logs. After restoring the path, it waits for new association messages
  from both the [SMF](https://github.com/open5gs/open5gs/blob/v2.7.6/src/smf/pfcp-sm.c)
  and the [UPF](https://github.com/open5gs/open5gs/blob/v2.7.6/src/upf/pfcp-sm.c).
  For N6 the guest verifies its local setting and failed probe before enabling replies.
- The controller requires two complete, healthy observations after the
  change and, for N4, after reassociation. Every required timestamp and
  probe start must advance. Both peers must report one active association.
  The guest also requires two distinct local echo replies. The controller
  requests rollback on failed verification or lost telemetry.
- Without a valid commit within 35 seconds, the guest watchdog reverts to
  the injected fault. A separate timer restores normal settings 105 seconds
  after injection even on rejection, expiry or rollback. The incident can
  then recover independently. The recorded repair outcome stays unchanged.
- The dashboard waits until the temporary change ends and independently
  requires two fresh observations of the affected signal before closing
  the incident. Recovery covers the existing session and the monitored
  association. Testing new session establishment is a separate step.
- The audit is a local file excluded from Git. Guest state and dashboard
  history are volatile. These actions are specific to the disposable lab.
