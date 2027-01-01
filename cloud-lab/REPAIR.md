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

Install the [configuration reader](README.md#check-the-cloud-lab-configuration)
with `python3 -m pip install -r cloud-lab/requirements.txt` before starting an
exercise. Manual approvals and one-use policies both compare the selected
guest's boot settings with its current test subscription immediately before
the final telemetry check. If the comparison fails or cannot be collected,
the controller refuses to apply the repair. You can still reject a pending
exercise. Use `python3 -m core_agent.configcheck` to review the main lab.

## Preapprove one automatic repair

A trusted local operator can approve one future exercise before the fault
occurs. This is optional. The normal lab has no repair channel and the
controller never starts automatically. Use the same checkout, Linux user
and local Prometheus port for the controller and dashboard. Keep the
Docker socket and `.corescope/` private. The dashboard and copilot have
no route for issuing commands.

Start with a healthy cloud lab. Choose **one** of the following command
pairs. Each recreates only the disposable core guest and temporarily
interrupts its metrics. Run the foreground controller immediately after
the guest starts, before it injects the fault. Omit the manual approval
steps below for this run.

**Private N6 echo**

```bash
LAB_N6_DRILL=repair LAB_N4_DRILL=0 docker compose -f cloud-lab/compose.yaml up -d --no-deps --force-recreate core
python3 -m core_agent.autonomy --preapprove n6 --window 180
```

**Private N4 association**

```bash
LAB_N4_DRILL=warmup LAB_N6_DRILL=0 docker compose -f cloud-lab/compose.yaml up -d --no-deps --force-recreate core
python3 -m core_agent.autonomy --preapprove n4 --window 270
```

The N4 warmup waits for 62 successful probes instead of 12. This lets
the previous guest age out of the two-minute SMF and UPF restart check.
A recent restart still blocks automation. The separate `validate` exercise
that requests an extra PDU session requires manual approval.

Check **Incidents → Automatic repairs** or run the first command below
for read-only status. From another terminal, the second command requests
withdrawal while waiting or verifying. Check the controller's final
output and guest acknowledgement. A withdrawal that arrives after the
commit decision cannot undo the repair.

```bash
python3 -m core_agent.autonomy
python3 -m core_agent.autonomy --cancel
```

### How the controller decides

1. The window is 1–300 seconds, measured against both wall and monotonic
   clocks. A local lock excludes concurrent manual decisions and policy
   runs. Only the first new exercise can qualify. Existing faults, scope
   changes, replaced trial IDs and new-session tests cannot use this grant.
2. The controller requires two distinct failed observations with every
   required timestamp and UE probe start advancing. It repeats the
   event-time investigation for each and again at the final preflight.
   The diagnosis must be observed, unique and consistent with all required
   follow-ups. Both peers must report one session and the UPF must report
   a QoS flow. Evidence must be at most 12 seconds old. The 55-second
   guest decision window still applies.
3. Before sending the fixed action the controller creates a one-use claim
   and saves the decision. The guest and controller separately verify the
   tentative change. Expiry, withdrawal, failed checks or loss of telemetry
   during verification trigger a rollback request. The guest's 35-second
   watchdog also protects against controller loss.
4. A guest commit starts a separate 25-second observation period. Two
   new healthy observations after acknowledgement must confirm both PFCP
   peers, all four scrapes, one registered UE, one PDU session, no new
   authentication faults, bidirectional N3 traffic and private UE echo.
   The check covers the existing lab session and private destination only.

A successful run exits zero with `verified`. All other repair runs exit
nonzero. `blocked`, `expired` or `cancelled` before application require a
new decision. `rolled_back` means the guest confirmed reversal and the
105-second cleanup timer will restore the lab. `unconfirmed` means the
guest outcome is uncertain. `unverified` means the guest committed but
the later service checks failed or were incomplete. Inspect the guest and
incident before any further exercise. There are no automatic retries.

The separate `.corescope/policy.jsonl` journal stores stages, reasons and
measurement timestamps. The approval in `repairs.jsonl` carries the policy
ID. The current controller periodically refreshes its status. A missing
update for over 20 seconds during an active run is shown as stale.
A restart never restores approval. Use the same checkout to retain the
local claim files and avoid concurrent operators across different hosts.

Return the lab to normal mode after **each** exercise to remove the
command channel. Leaving the exercise enabled would start another fault
on the next guest boot.

```bash
LAB_N4_DRILL=0 LAB_N6_DRILL=0 docker compose -f cloud-lab/compose.yaml up -d --no-deps core
python3 -m core_agent.labcheck --prometheus "http://127.0.0.1:${LAB_PROM_PORT:-9090}"
```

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

### Verify a new session after N4 repair

Choose this variant instead of the standard N4 drill to test session
establishment. Build once to include the pinned simulator client. The
ordinary lab and both standard drills keep the UE command interface disabled.

```bash
docker compose -f cloud-lab/compose.yaml build core
LAB_N4_DRILL=validate LAB_N6_DRILL=0 docker compose -f cloud-lab/compose.yaml up -d --no-deps --force-recreate core
python3 -m core_agent.repair --scope n4 --wait 180
```

The plan includes one additional session request after a successful commit.
Review and approve the printed trial as described below. The guest uses
[UERANSIM's CLI](https://github.com/aligungr/UERANSIM/blob/v3.2.7/src/lib/app/cli_cmd.cpp)
inside the UE network namespace. Only the test UE has the command interface
enabled. Its node name stays in the guest.

1. Confirm the original tunnel still reaches the private N6 host. Request
   an additional IPv4 session for DNN `internet` and SST 1.
2. Require a UPF session count of two, UE acceptance of PSI 2, an IPv4
   address on `uesimtun1` and two echo replies through that tunnel. Allow
   up to 42 one-second polls for setup. The UE may retry after its T3580
   timer expires. A retry alone cannot pass the test.
3. Leave a 12-second observation window for the SMF scrape. Release just
   PSI 2 and wait up to 36 one-second polls for the temporary tunnel to
   disappear. Verify that `uesimtun0`
   still gets a reply.
4. Check **N4 repair → View details** for the guest timeline. Independently,
   the local controller must observe the SMF count rise to two and fresh
   health measurements with one session after cleanup. Look for
   `second_session_seen` and `session_verified` in its audit.

The controller waits up to 130 seconds for the additional checks after commit.
The guest attempts to release a late second session even if setup timed out.
The new-session test starts only after commit. Its failure leaves N4
committed, returns a nonzero controller exit code and requires investigation.
If session cleanup fails, return to normal mode to recreate the disposable
guest. A fresh session alone cannot verify reachability to an external service.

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
  the incident. The optional new-session test has its own result.
- The audit and [incident history](../core_agent/README.md#incident-history)
  are local files excluded from Git. Guest state is volatile. **Incidents →
  Recovery history** summarizes previous approvals, including failed or
  incomplete session checks. These actions are specific to the disposable lab.
