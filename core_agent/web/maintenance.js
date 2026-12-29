// Server-generated historical assessments. Selection and replay change only this browser.
const states={forecast:"Forecast",breach:"Threshold reached",pending:"Confirming",checking:"Verifying",watch:"Watch",recovered:"Improved",stable:"Stable",learning:"Learning"}
const names={amf:"AMF",smf:"SMF",upf:"UPF",pcf:"PCF",n3:"N3"}
const percent=value=>value==null?"—":value.toLocaleString("en-US",{maximumFractionDigits:1})+"%"
const clock=t=>new Date(t*1000).toLocaleTimeString("en-GB",{hour:"2-digit",minute:"2-digit"})
const status=i=>states[i.state]
const active=i=>["forecast","breach","checking","watch"].includes(i.state)
const rule=i=>i.id==="n3"?"Egress as a percentage of ingress":"Open file descriptors as a percentage of the process limit"

function plot(item,end){
  const points=item.series
  if(!points.length)return '<div class="no-series">No continuous measurements available</div>'
  const wide=window.innerWidth>680, w=wide?665:312, h=wide?187:155
  const left=wide?48:36, width=w-left-12
  const lead=item.due?(item.due-end)/60:0
  const high=Math.max(100,Math.ceil(Math.max(...points,item.boundary || 0)/20)*20)
  const y=v=>h-10-(h-24)*v/high
  const x=m=>left+width*(m+59)/(59+(lead?15:0))
  const coords=points.map((v,k)=>[x(k-points.length+1),y(v)])
  const last=coords.at(-1)
  const ticks=wide?[-59,-45,-30,-15,0]:[-59,-30,0]
  if(lead)ticks.push(15)
  const grid=[0,0.25,0.5,0.75,1].map(f=>`
    <line x1="${left}" y1="${y(f*high)}" x2="${w-12}" y2="${y(f*high)}" stroke="#e8eaf3"/>
    <text x="${left-7}" y="${y(f*high)+4}" text-anchor="end">${Math.round(f*high)}%</text>`).join("")
  const threshold=item.boundary==null?"":`<line x1="${left}" x2="${w-12}" y1="${y(item.boundary)}" y2="${y(item.boundary)}" stroke="#d98122" stroke-dasharray="5 4" stroke-width="1.6"/>`
  const prediction=lead?`<path d="M${last} L${x(lead)},${y(item.boundary)}" stroke="#7051f6" stroke-width="2.5" fill="none" stroke-dasharray="5 4"/>
    <circle cx="${x(lead)}" cy="${y(item.boundary)}" r="4" fill="#d98122"/>`:""
  return `<svg class="history-chart" viewBox="0 0 ${w} ${h+21}" role="img" aria-label="${rule(item)} · ${points.length} one-minute readings · latest ${percent(item.current)}">
    <defs><linearGradient id="history-fill" x1="0" y1="0" x2="0" y2="1"><stop stop-color="#7958fe" stop-opacity=".20"/><stop offset="1" stop-color="#7653fa" stop-opacity=".025"/></linearGradient></defs>
    ${grid}${threshold}
    <path d="M${coords[0][0]},${y(0)} L${coords.join(" L")} L${last[0]},${y(0)} Z" fill="url(#history-fill)"/>
    <polyline points="${coords.join(" ")}" fill="none" stroke="#6844ec" stroke-width="2.6" stroke-linejoin="round"/>
    ${prediction}<circle cx="${last[0]}" cy="${last[1]}" r="4.5" stroke="white" stroke-width="2" fill="#6844ec"/>
    ${ticks.map(t=>`<text x="${x(t)}" y="${h+12}" text-anchor="${t===-59?"start":t===ticks.at(-1)?"end":"middle"}">${t>0?"+15m":clock(end+t*60)}</text>`).join("")}
    ${coords.map(([cx,cy],k)=>`<circle cx="${cx}" cy="${cy}" r="5" fill="transparent"><title>${clock(end-(points.length-1-k)*60)} · ${percent(points[k])}</title></circle>`).join("")}
  </svg>`
}

function explanation(i,p){
  const e=i.episode
  if(i.state==="learning")return i.samples<p.required?
    `The model needs ${p.required} consecutive valid minutes. ${i.samples} available.`:
    "The N3 reference or offered traffic is too variable to project a threshold."
  if(i.state==="pending")return "One reading suggests a crossing. Wait for another complete minute before scheduling a check."
  if(i.state==="forecast")return `At the current rate, this signal could reach ${percent(i.boundary)} at ${clock(i.due)}. Review it within ${(i.due-p.end)/60} min.`
  if(i.state==="checking")return "One improved observation. Wait for the next complete minute to verify the change."
  if(i.state==="recovered")return `Two improved minutes confirmed at ${clock(e.cleared)}. The maintenance watch has cleared.`
  if(i.state==="breach")return "The maintenance threshold has been reached. Check the workload and service health now."
  if(i.state==="watch")return "The earlier warning is still under review. The latest slope does not support a new crossing time."
  return "No confirmed crossing projected in the next 15 minutes. Continue routine monitoring."
}

export function renderMaintenance({panel,notice,data,selected,step,live,offline,icon}){
  const p=data.prevention
  const stale=live && (offline || Date.now()/1000-data.time>30 || (p && Date.now()/1000-p.end>90))
  const replay=!live && !!p?.items
  const chooser=`<div class="replay-links">${icon("flask",17)}<b>Try a replay</b>
    <button data-action="practice" data-id="capacity">SMF capacity ${icon("right",14)}</button>
    <button data-action="practice" data-id="return_path">N3 return traffic ${icon("right",14)}</button>
    <small>Simulated data · No lab changes</small></div>`
  notice.hidden=!!(stale || !p?.attention)
  notice.textContent=notice.hidden?"":p.items[0].title+" · "+status(p.items[0])+" · Review forecast →"
  if(!p?.items || stale){
    const message=stale?"Live data is stale. Waiting for a fresh observation.":
      p?.state==="paused"?"Assessment paused during an incident, exercise, workload change or gap in live measurements.":
      p?.state==="unavailable"?"Historical data is unavailable. The agent will retry on the next minute.":
      live?"Start the dashboard in cloud lab mode to assess historical telemetry.":"Choose a maintenance replay below to inspect an hour of simulated measurements."
    panel.innerHTML=`<div class="panel maintenance-empty">${icon("trend",26)}<h2>Forecasts on hold</h2><p>${message}</p></div>${chooser}`
    return
  }
  const i=p.items.find(item=>item.id===selected) || p.items[0]
  const n3=i.id==="n3", e=i.episode
  const next=["Advance 7 min","Simulate improvement","Verify next minute","Restart replay"][step]
  const guide=n3?"traffic":i.id
  const flags=p.attention?`${p.attention} to review`:""
  const rows=p.items.map(item=>`<button data-action="signal" data-id="${item.id}" aria-pressed="${i.id===item.id}">
    <span class="sig-icon">${icon(item.id==="n3"?"traffic":"database")}</span>
    <span><strong>${item.title}</strong><small class="${active(item)?"review":""}">${status(item)} · ${item.samples} min</small></span>
    <b>${percent(item.current)}</b>${icon("chevron",15)}</button>`).join("")
  const episode=e?`<div class="moment-list"><span>Warning <b>${clock(e.since)}</b></span>
    ${e.predicted?`<span>First estimate <b>${clock(e.predicted)}</b></span>`:""}
    ${e.crossed?`<span>Threshold reached <b>${clock(e.crossed)}</b></span>`:""}
    <span>Improvement checks <b>${e.passes} / 2</b></span></div>`:""
  const focus=panel.contains(document.activeElement)?document.activeElement.dataset:null
  panel.innerHTML=`
    ${replay?`<div class="practice-bar">${icon("flask")}<b>Simulated · Step ${step+1} of 4</b>
      <button class="button primary" data-action="next-minute">${next} ${icon("right",15)}</button></div>`:""}
    <div class="maintenance-grid">
      <div class="signal-stack">
        <section class="panel signal-menu">
          <div class="section-title"><h2>${icon("layers")}Signals</h2><span class="tag">${flags || p.ready+" of 5 assessed"}</span></div>
          ${rows}
        </section>
        <p class="model-note">One hour of history · Updated each minute. Two consecutive projections confirm a warning. Forecasts cannot trigger repairs.</p>
      </div>
      <section class="panel signal-detail">
        <div class="section-title"><h2>${i.title}</h2><span class="tag ${active(i)?"review":""}">${status(i)}</span></div>
        <p>${rule(i)}</p>
        <div class="readings">
          <div>Current<strong>${percent(i.current)}</strong></div>
          <div>${n3?"Baseline":"Descriptors"}<strong>${n3?percent(i.baseline):i.limit?i.used+" / "+i.limit:"—"}</strong></div>
          <div>Threshold<strong>${percent(i.boundary)}</strong></div>
          <div>Trend per min<strong>${i.slope==null?"—":(i.slope>0?"+":"")+Number(i.slope.toFixed(2))+" pp"}</strong></div>
        </div>
        ${plot(i,p.end)}
        <div class="plot-key"><span>Observed</span>${i.due?"<span>Projected</span>":""}${i.boundary!=null?"<span>Threshold</span>":""}</div>
        <div class="advisory ${active(i)?"watch":""}">${icon(active(i)?"warn":"activity",18)}<span>${explanation(i,p)}</span></div>
        ${episode}
        <div class="maintenance-steps">
          <h3>Preventive checks</h3><p>${i.action}</p>
          <h3>Verify improvement</h3><p>${i.verify}</p>
          <button class="text-link" data-action="guide" data-id="${guide}">Open ${n3?"N3":names[i.id]} runbook ${icon("right",15)}</button>
        </div>
        <small>${n3?"The packet rate ratio can change with demand. It cannot measure packet loss.":"The 80% threshold is a lab planning rule. It does not predict an outage."} Trend uses percentage points (pp).</small>
      </section>
    </div>${chooser}`
  if(focus?.action)panel.querySelector(`[data-action="${focus.action}"]${focus.id?'[data-id="'+focus.id+'"]':''}`)?.focus({preventScroll:true})
}
