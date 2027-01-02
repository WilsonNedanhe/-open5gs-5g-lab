# Open5GS incident agent

The monitor reads Prometheus, compares the signals with the expected lab workload,
opens an incident and explains what to check. It watches for evidence that the
affected function has recovered. It never restarts a service, edits a profile,
sends UE traffic or executes a model response.

The [controlled repair exercises](../cloud-lab/REPAIR.md) add a separate
local command for the private N4 path or N6 echo replies. Only the selected
exercise accepts a decision. Neither the monitor nor the web server can
send repair commands. The dashboard and JSON report show the guest's
latest `repair` status when available.

The [one-use controller](../cloud-lab/REPAIR.md#preapprove-one-automatic-repair)
can preapprove a future disposable lab exercise. It acts only on a fresh,
uncontested diagnosis with two advancing measurements and a final preflight.
It requests rollback on failed tentative verification and requires two more
healthy checks after a guest commit. The agent never restores a grant from
history. Run `python3 -m core_agent.autonomy` for status only. The dashboard
and CLI JSON expose a read-only `policy` summary for the local cloud lab
when history is enabled. Demo replays and remote sources have no policy
status. The incident monitor continues to decide recovery independently.

## CoreScope dashboard

Run `python3 -m core_agent.dashboard` from the repository root and visit
[http://127.0.0.1:3100](http://127.0.0.1:3100). The interface ships with the
agent, including its [Inter font and license](web/inter-LICENSE.txt).

- **Demo lab** starts with synthetic metrics, a history of recovered incidents
  and an open authentication incident. Select a node for its role and metrics.
  The diagram describes the configured 5G architecture. Its links illustrate
  interfaces and do not measure individual packets.
- **Simulate fault** selects a new replay. Use **Simulate recovery** to advance
  virtual time to a passing observation, then **Confirm next sample** to verify
  recovery. Each replay uses a separate monitor and deterministic runbook checks.
- **Concurrent faults** includes paired registration and authentication
  failures, N4 loss followed by a PDU rejection, and simultaneous N4 and
  N6 faults with independent explanations. These are synthetic replays.
- **Incidents** shows the opening evidence, recommended check, confirmation
  progress and values at recovery. **Runbooks** lists diagnostic steps and links
  to the Open5GS references.
- **Live Prometheus** displays a background monitor that starts with the server.
  A browser refresh never advances verification. Missing telemetry appears as
  unknown. The server holds 36 samples in memory and saves open incidents
  and up to 64 recoveries locally.

For the [isolated cloud lab](../cloud-lab/README.md), start the lab first and
run `python3 -m core_agent.dashboard --cloud-lab --interval 5`. The dashboard
opens in **Live Prometheus**. Select **N4** for the SMF and UPF peer counts,
PFCP events and related incidents. Select **UE → N6** for the echo result and
**N3 traffic** for the packet counter source. The lab generates this traffic
independently of the read-only monitor. **Demo lab** remains available.

For a test with ongoing bidirectional traffic, an example server command is

```bash
python3 -m core_agent.dashboard --prometheus http://127.0.0.1:9090 --expect-data --min-ues 4
```

The server accepts the same `PROMETHEUS_URL`, `--interval`, `--min-ues`,
`--expect-data` and optional `--ai-port` settings as the CLI. The model
prioritizes checks on live incidents when configured. Use `--port` to change
the dashboard port. The built-in server has no login or TLS. Keep its
loopback binding unless using an access-controlled private preview or proxy.

## Telecom copilot

Open [Copilot](http://127.0.0.1:3100/#copilot) or choose **Ask Copilot**
on an incident. The sidebar shows the current source, aggregate counts
and recent incidents. Answers retain their observation time as the dashboard
refreshes. Use **New chat** to clear the conversation, or clear the
incident shown above the question field to ask about another event.

| Question | Evidence used |
| --- | --- |
| Is the core healthy? | Open incidents, unavailable checks, warnings and fresh measurements |
| How many UEs are registered? | AMF aggregate and measurement time |
| Why did the last N6 echo fail? | Matching incident, ranked explanations, follow-up measurements and Open5GS guidance |
| Was recovery verified? | The selected incident's confirmation count or closing measurements and duration |
| How often has this happened? | Retained recoveries of the selected type and their median duration |
| Can N4 be up while N6 fails? | Peer counts, session state, N3 traffic and private echo results |
| What happened with N4 repairs? | Prior controller outcomes and separate new-session tests |
| What is the fault risk? | Current heartbeat timeout reports, failed registrations, session setup delay, process load and the next checks |
| Which function is at risk? | Separate 15-minute AMF, SMF, UPF and PCF scores |
| Review N6 trial | Isolated trial result, diagnosis and post-commit evidence |
| Review N4 recovery reliability | Verified share, median time, most recent issue and follow-up |
| Review UPF outcomes | Recent prediction errors, shadow learning and the rapid N3 check |
| What is the UPF risk? | N3 forecast, possible causes, Open5GS checks and agreement on a separate simulation set |
| How many false alarms? | Current and shadow warning scores, excluded observations and the current calibration decision |
| How did the simulations perform? | The most recent synthetic round, missed faults, false alarms and verified recoveries |
| Any maintenance forecasts? | The most recent hour of process limits and N3 return traffic, with a 15-minute projection horizon |
| Is automation armed? | Latest local policy stage, fault observations and post-commit service checks |
| What does PFCP do? | Local protocol notes and links to Open5GS documentation |

Live answers use the observer's published data. Asking a question cannot
poll Prometheus, advance a verification, issue a command, approve a repair
or alter the audit. Missing or stale measurements remain unknown. A
passing private echo cannot establish public Internet access. The
copilot cites reviewed local guidance and provides links to the original
documentation. It does not fetch new pages during a conversation.

The dashboard keeps up to 12 turns in tab memory. Changing sources or
starting a new replay clears the chat. Refreshing the page also clears it.
An incident follow-up refers to its fault type and detection time. The
server uses that pair to look up evidence in the selected source. If the
record has left the history window, the copilot reports that it is missing.
Avoid subscriber identifiers, credentials or raw logs in questions.

### Optional model for questions

The default uses local rules. To enable language interpretation, start the
[loopback model](#optional-local-ai-triage) and launch the dashboard with
the separate `--copilot-port` option.

```bash
python3 -m core_agent.dashboard --cloud-lab --interval 5 --copilot-port 18085
```

The model receives only a submitted question and an optional previous
topic. The [classifier](model.py) accepts only a fixed intent and topic
from the model. The [answer handler](copilot.py) applies explicit telecom
terms and builds the reply from checked measurements, incident records
and runbooks. The model cannot supply a measurement, a URL or executable
instructions. If the model is busy, invalid or unreachable the copilot
uses rules and labels the fallback. The separate `--ai-port` flag controls
incident triage. Enabling the copilot alone leaves that setting unchanged.

### Question API

Send a JSON POST to the dashboard. The request body limit is 4 KiB and the
question limit is 360 characters. The API never accepts client-provided
measurements, diagnostic commands, PromQL or target URLs.

```bash
curl -fsS http://127.0.0.1:3100/api/ask \
  -H 'Content-Type: application/json' \
  -d '{"source":"live","question":"Why did the last N6 echo fail?"}'
```

For a follow-up include the previous answer's `focus` object in the new
request. Responses include `source`, `time`, `method`, `stale`, `title`,
`lines`, `facts`, `references`, `focus` and `suggestions`. Times are Unix
seconds. For a replay send `source` set to `demo`, its `scenario`, zero-based
`step` and `start` from the first frame's `time`. The server reconstructs
the specified replay independently of live monitoring.

## Run from the repository root

Python 3.10+ is sufficient. Run the replay first, then pick one live mode when
your lab's Prometheus is reachable.

```bash
# Offline replay with synthetic metrics and simulated time
python3 -m core_agent --demo

# One live observation, including a check for at least one registered UE
python3 -m core_agent --once

# Follow the lab continuously, printing JSON Lines
python3 -m core_agent --watch --interval 10 --json

# Use during an active, bidirectional traffic test with four expected UEs
python3 -m core_agent --watch --min-ues 4 --expect-data

# Check the bundled cloud lab with its dedicated N3 counters and N6 probe
python3 -m core_agent --once --cloud-lab --json
python3 -m core_agent.labcheck --timeout 180
```

The default address is `http://127.0.0.1:9090`. Set `PROMETHEUS_URL` or
`--prometheus` to a trusted HTTP(S) base URL reachable from the agent.
A cloud workspace has its own loopback. To observe a separate lab, run the
agent alongside Prometheus or use an existing private connection. Keep the
Prometheus API private. The demo needs no connection.

- `--once` exits with 0 when the enabled checks are clear, 1 for an incident
  and 2 for unknown telemetry or invalid arguments.
- `--watch` polls every 10 seconds by default. A single observation can open an
  incident. Repeated failures update the same incident. Retain the JSON
  output if you need every observation.
- `--min-ues 0` disables the registration floor for an idle lab. Data checks
  require a positive floor. Enable `--expect-data` only while generating
  traffic that should have replies. Registered UEs can legitimately be idle.
- `--demo` uses its own four-UE test with a one-UE registration floor and
  data checks enabled. It includes a missing poll and a repeated scrape.
  The replay ends with all five simulated incidents resolved.

## Incident history

The dashboard and `--watch` each save open incidents and the latest 64
recoveries in a separate `.corescope/incidents-*.json` file in the repository.
The filename depends on the Prometheus URL, workload flags, UE minimum and
which program is reading. Use one writer per profile. Choose a private
`--history-dir PATH` to separate deployments that reuse a URL, or
`--no-history` to work in memory and skip audit summaries. The CLI's
`--once`, `--demo` and the browser simulations never save incident history.

Each checkpoint includes the original detection time, aggregate evidence,
diagnosis, relevant classified events and any trial attached to the incident.
Raw logs and the rolling metrics series are excluded. On restart, the
agent restores any pending verification hold and resets confirmation counts.
Both recovery measurements must postdate the restart. Duration includes
monitoring gaps. A corrupt checkpoint is left untouched. Monitoring continues
in memory and the storage status appears in **Incidents** and CLI output.

In **Incidents → Recovery history**, select **Recovered incidents** for
counts and median time to verified recovery by fault. With `--cloud-lab`
and the local Prometheus endpoint (`127.0.0.1` or `localhost` on the HTTP
port specified by `LAB_PROM_PORT`, default 9090), the agent also reads
`repairs.jsonl` in its history directory. The [local controller](../cloud-lab/REPAIR.md)
writes this audit to the default directory. The summary covers up to 100
prior approvals from the last 2 MB and excludes the current guest trial.
It counts a commit only after two advancing verification records, a commit
request and guest confirmation. A confirmed rollback is separate.
Missing confirmation stays unconfirmed even if the lab later recovers.
New PDU session checks have their own outcome. These records include
development drills and guide the next check. They cannot approve changes.

## Predictive maintenance

Open **[Forecasts](http://127.0.0.1:3100/#forecasts)** in CoreScope. Select
a signal to see its most recent uninterrupted history, planning threshold,
trend, recommended checks and verification criteria. The dashed purple line
appears only when the estimated crossing is within 15 minutes. Times refer
to completed observations. A forecast cannot open an incident, approve a
change or execute a repair. The monitor and the local repair controller
continue to check service independently.

Try **SMF capacity** or **N3 return traffic** at the bottom of the page.
Either choice switches to **Demo lab**. Step forward seven minutes to
observe the threshold crossing, simulate improvement, then verify another
minute. The scenarios use the same estimator as the live lab. Each step
reveals only data available at that point. Switch back to **Live Prometheus**
to resume viewing the cloud lab.

### What the agent checks

| Signal | Planning threshold | Preventive review | Evidence of improvement |
| --- | --- | --- | --- |
| Open file descriptors for AMF, SMF, UPF or PCF | 80% of the individual process limit | Compare sockets, peer churn and the relevant UE or session count. Inspect the function's own log before planning maintenance. | Two successive non-increasing readings below 70% of that limit |
| N3 egress rate divided by ingress rate | 50% of its earlier median ratio under comparable load | Check offered traffic, both ends of the GTP-U tunnel and the private N6 return path. | Two successive non-decreasing readings at or above 80% of the original ratio, with steady ingress |

These are engineering rules for the single-guest exercise. Open5GS provides
[metrics guidance](https://open5gs.org/open5gs/docs/tutorial/04-metrics-prometheus/)
and [troubleshooting checks](https://open5gs.org/open5gs/docs/troubleshoot/01-simple-issues/).
The thresholds are local assumptions. A file descriptor can represent a
socket, file or another resource. An increase alone cannot identify a leak.
Asymmetric traffic is common. A ratio of 70% means 70 outbound packets
per 100 inbound packets in aggregate. It cannot establish packet loss.

### How the projection works

With `--cloud-lab`, the dashboard observer and CLI each make at most one
fixed Prometheus range request per completed minute. It covers 60 minutes
at one-minute resolution. Each scrape target must have at least ten
successful scrapes in a minute with no observed failures. Each job is
expected to have one instance. The reader rejects multiple instances,
ambiguous series, malformed timestamps and non-finite values. The query
has a two-second Prometheus timeout and a three-second HTTP timeout.

- The first 20 minutes provide a reference. The next 10 estimate the
  slope using the median of all pairwise slopes (Theil–Sen). A second
  rolling estimate takes one more minute, so confirmation requires at
  least 31 comparable minutes. The estimator runs again on the available
  history after restart.
- A projection requires at least seven of nine recent intervals to move
  toward the threshold, a net change of at least five percentage points
  for descriptors or 10% of the N3 reference for traffic, and a crossing
  within 15 minutes. Two consecutive qualifying estimates establish a
  warning. Observed threshold crossings can also trigger review without
  a preceding forecast. The N3 reference stays fixed during a watch.
- Failed or sparse scrapes, changed process identity or limits, and
  repair exercises interrupt the relevant history. N3 also needs positive
  rates, a working UE probe, both PFCP peers, unchanged UE and session
  counts, and ingress within 20% of its median. Its earlier ratio must
  stay within 20% of the reference.
- A live incident, an exercise or stale current evidence pauses the
  assessment. A live workload change invalidates a cached assessment
  immediately. A failed history request leaves the forecast unavailable
  until a later query. Neither case can reuse an old forecast as current.
  A cleared watch remains visible for up to five minutes in the replayed
  hour. Distinct measurements drive confirmation. Browser visits do not.

The CLI and dashboard JSON expose `prevention` separately from the
existing short-range N3 `forecast`. The once-only exit code reflects
current service health. To inspect the live cloud lab or replay a longer
interval, run from the project root with the same Prometheus endpoint.

```bash
python3 -m core_agent --once --cloud-lab --json
python3 -m core_agent.backtest --hours 6
```

The backtest accepts 1–12 hours. It uses a bounded request per hour and
evaluates each minute using only the preceding hour through that minute.
The first 30 minutes are warmup. It checks whether the original threshold
was observed within 15 minutes of the first forecast during each watch.
`assessed` counts comparable minutes. `crossed` counts confirmed crossings,
`elapsed` counts completed windows without a crossing, and `incomplete`
counts interrupted or unfinished windows. `median_lead_min` covers
confirmed crossings only. A quiet backtest gives no estimate of warning
precision or the fraction of faults caught. The backtest does not replay
the live incident monitor or write any incident, approval or repair data.

## Multi-signal fault risk

Open **Forecasts → [Fault risk](http://127.0.0.1:3100/#risk)** in the
cloud lab, or ask the copilot “What is the fault risk?” The CLI exposes
the same result in `prevention.risk` when started with `--cloud-lab`.
The advisory is a rule for the next 15 minutes. It does not estimate a
probability, open an incident, change an approval or run a repair.

Select **N4 association** or **Registration** under **Try a replay** to
walk through the five steps. The first pair of signals triggers a watch.
A second reading supplies new evidence. The simulated monitor detects
the failure five minutes later. One healthy observation starts verification
and a second closes the incident. The dashboard separates this recovery
evidence from the earlier risk assessment. Select **Live Prometheus** to
return to the running lab.

### What counts as a signal

The following thresholds are lab settings. They have not been calibrated
for an operator network. The agent compares six consecutive completed
minute readings spanning five minutes. It needs a seventh reading to
confirm a warning. Each history strip shows up to seven such assessments.

| Signal | Elevated when | How to interpret it |
| --- | --- | --- |
| PFCP heartbeat | At least one explicit timeout report from SMF or UPF in five minutes | Both functions can log the same interruption. Zero reports gives no measurement of heartbeat round-trip time. |
| Registration | The simulated UE logs at least two failed initial registration attempts in five minutes | Retries can come from the same UE. Requests without a success in the same window are insufficient to infer failure. |
| PDU setup | The most recent measured time from a UE request to its accept is at least one second and less than five minutes old | The guest pairs only unambiguous observations. An idle UE has no recent timing. |
| Process load | Two successive minutes on the same function with CPU at or above 75% of one core, descriptors at or above 80% of the process limit, or resident memory up at least 25% and 16 MiB from the start of the window | AMF, SMF, UPF and PCF measurements together count as one signal. Expand **Process measurements** to inspect the values. |

Two different signals must remain elevated across consecutive assessments.
One must supply fresh evidence, such as another timeout, another failure,
a newly timed setup, or another high process reading. Two overlapping
windows containing only the same old events cannot confirm a warning.
A single elevated signal remains on watch. When there is insufficient
coverage, missing and idle measurements stay visible as gaps.

The historical request includes scrape counts, target timestamps and
counter reset checks. A missing probe, stale measurement, exercise,
failed scrape or changed process start time interrupts the window.
The live assessment also pauses during active incidents, stale telemetry
and workload transitions. Its status is independent of the longer
descriptor and N3 forecast warmup.

### Comparing warnings in the simulator

Run `python3 -m core_agent.simulation --benchmark 42` to compare the
existing fault predictor with **Either warning**. This column counts a
single positive when either the selected model warns or the advisory
rule confirms a warning. The comparison uses the same held-out cases,
exclusions and outcomes. It does not change training or validation.
There is no probability score for this combined decision.

The additional synthetic channels use only the history before the
decision, with a separate random stream. A directional change of 15
percentage points between the medians of the first and last three of
the ten recent samples permits multiple stress signals. Smaller changes
permit at most one extra signal. The generator supplies no direct data
about the future outcome to the advisory. This stress test measures how
the rule behaves when extra indicators accompany a trend. It cannot
establish independent predictive value on a live network. Abrupt cases
without a precursor remain difficult to predict.

## Function forecasts

Select **Forecasts → [Functions](http://127.0.0.1:3100/#functions)** or ask
the copilot “What is the SMF risk?” Four independent logistic regression
models estimate the risk of different events over the next 15 minutes.
They use six completed minute readings from the existing cloud lab range
request. The dashboard and CLI expose them in `prevention.functions`.
Each runbook includes Open5GS documentation and checks for other causes.
A contribution explains why an input raised a score. It cannot establish
which component caused a service problem.

| Function | Event being forecast | Service evidence |
| --- | --- | --- |
| AMF | Registered UE count reaches zero | Failed initial registration attempts in five minutes. Retries can come from one UE. |
| SMF | PDU session count reaches zero while UEs remain registered | Latest valid UE request-to-accept duration and PFCP heartbeat timeout reports. Idle setup timing contributes no pressure. |
| UPF | N3 egress stops with positive ingress and an active session | Fall in the N3 egress-to-ingress ratio and PFCP timeout reports. Ingress must stay within 20% of its median. |
| PCF | Policy session count reaches zero while a PDU session remains active | Increase in SM policy association requests compared with successes. Only a positive difference contributes pressure. The counts cannot pair individual requests with responses. |

All four use the selected process's CPU, open descriptor share and resident
memory. The lower of the last two CPU and descriptor readings is scaled
from 40% to 90%. Memory growth is the lower of the two latest values minus
the first reading, divided by the larger of 16 MiB or 25% of that first
reading. Values are clipped to the range from zero to one. The service
inputs reach full scale at four registration failures, a two-second setup
(starting at half a second), three PFCP reports, a 50% return ratio decline
or a difference of four policy requests. The ratio compares the larger of
the last two ratios with the median of the first three.

The PCF query reads `fivegs_pcffunction_pa_sessionnbr`,
`fivegs_pcffunction_pa_policysmassoreq` and
`fivegs_pcffunction_pa_policysmassosucc`. It checks scrape coverage,
freshness and counter resets before combining series per instance. The
dashboard keeps the PCF policy runbook separate from a failed PCF scrape.
A zero policy count needs investigation. It can result from normal releases
and does not prove the PCF process failed.

### Scores and confidence

Scores are displayed on a 0–100 scale. Below 25 is low, 25 to under 50 is
watch, and 50 or higher is elevated. Each score has its own target. They
do not add up to 100. Models use fixed synthetic weights. The displayed
score is a relative indicator with **unknown live accuracy**. Missing
inputs, a process restart, invalid timing, a changed workload or a lost
probe suppress affected forecasts. Current incidents and repair trials
pause live assessment. The dashboard labels unavailable results and
never treats missing evidence as zero risk.

The confidence figure is the fraction of correct binary decisions among
simulated calibration examples for the same function and 25-point score
band. A score of 50 or higher predicts the event. For example, a high
agreement rate in a low band counts correct predictions of no event.
The UI shows the count and an approximate 95% Wilson interval when at
least 30 examples are available. Paired scenarios and simulator assumptions
limit interpretation. The interval cannot account for differences between
simulation and live deployment.

These scores have no role in incident detection, approvals, repair or
recovery decisions. **Validation** has separate views for combined
warnings and individual function predictions. **Simulation lab** trains
its own model. The four function models keep their original weights.

### Replays and reproducibility

Choose AMF, SMF, UPF or PCF under **Replay a prediction**. The original
forecast stays fixed while the scenario advances five minutes to the
event and then through two independent healthy readings. The first three
replays exercise the same monitor used for live service incidents. The PCF
replay checks only the simulated gauge with an active PDU session. Service
health requires a separate policy transaction check. Select **Live
Prometheus** to return to the lab.

```bash
python3 -m core_agent --once --cloud-lab --json
python3 -m core_agent.function_study --models
python3 -m core_agent.function_study
python3 -m core_agent.function_study --audit
```

The last three commands run offline and print JSON. The first offline
command reproduces `core_agent/function_weights.json` without modifying
it. Each model fits 3,420 examples using 24 seeded passes with nonnegative
feature weights. A separate 2,280 examples provide calibration counts.
The test and audit use different seeds with 1,900 scored examples and
100 interrupted examples excluded per function in each run.

Each evaluation includes 700 challenging cases per function, including
sudden faults, isolated spikes and paired histories with different future
outcomes. The reported `challenge_subset` is included in the main total.
The remaining 1,200 cases simulate varying service and process pressure.
Future pressure follows a noisy drift and can cross a simulated limit.
The templates, pressure coupling and event frequencies are engineering
assumptions. No subscriber records or live incident outcomes are used
for training. The test and audit sets measure behavior under those same
assumptions. Results cannot establish production precision or recall.

## Function validation

Choose **Forecasts → Validation → [By function](http://127.0.0.1:3100/#outcomes)**
or ask “Review UPF outcomes”. The cloud dashboard records observations
without a browser connected. Use one writer per source and history directory.

```bash
python3 -m core_agent.dashboard --cloud-lab --interval 5
# Read the saved outcomes in a separate terminal
python3 -m core_agent.function_validation --json
# Run a synthetic study offline
python3 -m core_agent.function_audit
```

The dashboard returns `function_validation` in `/api/live`. The CLI reads
the dashboard checkpoint, with matching `--history-dir`, `--prometheus`
and `--min-ues` settings. It marks data older than 30 seconds stale.
The file `.corescope/functions-v*-*.json` separates model versions,
sources and workloads. It contains pending scores, the last 96 completed
windows per function and lifetime counts. A short restart resumes pending
scores. Unreadable history stays untouched and the dashboard labels the
session. A failed atomic save is retried at the next poll. With
`--no-history`, all observations stay in memory.

### Which forecasts count

Each function starts a 15-minute observation when a current forecast
is available on a clear poll. The first score at or above 50 can replace
an unfinished lower score. An elevated prediction stays fixed until it
closes or loses coverage. This samples non-overlapping windows for each
function. It does not score every minute or every incident.

The [four targets](#function-forecasts) are measured from later samples.
AMF requires zero registered UEs. SMF requires zero PDU sessions with
registration intact. With both registration and a session present, UPF
requires a zero one-minute N3 egress rate with positive ingress, and
PCF requires a zero policy session gauge. These are service indicators.
Confirm PCF behavior with an independent policy transaction. A passing
scrape alone cannot verify recovery.

A target needs fresh evidence after issuance and within the deadline.
A negative outcome needs every required measurement through the full
horizon. Poll gaps over 20 seconds, readings older than 15 seconds, failed
scrapes, missing dependencies, uncertain event timing and detected lab
exercises exclude affected observations. An early N3 observation also
blocks a new UPF prediction while the stall is under investigation.

**Original** scores the frozen model. **Shadow** tests a local adjustment
from earlier completed windows for that function in the same 25-point
score band. It needs eight examples, including two events and two clear
outcomes. On a 0–1 scale, the adjusted score is
`(8 × original + earlier events) / (8 + earlier examples)`.
Both decisions are frozen before the outcome is observed. Unpaired
archived incidents contribute diagnostic context only. The incident
summary filters recognized exercises and repair records. The dashboard
shows hits, false alarms, misses, correct negatives, precision, recall,
median lead on hits and mean squared probability error (Brier score,
lower is better). Undefined rates stay blank. No score can approve
a repair, change an alert threshold or close an incident.

### Sudden loss of N3 returns

The rapid check compares paired guest N3 RX and TX packet totals at
distinct probe measurement times. Two intervals of bidirectional traffic
establish a baseline. The detector flags a stall after at least two
one-way intervals spanning ten seconds with at least three incoming
packets in total. Recovery requires two fresh bidirectional intervals.
Idle senders, stale probes, counter resets and changes in UE or session
counts invalidate the baseline. This check assumes a bidirectional
lab workload. A brief stall can resolve before the one-minute egress
rate reaches zero. It does not isolate the cause to the UPF.

**Replay N3 outage** simulates a low forecast, a stall seen at ten seconds,
a zero one-minute egress rate at 60 seconds, and recovery checks at 65
and 70 seconds. The prediction remains a miss. The offline audit uses
separate seeded scenarios and an idealized trailing packet window. Real
detection time depends on workload and scrape timing. Replay and audit
data never enter live history.

## Configuration checks

Open **Forecasts → Validation → [Configuration](http://127.0.0.1:3100/#configuration)**
or ask the copilot “Review N6 configuration”. Select the main lab, an
isolated guest or one of five labeled examples. Each issue includes the
observed settings, the expected values, a suggested correction and the
service checks to repeat. The examples use the same comparison code.

On the trusted Docker host, run from the repository root.

```bash
python3 -m pip install -r cloud-lab/requirements.txt
python3 -m core_agent.configcheck --scope lab
python3 -m core_agent.dashboard --cloud-lab --interval 5 --config-interval 120
```

Use `--scope n4` or `--scope n6` for a prepared trial. The CLI prints JSON
and exits with 0 when every check passes or 1 when blocked or unavailable.
The optional dashboard worker checks only the main local lab every 60–240
seconds. It requires history and loopback Prometheus on port 9090. A page
visit or copilot question never starts a scan. The server revalidates
`.corescope/config-{scope}.json` for `/api/live` and drops the comparison
after five minutes. A repair always takes a new reading for its guest.

| Check | Evidence required in the bundled lab |
| --- | --- |
| Subscriber | The generated UE matches its synthetic test account and its MongoDB subscription is active. |
| PLMN | UE and gNB MCC and MNC match a PLMN present in AMF GUAMI, TAI and PLMN support. MNC digit count matters. |
| Tracking area | The AMF serves the gNB TAC on the same PLMN. |
| Slice | SST and optional SD agree across the UE session, configured and default NSSAI, gNB, AMF, NSSF and subscription. |
| DNN | The requested APN is allowed on that subscription slice and served by IPv4 pools at both SMF and UPF. |

This checks one non-roaming IPv4 session per UE in the supplied lab
templates. The reader uses the generated UERANSIM profiles, Open5GS boot
files and selected live MongoDB fields. It does not inspect runtime edits
inside the VM, compare authentication keys, or cover general roaming,
multiple UE sessions or implicit DNN selection. Keep configuration
snapshots private. They contain network names and settings. Only the
identity comparison result is stored, without subscriber identifiers,
keys or raw YAML. Recovery still needs measured registration, PDU setup
and application service. See the [Open5GS quickstart](https://open5gs.org/open5gs/docs/guide/01-quickstart/)
and [troubleshooting guide](https://open5gs.org/open5gs/docs/troubleshoot/01-simple-issues/).

## Configuration drift

Open **Forecasts → Validation → [Drift](http://127.0.0.1:3100/#drift)**.
Use the [configuration checks](#configuration-checks) setup above. A local
dashboard with history reads the main lab snapshot on every telemetry
poll. Use `--config-interval 120` for ongoing scans. A manual
`python3 -m core_agent.configcheck --scope lab` also supplies a reading.
The browser, copilot and simulated examples cannot trigger a scan.

### Establish the reference

All five settings checks must agree. Two healthy service observations
after the same scan must have advancing measurement times and increasing
N3 packet counters in both directions. CoreScope requires all four NF
scrapes, both PFCP peers, one UE, one PDU session, one policy session,
zero observed authentication rejects, bidirectional N3 rates and a passing
N6 echo. Readings must be at most 15 seconds old and the two observations
at most 30 seconds apart. Incomplete evidence resets the pending check.
Exercise activity pauses tracking. Remote sources, dashboards without
history and the isolated N4 and N6 guest profiles cannot seed a reference.

The reference stays fixed even if two compatible settings change together.
The comparison covers 17 fields, including UE, gNB, AMF and NSSF slice
settings, subscription slice and DNN pairs, and the SMF and UPF DNN lists.
Reordering or repeating entries in a membership list has no effect.

### Investigate a change

The drift notice links to the previous and current values. For each changed
field, CoreScope substitutes its reference value in a private copy of the
current model and reruns the comparisons. A rollback suggestion requires
a mismatch to clear without introducing another mismatch. Check subscription
authorization with the operator before restoring access. A compatible
change stays visible for review. The tool never edits a live configuration,
grants access, approves a repair or changes the incident verdict.

| Observed mismatch | Potentially related incident |
| --- | --- |
| Subscriber identity or status | Registration failure, or authentication failure with a timed UE rejection |
| PLMN or tracking area | Registration failure |
| Slice or DNN | Loss of PDU sessions |

CoreScope records a link only when a specific field passes the substitution
test and its new value was seen strictly before the failed measurement
and any relevant rejection evidence. A recent healthy sample must precede
the failure. A five-minute limit applies to both scan freshness and the
age of the observed change. An identical scan cannot renew its first
observation. A missing scan, ambiguous ordering or a long observation gap
limits the conclusion. A sampled change time is an upper bound on when
the edit happened. Timing alone cannot establish causation.

Open a linked incident or ask “Review configuration drift” or “What changed
before the last PDU session failure?” Try **DNN**, **Tracking area**,
**Compatible**, **Late scan** and **Restored** in the Drift view. The
examples use an in-memory tracker with simulated time. They never enter
the live history.

### Verify recovery and retain evidence

After a return to the reference, CoreScope waits for the incident monitor
to clear and requires two healthy observations again. A restored reference
records the service check times. Verify fresh access and application traffic
separately when required by the runbook. The reference covers the monitored
workload. A new subscriber still needs a separate registration and PDU test.

The local `/api/live` response includes `drift` with the current state,
baseline summary, differences, history and incident links. CoreScope keeps
the reference and up to 12 observation periods with up to eight incident
links per period in `.corescope/drift-v1-*.json`, scoped to the dashboard
source and workload. The checkpoint is private. It stores validated
network settings and timestamps without subscriber IDs, keys or raw YAML.
It survives restarts. Pending service checks start over. A damaged checkpoint
is preserved and shown as unavailable.

After an approved permanent change, stop the dashboard, archive the
matching drift checkpoint outside the history directory, and restart it
with the same settings. Collect a fresh comparison and check the two
service observations before relying on the new reference. Keep the old
checkpoint for investigations. Leave the incident and repair journals intact.

## Repair plans

Open **Forecasts → Validation → [Repair plans](http://127.0.0.1:3100/#remediation)**
or ask the copilot “Review the repair plan.” Use the [drift setup](#establish-the-reference)
to establish a healthy reference. The dashboard automatically compares the
current scan and searches for a unique smallest correction. It tries up
to three changed fields together, substituting their verified values in a
copy and repeating all five configuration checks. A compatible difference
can remain in the proposed settings. Ambiguous results, larger repairs,
identity changes and subscription changes require manual review.

Check the affected UE, cell or shared core, confirm which settings were
intentional, and retain the pre-change values for rollback. A passing
comparison only establishes consistency. It cannot establish the cause
of a fault or prove that service works.

### Verify a proposal in isolation

Run from the repository root with the [cloud lab](../cloud-lab/README.md#rehearse-a-configuration-change)
images and configuration reader available. The default command reads the
dashboard's local history for `http://127.0.0.1:9090` and shows a proposal.
An operator can request a rehearsal explicitly.

```bash
python3 -m core_agent.rehearsal
python3 -m core_agent.rehearsal --run
```

Use `--example dnn` with either command for the synthetic input. The other
examples are `tac`, `combined`, `core`, `subscription` and `compatible`.
The last two produce no executable test. The dashboard and copilot never
start a guest. The controller only supports targets matching the bundled
single-UE template across all 17 fields. It refuses custom targets. The
controller checks the guest's boot settings and projected subscription
against the target before and after the two service observations.

For an otherwise standard profile changing from `labtest` to `internet`,
the controller first reproduces the fault. It requires registration, an
AMF warning, both N4 peers, zero authentication rejects, zero UPF sessions
and zero completed UE setups. Open5GS can omit the SMF session series
until the first session succeeds. Missing measurements alone never count
as zero. Other eligible plans test only the proposed target on a fresh boot.

The corrected guest must register a UE, establish a PDU session with an
UPF session, and return two distinct private HTTP payloads through the UE
tunnel. Two further observations require healthy network functions, one
registered UE, one PDU session, one policy, both PFCP peers, N6 echo and
advancing N3 packet counters in both directions. All measurement times must
advance. Cleanup must succeed and the plan must remain current.

### Review the evidence

The private `.corescope/rehearsal-*.json` files hold a plan fingerprint
and numeric evidence. The dashboard rechecks the measurements and accepts
a result for 15 minutes. A new attempt invalidates the previous result.
The fingerprint covers the source, reference checks, change period and
all normalized settings before and after the proposal. Example results
remain separate from live plans. An expired, incomplete or unrelated
result cannot qualify a plan for review.

The dashboard moves a plan to **Ready for operator review** only when
every proposed field has a time-ordered link to a still-failing procedure
and the isolated verification passed. No deployment or live rollback is
performed. After an operator-approved correction, confirm the latest scan
and [verify service in the main lab](#verify-recovery-and-retain-evidence).
If service regresses, stop the rollout, restore the saved settings under
the operator's change procedure and repeat verification.

## Recovery trials

Open **Forecasts → Validation → [Recovery trials](http://127.0.0.1:3100/#trials)**
or run `python3 -m core_agent.trials` to inspect the local controller's
latest N4 and N6 results. These trials run on separate Open5GS guests.
The controller freezes the combined forecast and four function scores
before the first intervention. It saves fault evidence, temporary checks,
post-commit verification and two independent HTTP responses through the
existing UE tunnel. A later UE echo and packet movement in both directions
must also pass. The data stays outside the normal validation checkpoints.

See [isolated recovery trials](../cloud-lab/TRIALS.md) for preparation,
authorization, withdrawal and cleanup. The browser and copilot can only
read these results. The local dashboard publishes sanitized summaries in
`/api/live` under `trials`. Active attempts older than 30 seconds without a
controller update are shown as interrupted.

### Fresh UE assurance

When a local operator opts in with `--assure`, the controller verifies
new access after confirming the original tunnel. The dashboard shows
authentication, registration, PDU and HTTP checks, then release and a
final original-UE service check. Ask “Review N4 fresh UE assurance”.
Older trials have no such evidence. The optional `trials.<scope>.access`
record contains event times, two dual-UE observation times and the final
probe time. No subscriber identifiers are needed in the report.

See [fresh UE assurance](../cloud-lab/TRIALS.md#verify-service-for-a-fresh-ue)
for commands and the evidence required. The reliability summary records
`fresh_attempts` and `fresh_verified` separately. The existing median and
slowest times continue to cover original service on verified attempts.

### Subscriber fault localization

Ask “Why did the new UE fail in the N6 trial?” or open **Recovery trials**.
For a completed, unverified fresh UE check, CoreScope separates the initial
N4 or N6 fault from the later subscriber problem. The controller stores an
optional `access.failure` with a validated code and timestamp. It keeps raw
NAS lines, credentials and identifiers out of the report.

The CLI and local dashboard derive `trials.<scope>.diagnosis` from that
record. The finding includes the affected stage, supporting observation,
last event, areas to investigate, recovery criteria and Open5GS sources.
An AMF counter alone cannot establish which UE received a reject.
Incomplete telemetry or a timeout leaves the cause unresolved. An active,
withdrawn or interrupted check never produces a subscriber diagnosis.
History groups recurring failures by stage and code. Verified service
still requires every fresh UE check to pass.

Open **Explore subscriber faults** to review synthetic examples from the
same rules. They are delivered separately in `/api/config` and never
enter the trial history, training data or controller. See the
[operator guide](../cloud-lab/TRIALS.md#locate-a-subscriber-failure).

### Recovery reliability

On the same page, expand **History** for N4 or N6. Each path shows the
last 32 completed controller attempts, the number of confirmed injections,
the number fully verified, median and slowest verified times, and the
current verified streak. Unconfirmed outcomes remain visible even when
the guest watchdog later restores service. Inspect the most recent issue
and how many times that outcome and reason occurred together. The next
check comes from fixed guidance for that failure. A failed attempt pauses
repeated testing on that path until a fresh standalone trial verifies it.

Use `python3 -m core_agent.resilience` for the read-only report or ask
“Review N6 recovery reliability”. The local dashboard adds `resilience`
to `/api/live` only under the same conditions as `trials`. It exposes the
most recent series, path totals and sanitized outcomes. It omits guest
identifiers, approval identifiers, resource labels and raw journals.
Neither the copilot nor the web API can start, resume or withdraw a series.
See [repeat recovery trials](../cloud-lab/TRIALS.md#repeat-recovery-trials)
for the local command, scope limits and stop behavior.

## Prediction validation

Open **Forecasts → [Validation](http://127.0.0.1:3100/#validation)** on
the cloud lab dashboard. **Current** scores the multi-signal fault warning.
**Shadow** records what a stricter rule would have decided at the same
instant. Until a rule qualifies, both columns use the current rule.
The comparison has no authority to open an incident, change an alert,
approve a repair or verify recovery.

The dashboard collects observations without a browser connected. Run
one dashboard writer for each source and history directory. The following
commands start the observer and inspect its checkpoint from another terminal.

```bash
python3 -m core_agent.dashboard --cloud-lab --interval 5
python3 -m core_agent.validation --json
```

Match the dashboard's `--prometheus`, `--min-ues` and `--history-dir` if
overridden. The reader marks snapshots older than 30 seconds stale.
The dashboard saves the pending decision, last 192 scored windows, last
12 exclusions and lifetime counts in a source-specific
`.corescope/validation-*.json` file. A short restart resumes the same
window. A damaged checkpoint stays untouched and the dashboard reports
that only the current session is available. With `--no-history`, validation
runs in memory and the CLI cannot read that session.

### What gets scored

- One 15-minute observation can be open at a time. It begins while the
  service is healthy. A new warning replaces an unfinished quiet observation.
  Repeated warnings keep the first warning's time and votes. This measures
  warning episodes, so recall covers only faults during eligible observations.
- The first newly opened registration, authentication, N4 association,
  session, N3 traffic or N6 reachability incident closes the window.
  The monitor must see new evidence after the decision and detect the
  incident by the deadline. A hit means a service fault followed a warning.
  The score cannot establish which symptom caused that fault.
- A quiet window includes a watch without a confirmed warning. It requires
  coverage of the risk signals, allowing an idle UE with an older paired
  setup measurement. A clean outcome requires every monitored measurement
  to reach the end of the window. A warning then counts as a false alarm.
  When coverage catches up, the same poll can start the next eligible
  observation without waiting for a new forecast minute.
- The observer excludes controlled exercises, failed function scrapes,
  missing or stale measurements, polling gaps over 20 seconds and uncertain
  incident timing. Both five-minute assessments must start after a logged
  exercise ends. Required live readings must be at most 15 seconds old.
  Returning service still needs the monitor's usual recovery checks.

The table covers the retained scored windows. Precision divides hits by
warnings and recall divides hits by observed faults. A dash means there
is no denominator or no observed lead time. Median lead measures the time
from the frozen warning to monitor detection on hits. The validation JSON
reports `lead` in seconds. `stricter_cases` counts scored windows that
actually used a stricter shadow rule.

### How calibration works

Each group of 48 scored windows is split chronologically. The first 24
select one candidate and the next 24 check it once. Each half needs at
least four faults and eight clear outcomes. These are lab settings.

Each candidate changes **one** requirement. The choices are two PFCP
timeout reports, three registration failures, a 1.5-second setup time,
two fresh signals or three persistent signals. A raised threshold must
hold in both original readings for that signal to count. The other
signals can still establish a warning. A candidate can only remove a
warning that the current rule issued.

The selection step chooses the largest reduction in false alarms among
candidates that retain every current hit. The later check also requires
fewer false alarms with every hit retained. A passing rule applies only
to subsequent shadow observations. If it misses a fault anticipated by
the current rule, the shadow returns to the current rule. Each new group
of 48 gets a fresh decision. There is no automatic promotion to live use.

Use **Replay calibration** or `python3 -m core_agent.validation --demo` to
walk through four scripted stages, including a missed N4 fault. The replay
uses separate in-memory data. For a wider synthetic comparison, the
`calibration` section of `python3 -m core_agent.simulation --benchmark 42`
scores each case before using its outcome in a later calibration batch.
It starts from **Either warning**, always preserves a learned-model warning
and can filter the additional multi-signal warnings. Synthetic faults
include failed function scrapes. Live validation excludes those because
a failed scrape alone cannot prove a service outage. These two sets of
scores therefore cover different targets and must stay separate.

## Simulation lab

Use **Forecasts → Simulation lab** to compare a maintenance forecast with a
separate model that estimates the risk of a monitored fault. Select a signal
and a scenario, hide the outcome, then reveal the next 15 minutes and two
recovery observations. The trace shows the last 15 of the 45 input minutes.
The vertical line marks the decision. Open the linked runbook for the
relevant Open5GS checks. You can also ask the copilot “How did the
simulations perform?”

From the repository root on Linux, run a batch or opt in to scheduled rounds.

```bash
# Train six rounds, or continue from the last local checkpoint
python3 -m core_agent.simulation --rounds 6

# Inspect the latest round without training
python3 -m core_agent.simulation --json

# Start a dashboard that trains every 15 minutes while running
python3 -m core_agent.dashboard --simulation-interval 900

# Reproduce 42 rounds from the initial weights in memory, without writing a checkpoint
python3 -m core_agent.simulation --benchmark 42
```

You can append `--simulation-interval 900` to an existing dashboard launch
command. The minimum interval is 60 seconds. A worker checks for a due
round every 15 seconds. After a pause it runs at most one overdue round.
With scheduling off, the dashboard can still display results from the CLI.
Both commands use `.corescope/` unless you specify the same `--history-dir`
for each. `--no-history` disables the simulation view and cannot be combined
with scheduled training. Training uses a POSIX file lock.

`GET /api/simulations` returns the last completed summary and test cases.
The API cannot initiate rounds or supply labels. The simulator generates
all its inputs locally. It has no Prometheus, language model, network fault
injection or repair calls. It never uses subscriber data. Only the
simulator reads the learned weights. The live estimator, monitor and
repair policy operate independently.

### How to interpret a round

Each round covers AMF, SMF, UPF and PCF descriptor usage and the N3
egress-to-ingress ratio. Eight scenarios per signal cover steady load,
a spike, steady and irregular pressure, early relief, a threshold crossing
without a fault, abrupt failure and a telemetry gap. These are scripted
conditions with randomized values and onset times. A case with no visible
precursor can resemble healthy operation.

| Question | Prediction at minute zero | Outcome measured through minute 15 |
| --- | --- | --- |
| Will the planning threshold be reached? | The existing maintenance estimator issues a forecast | The generated trace reaches 80% of the descriptor limit or falls to half the reference N3 ratio |
| Will the monitor open an incident? | Estimated probability of at least 50% | An independent monitor detects the scripted failed metrics scrape or loss of N3 egress |

A scrape failure confirms loss of metrics access only. Descriptor usage
in these cases is the underlying generated trace, even while a scrape
fails. The simulator schedules faults explicitly. It cannot establish
whether descriptor pressure caused a failure. Each incident needs two
distinct healthy observations for recovery. Coverage gaps and disagreements
between the injection and monitor event are excluded from scoring and
training. Recovery is reported separately from prediction accuracy.

The learner makes one shuffled logistic regression pass over 80 training
cases per round, normally 70 after exclusions. Its inputs are the existing
forecast flag, distance to the boundary, directional slope and recent
variation around the slope, plus a constant. The initial weights give
about 80% risk with a forecast and 20% otherwise. Only training cases
update weights. The candidate replaces the selected simulator model only
if it lowers the Brier score on 40 separate validation cases with no
increase in misses or false alarms. Otherwise the previous selection
remains active while training continues from the candidate.

Only after selection does the simulator generate 40 held-out test cases,
normally 35 scored. The splits use separate seeds within the same scenario
families. The Brier score is mean squared probability error, where lower
is better. Precision is the fraction of warnings followed by the target.
Recall is the fraction of observed positives anticipated. Median lead uses
correct positive predictions only. Undefined measures appear as a dash.

The benchmark compares the selected model at each round with the unchanged
initial model on the same cases. It pools the test outcomes and breaks
them down by scenario. A lower probability error can coexist with more
misses. These results describe synthetic tests only. Use the historical
backtest separately for observed threshold forecasts.

The versioned `simulation.json` checkpoint contains numeric weights, counters
and the latest 12 score entries. Updates replace the file atomically under
`simulation.lock`. Test traces are regenerated from the round and seed on
restart. If the file fails validation, the worker leaves it untouched and
reports results unavailable. Inspect the file locally or use a new history
directory for an independent experiment.

## N3 early warnings

Choose **Demo lab → Simulate fault → Declining traffic before a fault**.
Inspect the two packet rates, select **Simulate traffic loss**, then step
through both recovery observations. The synthetic rates fall by 63% in
one direction. The warning precedes the simulated loss by five seconds.

With `--expect-data` or `--cloud-lab`, the agent uses 12 distinct, healthy
N3 rate observations at constant registered UE and PDU session counts.
The first eight readings must be within 20% of their median. Four readings
spanning at least ten seconds must then fall consecutively to half the
baseline or less. The opposite direction must remain within 20% of its
own baseline. A warning appears only if the median recent slope projects
zero within 60 seconds. Missing checks, active incidents, pending repairs,
restarts or sampling gaps over 30 seconds reset the window.

The estimate assumes steady offered traffic. One-minute rate smoothing
and demand changes can alter the estimate or hide a loss. Check the traffic
generator and both tunnel endpoints. A warning alone cannot open or clear
an incident. If the next fresh measurement confirms a matching one-way
loss within 30 seconds, the incident records the observed warning lead time.

## How to interpret an incident

The [runbooks](runbooks.py) contain reviewed, offline summaries from the official
Open5GS guides. Every opening event includes observations, possible checks, the
recommended first check, recovery criteria and source links. The following
thresholds are **lab policy**. Open5GS supplies the diagnostic guidance.

| Scope | Fault evidence | Evidence needed on both recovery observations | Open5GS reference |
| --- | --- | --- | --- |
| AMF, SMF, UPF or PCF metrics | The target has `up=0` | The same job has `up=1`. This verifies the metrics endpoint only. | [Metrics with Prometheus, runtime and manual visualization](https://open5gs.org/open5gs/docs/tutorial/04-metrics-prometheus/) and [Services Running](https://open5gs.org/open5gs/docs/troubleshoot/01-simple-issues/) |
| Registration | The AMF count falls below the expected minimum | The count reaches the minimum again. Check NGAP over SCTP, PLMN and TAC if the gNB fails to connect. | [Quickstart, sections 4 and 5](https://open5gs.org/open5gs/docs/guide/01-quickstart/) |
| Authentication | The AMF reject counter increased in five minutes | Zero increase, at least 60 reject-counter samples in five minutes, a positive initial registration success increase in that window and a registered UE | [UE fails to register](https://open5gs.org/open5gs/docs/troubleshoot/01-simple-issues/) |
| PDU sessions | During a data test the AMF has registered UEs but the SMF has zero sessions | Registered UEs and active sessions. Check the requested DNN and subscriber profile. | [UE connection issues](https://open5gs.org/open5gs/docs/troubleshoot/01-simple-issues/) |
| N3 traffic | During a data test one or both UPF packet rates are zero with sessions active | Positive one-minute rates in both directions with registered UEs and active sessions | [UE has an address but cannot reach the Internet](https://open5gs.org/open5gs/docs/troubleshoot/01-simple-issues/) and [UPF forwarding and NAT](https://open5gs.org/open5gs/docs/guide/01-quickstart/#UEInternet) |
| N4 association (`--cloud-lab`) | Both endpoints are observable and at least one reports zero active PFCP peers | Both endpoints respond and both report an active peer | [Open5GS metrics](https://open5gs.org/open5gs/docs/tutorial/04-metrics-prometheus/), [SMF](https://github.com/open5gs/open5gs/blob/v2.7.6/src/smf/pfcp-sm.c) and [UPF](https://github.com/open5gs/open5gs/blob/v2.7.6/src/upf/pfcp-sm.c) association handling |
| UE to N6 (`--cloud-lab`) | The simulated UE's last tunnel echo failed | Two distinct successful measurements to the private lab host | [UE connection issues](https://open5gs.org/open5gs/docs/troubleshoot/01-simple-issues/) and [UPF forwarding](https://open5gs.org/open5gs/docs/guide/01-quickstart/#UEInternet) |

The lab has one SMF and one UPF. The two `pfcp_peers_active` gauges describe
this pair only under that assumption. Aggregate counts cannot identify the
failed link in a multi-peer deployment. Existing forwarding rules can still
carry the test UE's traffic while N4 is down. Neither a passing ping nor
restored peer counts prove that a new PDU session can be established.

**Scope matters.** A recovery event verifies the aggregate observation in the
table. To verify a particular test UE, confirm registration and PDU session
establishment in UERANSIM, check that its tunnel exists, then test an approved
destination through that tunnel. For example, set `LAB_TEST_IP` to a reachable
lab host and run `ping -I uesimtun0 -c 3 "$LAB_TEST_IP"` on the simulator host
in the UE's network namespace. Check the AMF, UDM or SMF logs locally to
confirm a suspected cause. No subscriber identifiers or logs are needed by
the agent.

The [PromQL adapter](telemetry.py) uses the jobs in
[the lab scrape configuration](../prometheus-open5gs.yml) and the counters from
[the Grafana dashboard](../grafana/dashboards/open5gs_overview.json). It assumes
one target per job, a five-second scrape interval and synchronized clocks.
Prometheus estimates counter increases, so their values can be fractional.
If the scrape interval changes, review the 60-sample authentication policy.
A different Open5GS build may lack some of the lab's metric families.

Missing values, samples older than 30 seconds, unavailable dependencies and
failed polls prevent verification. Each recovery observation must advance
every required scrape timestamp. A missing poll or another fault resets the
confirmation count. A replayed scrape cannot advance it. A `clear` status
covers only enabled checks. The JSON fields `active`, `unknown` and `waiting`
show confirmation counts, unavailable checks and unresolved authentication
evidence respectively. Recovery events include the opening and current values.

## Root-cause investigation

When an incident opens, the dashboard, `--watch` and `--once` select a
[set of checks](evidence.py) for that fault. Open **Incidents**, select a
record, then choose **Root-cause investigation** to compare explanations,
read the evidence on each side and inspect the next recommended check.
The Open5GS references and recovery criteria stay with the incident.

| Symptom | Additional measurements | Question to investigate |
| --- | --- | --- |
| Low registration or authentication rejects | Connected gNBs, RAN UE contexts and AMF authentication requests | Did the UE reach authentication, lose N2 access or stop requesting registration? |
| No PDU session | SMF creation successes and PFCP session count, UPF sessions and QoS flows | Was a request rejected after N4 loss, or did session state diverge? |
| N4 peer loss | SMF and UPF process start time changes and session state | Was a peer restarted, or did an isolation event precede heartbeat loss? |
| Missing N3 packets or failed UE echo | SMF PFCP sessions, UPF sessions and QoS flows | Is forwarding state missing, is traffic one-way, or did the destination suppress replies? |
| Failed metrics scrape | Changes in the target's scrape status over two minutes | Is availability intermittent, isolated to one target or shared across functions? |

The [investigator](investigation.py) batches checks into one additional
Prometheus instant query per poll when needed. Each expression uses the
PromQL `@` modifier at the original failed measurement. Only aggregate
values and sample times are accepted. Missing series, a failed request
or a sample more than 30 seconds old leave a check unavailable. The request
uses a one-second Prometheus timeout and a two-second HTTP timeout. The
continuous observer can retry missing readings once within 30 seconds,
on a newer failing observation. Browser refreshes never initiate queries.

The ranking uses explicit rules. **Observed** requires the ordered evidence
of an N4 or N6 lab exercise. **Supported** has evidence in favor. **Mixed**
has evidence both for and against. **Possible** lacks direct evidence and
**Weakened** has evidence against it. The lead stays unresolved on a tie
or if no explanation reaches supported status. Aggregate counts cannot
identify a subscriber, establish a particular tunnel's state or prove the
cause of a rejection. The ranking provides diagnostic priorities only.

A live repair suggestion requires a single pending, eligible exercise,
a unique observed cause, complete follow-up readings and no competing
supported or mixed explanation. The investigator shares the controller's
[read-only preflight checks](preflight.py). Only the separate local
controller can act after operator approval and a new preflight. Suggestions
are excluded from history. Investigations never advance recovery counts.

Live dashboard records carry `root_cause`. CLI JSON includes `root_causes`
by incident name and `updated_causes` for each poll. Both expose a current
`recommendation` when available. Restarting restores saved rankings and
evidence. An interrupted collection window ends at restart.

Try **Demo lab → Simulate fault → Investigate a failed UE echo** offline.
The first frame has active session state and no clear cause. **Review next
observation** reveals an earlier ICMP suppression event. **Review incident**
opens the original failure, then **Simulate recovery** and **Confirm next
sample** demonstrate independent verification.

## Event correlation

In the cloud lab, select **Event timeline** below the topology for the latest
classified events. **View investigation** opens the evidence for an incident.
Open **Incidents** to revisit it after recovery. Demo scenarios use a separate
simulated timeline. The original Prometheus deployment requires no log reader
and continues to work with metrics alone.

The [correlation rules](diagnosis.py) match a fault to events from relevant
functions in the five minutes up to the fault measurement. The dashboard
keeps this evidence with the incident even if the underlying timeline changes.
Only the latest occurrence of each event type is available. Missing events
can leave a cause unresolved. Events that arrive after detection do not
rewrite opening evidence. For up to 30 seconds while the incident remains
open, the investigator checks for delayed events that happened by the
original measurement. These can update the ranking and add a separate
`follow_up` finding. The original `diagnosis` stays in the API.

| Finding | Evidence |
| --- | --- |
| Observed | A peer loss followed N4 isolation, or a failed probe followed N6 echo suppression. The window is 105 seconds for controlled exercises and 25 seconds for the short N6 drill. |
| Corroborated | A PFCP loss log supports the N4 gauge fault, or a UE authentication rejection and an AMF reject counter increase agree within five minutes. The cause still needs investigation. |
| Likely | A failed NG Setup, registration rejection, PDU rejection or PFCP loss in the prior 60 seconds supports a matching metric fault. |
| Unresolved | The available events provide context without a specific cause. With no relevant events the agent uses its existing metric evidence and runbook. |

A same-time or newer success for the corresponding check suppresses the
associated failure hypothesis. An unavailable exporter or publication time
older than 30 seconds removes the log context. Logs never open or close a
fault. In particular, seeing the N6 host resume replies cannot substitute
for two successful UE probes. The matching windows are lab policy for one
simulated UE. Aggregate time correlation cannot identify a subscriber in a
multi-UE deployment.

### Concurrent investigations

If two or more checks currently fail, the dashboard and CLI show
`investigations`. Each failed check belongs to one group. The lead identifies
the first runbook to consult. Related incidents keep their own evidence
and two-observation recovery criteria. A missing check or a fault that has
already started to recover cannot provide new support for a group.

| First check | Related symptom | Evidence for a possible connection |
| --- | --- | --- |
| Authentication | Low registration | A UE rejection within five minutes, an AMF reject increase and no subsequent registration success |
| N4 association | No active session | A peer reporting zero, a PFCP loss followed by a UE session rejection within 60 seconds, and no intervening success |

The rules only use events at or before the corresponding metric samples.
These associations are hypotheses. They cannot prove a common cause from
aggregate telemetry. A simultaneous failure outside these rules stays
separate. The last grouping is retained in each incident's history. Multiple
failures remain ineligible for a controlled repair.

In the optional N4 validation exercise, `session_check` reports the guest's
new-session test separately from the original N4 incident. The controller
also requires a separate SMF observation of two sessions followed by one
session and a full healthy sample after cleanup. A controller can leave
this result unconfirmed if it missed the temporary second session. The
audit on the controller host records the result of these additional checks.

With `--cloud-lab --json`, look for `timeline` at the top level and
`diagnosis` on opening events. The latter includes the fault measurement
time, finding, explanation and supporting timeline. Times are Unix seconds.
Log text, subscriber identifiers and event labels are excluded from model
inputs. The [guest setup](../cloud-lab/README.md#inspect-events) describes
the classifier and the Prometheus metrics.

## Optional local AI triage

With `--ai-port`, the agent asks a local language model to choose the most
relevant first check from the incident's Open5GS guidance. It sends only
aggregate numeric metrics and the relevant runbook to loopback. Direct
authentication evidence takes priority over model ranking. The model can
select only a listed check. Deterministic rules own detection and recovery.
Without a model the same checks run in their documented order. An invalid
or unavailable model produces `runbook_fallback`.

The cloud smoke test used [Qwen2.5 1.5B Instruct Q4_K_M](https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF)
and the llama.cpp server. The weights are about 1.1 GB. To reproduce with
Docker, store the model outside the repository and start the server in a
separate terminal.

```bash
model_dir="$HOME/.cache/open5gs-agent"
mkdir -p "$model_dir"
model="$model_dir/qwen2.5-1.5b-instruct-q4_k_m.gguf"
curl -fL https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/main/qwen2.5-1.5b-instruct-q4_k_m.gguf -o "$model"
printf '6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e  %s\n' "$model" | sha256sum -c - &&
docker run --rm -p 127.0.0.1:18085:8080 \
  --mount "type=bind,src=$model,dst=/model.gguf,readonly" \
  ghcr.io/ggml-org/llama.cpp@sha256:717b514ae769fce39288dcc6eec8f19314d19e8339020881beae7fce03e6928e \
  -m /model.gguf --alias local --host 0.0.0.0 --port 8080 -c 2048 -t 3 -np 1
```

Once the model is ready, run `python3 -m core_agent --demo --ai-port 18085`
or add `--ai-port 18085` to the live monitor. Look for `local_model` in
`prioritized_by` to confirm the model selected a check.

## Tests

```bash
python3 -m pip install -r cloud-lab/requirements.txt
python3 -m unittest discover -s tests -v
```

If a Prometheus executable is on PATH or supplied via `PROMETHEUS_BIN`, the
suite also starts an isolated local Prometheus, four synthetic NF endpoints
and a test probe. It checks registration recovery, stale probe handling and the historical range query.
No live Open5GS deployment or model is needed for the suite.
