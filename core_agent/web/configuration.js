// Inspection only. Live snapshots are never recalculated by browser actions.
const scopes={lab:"Main lab",n4:"N4 guest",n6:"N6 guest"}
const cases={dnn:"DNN",slice:"Slice",plmn:"PLMN",tac:"Tracking area",subscriber:"Subscription"}
const escapeText=value=>String(value).replaceAll("&","&amp;").replaceAll("<","&lt;").replaceAll(">","&gt;")
const when=t=>new Date(t*1000).toLocaleString([], {month:"short",day:"numeric",hour:"2-digit",minute:"2-digit",second:"2-digit"})
const verdicts={match:"Match",mismatch:"Mismatch",unknown:"Unresolved"}
const pick=(id,label,selected)=>`<button data-compare="${id}" aria-pressed="${id===selected}">${label}</button>`

function table(profile,icon){
  const rows=profile.checks
  return `<section class="panel cfg-profile">
    <div class="section-title"><h2>${icon("phone",17)}${escapeText(profile.profile)}</h2>
      <small>${rows.filter(r=>r.state==="match").length} / ${rows.length} matched</small></div>
    <div class="cfg-table">
      <div class="cfg-row cfg-head"><span>Check</span><span>UE or gNB</span><span>Expected settings</span><span>Result</span></div>
      ${rows.map(r=>`<div class="cfg-row ${r.state}">
        <div><strong>${escapeText(r.label)}</strong><small>${escapeText(r.path)}</small></div>
        <div><small>UE or gNB</small>${escapeText(r.actual)}</div>
        <div><small>Expected settings</small>${escapeText(r.expected)}</div>
        <span class="cfg-badge">${icon(r.state==="match"?"done":"warn",14)}${verdicts[r.state]}</span>
      </div>`).join("")}
    </div></section>`
}

function diagnosis(report,icon){
  const findings=report.profiles.flatMap(p=>p.checks.filter(c=>c.state!=="match").map(c=>({...c,profile:p.profile})))
  if(!findings.length)return ""
  return `<section class="cfg-fixes panel"><h2>${icon("warn",18)}Recommended checks</h2>
    ${findings.map(r=>`<div><strong>${escapeText(r.profile)} · ${escapeText(r.label)}</strong>
      <p>${escapeText(r.correction)}</p><p><b>Verify</b> · ${escapeText(r.verify)}</p></div>`).join("")}</section>`
}

export function renderConfiguration(panel,data,live,offline,examples,icon,sourceLinks){
  const key=panel.dataset.selection
  const selection=Object.hasOwn(scopes,key)||Object.hasOwn(cases,key)?key:"lab"
  const synthetic=Object.hasOwn(cases,selection)
  const fresh=live && !offline && Date.now()/1000-data.time<=30 && Date.now()/1000-data.time>=-5
  const report=synthetic?examples[selection]:fresh?data.configuration?.[selection]:null
  const focused=panel.contains(document.activeElement)?document.activeElement.dataset.compare:null
  const controls=`<div class="cfg-controls">
    <div role="group" aria-label="Configuration source">${Object.entries(scopes).map(([key,label])=>pick(key,label,selection)).join("")}</div>
    <div role="group" aria-label="Simulated examples"><span>${icon("flask",15)} Examples</span>
      ${Object.entries(cases).map(([key,label])=>pick(key,label,selection)).join("")}</div>
  </div>`
  let content
  if(!report?.profiles){
    const note=!live?"Switch to Live Prometheus to see local snapshots.":!fresh?"Waiting for a current dashboard poll.":
      report?.state==="stale"?"The last comparison is more than five minutes old.":report?.advice||
      "No current comparison has been recorded for this guest."
    content=`<section class="panel cfg-empty"><h2>${icon("clock",18)}${scopes[selection]} · No current result</h2>
      <p>${escapeText(note)}</p><p>Choose an example above or check the selected lab on the Docker host.</p>
      <code>python3 -m core_agent.configcheck --scope ${selection}</code></section>`
  }else{
    const ok=report.state==="ready"
    const title=ok?"Settings match":"Configuration needs review"
    const description=synthetic?"Simulated example · Live settings and history are unchanged.":
      `${scopes[selection]} · Compared ${when(report.at)} · Read only`
    content=`<section class="panel cfg-result ${ok?"cfg-ok":"cfg-blocked"}">
      <div class="cfg-mark">${icon(ok?"done":"warn",23)}</div>
      <div><h2>${title}</h2><p>${description}</p></div>
      <div class="cfg-count"><b>${report.matched} / ${report.total}</b> checks matched</div>
    </section>
    ${selection==="lab"?`<a class="drift-shortcut" href="#drift" data-action="review-drift">Compare with the verified reference ${icon("right",15)}</a>`:""}
    ${diagnosis(report,icon)}
    ${report.profiles.map(p=>table(p,icon)).join("")}
    <section class="cfg-foot"><p>Compared against the test subscription and Open5GS boot settings.
      Verify registration, a new PDU session and application traffic separately.</p>
      ${sourceLinks(report)}</section>`
  }
  panel.innerHTML=controls+content
  panel.onclick=event=>{
    const target=event.target.closest("button[data-compare]")
    if(!target)return
    panel.dataset.selection=target.dataset.compare
    renderConfiguration(panel,data,live,offline,examples,icon,sourceLinks)
  }
  if(focused)panel.querySelector('[data-compare="'+focused+'"]')?.focus({preventScroll:true})
}
