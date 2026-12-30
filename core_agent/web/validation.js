// Only the server observer records decisions. Changing the view never scores a window.
const fmtTime=t=>new Date(t*1000).toLocaleTimeString([], {hour:"2-digit",minute:"2-digit",second:"2-digit"})
const fmtDate=t=>new Date(t*1000).toLocaleDateString([], {day:"numeric",month:"short"})
const percent=v=>v==null?"—":(v*100).toFixed(1)+"%"
const lead=v=>v==null?"—":v<60?v+" s":Number((v/60).toFixed(1))+" min"
const sources={pfcp:"PFCP timeout",registration:"Registration",setup:"PDU delay",resources:"Process load"}
const excluded={exercise:"Lab exercise",gap:"Telemetry gap",scrape:"Scrape failed",uncertain:"Timing uncertain"}
const incidents={association:"N4 association lost",registration:"Low registration",authentication:"Authentication rejects",session:"No PDU session",traffic:"N3 traffic stopped",reachability:"N6 echo failed"}
const decisions={
  collecting:["Collecting evidence","The current rule also runs in shadow until a candidate passes both checks."],
  insufficient:["Insufficient evidence","One half of the last batch lacked enough faults or clear windows. The current rule stays in shadow."],
  no_gain:["Current rule retained","No stricter threshold reduced false alarms on the first half without losing a hit."],
  rejected:["Candidate rejected","The later windows did not confirm fewer false alarms with every hit preserved."],
  accepted:["Testing in shadow","The candidate reduced false alarms and kept every hit in both halves. Only later windows measure its performance."],
  reverted:["Returned to current rule","The shadow missed a fault that the current rule anticipated. The agent withdrew that threshold from the comparison."]
}

function observation(r,icon,demo){
  const p=r.pending
  const progress=p?Math.min(r.horizon*60,Math.max(0,r.last-p.start)):0
  const title=p?(p.votes.length?"Following a warning":"Observing a quiet window"):
    demo?"Scripted outcomes":"Waiting for an eligible reading"
  const subtitle=p?(p.votes.length?p.signals.map(key=>sources[key]).join(" · "):"A new warning starts its own 15-minute window."):
    demo?"Simulated cases remain separate from live history.":"Scoring resumes when the cloud lab is clear and the risk signals are available."
  return `<div class="panel validation-now">
    <div><span class="risk-caption">${icon("clock",16)}${demo?"Calibration replay":"Live observation"}</span>
      <h2>${title}</h2><p>${subtitle}</p></div>
    ${p?`<div class="validation-progress">
      <div><b>${Math.floor(progress/60)} of ${r.horizon} min</b><span>${progress===r.horizon*60?"Confirming coverage":"Pending"}</span></div>
      <progress value="${progress}" max="${r.horizon*60}" aria-label="Observed time"></progress>
      <div><span>${fmtTime(p.start)}</span><span>${fmtTime(p.start+r.horizon*60)}</span></div>
    </div>`:`<span class="tag">${r.completed} completed</span>`}
    </div>`
}

function performance(r,icon){
  const current=r.baseline, shadow=r.shadow
  const saved=current.fp-shadow.fp, missed=shadow.fn-current.fn
  const verdict=r.stricter_cases?`A stricter rule ran in ${r.stricter_cases} window${r.stricter_cases===1?"":"s"}. Shadow avoided ${saved} false alarms and missed ${missed} additional fault${missed===1?"":"s"}.`:
    r.scored?"Both columns use the current rule so far.":
    "Results appear after a fault or a complete observation window."
  return `<section class="panel validation-score">
    <div class="section-title"><h2>${icon("activity",19)}Warning performance</h2><span class="tag">${r.scored} scored</span></div>
    <table><thead><tr><th>Measure</th><th>Current</th><th>Shadow</th></tr></thead><tbody>
    ${[["tp","Faults predicted"],["fp","False alarms"],["fn","Missed faults"],["tn","Correct negatives"],
       ["precision","Precision",percent],["recall","Recall",percent],["lead","Median lead",lead]]
      .map(([k,label,format=String])=>`<tr><th scope="row">${label}</th>
       <td>${format(current[k])}</td><td>${format(shadow[k])}</td></tr>`).join("")}</tbody></table>
    <p>${verdict} ${current.recall==null?"Recall needs at least one observed fault.":""}</p></section>`
}

function calibration(r,icon,expanded){
  const d=r.selection, [title,description]=decisions[d.reason]
  const partial=r.progress%(r.batch/2)
  return `<section class="panel analysis validation-gate">
    <div class="section-title"><h2>${icon("sparkle",19)}Threshold calibration</h2><span class="tag">Shadow only</span></div>
    <h3>${title}</h3><p>${description}</p>
    <div class="validation-rule">Shadow rule<strong>${r.profiles[d.policy]}</strong></div>
    <div class="validation-meter">${[0,1].map(i=>{
      const amount=i===0 && r.progress>=r.batch/2?r.batch/2:i===1 && r.progress<r.batch/2?0:partial
      return `<div><div>${i?"Validation":"Selection"} <b>${amount} / ${r.batch/2}</b></div>
        <progress value="${amount}" max="${r.batch/2}" aria-label="${i?"Validation":"Selection"} windows"></progress></div>`
    }).join("")}</div>
    ${d.candidate?`<p><b>Last candidate · ${r.profiles[d.candidate]}</b></p>
      <p>${[["Selection",d.train],["Validation",d.check]].map(([label,score])=>score?`${label} · ${score.saved} false alarms avoided, ${score.lost} hits lost`:label+" · insufficient cases").join("<br>")}</p>`:""}
    <details ${expanded?"open":""}><summary>How thresholds are chosen</summary>
      <p>Each half needs ${r.minimum_faults} faults and ${r.minimum_clear} clear windows. The second half tests one candidate selected on the first. Each half must show fewer false alarms with no lost hits.</p>
      <p>Each candidate changes one requirement. The live warning rule and repair approvals stay unchanged.</p>
      <ul>${Object.entries(r.profiles).filter(([k])=>k!=="default").map(([,label])=>`<li>${label}</li>`).join("")}</ul>
    </details></section>`
}

function history(r,icon){
  return `<section class="panel validation-log">
    <div class="section-title"><h2>${icon("layers",19)}Recent outcomes</h2><span class="tag">${r.excluded} excluded in total</span></div>
    ${!r.recent.length?`<p>No completed windows yet. Interrupted observations are excluded from calibration.</p>`:
     r.recent.map(row=>{
        const skip=excluded[row.outcome]
        const warned=row.votes.length>0
        const label=skip?"Excluded":row.outcome==="clear"?(warned?"False alarm":"Correct negative"):(warned?"Predicted":"Missed")
        const rule=r.profiles[row.policy]
        return `<div class="validation-entry">
          <div><strong>${fmtDate(row.start)} · ${fmtTime(row.start)}</strong><small>Closed ${fmtTime(row.closed)}</small></div>
          <div><strong>${skip || incidents[row.outcome] || "Clear for 15 min"}</strong>
            <small>${warned?row.signals.map(k=>sources[k]).join(" · "):"No warning"}</small></div>
          <div><strong>${row.votes.includes(row.policy)?"Shadow warned":"Shadow silent"}</strong><small>${rule}</small></div>
          <span class="status ${skip?"verifying":label==="Missed" || label==="False alarm"?"active":"recovered"}">${label}</span>
        </div>`
     }).join("")}
    </section>`
}

export function renderValidation({panel,data,scenario,step,live,offline,icon}){
  const demo=!live && scenario==="calibration"
  const r=data.validation
  const stale=live && (offline || !r || Date.now()/1000-r.last>30)
  const replay=demo?`<div class="practice-bar">${icon("flask")}<b>Simulated · Step ${step+1} of 4</b>
    <button class="button primary" data-action="next-minute">${["Check candidate","Test on new cases","Show a missed fault","Restart replay"][step]} ${icon("right",16)}</button></div>`:
    `<div class="validation-tools"><p>Compare warnings with observed faults. Shadow decisions cannot alter live alerts or repairs.</p>
    <button class="button" data-action="practice" data-id="calibration">${icon("flask",16)}Replay calibration</button></div>`
  if(!r || stale){
    panel.innerHTML=replay+`<div class="panel risk-empty"><h2>Validation unavailable</h2><p>${!live?"Choose a calibration replay or switch to Live Prometheus.":r?"Waiting for the next fresh observation.":"Start CoreScope with cloud lab monitoring enabled."}</p></div>`
    return
  }
  const expanded=panel.querySelector(".validation-gate details[open]")
  const warning={memory:"History is in memory only.",unavailable:"Stored history could not be read. Showing this session only.",write_failed:"The latest update could not be saved."}[r.storage]
  panel.innerHTML=replay+(warning?`<p class="advisory watch">${warning}</p>`:"")+observation(r,icon,demo)+
    `<div class="validation-panels">${performance(r,icon)}${calibration(r,icon,expanded)}</div>`+history(r,icon)
}
