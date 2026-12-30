// Published decisions and service observations are intentionally kept separate.
const roles={amf:"Registration",smf:"PDU sessions",upf:"N3 return",pcf:"Policy sessions"}
const labels={clear:"Passing",observed:"Target observed",checking:"Checking",gap:"Data gap",scrape:"Scrape failed",exercise:"Exercise",dependency:"Blocked"}
const excluded={gap:"Telemetry gap",scrape:"Scrape failed",exercise:"Exercise",dependency:"Prerequisite lost",timing:"Timing uncertain"}
const clock=t=>new Date(t*1000).toLocaleTimeString([], {hour:"2-digit",minute:"2-digit",second:"2-digit"})
const rate=v=>v==null?"—":(v*100).toFixed(1)+"%"
const score=v=>v==null?"—":(v*100).toFixed(1)
const seconds=v=>v==null?"—":v+" s"
const loss=v=>v==null?"—":v.toFixed(3)

function pathSummary(n,icon){
  const info={
    flowing:["Traffic flowing","Fresh packet counters are advancing in both directions."],
    waiting:["Building baseline","Waiting for two intervals of bidirectional traffic."],
    idle:["No incoming packets","A quiet sender cannot establish return loss."],
    unavailable:["Check paused","Waiting for fresh counters and an active workload."],
    watch:["Watching returns","Waiting for more incoming packets or returning traffic."],
    stall:["Return stall detected",`${n.packets} incoming packets and no returns over ${n.seconds} seconds. Check the N3 and N6 paths.`],
    checking:["Checking recovery","One interval passed. Waiting for a second independent observation."]
  }
  const [title,message]=info[n.state]
  return `<div class="panel fv-path ${n.state}">
    <span class="square ${n.state==="stall"?"orange":"teal"}">${icon("traffic",20)}</span>
    <div><h2>N3 · ${title}</h2><p>${message}</p></div>
    <button data-action="guide" data-id="traffic" class="text-link">N3 runbook ${icon("right",15)}</button></div>`
}

function tab(nf,r,selected){
  const item=r.items[nf], pending=item.pending
  const state=r.watch.targets[nf].state
  const rapid=nf==="upf" && state==="clear" && ({stall:"Stall",checking:"Checking",watch:"Watching"})[r.watch.n3.state]
  const elapsed=pending?Math.min(r.horizon*60,r.last-pending.start):0
  return `<button class="panel fv-card" data-action="select-outcome" data-id="${nf}" aria-pressed="${nf===selected}">
    <span><b>${nf.toUpperCase()}</b><small class="fv-${rapid?"observed":state}">${rapid||labels[state]}</small></span>
    <strong>${roles[nf]}</strong>
    <span>${item.scored} scored <small>${pending?Math.floor(elapsed/60)+" / "+r.horizon+" min":"No pending score"}</small></span>
    <progress max="${r.horizon*60}" value="${elapsed}" aria-label="${nf.toUpperCase()} observation time"></progress>
    </button>`
}

function performance(nf,item,icon){
  return `<section class="panel validation-score">
   <div class="section-title"><h2>${icon("activity",18)}${nf.toUpperCase()} performance</h2><span class="tag">${item.scored} scored</span></div>
   <p class="fv-target">${item.target}</p>
   <table><thead><tr><th>Measure</th><th>Original</th><th>Shadow</th></tr></thead>
   <tbody>${[["tp","Hits"],["fp","False alarms"],["fn","Missed events"],["tn","Correct negatives"],
     ["precision","Precision",rate],["recall","Recall",rate],["lead_seconds","Median lead",seconds],["brier","Brier score",loss]]
     .map(([k,label,fmt=String])=>`<tr><th scope="row">${label}</th><td>${fmt(item.baseline[k])}</td><td>${fmt(item.shadow[k])}</td></tr>`).join("")}
   </tbody></table>
   <p>${item.baseline.recall==null?"Recall needs at least one observed target event. ":""}${item.adapted} scored with a history adjustment. Lower Brier scores indicate smaller errors.</p></section>`
}

function learning(nf,r,item,icon,expanded){
  const d=item.pending || item.recent[0]
  const h=r.archive[nf]
  const heading=item.pending?"Pending forecast":d?"Last scored forecast":"Waiting for a forecast"
  const drill=h.exercises?` Excluded ${h.exercises} lab exercise${h.exercises===1?"":"s"}.`:""
  const archive=nf==="pcf"?"Policy session outcomes use fresh gauge readings. PCF scrape failures are tracked separately.":
    (h.matches?`${h.matches} matching recoveries. Median time to recovery was ${seconds(h.median_recovery)}.`:
    "No matching service recoveries outside exercises.")+drill
  return `<section class="panel analysis validation-gate">
    <div class="section-title"><h2>${icon("sparkle",18)}Learning from history</h2><span class="tag">Shadow only</span></div>
    <h3>${heading}</h3>
    ${d?`<p>${clock(d.start)} → ${clock(item.pending?d.start+r.horizon*60:d.closed)} · ${d.learned?"Adjusted using earlier outcomes":"Original score retained"}</p>
    <div class="fv-values"><span>Original <b>${score(d.score)}</b></span><span>Shadow <b>${score(d.shadow)}</b></span><span>Prior events <b>${d.faults} / ${d.samples}</b></span></div>
    <p>${d.learned?"Earlier outcomes in the same score band affected only the shadow estimate.":
      `Learning needs ${r.minimum} earlier windows in this band, including ${r.each} events and ${r.each} clear outcomes.`}</p>`:
    "<p>The next eligible forecast will start a 15-minute window.</p>"}
    <div class="fv-history"><b>Incident history</b><p>${archive}</p></div>
    <details ${expanded?"open":""}><summary>How validation works</summary>
      <p>We freeze each function’s score before the observation. A score of 50 or higher predicts the event. Detection after a sudden change cannot earn a forecast hit.</p>
      <p>The shadow uses closed outcomes in the same 25-point band and gives the original score the weight of ${r.prior} windows. The table covers up to ${r.keep} scored windows. Archived incidents without a prediction provide context only.</p>
      <p>Neither the fast check nor the shadow score can authorize a repair.</p>
    </details></section>`
}

function recent(item,icon){
  const skipped=Object.entries(item.excluded).filter(([,n])=>n).map(([key,n])=>excluded[key]+" · "+n)
  return `<section class="panel validation-log">
    <div class="section-title"><h2>${icon("layers",18)}Recent outcomes</h2><span class="tag">${item.completed} scored in total</span></div>
    ${skipped.length?`<p>Excluded in total · ${skipped.join(" · ")}</p>`:""}
    ${item.recent.length?item.recent.map(row=>{
      const yes=row.score>=.5
      const label=row.fault?(yes?"Hit":"Miss"):(yes?"False alarm":"Correct negative")
      return `<div class="validation-entry"><div><strong>${new Date(row.start*1000).toLocaleDateString()} · ${clock(row.start)}</strong>
       <small>Closed ${clock(row.closed)}</small></div>
       <div><strong>${row.fault?"Target observed":"Clear for 15 min"}</strong><small>Original · ${score(row.score)}</small></div>
       <div><strong>Shadow · ${score(row.shadow)}</strong><small>${row.learned?"Adjusted":"Unchanged"}</small></div>
       <span class="status ${yes===row.fault?"recovered":"active"}">${label}</span></div>`
    }).join(""):"<p>No completed forecasts for this function yet.</p>"}</section>`
}

export function renderOutcomes({panel,notice,data,selected,step,live,offline,icon}){
  const r=data.function_validation
  const age=Date.now()/1000-r?.last
  const stale=live && (offline || age>30 || age < -5)
  const demo=!live && r?.storage==="demo"
  const n3=r?.watch?.n3
  const anomaly=n3?.state==="stall"?"N3 return stall":r?.watch?.targets.pcf.state==="observed"?"Zero PCF policy sessions":null
  notice.hidden=!live || stale || !anomaly
  notice.textContent=notice.hidden?"":anomaly+" · Review service evidence →"
  notice.dataset.id=n3?.state==="stall"?"upf":"pcf"
  notice.dataset.action="select-outcome"
  const tools=demo?`<div class="practice-bar">${icon("flask")}<b>Simulated · +${r.elapsed} s</b>
     <span>${["Original forecast issued","Stall observed after onset","N3 rate reached zero · forecast missed","First recovery check passed","Recovery verified"][step]}</span>
     <button class="button primary" data-action="next-minute">${["Advance 10 s","Check one-minute rate","Check recovery","Verify next sample","Restart replay"][step]} ${icon("right",15)}</button></div>`:
    `<div class="validation-tools"><p>Compare each 15-minute forecast with later service measurements. Detection after onset is tracked separately.</p>
     <button class="button" data-action="practice" data-id="abrupt">${icon("flask",16)}Replay N3 outage</button></div>`
  if(!r || stale || !n3){
    panel.innerHTML=tools+`<div class="panel risk-empty"><h2>Waiting for observations</h2><p>${live?"Function validation needs a fresh cloud dashboard poll.":"Switch to Live Prometheus or try the N3 replay."}</p></div>`
    return
  }
  const nf=Object.hasOwn(r.items,selected)?selected:demo||n3.state==="stall"?"upf":Object.keys(r.items).find(k=>r.watch.targets[k].state==="observed")||"amf"
  const item=r.items[nf]
  const opened=panel.querySelector("details[open]")
  const focused=panel.contains(document.activeElement)?document.activeElement:null
  const warning={memory:"This session is in memory only.",write_failed:"The latest observation could not be saved.",unavailable:"Saved history is unreadable. Only current-session outcomes are shown."}[r.storage]
  panel.innerHTML=tools+(warning?`<p class="advisory watch">${warning}</p>`:"")+pathSummary(n3,icon)+
    `<div class="fv-cards">${Object.keys(roles).map(k=>tab(k,r,nf)).join("")}</div>
     <div class="validation-panels">${performance(nf,item,icon)}${learning(nf,r,item,icon,opened)}</div>`+recent(item,icon)
  if(focused)Array.from(panel.querySelectorAll("button,summary")).find(b=>b.tagName===focused.tagName && b.dataset.action===focused.dataset.action && b.dataset.id===focused.dataset.id)?.focus({preventScroll:true})
}
