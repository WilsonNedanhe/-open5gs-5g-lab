// All evidence and decisions come from the selected server observation.
const labels={quiet:"No warning",partial:"Partial coverage",watch:"Watch",warning:"Early warning",learning:"Collecting data"}
const glyphs={pfcp:"network",registration:"phone",setup:"clock",resources:"database"}
const rules={
  pfcp:"One or more SMF or UPF timeout reports in five minutes. Multiple reports may describe the same interruption.",
  registration:"Two or more failed initial registration attempts in five minutes. The UE can retry, so failures do not count unique subscribers.",
  setup:"The latest unambiguous PDU request to accept took at least one second within the last five minutes. Retries and rejects cannot supply a timing.",
  resources:"Two high readings on the same process. Watch at 75% of one CPU core, 80% of the descriptor limit, or a memory increase of at least 25% and 16 MiB."
}

function signal(row,icon){
  const state=row.alert?"Elevated":row.available?"In range":"No reading"
  return `<div class="risk-row">
    <div class="risk-value"><span class="square ${row.alert?"orange":"purple"}">${icon(glyphs[row.id])}</span>
      <div><h3>${row.title}</h3><small>${state}</small></div></div>
    <div class="risk-read"><strong>${row.value}</strong><p>${row.detail}</p></div>
    <div class="risk-strip" role="img" aria-label="${row.title} last seven minutes, oldest first. ${row.trend.map(v=>v==null?"Unavailable":v?"Elevated":"In range").join(", ")}">
      ${row.trend.map((v,i)=>`<i class="${v==null?"gap":v?"high":"ok"}" title="${i-6} min · ${v==null?"Unavailable":v?"Elevated":"In range"}"></i>`).join("")}
    </div></div>`
}

function incident(data,icon){
  const entry=data.incidents[0]
  const count=data.active[entry.id]
  return `<div class="panel risk-empty"><h2>${icon("warn")} ${entry.title}</h2><p>${entry.meaning}</p>
    <p>${count?"One fresh sample passed. A second independent sample is required.":"The monitor opened an incident. Forecasting is paused."}</p>
    <button class="text-link" data-action="guide" data-id="${entry.id}">Open runbook ${icon("right")}</button></div>`
}

function processes(rows,open){
  const readings=rows.find(row=>row.id==="resources")?.processes
  if(!readings?.length)return ""
  return `<details class="risk-processes" ${open?"open":""}><summary>Process measurements</summary>
    <table><thead><tr><th>Function</th><th>CPU</th><th>Memory</th><th>5 min change</th><th>Open files</th></tr></thead><tbody>
    ${readings.map(p=>`<tr><th scope="row">${p.nf}</th><td>${p.cpu}%</td><td>${p.memory}</td>
       <td>${p.growth>0?"+":""}${p.growth}</td><td>${p.files}%</td></tr>`).join("")}
    </tbody></table><p>CPU is relative to one core. Resident memory and its change are in MiB. Open files are a share of the process limit.</p>
    </details>`
}

export function renderRisk({panel,notice,data,live,offline,scenario,step,icon}){
  const result=data.prevention?.risk
  const stale=live && (offline || Date.now()/1000-data.time>30 || (result && Date.now()/1000-result.end>90))
  const demo=!live && scenario.startsWith("risk_")
  const replayName=scenario==="risk_n4"?"N4 association":"Registration"
  const next=["Confirm next minute","Advance 5 min","Check recovery","Verify next sample","Restart replay"][step]
  notice.hidden=stale || result?.state!=="warning"
  notice.textContent=notice.hidden?"":`${result.persistent.length} persistent signals · Review fault risk →`
  const chooser=`<div class="replay-links">${icon("flask",17)}<b>Try a replay</b>
    <button data-action="practice" data-id="risk_n4">N4 association ${icon("right",14)}</button>
    <button data-action="practice" data-id="risk_access">Registration ${icon("right",14)}</button>
    <small>Simulated data · No lab changes</small></div>`
  const bar=demo?`<div class="practice-bar">${icon("flask")}<b>Simulated · ${replayName} · Step ${step+1} of 5</b>
    <button class="button primary" data-action="next-minute">${next} ${icon("right",15)}</button></div>`:""
  if(!result || stale){
    const text=stale?"Waiting for fresh observations.":live?"Wait for a clear cloud lab observation with current history.":"Choose a fault risk replay below to see the signals leading up to a failure."
    panel.innerHTML=bar+(demo && data.incidents.length?incident(data,icon):
      `<div class="panel risk-empty"><h2>Risk assessment unavailable</h2><p>${text}</p></div>`)+chooser
    return
  }
  const urgent=result.state==="warning" || result.state==="watch"
  const rows=result.signals
  const open=panel.querySelector(".risk-checks details[open]")
  const showProcesses=panel.querySelector(".risk-processes[open]")
  const stamp=new Date(result.end*1000).toLocaleTimeString([], {hour:"2-digit",minute:"2-digit"})
  panel.innerHTML=bar+`<div class="risk-banner panel ${urgent?"raised":""}">
    <div><span class="risk-caption">${icon("activity",17)}15-minute outlook · ${stamp}</span>
    <h2>${demo && step===4?"Recovery verified":labels[result.state]}</h2>
    <p>${demo && step===4?"Two fresh observations confirmed recovery. ":""}${result.message}</p></div>
    <div class="risk-count"><div><strong>${result.available} / 4</strong>Available</div>
      <div><strong>${result.active.length}</strong>Elevated</div><div><strong>${result.persistent.length}</strong>Persistent</div></div>
    </div>
    <div class="risk-grid">
      <section class="panel">
        <div class="section-title"><h2>${icon("layers",19)}Signal history</h2><span class="tag">Last 7 minutes</span></div>
        ${rows.length?rows.map(row=>signal(row,icon)).join(""):'<p class="risk-warmup">The first assessment needs five minutes of change. A second window confirms persistence.</p>'}
        <div class="risk-key"><span><i class="ok"></i>In range</span><span><i class="high"></i>Elevated</span><span><i class="gap"></i>No reading</span>Oldest to newest</div>
        ${processes(rows,showProcesses)}
      </section>
      <aside class="panel analysis"><div class="section-title"><h2>${icon("sparkle",19)}Agent assessment</h2></div>
        <div class="risk-checks">
          <p>Two different signals must stay elevated across consecutive readings. At least one must provide fresh evidence. A warning cannot start a repair.</p>
          ${rows.filter(row=>row.alert).map(row=>`<div><h3>${row.title}</h3><p>${row.action}</p><button class="text-link" data-action="guide" data-id="${row.guide}">Open runbook ${icon("right",14)}</button></div>`).join("")}
          ${!result.active.length?'<div><h3>What to check next</h3><p>Review the next session setup when the UE requests one. An idle UE supplies no fresh latency measurement.</p></div>':""}
          <details ${open?"open":""}><summary>How warnings work</summary>
          ${Object.values(rules).map(rule=>`<p>${rule}</p>`).join("")}</details>
        </div>
      </aside>
    </div>`+chooser
}
