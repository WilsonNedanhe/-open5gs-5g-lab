// Stored comparisons are advisory. Page visits never collect or acknowledge a reading.
const cases={dnn:"DNN",tac:"Tracking area",compatible:"Compatible",late:"Late scan",restored:"Restored"}
const titles={learning:"Learning the reference",waiting:"Waiting for a scan",clear:"No drift detected",
  changed:"Settings changed",restored:"Reference restored",checking:"Verifying service",
  paused:"Exercise in progress",stale:"Waiting for fresh settings",unavailable:"History unavailable"}
const escape=value=>String(value).replaceAll("&","&amp;").replaceAll("<","&lt;").replaceAll(">","&gt;")
const when=stamp=>new Date(stamp*1000).toLocaleString([],{month:"short",day:"numeric",hour:"2-digit",minute:"2-digit",second:"2-digit"})
const transition=(item,icon)=>`<span class="drift-values"><code>${escape(item.before)}</code>${icon("right",15)}<code>${escape(item.after)}</code></span>`

export function incidentDrift(result,item,icon){
  const link=result?.correlations.find(r=>r.id===item.id&&r.opened===item.opened)
  if(!link)return ""
  return `<section class="finding drift-case"><h4>Earlier configuration change</h4>
    ${link.fields.map(field=>`<p>${escape(field.label)} · seen ${link.sample-field.since} s before the failed measurement</p>
      ${transition(field,icon)}`).join("")}
    <p>Compare the change with the intended settings. Timing alone cannot establish the cause.</p>
    <button class="text-link" data-action="review-drift">Review drift history ${icon("right",15)}</button></section>`
}

function comparison(result,icon,at){
  if(!result.changes.length)return ""
  return `<section class="panel drift-review">
    <h2>${icon("layers",18)} Changes from the reference</h2>
    ${result.changes.map(item=>`<article>
      <div><h3>${escape(item.label)}</h3>
        <small>${item.since?"First seen "+at(item.since):"Change time unknown"}</small>
        ${transition(item,icon)}
      </div>
      <div><strong>${item.fixes.length?"Rollback review":"Operator review"}</strong>
        <p>${escape(item.advice)}</p><p><b>Verify</b> · ${escape(item.verify)}</p>
      </div></article>`).join("")}</section>`
}

function timeline(result,icon,at,incidents,selection){
  const events=[]
  for(const entry of result.history){
    events.push({at:entry.at,title:entry.restored?"Reference settings returned":"New settings observed",
      detail:entry.changes.map(row=>`<div>${escape(row.label)} ${transition(row,icon)}</div>`).join("")+
        (entry.gap?"<small>Scan gap · exact order unknown</small>":"")})
    if(entry.checks.length)events.push({at:entry.checks[1],good:true,title:"Service checks passed",
      detail:"Two independent observations confirmed registration, sessions, N3 traffic and N6 echo."})
  }
  for(const event of result.correlations){
    const known=!result.simulated && incidents.some(item=>item.id===event.id&&item.opened===event.opened)
    events.push({at:event.sample,warning:true,title:escape(event.title),
      detail:event.fields.map(item=>`<p>${escape(item.label)} was first observed with a new value ${event.sample-item.since} s before the failed measurement.</p>`).join("")+
        `<p>Timing and the affected procedure are consistent with this fault. The cause remains unconfirmed.</p>`+
        (known?`<button class="text-link" data-action="incident" data-id="${event.id}-${event.opened}">Review incident ${icon("right",14)}</button>`:"")})
  }
  if(selection==="late")events.push({at:result.start+120,warning:true,title:"PDU session loss",
    detail:"The first scan showing a different DNN came 10 s later. No earlier change can be established."})
  events.sort((a,b)=>b.at-a.at)
  return `<section class="panel drift-log"><h2>${icon("clock",18)} Change history</h2>
    ${events.length?`<ol>${events.map(event=>`<li class="${event.warning?"drift-fault":event.good?"drift-pass":""}">
      <small>${at(event.at)}</small><h3>${event.title}</h3><div>${event.detail}</div></li>`).join("")}</ol>`:
      `<p class="drift-empty">Changes and related incidents will appear here as the lab is monitored.</p>`}
    <p class="drift-note">Scan times show when a change was observed. The exact edit time may be earlier.</p>
  </section>`
}

function reference(base,icon,at){
  return `<section class="panel drift-base">
    <h2>${icon("done",18)} Verified reference</h2>
    <p>${at(base.checks[1])} · Two service checks passed</p>
    <dl>${base.settings.map(row=>`<div><dt>${escape(row.label)}</dt><dd>${escape(row.value)}</dd></div>`).join("")}</dl>
  </section>`
}

export function renderDrift(panel,notice,data,live,examples,icon,sourceLinks){
  const choice=panel.dataset.selection
  const selection=Object.hasOwn(cases,choice)?choice:"lab"
  const synthetic=selection!=="lab"
  const fresh=live && Date.now()/1000-data.time<=30 && Date.now()/1000-data.time>=-5
  const current=fresh&&(!data.drift?.at || Date.now()/1000-data.drift.at<=300)?data.drift:null
  notice.hidden=current?.state!=="changed"
  if(!notice.hidden)notice.innerHTML=`${icon("layers",16)} Configuration drift · ${current.changes.length} changed ${current.changes.length===1?"setting":"settings"} · Review ${icon("right",15)}`
  const result=synthetic?examples[selection]:current
  const at=stamp=>synthetic?`+${stamp-result.start} s`:when(stamp)
  const focused=panel.contains(document.activeElement)?document.activeElement.dataset.drift:null
  const pick=(key,label)=>`<button data-drift="${key}" aria-pressed="${selection===key}">${label}</button>`
  const controls=`<div class="cfg-controls">
    <div>${pick("lab","Main lab")}</div>
    <div role="group" aria-label="Drift examples"><span>${icon("flask",15)} Examples</span>
      ${Object.entries(cases).map(([key,label])=>pick(key,label)).join("")}</div></div>`
  const good=["clear","restored"].includes(result?.state)
  const subtitle=synthetic?"Simulated example · No changes to live history":result?.at?"Main lab · Scanned "+at(result.at):"Main lab · Read only"
  let body
  if(!result){
    body=`<section class="panel cfg-empty"><h2>${icon("clock",18)} No live drift comparison</h2>
      <p>Use Live Prometheus with local cloud lab history, or explore a simulated example.</p></section>`
  }else{
    const count=result.changes.length
    const summary=result.baseline && ["clear","changed","restored"].includes(result.state)?
      `<b>${count}</b> changed ${count===1?"setting":"settings"}`:
      ["learning","checking"].includes(result.state)?`<b>${result.passes} / 2</b> service checks`:""
    body=`<section class="panel cfg-result ${good?"cfg-ok":"cfg-blocked"}">
      <div class="cfg-mark">${icon(good?"done":count?"layers":"clock",22)}</div>
      <div><h2>${titles[result.state]}</h2><p>${subtitle}</p><p>${escape(result.message)}</p></div>
      <div class="cfg-count">${summary}</div></section>
      ${comparison(result,icon,at)}
      ${!synthetic||["dnn","tac","compatible"].includes(selection)?
        `<a class="drift-shortcut" href="#remediation" data-action="review-plan" data-id="${selection}">Review repair plan ${icon("right",15)}</a>`:""}
      ${result.baseline?`<div class="drift-grid">${timeline(result,icon,at,data.incidents,selection)}${reference(result.baseline,icon,at)}</div>`:
        `<section class="panel cfg-empty"><h2>Establish a healthy reference</h2>
        <p>Check the main lab settings and confirm that service is healthy. Each check needs new measurements and packet movement in both directions.</p>
        <code>python3 -m core_agent.configcheck --scope lab</code></section>`}
      <section class="cfg-foot"><p>Read only · Review planned changes with the operator before restoring any setting.</p>${sourceLinks(result)}</section>`
  }
  panel.innerHTML=controls+body
  panel.onclick=event=>{
    const target=event.target.closest("button[data-drift]")
    if(!target)return
    panel.dataset.selection=target.dataset.drift
    renderDrift(panel,notice,data,live,examples,icon,sourceLinks)
  }
  if(focused)panel.querySelector('[data-drift="'+focused+'"]')?.focus({preventScroll:true})
}
