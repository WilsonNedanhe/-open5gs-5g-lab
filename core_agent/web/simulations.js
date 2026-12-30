// The dashboard reads completed rounds. UI interactions only change the local view.
const pct = value => value == null ? "—" : Math.round(value * 100) + "%"
const riskLabel = risk => risk < .5 && risk >= .495 ? "&lt;50%" : pct(risk)
const number = value => value.toFixed(3)
const sign = value => value > 0 ? "+" + value : value
const minutes = value => value == null ? "—" : value + " min"

function trace(c, reveal) {
  const offset = c.past.length - 1
  const x = m => 44 + 582 * (offset + m) / (offset + c.future.length)
  const y = v => 207 - v * 1.6
  const line = (values, start, color) => {
    const path = values.map((v, i) => v == null ? "" :
      (values[i-1] == null ? "M" : "L") + x(start+i) + " " + y(v)).join(" ")
    return `<path d="${path}" stroke="${color}" fill="none" stroke-width="3" stroke-linejoin="round"/>`
  }
  const marker = (m, color, label) => m == null ? "" : `<circle cx="${x(m)}" cy="${y(m ? c.future[m-1] : c.past.at(-1))}"
    r="5" fill="${color}" stroke="white" stroke-width="2"><title>${label} · minute ${m}</title></circle>`
  return `<svg class="trial-chart" viewBox="0 0 642 243" role="img" aria-label="${c.title} around the forecast decision">
    <rect x="${x(0)}" width="${x(17)-x(0)}" y="31" height="176" fill="#f1f6ff"/>
    ${[0,25,50,75,100].map(n => `<path d="M44 ${y(n)}H626" stroke="#e7ebf4"/>
      <text x="35" y="${y(n)+4}" text-anchor="end">${n}%</text>`).join("")}
    <path d="M44 ${y(c.boundary)}H626" stroke="#df831e" stroke-width="1.7" stroke-dasharray="6 5"/>
    <path d="M${x(0)} 25V207" stroke="#7883a3" stroke-dasharray="4 4"/>
    <text x="${x(0)}" y="16" text-anchor="middle" font-weight="600">Decision</text>
    ${[-14,-7,0,5,10,15].map(t => `<text x="${x(t)}" y="229" text-anchor="middle">${sign(t)}m</text>`).join("")}
    ${line(c.past,-offset,"#6846eb")}
    ${reveal ? line([c.past.at(-1),...c.future],0,"#2679d9") +
      marker(c.opened,"#db4558","Incident opened") + marker(c.recovered,"#059873","Recovery verified") : ""}
    ${marker(0,"#6846eb","Prediction")}</svg>`
}

function outcome(c) {
  if (!c.complete) return c.opened !== c.injected ? "Detector mismatch" : "Telemetry gap"
  if (c.opened) return c.risk >= 0.5 ? "Predicted fault" : "Missed fault"
  return c.risk >= 0.5 ? "False alarm" : "Correct negative"
}

function caseView(report, c, reveal, icon) {
  const signals = [...new Map(report.cases.map(row => [row.key, row.title]))]
  const choices = report.cases.filter(row => row.key === c.key)
  const fault = c.key === "n3" ? "N3 egress stopped" : c.key.toUpperCase()+" scrape failed"
  const summary = !c.complete ? "Excluded from training and scoring. " +
      (c.injected === c.opened ? "One minute of telemetry is missing." : "The injection and monitor event disagree.") :
    c.opened ? `${fault} at +${c.opened} min. ${c.recovered ? "Two healthy samples confirmed recovery at +"+c.recovered+" min." : "Recovery unverified."}` :
    "No monitored fault occurred during the 15-minute window."
  const crossing = c.crossed ? "Crossed at +"+minutes(c.crossed) : "No crossing"
  const opts = (rows, selected) => rows.map(([id, label]) =>
    `<option value="${id}" ${id===selected?"selected":""}>${label}</option>`).join("")
  return `<div class="section-title"><h2>${icon("activity",20)}Test case</h2>
      <button class="text-link" data-review="toggle">${reveal ? "Hide outcome" : "Reveal outcome"} ${icon(reveal?"reload":"right")}</button></div>
    <div class="trial-controls">
      <select data-review="signal" aria-label="Signal">${opts(signals,c.key)}</select>
      <select data-review="scenario" aria-label="Scenario">${opts(choices.map((row,i)=>
        [row.profile,reveal?row.scenario:"Case "+(i+1)]),c.profile)}</select>
    </div>
    ${trace(c,reveal)}
    <div class="trial-key"><span>History</span>${reveal?"<span>Outcome</span>":""}<span>Threshold · ${Number(c.boundary.toFixed(1))}%</span></div>
    <div class="trial-pair">
      <div>Threshold forecast<strong>${c.forecast ? "Within "+minutes(c.due) : "No warning"}</strong>${reveal ? (!c.complete?"Unscored":crossing) : ""}</div>
      <div>15-minute fault risk<strong>${riskLabel(c.risk)} · ${c.risk>=0.5?"Warning":"No warning"}</strong>${reveal ? outcome(c) : ""}</div>
    </div>
    <p><b>Multi-signal check · </b>${c.support.warning ? "Warning" : "No warning"}${c.support.signals.length?
      " · "+c.support.signals.map(key=>({pfcp:"PFCP",registration:"Registration",setup:"PDU setup",resources:"Process load"})[key]).join(", "):""}</p>
    <p>${reveal ? summary : "The model used 45 minutes of observations. Reveal the next 15 minutes and two recovery checks to compare."}</p>
    <button class="text-link" data-action="guide" data-id="${c.incident}">${icon("book",16)}${c.key.toUpperCase()} runbook ${icon("chevron",15)}</button>`
}

function training(report, icon) {
  const history=report.history, last=history.at(-1)
  let digits=3
  while(digits<6 && last.prior!==last.candidate && last.prior.toFixed(digits)===last.candidate.toFixed(digits))digits++
  const x=i=>16+300*i/Math.max(1,history.length-1)
  const top=Math.max(.1,...history.map(h=>h.brier))*1.1
  const y=v=>98-90*v/top
  const points=history.map((h,i)=>x(i)+","+y(h.brier))
  return `<div class="section-title"><h2>${icon("sparkle",20)}Model selection</h2>
    <span class="status ${last.accepted?"recovered":"verifying"}">${last.accepted?"Updated":"Kept prior"}</span></div>
    <p>The simulator accepts a lower validation Brier score only when missed faults and false alarms both stay level or fall.</p>
    <dl class="gate">
      <div><dt>Validation Brier</dt><dd>${last.prior.toFixed(digits)} → ${last.candidate.toFixed(digits)}</dd></div>
      <div><dt>Change in misses</dt><dd>${sign(last.misses)}</dd></div>
      <div><dt>Change in false alarms</dt><dd>${sign(last.false_alarms)}</dd></div>
    </dl>
    <h3>Test Brier score <b>${number(last.brier)}</b></h3>
    <svg viewBox="0 0 332 126" class="learning-chart" role="img" aria-label="Held-out fault probability error by round">
      <path d="M16 8H316M16 53H316M16 98H316" stroke="#e7e6f3" fill="none"/>
      <polygon points="16,98 ${points.join(" ")} ${x(history.length-1)},98" fill="#f0ecff"/>
      <polyline points="${points.join(" ")}" stroke="#704dec" fill="none" stroke-width="2.4"/>
      ${history.map((h,i)=>`<circle cx="${x(i)}" cy="${y(h.brier)}" r="4" fill="#704dec" stroke="white"><title>Round ${h.round} · ${number(h.brier)}</title></circle>
        <text x="${x(i)}" y="117" text-anchor="middle">${h.round<1000 || i%2 || !i ? h.round : ""}</text>`).join("")}</svg>
    <p>Lower is better. The starting model scored ${number(report.initial.brier)} on this round’s test cases.
       Each round uses new cases from the same scenario families.</p>
    <div class="learned">${icon("database",16)}${report.trained.toLocaleString()} training examples to date</div>`
}

function comparison(report, icon) {
  const extra=report.combined.tp-report.fault.tp, alarms=report.combined.fp-report.fault.fp
  return `<section class="panel trial-results risk-compare"><div class="section-title"><h2>${icon("layers",20)}Held-out test results</h2></div>
    <table><thead><tr><th>Measure</th><th>Threshold crossing</th><th>Fault model</th><th>Either warning</th></tr></thead>
    <tbody>${[["tp","Hits"],["fp","False alarms"],["fn","Misses"],["tn","Correct negatives"],["lead","Median lead on hits",minutes],
      ["precision","Precision",pct],["recall","Recall",pct]].map(([k,label,format=String])=>
        `<tr><th scope="row">${label}</th><td>${format(report.threshold[k])}</td><td>${format(report.fault[k])}</td><td>${format(report.combined[k])}</td></tr>`).join("")}</tbody></table>
    <p><b>Adding the multi-signal warning caught ${extra} more faults and raised ${alarms} more false alarms.</b>
    Both methods saw the same cases. Extra telemetry is simulated from prior drift, so this comparison cannot establish live accuracy.</p>
    <p>The forecast tracks descriptor usage or the N3 return ratio. The learner warns at 50% risk of a failed metrics scrape or stopped N3 egress.
    A failed scrape alone cannot confirm a service outage. Descriptor traces show simulated usage even during a scrape failure.</p></section>`
}

function overview(report,icon) {
  const f=report.fault
  const interval=report.interval ? "Every "+(report.interval%60 ? report.interval+" sec" : report.interval/60+" min") : "Schedule off"
  const cards=[
    ["flask","purple","Scored cases",f.scored,f.excluded+" excluded"],
    ["trend","blue","Faults predicted",f.tp+" / "+(f.tp+f.fn),pct(f.recall)+" recall"],
    ["warn","orange","False alarms",f.fp,f.fn+" missed faults"],
    ["done","teal","Verified recoveries",report.verified+" / "+report.injected,report.detected+" detected"]
  ]
  return `<div class="trial-intro"><div><b>Round ${report.round} · Synthetic telemetry</b><p>Training stays in the simulator. Live forecasts and repair rules are unchanged.</p></div>
    <span>${icon("clock",16)}${interval} · ${new Date(report.updated*1000).toLocaleString()}</span></div>
    <div class="trial-cards">${cards.map(([glyph,tone,name,value,note])=>
      `<div class="panel ${tone}"><div class="metric-name"><span class="square">${icon(glyph)}</span>${name}</div><strong>${value}</strong><small>${note}</small></div>`).join("")}</div>
    <div class="trial-panels"><section class="panel trial-review"></section>
      <section class="panel trial-learning analysis">${training(report,icon)}</section></div>
    ${comparison(report,icon)}`
}

export function createSimulations(panel,get,icon) {
  let report, timer, signal="n3", profile="ramp", reveal=true
  function review() {
    const c=report.cases.find(row=>row.key===signal && row.profile===profile)
    panel.querySelector(".trial-review").innerHTML=caseView(report,c,reveal,icon)
  }
  function choose(e){
    const field=e.target.closest("[data-review]")?.dataset.review
    if(!field || (e.type==="click")!==(field==="toggle"))return
    if(field==="toggle")reveal=!reveal
    if(field==="signal")signal=e.target.value
    if(field==="scenario")profile=e.target.value
    review()
    panel.querySelector(`[data-review="${field}"]`).focus({preventScroll:true})
  }
  panel.addEventListener("click",choose)
  panel.addEventListener("change",choose)
  async function refresh() {
    let next
    try{ next=await get("/api/simulations") }catch{ next={status:"unavailable"} }
    if(panel.hidden)return
    if(next.status==="ready"){
      if(report?.round===next.round && report.updated===next.updated)return
      report=next
      panel.innerHTML=overview(report,icon)
      review()
    }else{
      report=null
      const states={empty:"No simulations yet. Run python3 -m core_agent.simulation --rounds 1 on the dashboard host or enable scheduled rounds.",
        disabled:"Simulation results are disabled when history is off.",loading:"Preparing simulation results…",
        unavailable:"Simulation results are unavailable. Check the dashboard and its local simulation checkpoint."}
      panel.textContent=states[next.status]
    }
  }
  return visible=>{
    clearInterval(timer)
    if(visible){
      refresh()
      timer=setInterval(()=>{if(!document.hidden)refresh()},15000)
    }
  }
}
