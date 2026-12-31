// Isolated exercise records never drive the live status, alerts or approval dialog.
const names={n4:"PFCP association",n6:"UE echo"}
const stages={
  baseline:"Checking baseline",armed:"Waiting for fault",observing:"Investigating",
  applying:"Applying",verifying:"Verifying",committing:"Committing",confirming:"Checking service",
  verified:"Verified",blocked:"Blocked",expired:"Expired",cancelled:"Cancelled",rolled_back:"Rolled back",
  unconfirmed:"Commit uncertain",unverified:"Service unverified",unavailable:"Unreadable",interrupted:"Interrupted"
}
const reasons={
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
  const view=r.risk==="warning"?"Combined warning":"No combined warning"
  return `<section class="panel trial-card">${head}
    <p class="trial-date">${date(r.updated)} · ${stamp(r.updated)}</p>
    <div class="trial-times"><div><small>Fault confirmed</small><strong>${elapsed(r,"detected")}</strong></div>
      <div><small>Guest commit</small><strong>${elapsed(r,"committed")}</strong></div>
      <div><small>Service verified</small><strong>${ok?elapsed(r,"updated"):"—"}</strong></div></div>
    <p>${r.detected?diagnosis:"Waiting for confirmation from the affected service and guest logs."}</p>
    ${r.reason||r.stage==="interrupted"?`<p class="trial-warning">${reasons[r.reason]||"Controller updates stopped. Check the guest before another trial."}</p>`:""}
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

export function renderTrials(panel,data,live,offline,icon){
  const trials=data.trials
  const stale=offline || Date.now()/1000-data.time>30 || data.time>Date.now()/1000+5
  if(!live || stale || !trials || !Object.keys(trials).length){
    const msg=!live?"Switch to Live Prometheus for saved lab results.":stale?"Waiting for a current dashboard poll.":
      "This read-only view shows trials from the local controller. Start a separate N4 or N6 test guest to collect evidence."
    panel.innerHTML=`<section class="panel risk-empty"><h2>Waiting for trial evidence</h2><p>${msg}</p></section>`
    return
  }
  const opened=[...panel.querySelectorAll("details[open]")].map(e=>e.dataset.scope)
  const focus=panel.contains(document.activeElement)?document.activeElement:null
  panel.innerHTML=`<div class="panel fv-path trial-intro">
      <span class="square purple">${icon("flask",20)}</span><div><h2>Isolated Open5GS guests</h2>
      <p>Latest attempt for each path. Times start at fault injection. These exercises stay outside live learning.</p></div>
      <span class="tag">Read only</span></div>
    <div class="trial-grid">${["n4","n6"].map(s=>card(s,trials[s],icon,opened.includes(s))).join("")}</div>
    <p class="trial-note">Each guest uses a simulated UE and a private data host. Verification requires two fresh HTTP responses through the existing tunnel, plus a later passing echo and packet movement in both directions. A forced fault does not establish live prediction accuracy.</p>`
  if(focus){
    const match=focus.tagName==="SUMMARY"?panel.querySelector('details[data-scope="'+focus.parentElement?.dataset.scope+'"] summary'):
      [...panel.querySelectorAll("button")].find(b=>b.dataset.id===focus.dataset.id)
    match?.focus({preventScroll:true})
  }
}
