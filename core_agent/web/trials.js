// Isolated exercise records never drive the live status, alerts or approval dialog.
const names={n4:"PFCP association",n6:"UE echo"}
const stages={
  baseline:"Checking baseline",armed:"Waiting for fault",observing:"Investigating",
  applying:"Applying",verifying:"Verifying",committing:"Committing",confirming:"Checking service",
  verified:"Verified",blocked:"Blocked",expired:"Expired",cancelled:"Cancelled",rolled_back:"Rolled back",
  unconfirmed:"Unconfirmed",unverified:"Service unverified",unavailable:"Unreadable",interrupted:"Interrupted"
}
const reasons={
  configuration:"The guest configuration check failed or was unavailable. Review Configuration before retrying.",
  access:"Fresh UE assurance was incomplete. Check authentication, the new session and release.",
  baseline:"The guest lacked a clean baseline or a complete forecast.",
  evidence:"The evidence did not establish a single eligible fault.",
  telemetry:"Trial telemetry was unavailable.",service:"Service checks after commit were incomplete.",
  http:"The application response or final packet checks were incomplete.",
  trial:"The trial or decision window changed.",duplicate:"The guest ticket was already used.",
  storage:"The controller could not save its decision.",verification:"The tentative checks failed.",
  ack:"The guest outcome is uncertain.",cancelled:"The operator withdrew approval.",expired:"The approval expired."
}
const stamp=t=>new Date(t*1000).toLocaleTimeString([], {hour:"2-digit",minute:"2-digit",second:"2-digit"})
const date=t=>new Date(t*1000).toLocaleDateString([], {day:"numeric",month:"short",year:"numeric"})
const elapsed=(row,key)=>row.injected && row[key]?String(row[key]-row.injected)+" s":"—"

const accessEvents={
  started:"Fresh UE launched",request:"Initial registration request",challenge:"Authentication challenge",
  security:"Security mode command",registered:"Registration successful",pdu:"New PDU session",
  tunnel:"Fresh tunnel ready",first:"First fresh HTTP response",second:"Second fresh HTTP response",
  release:"Deregistration requested",restored:"Original HTTP after release"
}

function finding(f,sourceLinks){
  const last=f.last? `Last event · ${accessEvents[f.last]} at ${stamp(f.last_at)}`:""
  return `<div class="ue-finding">
    <div class="ue-observation">
      <div class="inline"><span class="tag">${f.basis}</span>${f.at?stamp(f.at):"Simulated example"}</div>
      <h3>${f.title}</h3><p>${f.detail}</p>
      ${last?`<small>${last}</small>`:""}
    </div>
    <div><h4>Check next · ${f.path}</h4><p>${f.advice}</p>
      <h4>Verify recovery</h4><p>${f.verify}</p>
      ${sourceLinks(f)}
    </div>
  </div>`
}

const explore=icon=>`<button class="text-link ue-explore" data-action="ue-example" data-id="authentication">
  ${icon("book",16)} Explore subscriber faults ${icon("right",14)}</button>`

export function exampleDialog(examples,id,sourceLinks){
  const current=examples.find(f=>f.stage===id) || examples[0]
  return ["Subscriber fault examples",`
    <p>Explore simulated outcomes. These examples never start a trial or change live history.</p>
    <div class="ue-choices" role="group" aria-label="Select an example">
      ${examples.map(f=>`<button data-action="ue-example" data-id="${f.stage}" aria-pressed="${f===current}">${f.title}</button>`).join("")}
    </div>
    ${finding(current,sourceLinks)}`]
}

function assurance(r,icon,sourceLinks){
  const a=r.access,e=a.events,ok=r.stage==="verified"
  const running=["armed","baseline","observing","applying","verifying","committing","confirming"].includes(r.stage)
  const missing=running?"Awaiting":"No confirmation of"
  const steps=[
    ["Authentication",e.security && a.checks.length,e.security?"Challenge and security mode observed":missing+" security mode"],
    ["Registration",e.registered && a.checks.length,e.registered?"UE reported registration success":missing+" registration acceptance"],
    ["PDU & HTTP",a.checks.length===2,`${Number(!!e.first)+Number(!!e.second)} of 2 HTTP replies on the new tunnel`],
    ["Release",ok,ok?"Original UE passed HTTP and echo":missing+" release and original service"]
  ]
  const stage=r.diagnosis?.stage
  const stopped=({authentication:0,registration:1,session:2,http:2,tunnel:2,release:3})[stage]
  const title=r.scope.toUpperCase()+" · Fresh UE assurance"
  const detail=ok?`Original tunnel verified in ${a.original-r.injected} s · Full assurance in ${r.updated-r.injected} s`:
    a.original?`Original tunnel verified in ${a.original-r.injected} s · ${running?"Testing the second UE":"Fresh UE check incomplete"}`:
      "The second UE requires verified service on the original tunnel."
  return `<section class="panel ue-assurance">
    <div class="section-title"><h2>${icon("network",18)}${title}</h2>
      <span class="tag ${ok?"trial-good":""}">${ok?"Verified":running?"In progress":"Incomplete"}</span></div>
    <p>${detail}</p>
    <ol>${steps.map(([label,done,note],index)=>`<li class="${stopped===index?"ue-stop":done?"pass":""}">
      <span>${stopped===index?"!":done?icon("done",15):index+1}</span><div><strong>${label}</strong><small>${note}</small></div></li>`).join("")}</ol>
    ${r.diagnosis?finding(r.diagnosis,sourceLinks):""}
    <p>${a.checks.length} of 2 independent observations confirmed two registered UEs, two sessions and two policies.
      ${ok?"The test UE was released.":running?"":"Review the last event in the trial timeline."}</p>
  </section>`
}


function card(scope,r,icon,opened){
  const n4=scope==="n4",ok=r?.stage==="verified"
  const title=scope.toUpperCase()+" · "+names[scope]
  const head=`<div class="section-title"><h2>${icon(n4?"network":"traffic",18)}${title}</h2>
    <span class="tag ${ok?"trial-good":""}">${r?stages[r.stage]:"No trial"}</span></div>`
  if(!r?.issued){
    return `<section class="panel trial-card">${head}<p>${r?"This record could not be validated.":"No local trial recorded for this scope."}</p></section>`
  }
  const diagnosis=n4?"Both PFCP peers were lost after the guest isolated the N4 path. The existing UE echo still passed.":
    "The private host stopped answering ICMP. The UE echo failed while both PFCP peers stayed associated."
  const checks=[["Fault evidence",r.checks],["Tentative repair",r.temporary],["After commit",r.proofs],["HTTP via UE",Number(!!r.http_first)+Number(!!r.http_second)]]
  const timeline=[["Forecast frozen",r.frozen],["Fault injected",r.injected],["N3 stall observed",r.stall],["Fault confirmed",r.detected],["Repair authorized",r.applied],["Guest committed",r.committed],["First HTTP request",r.http_first],["Second HTTP request",r.http_second],["Final UE echo",r.final_probe],["Service verified",ok?r.updated:0]]
  if(r.access){
    timeline.push(["Original service verified",r.access.original],["Fresh UE authorized",r.access.requested],
      ...Object.entries(r.access.events).map(([k,t])=>[accessEvents[k],t]),
      ...r.access.checks.map((t,i)=>["Both UEs active · "+(i+1),t]),["Original UE rechecked",r.access.final])
    if(r.diagnosis)timeline.push(["Check stopped · "+r.diagnosis.title,r.diagnosis.at])
  }
  const view=r.risk==="warning"?"Combined warning":"No combined warning"
  return `<section class="panel trial-card">${head}
    <p class="trial-date">${date(r.updated)} · ${stamp(r.updated)}</p>
    <div class="trial-times"><div><small>Fault confirmed</small><strong>${elapsed(r,"detected")}</strong></div>
      <div><small>Guest commit</small><strong>${elapsed(r,"committed")}</strong></div>
      <div><small>${r.access?"Full assurance":"Service verified"}</small><strong>${ok?elapsed(r,"updated"):"—"}</strong></div></div>
    <p>${r.detected?diagnosis:"Waiting for confirmation from the affected service and guest logs."}</p>
    ${r.reason||r.stage==="interrupted"?`<p class="trial-warning">${r.diagnosis?.detail||reasons[r.reason]||"Controller updates stopped. Check the guest before another trial."}</p>`:""}
    <h3>Verification checks</h3>
    <div class="trial-checks">${checks.map(([label,n])=>`<div><span>${label}</span><b class="${n===2?"complete":""}">${n} / 2</b></div>`).join("")}</div>
    <div class="trial-forecast"><h3>${r.frozen?view:"Awaiting forecast"}</h3>
    ${r.frozen?`<p>Frozen ${stamp(r.frozen)} · ${r.available} of 4 signals available</p>
    <div class="trial-scores">${Object.entries(r.scores).map(([nf,x])=>`<span>${nf.toUpperCase()} <b>${(100*x).toFixed(1)}</b></span>`).join("")}</div>
    <p>${r.detected?(r.observed.length?"Targets seen at confirmation · "+r.observed.map(k=>k.toUpperCase()).join(", "):"No matching function target was observed at confirmation."):"The four function scores have separate service targets."}</p>`:""}
    </div>
    ${r.previous?`<p class="trial-date">Prior attempt · ${date(r.previous.updated)} · ${stamp(r.previous.updated)} · ${stages[r.previous.stage]}</p>`:""}
    <details data-scope="${scope}" ${opened?"open":""}><summary>Trial timeline</summary>
    ${timeline.filter(([,t])=>t).sort((a,b)=>a[1]-b[1]).map(([label,t])=>`<div><span>${label}</span><time>${stamp(t)}</time></div>`).join("")}
    </details>
    <button class="text-link" data-action="guide" data-id="${n4?"association":"reachability"}">${scope.toUpperCase()} runbook ${icon("right",15)}</button>
  </section>`
}

const seriesLabels={
  provisioning:"Preparing guest",baseline:"Collecting baseline",testing:"Running checks",cleanup:"Cleaning up",
  complete:"Series complete",cancelled:"Series cancelled",stopped:"Series stopped",interrupted:"Updates stopped"
}

function seriesHeader(series,icon){
  const status=series?.stage
  const issue=["cancelled","stopped","interrupted","unavailable"].includes(status)
  let heading="Isolated Open5GS guests",detail="Each trial uses a fresh guest. Results stay outside live learning."
  if(series?.plan){
    const path=series.plan[series.step-1].toUpperCase()
    heading=seriesLabels[status]+" · "+series.verified+" of "+series.plan.length+" verified"
    const progress=status==="complete"?date(series.updated)+" · "+stamp(series.updated):
      "Step "+series.step+" of "+series.plan.length+" · "+path
    detail=progress+" · "+(issue?"Inspect the guest and local record before restarting.":"Isolated Open5GS guests")
  }else if(issue){
    heading="Series progress unavailable"
    detail="Check the controller journal before another trial."
  }
  return `<section class="panel fv-path trial-intro ${issue?"stall":""}">
    <span class="square purple">${icon("flask",20)}</span><div><h2>${heading}</h2><p>${detail}</p></div>
    ${series?.plan?`<ol class="series-steps" aria-label="Series order">${series.plan.map((scope,i)=>{
      const done=i<series.verified,active=i===series.step-1 && !done
      return `<li class="${done?"done":active?"active":""}" ${active?'aria-current="step"':""}>
        ${done?icon("done",14):i+1} ${scope.toUpperCase()}</li>`
    }).join("")}</ol>`:""}
    ${explore(icon)}<span class="tag">Read only</span></section>`
}

const seconds=n=>n==null?"—":n+" s"

function reliability(path,scope,open){
  if(!path || path.unavailable || !path.attempts){
    return `<div class="recovery-empty"><b>${scope.toUpperCase()}</b> · ${path?.unavailable?
      "History unavailable. Inspect the local record before repeating.":"No completed trials yet."}</div>`
  }
  const lesson=path.lesson
  const count=path.injected?`${path.verified} / ${path.injected}`:"—"
  const pending=path.hold?"Verify a standalone trial before repeating this path.":""
  const info=Object.entries(path.counts).filter(([stage])=>stage!=="verified").map(([stage,n])=>n+" "+stages[stage].toLowerCase())
  if(path.excluded)info.push(path.excluded+" excluded")
  const summary=info.length?info.join(" · "):"All injections verified"
  return `<details class="recovery-history" data-scope="history-${scope}" ${open?"open":""}>
    <summary>
      <div class="recovery-path"><strong>${scope.toUpperCase()} · ${names[scope]}</strong>
        <small>${summary}</small></div>
      <div><small>Verified</small><strong>${count}</strong></div>
      <div><small>Median</small><strong>${seconds(path.median_seconds)}</strong></div>
      <div><small>Slowest</small><strong>${seconds(path.slowest_seconds)}</strong></div>
      <div><small>Streak</small><strong>${path.streak}</strong></div>
      <span class="history-link">History</span>
    </summary>
    ${lesson?`<div class="recovery-lesson">
      <strong>Last issue · ${stages[lesson.stage]} · ${date(lesson.updated)}</strong>
      <p>${lesson.advice}</p><p>${lesson.occurrences} matching ${lesson.occurrences===1?"outcome":"outcomes"} · ${path.streak} verified since</p>
    </div>`:""}
    <ol aria-label="${scope.toUpperCase()} history, newest first">${path.timeline.map(row=>`
      <li><time>${date(row.at)} · ${stamp(row.at)}</time><span class="${row.stage==="verified"?"passed":"issue"}">${stages[row.stage]}</span>
      <b>${row.injected?seconds(row.seconds):"Excluded"}</b>
      ${row.assurance_seconds?`<p>Full fresh UE assurance · ${seconds(row.assurance_seconds)}</p>`:""}
      ${row.reason?`<p>${row.finding||reasons[row.reason]}</p>`:""}</li>`).join("")}
    </ol>
  </details>${pending?`<p class="recovery-hold">${scope.toUpperCase()} series on hold. ${pending}</p>`:""}`
}

function historyPanel(history,opened){
  if(!history)return ""
  return `<section class="panel recovery-panel">
    <h2>Recovery reliability</h2>
    <p>Up to ${history.limit} completed attempts per path. Counts use confirmed injections. Times measure recovery of the original tunnel. History lists fresh UE checks separately.</p>
    ${["n4","n6"].map(scope=>reliability(history.paths[scope],scope,opened.includes("history-"+scope))).join("")}
  </section>`
}


export function renderTrials(panel,data,live,offline,icon,sourceLinks){
  const trials=data.trials
  const stale=offline || Date.now()/1000-data.time>30 || data.time>Date.now()/1000+5
  const history=data.resilience
  const hasHistory=history && (history.series || Object.values(history.paths).some(p=>p.attempts || p.unavailable))
  if(!live || stale || !trials || (!Object.keys(trials).length && !hasHistory)){
    const msg=!live?"Switch to Live Prometheus for saved lab results.":stale?"Waiting for a current dashboard poll.":
      "This read-only view shows trials from the local controller. Start a separate N4 or N6 test guest to collect evidence."
    panel.innerHTML=`<section class="panel risk-empty"><h2>Waiting for trial evidence</h2><p>${msg}</p>${explore(icon)}</section>`
    return
  }
  const opened=[...panel.querySelectorAll("details[open]")].map(e=>e.dataset.scope)
  const focus=panel.contains(document.activeElement)?document.activeElement:null
  const checks=Object.values(trials).filter(r=>r.access).sort((a,b)=>b.updated-a.updated)
  panel.innerHTML=checks.map(r=>assurance(r,icon,sourceLinks)).join("")+seriesHeader(history?.series,icon)+historyPanel(history,opened)+`
    <h2 class="trial-latest">Latest attempt by path</h2>
    <div class="trial-grid">${["n4","n6"].map(s=>card(s,trials[s],icon,opened.includes(s))).join("")}</div>
    <p class="trial-note">Each guest uses a simulated UE and a private data host. Verification requires two fresh HTTP responses through the existing tunnel, plus a later passing echo and packet movement in both directions. These exercises stay outside live learning. A forced fault does not establish live prediction accuracy.</p>`
  if(focus){
    const match=focus.tagName==="SUMMARY"?panel.querySelector('details[data-scope="'+focus.parentElement?.dataset.scope+'"] summary'):
      [...panel.querySelectorAll("button")].find(b=>b.dataset.id===focus.dataset.id)
    match?.focus({preventScroll:true})
  }
}
