# One approved N6 repair

This exercise lets a local operator authorize one action for one incident.
The controller can turn ICMP echo replies back on in the **disposable guest's
private data host**. The ordinary cloud lab, the original 25-second N6 drill
and the demo have no repair channel. The dashboard has no write API. The
optional language model has no role in permission, execution or verification.

Use a trusted Linux Docker host with the local socket at
`/var/run/docker.sock`. The operator needs permission to use Docker. The
guest receives only a fixed verb and a random numeric trial ID through a
private virtual serial port. The ID identifies the current exercise. Access
to the local Docker socket controls authorization. Keep the socket private.

## Run the drill

1. Follow the [cloud lab setup](README.md). Leave the dashboard open with
   `--cloud-lab --interval 5`. Run commands from the repository root.
2. Start a fresh exercise and wait for the plan. **This recreates the guest**
   and temporarily interrupts its metrics. After 12 successful probes the
   test host suppresses ICMP replies. The plan command makes no changes.

   ```bash
   LAB_N6_DRILL=repair docker compose -f cloud-lab/compose.yaml up -d --no-deps --force-recreate core
   python3 -m core_agent.repair --wait 180
   ```

3. Inspect **Review plan** in the dashboard. In the terminal, use exactly one
   of the two commands printed by the planner. The commands include the
   current ID. An approval authorizes a temporary change, health verification
   and a conditional commit. Rejecting leaves the original drill timer in
   control. The controller accepts approvals during the first 55 seconds
   from fault injection. The guest closes decisions at 60 seconds.
4. Inspect the result in **Incidents** and the local audit file
   `.corescope/repairs.jsonl`. Run `python3 -m core_agent --once --cloud-lab --json`
   to read the guest's `repair` state independently. A zero exit code for
   an approval requires the guest to acknowledge the commit. A failed
   command or loss of telemetry leaves the outcome unconfirmed until a
   new guest observation arrives. Do not infer success from the command being sent.
5. Return to normal mode. This also removes the command channel. A restart
   while the exercise configuration is active creates a new ticket.

   ```bash
   LAB_N6_DRILL=0 ./cloud-lab/up.sh
   ```

If using a custom Prometheus port, export `LAB_PROM_PORT` as described in the
[setup guide](README.md). The controller uses a local loopback endpoint.

## Decision and rollback rules

- The planner requires the observed host suppression followed by a failed
  UE echo, a matching pending ticket, one registered UE, one session, both
  N3 directions, four healthy scrapes and no other active or unknown checks.
  Required measurements must be at most 12 seconds old. The controller
  repeats the checks immediately before approval.
- The guest checks its local setting and failed probe before enabling replies.
  It accepts one application per boot. The controller compares two complete
  sets of post-change health measurements. Every required timestamp must
  advance. It requests rollback on failed verification, including a lost
  connection to Prometheus. The guest also checks local probe results.
- If the guest receives no valid commit within 35 seconds, its watchdog
  restores the setting recorded at approval, which suppresses replies for
  the rest of this drill. This rollback is deliberately confined to the
  simulated data host. A separate exercise deadline restores normal replies
  105 seconds after injection, including on rejection, expiry and rollback.
  The original incident can then recover independently. The recorded repair
  outcome remains rejected, expired or rolled back.
- The dashboard waits for verification to finish before counting two fresh
  recovery observations. A probe responding during the temporary change
  cannot close the incident by itself.
- The audit records decisions, measurements and acknowledgements on the
  controller host. It is an ordinary local file, excluded from Git. Guest
  state and the dashboard's incident history are volatile. Retain the audit
  separately if required. Never treat this exercise as a general-purpose
  production repair mechanism.
