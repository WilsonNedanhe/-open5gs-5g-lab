// All four models share the same issue time. Selection never initiates a new observation.
const roles={amf:["phone","purple"],smf:["layers","blue"],upf:["traffic","teal"],pcf:["book","orange"]}
const labels={low:"Low",watch:"Watch",elevated:"Elevated",unavailable:"No score"}
const percent=x=>(x*100).toFixed(1)+"%"
const clock=t=>new Date(t*1000).toLocaleTimeString([], {hour:"2-digit",minute:"2-digit"})

function card(item,selected,icon){
  const [glyph,color]=roles[item.id]
  return `<button class="panel nf-card ${item.state}" data-action="choose-function" data-id="${item.id}" aria-pressed="${item.id===selected}">
    <span class="nf-name"><span class="square ${color}">${icon(glyph,18)}</span>${item.id.toUpperCase()}
    <span class="nf-state">${labels[item.state]}</span></span>
    <span class="nf-target">${item.title}</span>
    <span class="nf-score"><b>${item.score==null?"—":(item.score*100).toFixed(1)}</b> / 100</span>
    ${item.score==null?"":`<progress aria-label="${item.id.toUpperCase()} risk score" value="${item.score}" max="1"></progress>`}
    <span class="nf-context">${item.context || "Incomplete evidence"}</span></button>`
}

function detail(item,icon,expanded){
  const conf=item.confidence
  const show=item.score!=null
  const top=Math.max(0,...item.evidence.map(r=>r.contribution))
  return `<div class="nf-grid">
    <section class="panel nf-signals">
      <div class="section-title"><h2>${icon("activity",19)}${item.id.toUpperCase()} evidence</h2><span class="tag">Last 5 min</span></div>
      <p><b>Event being forecast</b> · ${item.target}</p>
      ${show?`<dl>${item.evidence.map(r=>`<div><dt>${r.title}</dt>
       <dd>${item.score>=.25 && r.contribution===top?'<span class="tag">Top driver</span>':""}${r.value}</dd></div>`).join("")}</dl>`:""}
      <div class="nf-confidence">
      <div><h3>Simulation confidence</h3><strong>${conf?percent(conf.rate):"—"}</strong></div>
      <p>${conf?`${conf.correct} of ${conf.count} decisions in this score band matched the outcome. 95% interval of ${percent(conf.low)} to ${percent(conf.high)}.`:
        show?"Too few calibration cases in this score band.":"No confidence estimate without a score."}</p></div>
    </section>
    <aside class="panel analysis nf-why">
      <div class="section-title"><h2>${icon("sparkle",19)}Agent assessment</h2></div>
      <h3>${show?item.state==="low"?"Current outlook":"Possible cause":"Waiting for evidence"}</h3>
      <p>${item.reason}</p>
      ${show && item.state!=="low"?`<p>${item.alternative}</p>`:""}
      <h3>What to check</h3><p>${item.check}</p>
      <button class="text-link" data-action="guide" data-id="${item.guide}">Open runbook ${icon("right",14)}</button>
      <details ${expanded?"open":""}><summary>How to read these scores</summary>
      <p>Each model uses six minute readings. Scores below 25 are low, 25 to under 50 are on watch, and 50 or above are elevated. The top driver contributes most to the model output. It cannot prove the cause.</p>
      <p>Confidence measures agreement with outcomes on separate simulated cases in the same 25-point band. A score of 50 or more predicts the event. The interval describes sampling uncertainty in that simulation.</p>
      <p>Live accuracy is unknown. These advisory scores cannot open incidents or authorize repairs.</p>
      </details>
    </aside></div>`
}

function replay(trace,metrics,step,icon){
  if(!trace)return ""
  const nf=trace.nf.toUpperCase()
  const status=trace.failed?"Target observed":trace.passes===2?"Two healthy readings":trace.passes?"First healthy reading":"Forecast issued"
  const note={
    amf:`Registered UEs · ${metrics.registered}`,
    smf:`PDU sessions · ${metrics.sessions} · Registered UEs · ${metrics.registered}`,
    upf:`N3 packets/s · ${metrics.n3_in_pps} in · ${Number(metrics.n3_out_pps.toFixed(2))} out`,
    pcf:trace.failed?"PCF gauge is zero. The scrape still passes.":`Policy sessions · ${metrics.policies} · PDU sessions · ${metrics.sessions}`
  }[trace.nf]
  return `<div class="practice-bar">${icon("flask")}<b>Simulated · ${nf} · +${trace.minute} min · ${status}</b>
    <span>${note}</span>
    <button class="button primary" data-action="next-minute">${["Advance 5 min","Check recovery","Verify next sample","Restart replay"][step]} ${icon("right",16)}</button></div>`
}

export function renderFunctions({panel,data,selected,step,live,offline,icon}){
  const result=data.prevention?.functions
  const trace=!live && data.prevention?.trace
  const now=Date.now()/1000
  const stale=live && (offline || now-data.time>30 || data.time>now+5 || (result && (now-result.end>90 || result.end>now+5)))
  const chooser=`<div class="replay-links">${icon("flask",17)}<b>Replay a prediction</b>
    ${Object.keys(roles).map(id=>`<button data-action="practice" data-id="predict_${id}">${id.toUpperCase()} ${icon("right",14)}</button>`).join("")}
    <small>Simulated data · No lab changes</small></div>`
  if(!result || stale){
    const msg=stale?"Waiting for fresh readings.":live?"The models need a healthy cloud lab with current telemetry. Forecasts pause during incidents and lab exercises.":"Select a replay below or switch to Live Prometheus."
    panel.innerHTML=`<div class="panel maintenance-empty">${icon("network",24)}<h2>Function forecasts on hold</h2><p>${msg}</p></div>`+chooser
    return
  }
  const best=result.items.reduce((a,b)=>(b.score??-1)>(a.score??-1)?b:a)
  const item=result.items.find(r=>r.id===selected) || best
  const expanded=panel.querySelector("details[open]")
  const focused=panel.contains(document.activeElement)?document.activeElement:null
  panel.innerHTML=replay(trace,data.series.at(-1).metrics,step,icon)+`<div class="nf-intro"><div class="risk-caption">${icon("clock",16)}${trace?"Original forecast · ":""}${result.horizon}-minute outlook · ${clock(result.end)} · ${result.ready} of 4 scored</div>
    <p>Trained on simulations. Scores indicate relative risk. Live accuracy is unknown.</p>
    ${live?`<a class="text-link" data-action="choose-function" data-id="${item.id}" href="#outcomes">Review outcomes ${icon("right",14)}</a>`:""}</div>
    <div class="nf-cards">${result.items.map(r=>card(r,item.id,icon)).join("")}</div>`+detail(item,icon,expanded)+chooser
  if(focused){
    const controls=panel.querySelectorAll("button,summary")
    Array.from(controls).find(b=>b.tagName===focused.tagName && b.dataset.id===focused.dataset.id &&
      b.dataset.action===focused.dataset.action)?.focus({preventScroll:true})
  }
}
