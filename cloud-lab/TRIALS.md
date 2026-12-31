# Isolated Open5GS recovery trials

Use a second disposable guest to test an abrupt **N4 association loss** or
**N6 echo failure**. The ordinary lab can keep serving the dashboard. Each
test uses a separate Compose project, network, subscriber database, UE profile,
Prometheus instance and controller journal. The radio and UE are simulated.
The guest runs Open5GS. There is no public destination or host network change.

Only a trusted operator on the Docker host can start a trial. The dashboard and
copilot only read summaries. A forecast cannot authorize a fault or repair.

## Prepare one guest

Start with the [ordinary lab setup](README.md#start-and-verify). Preparation
uses the cached images, the local Docker socket and Python 3.10 or later.
Allow space for a second stack. The Docker VFS driver copies image contents
for each container. Run one trial stack at a time on a small host.

From the checkout root, choose **one** value for `scope` and keep the same
terminal until cleanup. For an N4 trial use `scope=n4` on the first line.

```bash
scope=n6
./cloud-lab/prepare-trial.sh "$scope"
```

| Scope | Dedicated Compose project | Prometheus | What the guest changes |
| --- | --- | --- | --- |
| n4 | corescope-trial-n4 | 127.0.0.1:19094 | Temporarily isolates two PFCP-only addresses |
| n6 | corescope-trial-n6 | 127.0.0.1:19096 | Temporarily suppresses ICMP echo replies on the private data host |

The script refuses to recreate an existing project. It starts MongoDB, runs
the one-shot subscriber seed, then starts the core and Prometheus. Each
trial guest waits up to 30 minutes for a single matching command. An
operator can run this separate, read-only readiness check at any time.

```bash
python3 -m core_agent.trials --check "$scope" --wait 900
```

Allow about eight minutes for startup and seven complete minute readings.
The private UE must retrieve a boot-specific HTTP payload from the data
host over `uesimtun0`. There must be one registered UE, one PDU session,
one policy session, both PFCP peers, fresh probes and bidirectional N3 traffic.
All four function forecasts and at least three combined warning signals
must be available. A PDU setup measurement can be idle between session
requests. A missing signal can make the combined forecast partial.
Preparing a guest and checking readiness grant no permission to act.

## Authorize and verify one exercise

```bash
python3 -m core_agent.trials --run "$scope"
```

This foreground command authorizes a single local injection and its
[bounded repair](REPAIR.md#how-the-controller-decides) for this guest.
The 150-second authorization starts at invocation. It never resumes from
disk. While the controller is waiting or verifying, a second local terminal
can request withdrawal with `python3 -m core_agent.trials --cancel`.
A withdrawal after the commit decision cannot reverse a committed change.
An injected fault remains subject to the independent guest cleanup timer.

1. The controller obtains the guest identity and checks two fresh intervals
   of bidirectional packets. It records the combined warning state and
   four original scores **before** sending the one-use begin command.
2. Two independent fault samples must agree with a fresh investigation
   and the final preflight. N4 requires both peer gauges to fall, matching
   log events and continued UE echo. N6 requires a failed echo after
   the recorded suppression while the two peers remain associated.
3. Only the fixed change for this trial can be requested. The existing
   tentative verification, rollback, one-use claim, guest acknowledgement
   and two post-commit service checks still apply. A lost controller cannot
   extend the 35-second guest verification lease. The guest restores the
   test setting after 105 seconds if the fault remains uncommitted.
4. After commit, the UE also retrieves two distinct, newly generated HTTP
   responses from the private host. Both request times must follow the
   commit. A later passing UE echo, fresh health readings and movement of
   both raw N3 counters are required before the controller reports
   **verified**. A timeout, frozen probe or wrong response after commit
   leaves the service unverified. This additional check cannot roll back a
   committed repair.

The controller exits zero only for a verified run. A failed, interrupted
or unconfirmed attempt needs inspection. Keep the result and check guest
state before removing the trial stack. Never infer successful repair from
a later automatic cleanup. Every new trial requires a new guest.

## Review results

```bash
python3 -m core_agent.trials
```

Use **Forecasts → Validation → [Recovery trials](http://127.0.0.1:3100/#trials)**
on the ordinary cloud dashboard or ask the copilot “Review N6 trial”.
The page shows the latest attempt for each path, the preceding outcome
when available, the evidence timeline and Open5GS runbook links.
The controller records the first qualifying detection after investigation.
Elapsed times use guest event timestamps and host observation timestamps
with one-second resolution, plus sampling and query delay.

The combined warning concerns service incidents. Each individual model has
a [different target](../core_agent/README.md#function-forecasts). A lost
association can leave the existing PDU session working. A short echo
interruption can end before the one-minute egress rate reaches zero.
A missing forecast warning on a forced outage is informative for the trial.
The controller never adds it to the normal live accuracy or training data.
Two successful HTTP reads establish reachability to this one private
application through the existing tunnel. Use the separate
[new-session exercise](REPAIR.md#verify-a-new-session-after-n4-repair)
to test creation of another session.

Controller records stay in `.corescope/trials/` outside Git. Keep the local
journals private. The dashboard reads only validated summaries when running
against the local cloud lab with history enabled. If the dashboard uses a
different source or `--no-history`, read the CLI results on the controller host.

## Clean up

After the controller exits, check the project name and scope, then remove
only this disposable trial and its test volumes. Run these commands from
the repository root in the terminal used for preparation.

```bash
case "$scope" in
  n4|n6)
    LAB_CHALLENGE="$scope" LAB_PROM_PORT="1909${scope#n}" \
      docker --host=unix:///var/run/docker.sock compose -p "corescope-trial-$scope" \
      -f cloud-lab/compose.yaml -f cloud-lab/trials.yaml down --volumes
    ;;
esac
```

This leaves the ordinary lab and the local trial reports intact.
