# Isolated Open5GS recovery trials

Use a second disposable guest to test an abrupt **N4 association loss** or
**N6 echo failure**. The ordinary lab can keep serving the dashboard. Each
test uses a separate Compose project, network, subscriber database, UE profile,
Prometheus instance and controller journal. The radio and UE are simulated.
The guest runs Open5GS. There is no public destination or host network change.

Only a trusted operator on the Docker host can start a trial.
For post-repair registration, see [fresh UE assurance](#verify-service-for-a-fresh-ue).
For repeated testing, skip manual preparation and use the
[series controller](#repeat-recovery-trials). The dashboard and
copilot only read summaries. A forecast cannot authorize a fault or repair.

## Prepare one guest

Start with the [ordinary lab setup](README.md#start-and-verify). Preparation
uses the cached images, the local Docker socket and Python 3.10 or later.
Install the [configuration reader](README.md#check-the-cloud-lab-configuration)
once with `python3 -m pip install -r cloud-lab/requirements.txt` before
running a single exercise or a series.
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

The readiness check compares each configured UE with the gNB, Open5GS
settings and that guest's test subscription. A provisioning mismatch can
surface even before the original UE registers. To inspect the individual
checks, run `python3 -m core_agent.configcheck --scope "$scope"`. An
assurance guest has two profiles and must pass ten checks.

The controller collects a fresh, guest-specific comparison before starting
a fault and again before applying the repair. A blocked attempt before
injection is excluded from recovery statistics. Review the correction in
**Forecasts → Validation → Configuration** and prepare a corrected guest
before another attempt. The reader cannot edit a subscription or start a
recovery. A matching configuration still requires full service verification.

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

## Repeat recovery trials

A local operator can authorize an ordered series of **two to four** fresh
guests. Start with the cached ordinary lab images and free space for one
additional lab. Leave the ordinary lab running. Do not manually prepare a
guest first. The following command authorizes one N6 exercise followed by
one N4 exercise, including their bounded repairs and cleanup of verified
guests. Repeat a scope in the list to exercise the same path twice.

```bash
python3 -m core_agent.resilience --run n6 n4
```

Stay in the foreground. Allow roughly ten minutes per guest on a small
host. The series reserves the local controller lock so other repairs
cannot overlap. It has an overall budget of 20 minutes per listed guest.
The controller checks both elapsed time and wall time before issuing new
decisions. Post-commit observation and safe cleanup can finish later.

1. Check the history of **every** requested path before creating a guest.
   An unresolved controller attempt or unreadable evidence blocks that path.
2. Start a fresh project using the same local socket, fixed port and
   private test network as a single trial. The controller refuses existing
   projects. It records a fresh ownership label on each guest's three
   containers, two named volumes and two networks.
3. Wait up to 900 seconds for the read-only preflight. Recheck ownership
   and history. Only then create the guest's single-use 150-second approval.
   The same fault evidence, service, HTTP and rollback requirements apply.
4. Match the saved result to the current verified attempt. Recheck resource
   ownership and remove only this disposable project and its volumes.
   Start the next guest only after successful cleanup.

### Stop or inspect

Use a second local terminal to withdraw the **whole** series.

```bash
python3 -m core_agent.resilience --cancel
```

The controller checks withdrawal between setup operations and during the
baseline wait and approval checks. A Docker operation already in progress
can finish. Withdrawal cannot reverse a commit. The guest watchdog and
rollback deadlines remain independent. If a decision is already committed,
the controller can finish verification and cleanup before stopping.
Closing the process never schedules a restart. Saved state cannot authorize
a new action. Dashboard restarts do not resume a series.

An interruption, failed preflight, unverified outcome or cleanup error
stops the series. Inspect the saved result, local journals and guest state
before [manual cleanup](#clean-up). If a trial ended without verification,
correct the underlying problem and verify a fresh [single exercise](#authorize-and-verify-one-exercise)
on that path before scheduling another series. An error during provisioning
or readiness may leave a project without an injected fault. Inspect that
project too. Never count cleanup alone as a repair.

### Read the results

```bash
python3 -m core_agent.resilience
```

The command without arguments is read-only. The recovery trials page
shows series progress and a **History** control for each path. Both use
the same local records under `.corescope/trials/`. The newest snapshot and
the per-path history files retain up to 32 completed attempts per path in
the report. The next trial archives the preceding snapshot atomically.
Only full records enter these counts. A short legacy “previous” note
cannot establish verification.

- **Verified share** counts fully verified outcomes out of completed
  attempts with a recorded injection. Rollbacks, unconfirmed decisions and
  post-commit verification failures stay in the denominator. Attempts with
  no confirmed injection appear separately as excluded. Active trials
  contribute nothing until they finish or become interrupted.
- **Median and slowest** measure whole seconds from injection to the final
  original tunnel verification for successful attempts only. The median of an
  even number of samples can end in half a second.
- **Streak** counts consecutive verified attempts since the most recent
  unsuccessful attempt within the window. The last issue includes the
  number of matching outcomes and reasons, plus a suggested check.
  The controller learns which path to hold from that history. It never
  changes approval limits, repair actions or live model weights.

These are observations of controlled exercises on a simulated UE and
private host. Compare like workloads and software versions before using
them as a benchmark. They do not estimate production availability,
forecast recall or repair performance for other fault classes.

## Verify service for a fresh UE

The ordinary recovery check uses the existing PDU session. A working
tunnel can survive loss of the N4 association. To verify new subscriber
access after a repair, opt in to **fresh UE assurance**. It works on
either isolated path and leaves the ordinary lab alone. The test uses
the same Open5GS guest and gNB as the original UE, with a separate
synthetic subscription, equipment identity, radio link and network
namespace for the new UE. The subscriber seed generates independent
keys in the disposable project. Never export the profiles.

### One trial

From the checkout root, choose one scope. Wait for the first command to
finish successfully before running the second. Keep the scope set for
[manual cleanup](#clean-up).

```bash
scope=n4
./cloud-lab/prepare-trial.sh "$scope" --assure
python3 -m core_agent.trials --run "$scope" --assure
```

Preparation provisions two profiles but starts only the original UE.
The second command authorizes the same isolated fault and bounded repair
as a normal trial, plus one new UE test after the original service
passes. The controller checks the guest capability before injection.
Omitting `--assure` at run time leaves the second subscriber idle. A
guest prepared without it cannot perform the extra check.

### Series

For a series, start with no trial projects and skip manual preparation.
The following example authorizes two exercises, each with its own fresh
subscriber and guest.

```bash
python3 -m core_agent.resilience --run n6 n4 --assure
```

The [series stop rules](#stop-or-inspect) apply. A failed fresh UE check
stops the series and leaves its guest for inspection. Withdrawing the
series before the fresh UE command prevents that command. A command
already delivered can finish deregistration and observation. The
controller never retries a failed command, undoes a committed repair
or grants extra repair time. The service check has up to 120 seconds of
read-only follow-up after dispatch.

### Evidence required

1. The original tunnel passes its two HTTP responses, later echo and N3
   packet checks. Only then can the controller send one guest-bound
   `assure` command within the original 150-second authorization.
2. The second UE initiates registration. Its own NAS stream must show
   the authentication challenge, security mode command, successful
   initial registration and PDU session establishment in order. The
   AMF authentication request counter must increase without a new
   rejection. AMF registration successes and SMF session creation
   successes must each advance by exactly one. These signals together
   corroborate authentication. No credential or authentication vector
   is inspected. A network function restart invalidates the comparison.
3. The fresh namespace has no default route. Its only route to the
   private HTTP host uses its own tunnel with a distinct UE address.
   It retrieves two different per-trial payloads. Two independent
   observations must show two registered UEs, two SMF and UPF sessions,
   two PCF policies, both PFCP peers, a passing original echo and
   increasing N3 counters in each direction.
4. The guest requests deregistration of the new UE. Its tunnel must
   disappear. The original address must remain, with a fresh HTTP
   response and a later echo, advancing counters and exactly one
   registration, session and policy again.

Read **Forecasts → Validation → Recovery trials**, ask the copilot
“Review N4 fresh UE assurance”, or run `python3 -m core_agent.trials`.
The fresh UE timeline exposes fixed event names and receipt times.
The second UE's raw NAS log is consumed inside the guest. Clock values
are in whole seconds, so adjacent NAS events can have the same timestamp.
An incomplete result after commit is **unverified**, even when the
original service passed. Review the last observed step before cleanup.

The reliability table uses original tunnel times from verified trials
to keep earlier measurements comparable. History lists the full time
including fresh UE release separately. Old trials have no fresh UE
evidence. This exercise checks one simulated radio path, one subscription
profile type, the internet DNN and a private data host. It does not test
a physical handset, mobility or public Internet access.

## Locate a subscriber failure

After an assurance attempt, run `python3 -m core_agent.trials` or ask
the copilot “What caused the fresh UE check to fail in the N6 trial?”.
Use the original service timestamp to separate the recovered path from
the failed new connection. Review the last recorded event, the basis for
the finding and the time of the stop before removing the guest.

| Observation | First checks | Evidence to seek on a new trial |
| --- | --- | --- |
| UE received an Authentication Reject | Compare AMF, AUSF and UDM logs and confirm the test profile locally | Challenge, security mode, registration success and no new rejects |
| Initial registration failed | Check NGAP, PLMN, TAC and the allowed slice at the AMF | Successful initial registration and an additional registered UE |
| Session reject or forwarding failure after registration | Compare the requested DNN and S-NSSAI with the subscription. Check SMF selection and PFCP peers | A new PDU session at the SMF and UPF |
| Session exists without a working new tunnel | Check the distinct address and private route in the fresh namespace | The isolated route uses the new tunnel |
| HTTP check failed | Check N3 packet movement, UPF forwarding, return route and private listener | Two distinct replies while both UEs are active |
| Release or original service check failed | Check AMF context release, SMF session removal and original UE service | One active registration, session and policy, plus passing original HTTP and echo |

**Interpret the evidence carefully.** A received rejection establishes the
failed procedure. An aggregate counter increase alone cannot identify a
subscriber. Missing events, out-of-order messages or stale telemetry can
leave the cause unknown. In particular, a missing HTTP response alone
cannot distinguish a routing problem from a stopped application. Check
the [Open5GS troubleshooting guide](https://open5gs.org/open5gs/docs/troubleshoot/01-simple-issues/)
and [configuration guide](https://open5gs.org/open5gs/docs/guide/01-quickstart/).

If PDU establishment times out after registration, the guest checks for
an Open5GS AMF warning about an unsupported or unsubscribed DNN in the
slice. Only warnings received between successful registration and the
timeout qualify. The guest publishes a fixed code without the DNN or UE
identifier. The warning alone cannot distinguish a subscription mismatch
from a data network the slice does not support.

The finding never changes the guest or authorizes another attempt. The
controller keeps the outcome unverified even if the original path passed.
Inspect the evidence, clean up only the disposable guest and obtain fresh
authorization for a standalone trial. A series stays on hold for that
path until a standalone check passes.
