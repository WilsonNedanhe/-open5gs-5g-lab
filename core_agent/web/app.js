import { renderConfiguration } from "./configuration.js"
import { renderDrift, incidentDrift } from "./drift.js"
import { renderRemediation } from "./remediation.js"
import { exampleDialog, renderTrials } from "./trials.js"
import { renderOutcomes } from "./outcomes.js"
import { renderValidation } from "./validation.js"
import { renderFunctions } from "./functions.js"
import { renderRisk } from "./risk.js"
import { renderMaintenance } from "./maintenance.js"
import { createSimulations } from "./simulations.js"
import { topology, nodes } from "./topology.js"
import { createCopilot } from "./copilot.js"

const paths = {
  trend:'<path d="M3 17l6-6 4 4 8-9m-6 0h6v6"/>',
  send:'<path d="M12 20V4m-7 7 7-7 7 7"/>',
  grid: '<rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/>',
  activity: '<path d="M2 12h5l3-9 4 18 3-9h5"/>',
  book: '<path d="M12 6Q7 3 2 5v14q5-2 10 1 5-3 10-1V5q-5-2-10 1v14"/>',
  bell: '<path d="M18 8a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9M10 21q2 2 4 0"/>',
  settings:'<path d="m9.6 3 .4-1h4l.9 2.6 2.1 1.2 2.7-.5 2 3.4-1.8 2V13l1.8 2.2-2 3.5-2.7-.6-2.1 1.2L14 22h-4l-.9-2.7L7 18.1l-2.7.6-2-3.5 1.8-2.2v-2.3l-1.8-2 2-3.4 2.7.5 2.1-1.2Z"/><circle cx="12" cy="12" r="3.5"/>',
  play: '<path d="M6 4.4q0-1.8 1.7-.9l12.1 7.6q1.5.9 0 1.8L7.7 20.5Q6 21.4 6 19.6Z" fill="currentColor" stroke="none"/>',
  flask:'<path d="M9 3h6m-5 0v7L4 19q-1 2 1.5 2h13q2.5 0 1.5-2l-6-9V3M7.5 14h9"/>',
  network:'<rect x="9" y="2" width="6" height="6" rx="1.2"/><rect x="2" y="16" width="6" height="6" rx="1.2"/><rect x="16" y="16" width="6" height="6" rx="1.2"/><path d="M12 8v4m-7 4v-4h14v4"/>',
  expand:'<path d="M4 9V4h5m6 0h5v5m0 6v5h-5M9 20H4v-5"/>',
  sparkle:'<path d="M10 3C9 10 8 11 2 12c6 1 7 2 8 9 1-7 2-8 8-9-6-1-7-2-8-9ZM19 2v6m-3-3h6M19 16v4m-2-2h4"/>',
  down:'<path d="m6 9 6 6 6-6"/>', right:'<path d="M4 12h16m-6-6 6 6-6 6"/>',
  chevron:'<path d="m9 6 6 6-6 6"/>', close:'<path d="m6 6 12 12M6 18 18 6"/>',
  search:'<circle cx="10.5" cy="10.5" r="7"/><path d="M16 16l5 5"/>',
  phone:'<rect x="6" y="2" width="12" height="20" rx="2.5"/><path d="M11 18.5h2"/>',
  layers:'<path d="m12 3 10 5-10 5L2 8ZM2 12l10 5 10-5M2 16l10 5 10-5"/>',
  traffic:'<path d="M7 20V4M2 9l5-5 5 5m5-5v16m-5-5 5 5 5-5"/>',
  warn:'<path d="M10.3 4q1.7-3 3.4 0l8 14q1.6 3-1.7 3H4q-3.3 0-1.7-3ZM12 9v5m0 3v.1"/>',
  check:'<path d="m5 12 4 4L19 6"/>',
  done:'<circle cx="12" cy="12" r="9"/><path d="m8 12 3 3 5-6"/>',
  reload:'<path d="M21 4v6h-6M3 20v-6h6M4.4 8a8 8 0 0 1 14-2L21 10M3 14l2.6 4a8 8 0 0 0 14-2"/>',
  external:'<path d="M14 4h6v6M20 4 10 14m0-9H5v15h14v-5"/>',
  database:'<ellipse cx="12" cy="5" rx="8.5" ry="3"/><path d="M3.5 5v14c0 4 17 4 17 0V5M3.5 12c0 4 17 4 17 0"/>',
  clock:'<circle cx="12" cy="12" r="9"/><path d="M12 7v6l3 2"/>',
}
const icon = (name,size=18) => `<svg aria-hidden="true" width="${size}" height="${size}" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round" fill="none">${paths[name]}</svg>`
const el = id => document.getElementById(id)
document.querySelectorAll("[data-icon]").forEach(e => e.innerHTML=icon(e.dataset.icon,20))

const functions={policy_session:"pcf",registration:"amf", authentication:"amf", session:"smf", traffic:"upf", reachability:"dn", association:"n4"}
const nf = key => functions[key] || key
const metricInfo = {
  registered:["Registered UEs","phone","purple","UEs registered at the AMF"],
  sessions:["PDU sessions","layers","blue","Active data sessions at the SMF"],
  traffic:["N3 traffic","traffic","teal","Combined inbound and outbound packet rate at the UPF"],
  count:["Active incidents","warn","orange","Incidents awaiting two positive recovery observations"],
}
const labels={n6_success:"UE to N6 echo · 1 = reply",amf:"AMF scrape",smf:"SMF scrape",upf:"UPF scrape",pcf:"PCF scrape",
  smf_peers:"Active PFCP peers at SMF",upf_peers:"Active PFCP peers at UPF",
  rejects_5m:"Authentication rejects · 5 min",reg_success_5m:"Successful registrations · 5 min",
  reg_requests_5m:"Registration requests · 5 min", registered:"Registered UEs",
  sessions:"Active PDU sessions",pdu_requests_5m:"PDU requests · 5 min",
  n3_in_pps:"N3 ingress · packets/s",n3_out_pps:"N3 egress · packets/s",
  minimum_ues:"Minimum expected UEs",reject_samples:"Reject samples · 5 min"}
const nodeMetrics = {
  ue:["registered","sessions"],gnb:["reg_requests_5m","n3_in_pps","n3_out_pps"],
  amf:["amf","registered","reg_requests_5m","reg_success_5m","rejects_5m"],
  smf:["smf","sessions","pdu_requests_5m"],pcf:["pcf"],
  upf:["upf","n3_in_pps","n3_out_pps"],dn:["n3_in_pps","n3_out_pps"]
}
const time = seconds=> new Date(seconds*1000).toLocaleTimeString("en-GB",{hour12:false})
const when = seconds=>new Date(seconds*1000).toLocaleString("en-GB",{day:"numeric",month:"short",hour:"2-digit",minute:"2-digit",second:"2-digit"})
const num = v => v==null ? "—" : v.toLocaleString("en-US",{maximumFractionDigits:2})
const mobile = matchMedia("(max-width: 680px)")
let signal=null, selectedFunction=null
let config, data, frames, step=0, scenario="authentication", source="demo", filter="all"
let dialog=null, fetching=0, notified="", noticeTimer, offline=false
const live=()=>source==="live"
const cloud=()=>live() && config.cloudLab
const metrics=()=>data?.series.at(-1).metrics || {}
function association(){
  const m=metrics()
  if(!m.smf || !m.upf || m.smf_peers==null || m.upf_peers==null) return ["unknown","Unknown"]
  if(!m.smf_peers || !m.upf_peers) return ["warning","Down"]
  if("association" in data.active) return ["warning","Verifying"]
  return ["healthy","Associated"]
}
const statuses=()=> {
  const m=metrics(), states={}
  for(const id of ["amf","smf","upf","pcf"]) {
    const affected=Object.keys(data?.active||{}).some(name=>nf(name)===id)
    const missing=data?.unknown.some(name=>nf(name)===id)
    states[id]=m[id]==null?"unknown":m[id]===0?"offline":affected?"warning":missing?"unknown":"healthy"
  }
  if(cloud() || m.smf_peers!=null) states.n4=association()[0]
  return states
}
const age = t => {
  const sec=data.time-t
  return sec<60?"Just now":sec<3600?Math.floor(sec/60)+" min ago":sec<86400?time(t):when(t).split(",")[0]
}

function value(point,id){
  const m=point.metrics
  if(id==="traffic") return m.upf && m.n3_in_pps!=null && m.n3_out_pps!=null ? m.n3_in_pps+m.n3_out_pps : null
  if(id==="count") return Object.keys(m).length || point.count ? point.count : null
  if(!m[id==="registered"?"amf":"smf"]) return null
  return m[id]
}

function chart(id, detail=false){
  const series=data.series.slice(detail?0:-26)
  const vals=series.map(point=>value(point,id)), known=vals.filter(x=>x!=null)
  if(known.length<2) return ""
  const lo=Math.min(...known), hi=Math.max(...known)
  const w=detail?430:128, h=detail?104:44
  const coords=vals.map((n,i)=>n==null?null:[i*w/(vals.length-1),hi===lo?h/2:h-6-(n-lo)*(h-11)/(hi-lo)])
  const parts=[]
  let points=[]
  for(const p of [...coords,null]){
    if(p) {points.push(p);continue}
    if(points.length>1){
      let line=`M${points[0]}`
      for(let i=1;i<points.length;i++){
        const [x,y]=points[i], [x0,y0]=points[i-1]
        line+=id==="count"?`H${x}V${y}`:`C${(x+x0)/2} ${y0},${(x+x0)/2} ${y},${x} ${y}`
      }
      parts.push(`<path fill="url(#g${id}${detail})" d="${line}V${h+3}H${points[0][0]}Z"/><path fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" vector-effect="non-scaling-stroke" d="${line}"/>`)
    }
    points=[]
  }
  return `<svg class="chart" aria-hidden="true" viewBox="0 0 ${w} ${h+3}" preserveAspectRatio="none">
    <defs><linearGradient id="g${id}${detail}" x1="0" x2="0" y1="0" y2="1">
      <stop offset="0%" stop-color="currentColor" stop-opacity=".23"/><stop offset="100%" stop-color="currentColor" stop-opacity="0"/>
    </linearGradient></defs>${parts.join("")}</svg>`
}

function cards(){
  el("metrics").innerHTML=Object.entries(metricInfo).map(([id,[title,symbol,color]])=>`
    <button class="panel metric ${color}" data-action="metric" data-id="${id}">
      <span class="metric-name"><span class="square">${icon(symbol,19)}</span>${title}</span>
      <span class="metric-content"><strong>${num(value(data.series.at(-1),id))}${id==="traffic"?'<small>pkt/s</small>':""}</strong>${chart(id)}</span>
    </button>`).join("")
}
function status(item) {
  const state=item.resolved?"Recovered":data.active[item.id]===1?"Verifying":"Active"
  return `<span class="status ${state.toLowerCase()}"><i class="dot"></i>${state}</span>`
}
const empty = title => `<div class="empty">${title}</div>`
const titleOf = id=>config.guides[id].title
const incidentKey=e=>e.id+"-"+e.opened
const byKey=id=>data.incidents.find(e=>incidentKey(e)===id)
const copilot=createCopilot({el,icon,when,age})
function incidentTable(items,recent=false) {
  if(!items.length) return empty(!data.incidents.length?"No incidents recorded":"No matching incidents")
  return `<div class="incident-list ${recent?"short":""}">
    <div class="row column-labels"><span>Incident</span><span>Function</span><span>Status</span><span>Detected</span><span></span></div>
    ${items.map(e=>`<button class="row" data-action="incident" data-id="${incidentKey(e)}">
      <span class="incident-title">${e.resolved?icon("done"):icon("warn")}<span>${e.title}</span></span>
      <span><span class="tag">${nf(e.id).toUpperCase()}</span></span>
      <span>${status(e)}</span><span class="timestamp" title="${when(e.opened)}">${age(e.opened)}</span>${icon("chevron",15)}
    </button>`).join("")}</div>`
}
const describe = e => {
  const v=e.evidence
  switch(e.id) {
    case "authentication": return `The AMF recorded ${num(v.rejects_5m)} authentication rejects over five minutes.`
    case "registration": return `The AMF reported ${num(v.registered)} registered UEs, below the minimum of ${num(v.minimum_ues)}.`
    case "session": return `The SMF reported no active sessions while ${num(v.registered)} UEs were registered during a data test.`
    case "association": return `Active PFCP peers at detection were ${num(v.smf_peers)} at the SMF and ${num(v.upf_peers)} at the UPF.`
    case "traffic": return `The N3 link showed ${num(v.n3_in_pps)} packets/s inbound and ${num(v.n3_out_pps)} outbound with ${num(v.sessions)} sessions active.`
    case "reachability": return v.sessions ? "Registration and the PDU session were active when the UE echo test failed." : e.meaning
    default: return e.meaning
  }
}

function analysis(unavailable) {
  const item=data.incidents[0]
  const historical=live() && item?.resolved && data.time-item.resolved>300
  const groups=data.investigations
  let content, label=""
  if(unavailable){
    content="<h3>Awaiting telemetry</h3><p>Prometheus has no usable samples. Existing incidents stay open until fresh evidence returns.</p>"
  }else if(data.forecast){
    label="Early warning"
    content=`<h3>Falling N3 ${data.forecast.direction}</h3><p>Traffic is still flowing. Check the offered load and the other end of the tunnel before treating the decline as a fault.</p>
      ${button("forecast","Inspect trend","","text-link")}`
  }else if(groups.length){
    const count=groups.reduce((n,g)=>n+1+g.related.length,0)
    label="Correlation"
    content=`<h3>${count} faults · ${groups.length} investigation${groups.length>1?"s":""}</h3>
      ${groups.map(g=>`<div class="cause">
        <b>${titleOf(g.lead)}</b> <span class="tag">${diagnosisLevel(g)}</span>
        <p>${g.reason}</p>${detailsLink(data.incidents.find(e=>e.id===g.lead))}
      </div>`).join("")}`
  }else if(data.session_check && (!item || item.resolved)){
    content=`<h3>New PDU session · ${data.session_check.state}</h3>
      <p>${data.session_check.detail}</p>${button("repair","View evidence","","text-link")}`
  }else if(!item || item.resolved){
    const summary=cloud() && data.status==="clear" ?
      "The simulated UE reached 192.0.2.2 through its PDU session. The dedicated N3 link is carrying packets in both directions." :
      "The agent is watching for changes to the configured lab signals."
    content=`<h3>${data.unknown.length?"Some checks are unavailable":item && !historical?"Recovery verified":"No active incidents"}</h3>
      <p>${item && !historical?item.recovery:summary}</p>
      ${historical?`<p>Last verified recovery · ${item.title} · ${when(item.resolved)}</p>`:""}
      ${item?detailsLink(item):""}`
  }else{
    const finding=item.follow_up || item.diagnosis
    const cause=item.root_cause
    label=cause?causeLabel(cause):finding ? diagnosisLevel(finding) : item.prioritized_by==="local_model"?"Local AI":"Open5GS"
    content=`<h3>${cause?.leading || item.title}</h3><p>${describe(item)} ${cause?.next_check || finding?.explanation || item.first_check}</p>
      ${cause?button("causes","Compare explanations",incidentKey(item),"text-link"):detailsLink(item)}`
  }
  el("method").innerHTML=label?`<span class="tag">${label}</span>`:""
  const verification=item && !historical && !unavailable && !groups.length && !data.forecast &&
    (!item.resolved || !data.session_check)
    ? progress(item.resolved?2:data.active[item.id]) : ""
  el("analysis").innerHTML=content+verification
}
const progress=score=>`<div class="verification">
  <h4>Recovery verification <span>${score} of 2 checks</span></h4>
  <div class="progress"><i class="${score>0?"pass":""}"></i><i class="${score>1?"pass":""}"></i></div>
</div>`
const detailsLink=item=>`<button class="text-link" data-action="incident" data-id="${incidentKey(item)}">View investigation ${icon("right",16)}</button>`
function results(){
  el("filters").innerHTML=["all","active","recovered"].map(f=>`<button data-action="filter" data-id="${f}" aria-pressed="${filter===f}">${f}</button>`).join("")
  const term=el("query").value.toLowerCase().trim()
  const matches=data.incidents.filter(e=>(filter==="all" || (filter==="recovered" ? e.resolved:!e.resolved)) &&
     (e.title+" "+nf(e.id)).toLowerCase().includes(term))
  el("results").innerHTML=incidentTable(matches)
}

function runbooks() {
  const term=el("find").value.trim().toLowerCase()
  el("guides").innerHTML=Object.entries(config.guides)
    .filter(([id,g])=>[nf(id),g.title,g.meaning,...g.checks].join(" ").toLowerCase().includes(term))
    .map(([id,g])=>`<button data-action="guide" data-id="${id}" class="panel guide">
      <span class="tag">${nf(id).toUpperCase()}</span><h3>${g.title}</h3>
      <p>${g.meaning}</p><span class="text-link">Read runbook ${icon("right",16)}</span>
    </button>`).join("") || empty("No matching runbooks")
}

// Detail views keep observations, hypotheses and verification separate.
const button=(action,text,id="",cls="button")=>`<button class="${cls}" data-action="${action}" data-id="${id}">${text}</button>`
const sourceLinks=g=>`<h4>Open5GS references</h4><div class="refs">${g.sources.map(url=>{
  const name=url.includes("troubleshoot")?"Troubleshooting":url.includes("quickstart")?"Quickstart":"Metrics with Prometheus"
  return `<a href="${url}" target="_blank" rel="noopener noreferrer">${icon("book",16)}${name} ${icon("external",14)}</a>`
}).join("")}</div>`
const evidence = values=> `<dl>${Object.entries(values).map(([k,v])=>`<div><dt>${labels[k]||k}</dt><dd>${num(v)}</dd></div>`).join("")}</dl>`
const hint=(text)=>`<div class="hint">${text}</div>`
const policyStages={
  off:["Off","A local operator can authorize one future N4 or N6 exercise. No approval is recorded."],
  armed:["Armed","Waiting for one new exercise within the approved window."],
  observing:["Checking the fault","Two distinct fault observations must agree with the investigation before any change."],
  applying:["Applying repair","The controller claimed this trial and is rechecking authorization."],
  verifying:["Verifying repair","The guest will revert the change unless two healthy observations pass and the controller commits."],
  committing:["Awaiting commit","The tentative change passed both health checks. Waiting for the guest to confirm the commit."],
  confirming:["Checking service","The guest confirmed the commit. Two new service checks must pass."],
  verified:["Recovery verified","The guest committed the change. Two later checks confirmed both PFCP peers, one registered UE, one PDU session, N3 traffic and a successful private N6 echo."],
  rolled_back:["Rolled back","The guest confirmed rollback. The exercise timer handles final cleanup. Check the incident for service recovery."],
  unconfirmed:["Outcome unknown","The controller could not confirm the guest outcome. Inspect the guest before any new exercise."],
  unverified:["Recovery unverified","The guest committed the repair. Independent service checks did not confirm recovery. Investigate before retrying."],
  blocked:["Blocked","The exercise did not qualify for an automated repair. Review the fault evidence and local controller output."],
  cancelled:["Cancelled","Approval was withdrawn before the repair."],
  expired:["Expired","The approval window closed before the repair."],
  unavailable:["Status unavailable","Check the policy journal on the local controller."],
  interrupted:["Status stale","The controller stopped reporting. Check the local controller and guest state."],
}
function policyInfo(){
  if(!cloud() || !data.policy)return null
  const p=data.policy
  const busy=["armed","observing","applying","verifying","committing","confirming"].includes(p.stage)
  const stage=busy && (offline || Date.now()/1000-p.time>20)?"interrupted":p.stage
  const [label,description]=policyStages[stage]
  const mode=["interrupted","unavailable"].includes(stage)?"Unknown":busy?"In progress":"Off"
  return {...p,stage,mode,label,description}
}
function policyRow(){
  const p=policyInfo()
  if(!p)return ""
  const detail=p.scope?p.scope.toUpperCase()+" · "+p.label+" · "+when(p.time):p.description
  return `<button class="policy" data-action="policy">${icon("settings")}
    <b>Automatic repairs</b><span class="tag">${p.mode}</span>
    <small>${detail}</small>${icon("right",16)}</button>`
}
function policyDetails(){
  const p=policyInfo()
  if(!p)return empty("Policy status unavailable")
  return `<section class="finding">
    <h4>${p.scope?p.scope.toUpperCase()+" · ":""}${p.label}<span class="tag">Automation · ${p.mode}</span></h4>
    <p>${p.description}</p>
    ${p.reason?`<p>${p.reason}</p>`:""}
    ${p.scope?`<dl>
      <div><dt>Trial</dt><dd>${p.trial || "Awaiting exercise"}</dd></div>
      <div><dt>Permitted action</dt><dd>${p.scope==="n4"?"Restore PFCP addresses":"Enable private echo replies"}</dd></div>
      <div><dt>Fault observations</dt><dd>${p.checks} of 2</dd></div>
      <div><dt>Post-commit checks</dt><dd>${p.proofs} of 2</dd></div>
      <div><dt>Approval window</dt><dd>${time(p.issued)} – ${time(p.expires)}</dd></div>
      <div><dt>Last update</dt><dd>${when(p.time)}</dd></div>
    </dl>`:""}
  </section>
  ${hint("Only a local operator can grant or withdraw a one-use approval. Each repair is limited to one disposable lab guest. The dashboard and copilot are read-only.")}`
}
const repairStages={
  pending:["Awaiting review","A local operator must approve this trial or have preapproved the exercise. The controller rechecks the fault before applying the change."],
  verifying:["Verifying repair","The guest rolls back after 35 seconds unless the controller confirms two fresh health checks."],
  committed:["Repair committed","The guest accepted the change after verification. The monitor checks recovery independently."],
  rolled_back:["Repair rolled back","The guest reverted the change. The exercise timer handles final cleanup."],
  rejected:["Repair declined","The guest skipped the repair. The exercise timer handles final cleanup."],
  expired:["Approval expired","No repair was applied. The exercise timer handles final cleanup."],
}
function repairDetails(trial, current, check){
  if(!trial)return ""
  const policy=policyInfo()
  const automatic=policy?.mode==="In progress" && policy.trial===trial.id
  const [label,description]=automatic && trial.stage==="pending" ? [policy.label,policy.description] : repairStages[trial.stage]
  const review=!automatic && current && trial.stage==="pending" && data.recommendation?.id===trial.id
  const n4=trial.scope==="n4"
  return `<section class="finding">
    <h4>${trial.scope.toUpperCase()} repair · ${label}</h4>
    <p>${description}</p>
    <dl><div><dt>Trial</dt><dd>${trial.id}</dd></div>
    <div><dt>Stage recorded</dt><dd>${time(trial.changed)}</dd></div>
    <div><dt>Target</dt><dd>${n4?"Private N4 path":"Private N6 host"}</dd></div>
    <div><dt>Action</dt><dd>${n4?"Restore PFCP addresses":"Enable ICMP replies"}</dd></div></dl>
    ${n4?"<p>Both functions must report a new association. The controller then checks peer counts, registration, the PDU session, N3 traffic and UE echo replies.</p>":""}
    ${trial.validate && ["pending","verifying"].includes(trial.stage)?"<p>After commit, the guest will request, probe and release one additional PDU session.</p>":""}
    ${check?`<h4>New PDU session · ${check.state}</h4><p>${check.detail}</p>${eventList(check.timeline)}`:""}
    ${automatic?button("policy","Automatic repair · "+policy.label,"","text-link"):""}
    ${!automatic && current && trial.stage==="pending" && !review?hint("No repair recommendation. Review the evidence and wait for all preflight checks to pass."):""}
    ${review?`<p>The guest will undo the repair after 35 seconds unless two fresh health checks pass and the controller commits it.</p>
       <p>Review in a local terminal before ${time(trial.changed+55)}. The command prints the approval and rejection options if the checks pass.</p>
       <code>python3 -m core_agent.repair --scope ${trial.scope}</code>`:""}
  </section>`
}
const diagnosisLevel=d=>({observed:"Observed",corroborated:"Corroborated",likely:"Likely",inconclusive:"Unresolved"})[d.level]
function eventList(entries){
  if(!entries.length) return empty("No classified events available")
  return `<ol class="event-list">${entries.map(e=>`<li>
    <time title="${new Date(e.time*1000).toLocaleString()}">${time(e.time)}</time>
    <span class="tag">${e.source}</span><span>${e.message}</span>
  </li>`).join("")}</ol>`
}
function diagnosis(d){
  if(!d) return ""
  return `<section class="finding">
    <h4>${d.title} <span class="tag">${diagnosisLevel(d)}</span></h4>
    <p>${d.explanation}</p>
    <h4>${live()?"Related log events":"Simulated log events"}</h4>
    ${eventList(d.timeline)}
  </section>`
}
const storageNames={local:"Saved locally",memory:"In memory",unavailable:"History unavailable",write_failed:"Save failed"}
function memoryPanel(){
  const panel=el("memory"), m=data.memory
  panel.hidden=!live() || !m
  if(panel.hidden){panel.replaceChildren();return}
  const entries=Object.entries(m.repairs || {})
  panel.innerHTML=`<div class="section-title"><h2>${icon("clock")}Recovery history</h2>
    <span class="tag">${storageNames[m.storage]}</span></div>
    <div class="outcomes">
      <button data-action="history"><span>Recovered incidents</span>
        <strong>${m.recovered} ${icon("right",16)}</strong>
        <small>${Object.keys(m.by_fault).length} fault type${Object.keys(m.by_fault).length===1?"":"s"} · View durations</small></button>
      ${entries.map(([id,c])=>`<button data-action="outcome" data-id="${id}">
        <span>${id.toUpperCase()} repairs</span><strong>${c.committed} of ${c.approved} committed ${icon("right",16)}</strong>
        <svg viewBox="0 0 ${c.approved} 1" preserveAspectRatio="none" aria-hidden="true">
          <rect width="${c.approved}" height="1" fill="#d7dbe9"/>
          <rect width="${c.committed+c.rolled_back}" height="1" fill="#f5a028"/>
          <rect width="${c.committed}" height="1" fill="#11b783"/>
        </svg><small>${c.rolled_back} rolled back · ${c.unconfirmed} unconfirmed</small>
      </button>`).join("")}
    </div>
    ${policyRow()}
    ${m.repairs===null?hint("The local controller audit could not be read."):""}
    ${["unavailable","write_failed"].includes(m.storage)?hint("History could not be saved. Live monitoring continues in memory."):""}`
}
function outcome(id){
  const c=data.memory.repairs?.[id]
  if(!c)return empty("No previous approvals for this exercise")
  const tests=c.passed+c.failed+c.incomplete
  return `<p>Earlier local approvals for ${id==="n4"?"restoring the private PFCP path":"restoring private N6 echo replies"}.</p>
    <dl><div><dt>Approved</dt><dd>${c.approved}</dd></div><div><dt>Commit confirmed</dt><dd>${c.committed}</dd></div>
      <div><dt>Rollback confirmed</dt><dd>${c.rolled_back}</dd></div>
      <div><dt>Unconfirmed</dt><dd>${c.unconfirmed}</dd></div></dl>
    ${tests?`<h4>New PDU session checks</h4>
      <p>${c.passed} verified · ${c.failed} failed · ${c.incomplete} unconfirmed</p>`:""}
    ${hint(c.advice)}
    <p>Counts cover the latest 100 local approvals available across both drills, excluding the current trial. Development tests are included. These counts do not estimate production reliability.</p>`
}
function forecastDetails(f){
  if(!f)return empty("The trend no longer meets the early warning criteria.")
  const peak=Math.max(...f.samples,...f.opposite)
  const points=values=>values.map((n,i)=>`${8+i*36},${135-120*n/peak}`).join(" ")
  return `<div class="inline"><span class="tag">${live()?"Live":"Simulation"}</span> ${when(f.observed)}</div>
    <h4>N3 ${f.direction} is down ${f.drop}%</h4>
    <p>The rate fell from a median of ${num(f.baseline)} to ${num(f.current)} packets/s. If the recent slope holds, it could reach zero in about ${f.seconds} seconds.</p>
    <div class="trend"><svg viewBox="0 0 412 145" aria-label="Twelve consecutive N3 measurements">
      <path d="M8 15H404 M8 75H404 M8 135H404" stroke="#dedfec" fill="none"/>
      <path d="M278 6V135" stroke="#a9adc5" stroke-dasharray="4 4"/>
      <polyline fill="none" stroke="#10a584" stroke-width="3" points="${points(f.opposite)}"/>
      <polyline fill="none" stroke="#6845ed" stroke-width="3" points="${points(f.samples)}"/>
    </svg><div class="axis"><span>8 baseline samples</span><span>4 recent samples</span></div>
    <div class="inline"><i class="dot falling"></i>N3 ${f.direction}<i class="dot healthy"></i>Opposite direction</div></div>
    ${hint("This projection assumes steady demand. Check the traffic generator and N3 counters. A warning cannot start a repair or open an incident.")}
    ${!live()?`<div class="dialog-buttons">${button("advance","Simulate traffic loss","","button primary")}</div>`:""}`
}
const awaitingEvidence=()=>!live() && scenario==="investigate" && step===0
const causeLabel=r=>r.leading ? r.candidates[0].level==="observed"?"Observed":"Supported":"Unresolved"
const collectButton=()=>button("collect","Review next observation","","button primary")

function causeDetails(e){
  if(!e?.root_cause)return ["Root-cause investigation",empty("No saved investigation for this incident.")]
  const r=e.root_cause
  const available=r.checks.filter(c=>c.value!=null).length
  const suggestion=!e.resolved && data.recommendation?.id===e.repair?.id && data.recommendation
  const finding=e.follow_up || e.diagnosis
  return ["Root-cause investigation",`
    <div class="inline"><span class="tag">${live()?"Prometheus":"Simulation"}</span>${when(r.observed)} · ${e.title}</div>
    <div class="case-grid">
      <section>
        <h4>Ranked explanations</h4>
        ${"initial_leading" in r && r.initial_leading!==r.leading?`<div class="inline revision">Initial assessment · ${r.initial_leading || "Unresolved"}</div>`:""}
        ${r.leading?"":hint("Cause unresolved. No single explanation has enough evidence.")}
        <div class="rankings">${r.candidates.map((c,i)=>`
          <article class="hypothesis ${i===0 && r.leading?"leader":""}">
            <div><strong>${c.title}</strong><span class="tag ${c.level}">${c.level}</span></div>
            ${c.support.map(note=>`<p class="reason pro">${icon("check",15)}<span><b>Supports</b> · ${note}</span></p>`).join("")}
            ${c.against.map(note=>`<p class="reason">${icon("warn",15)}<span><b>Against</b> · ${note}</span></p>`).join("")}
            ${c.support.length+c.against.length?"":`<p>No direct evidence. ${c.check}</p>`}
          </article>`).join("")}</div>
      </section>
      <section>
        <h4>Follow-up checks · ${available} of ${r.checks.length}</h4>
        ${r.attempts?`<dl class="extra-checks">${r.checks.map(c=>`<div><dt>${c.label}${c.time?`<small>${time(c.time)}</small>`:""}</dt>
          <dd>${c.value==null?"Unavailable":num(c.value)}</dd></div>`).join("")}</dl>
          ${available<r.checks.length?"<p>Missing readings carry no weight.</p>":""}`:"<p>This replay uses only the initial metrics and classified events.</p>"}
        ${e.follow_up?`<p>Additional log evidence arrived at ${time(e.updated)}. It predates the failed measurement.</p>`:""}
        <h4>Next check</h4>${hint(r.next_check)}
        ${suggestion?`<h4>Recommended repair</h4><p>${suggestion.action}. ${suggestion.verification}</p>`:""}
        ${awaitingEvidence()?`<div class="dialog-buttons">${collectButton()}</div>`:""}
        ${finding?.timeline?.length?`<h4>Relevant events</h4>${eventList(finding.timeline)}`:""}
      </section>
    </div>
    ${sourceLinks(e)}
    <div class="dialog-buttons">${button("incident","Review incident",incidentKey(e))}${button("guide","Open runbook",e.id)}</div>`]
}
function investigation(e){
  if(!e) return ["History",empty("This incident is no longer in recent history.")]
  const score=e.resolved?2:data.active[e.id]
  const blocked=!e.resolved && data.unknown.includes(e.id)
  const group=e.investigation
  const prior=live() && data.memory?.by_fault[e.id]
  const scope={association:"n4",reachability:"n6"}[e.id]
  const past=live() && data.memory?.repairs?.[scope]
  const method={local_model:"Local AI",authentication_evidence:"Authentication evidence",session_evidence:"Session evidence",runbook:"Runbook",runbook_fallback:"Runbook fallback"}[e.prioritized_by]
  return [e.title,`
    <div class="inline">${status(e)} <span class="tag">${nf(e.id).toUpperCase()}</span>Detected ${when(e.opened)}</div>
    <p>${e.meaning}</p>
    ${incidentDrift(data.drift,e,icon)}
    ${e.root_cause?`<button class="cause-summary" data-action="causes" data-id="${incidentKey(e)}">
      <span>${icon("search",16)} Root-cause investigation · ${causeLabel(e.root_cause)}</span>
      <strong>${e.root_cause.leading || "More evidence needed"}</strong>
      <span>Compare ${e.root_cause.candidates.length} explanations ${icon("right",15)}</span></button>`:""}
    ${e.warning?`<p>An early warning flagged falling N3 ${e.warning.direction} ${e.lead_seconds} seconds before detection. The rate had fallen ${e.warning.drop}% to ${num(e.warning.current)} packets/s.</p>`:""}
    ${prior && !e.resolved?`<p>${prior.count} previous ${prior.count===1?"recovery":"recoveries"} · Median duration ${num(prior.median_seconds)} seconds</p>`:""}
    ${past?`<section class="finding"><h4>Previous ${scope.toUpperCase()} repairs</h4><p>${past.advice}</p>
      ${button("outcome","View outcomes",scope,"text-link")}</section>`:""}
    ${repairDetails(e.repair,false,e.session_check)}
    ${group?`<section class="finding">
      <h4>${group.related.length?"Possible shared cause":"Separate investigation"} <span class="tag">${diagnosisLevel(group)}</span></h4>
      <p>${[group.lead,...group.related].map(titleOf).join(" · ")}</p>
      <p>${group.reason}</p>
      ${group.timeline.length?`<h4>Supporting events</h4>${eventList(group.timeline)}`:""}
      ${button("guide","First check · "+nf(group.lead).toUpperCase(),group.lead,"text-link")}
    </section>`:""}
    ${e.follow_up?`<p>Additional log evidence arrived at ${time(e.updated)}. The initial finding was ${e.diagnosis?.title || "unavailable"}.</p>`:""}
    ${group && !group.related.length?"":diagnosis(e.follow_up || e.diagnosis)}
    <h4>Evidence at detection</h4>${evidence(e.evidence)}
    <h4>First check · ${method}</h4>${hint(e.first_check)}
    ${progress(score)}
    <p>${e.recovery}</p>
    ${e.resolved?`<h4>Verified ${when(e.resolved)}</h4>${evidence(e.after)}`:
      `<p>${blocked?"Waiting for fresh telemetry.":score?"One fresh observation passed. Waiting for a second.":"Two consecutive fresh observations must pass."}</p>`}
    ${sourceLinks(e)}
    <div class="dialog-buttons">
      ${button("guide","Full runbook",e.id)}
      ${button("askcase","Ask Copilot",incidentKey(e))}
      ${!live()&&!e.resolved ? awaitingEvidence()?collectButton():button("recover",score?"Confirm next sample":"Simulate recovery","","button primary"):""}
    </div>`]
}

function detail(type,id) {
  if(type==="ue-example")return exampleDialog(config.accessExamples,id,sourceLinks)
  if(type==="policy")return ["Automatic repairs",policyDetails()]
  if(type==="causes")return causeDetails(byKey(id))
  if(type==="forecast")return ["N3 early warning",forecastDetails(data.forecast)]
  if(type==="outcome")return [id.toUpperCase()+" repair outcomes",outcome(id)]
  if(type==="history")return ["Recovery durations",`
    <p>Median time from detection to verified recovery, including any monitoring gaps. The latest 64 resolved incidents are retained per source and workload.</p>
    <dl>${Object.entries(data.memory.by_fault).map(([key,v])=>`<div><dt>${titleOf(key)} × ${v.count}</dt><dd>${num(v.median_seconds)} s</dd></div>`).join("")}</dl>
    ${data.memory.recovered?"":empty("No confirmed recoveries yet")}`]
  if(type==="pfcp"){
    const [state,message]=association()
    const m=metrics(), related=data.incidents.filter(e=>e.id==="association")
    const events=data.timeline.filter(e=>e.source==="N4 lab" || e.message.includes("PFCP"))
    return ["N4 · SMF and UPF",`
      <div class="inline"><i class="dot ${state}"></i>${message}</div>
      <p>The SMF uses PFCP to control forwarding at the UPF. Each side has one configured peer in this lab.</p>
      ${evidence({smf_peers:m.smf_peers,upf_peers:m.upf_peers,n6_success:m.n6_success})}
      ${hint("An existing session can keep carrying traffic while the control path is down. The UE echo tests that session separately.")}
      <h4>Latest PFCP events</h4>${eventList(events)}
      ${related.length?`<h4>Recent incidents</h4>${alerts(related.slice(0,3))}`:""}
      <div class="dialog-buttons">${button("guide","N4 runbook","association")}</div>`]
  }
  if(type==="repair")return ["Controlled repair",repairDetails(data.repair,true,data.session_check) || empty("No current trial information")]
  if(type==="timeline")return [live()?"Lab event timeline":"Simulated event timeline",`
    <p>${live()?"Latest occurrence of each event during this guest boot. Times show when the guest classified the log messages.":"These events belong to the simulated scenario."}</p>
    ${eventList(data.timeline)}`]
  if(type==="incident") return investigation(byKey(id))
  if(type==="guide"){
    const g=config.guides[id]
    return [g.title,`<span class="tag">Open5GS · ${nf(id).toUpperCase()}</span>
      <p>${g.meaning}</p><h4>Diagnostic checks</h4>
      <ol>${g.checks.map(c=>`<li>${c}</li>`).join("")}</ol>
      <h4>Lab recovery criteria</h4>${hint(g.recovery+(id==="policy_session"?"":" The monitor requires two fresh observations."))}
      ${sourceLinks(g)}`]
  }
  if(type==="expand") return ["Network topology",`<div class="canvas expanded">${topology(statuses(), mobile.matches)}</div>`]
  if(type==="node") {
    const [name,description,role]=nodes[id], state=statuses()[id]
    const probe=cloud() && ["ue","dn"].includes(id)
    const keys=probe?[...nodeMetrics[id],"n6_success"]:nodeMetrics[id]
    const peer=cloud() && ["smf","upf"].includes(id)
    const related=data.incidents.filter(e=>nf(e.id)===id || (peer && e.id==="association"))
    const displayed={warning:"Degraded",healthy:"Healthy",offline:"Metrics down",unknown:"Unknown"}
    return [name+" · "+description,`
      ${state?`<div class="inline"><i class="dot ${state}"></i>${displayed[state]}</div>`:""}
      <p>${role}</p>
      ${probe?hint("A simulated UE sends ICMP echo requests through uesimtun0 to the private N6 host at 192.0.2.2. This tests the lab path only."):
        state?"":hint("This endpoint provides context. The lab observes it indirectly through core metrics.")}
      <h4>${state?"Current metrics":"Related core metrics"}</h4>
      ${evidence(Object.fromEntries((peer?[...keys,id+"_peers"]:keys).map(k=>[k,metrics()[k]])))}
      ${state?'<p>A scrape value of 1 means Prometheus reached the metrics endpoint. A value of 0 indicates a failed scrape.</p>':""}
      ${related.length?`<h4>Recent incidents</h4>${alerts(related)}`:""}`]
  }
  if(type==="metric"){
    const [title,,color,desc]=metricInfo[id]
    const about=id==="traffic" && cloud() ?
      "Combined RX and TX packet rates on the dedicated N3 link at the UPF, averaged over one minute. These are interface counters." : desc
    return [title,`<p>${about}</p>
      <div class="large-plot ${color}"><strong>${num(value(data.series.at(-1),id))}${id==="traffic"?" pkt/s":""}</strong>
      ${chart(id,true)||empty("Awaiting more samples")}
      <div class="axis"><span>${time(data.series[0].time)}</span><span>${time(data.time)}</span></div></div>
      <h4>Latest samples</h4>${evidence(Object.fromEntries(data.series.slice(-6).reverse().map(s=>[time(s.time),value(s,id)])))}`]
  }
  if(type==="alerts")return ["Notifications",alerts(data.incidents)]
  if(type==="settings")return ["Monitor settings",`
    <p>Review the current data source and agent configuration.</p>
    <dl>${[
      ["Data source",live()?"Prometheus":"Demo lab"],
      ["Monitoring",live()?`Every ${config.interval} seconds`:"Simulated time"],
      ["Minimum registered UEs",live()?config.minUEs:1],
      ["Session and traffic checks",!live()||config.expectData?"Enabled":"Disabled"],
      ["UE to N6 probe",cloud()?"Enabled":"Disabled"],
      ["Triage",live()&&config.model?"Local model with fallback":"Open5GS runbooks"],
      ["Copilot",config.copilotModel?"Local model with fallback":"Local rules"],
      ["Recovery confirmation","2 fresh observations"],
      ["Incident history",live()?storageNames[data.memory?.storage]:"Isolated replay"],
    ].map(([k,v])=>`<div><dt>${k}</dt><dd>${v}</dd></div>`).join("")}</dl>
    <h4>Data source</h4>${sourceChoices()}
    <p>Live monitoring uses the Prometheus endpoint configured on the dashboard server. The agent has read-only access.</p>`]
  if(type==="simulate")return ["Simulate a fault",`
    <p>Choose an isolated replay. The live lab is unaffected.</p>
    <h4>Root-cause investigation</h4>
    <div class="choices"><button data-action="scenario" data-id="investigate"><span class="tag">N6</span>
      <span>Investigate a failed UE echo<small>Compare explanations as more evidence arrives.</small></span>${icon("chevron")}</button></div>
    <h4>Predictive maintenance</h4>
    <div class="choices"><button data-action="practice" data-id="capacity"><span class="tag">SMF</span>Rising descriptor usage ${icon("chevron")}</button>
    <button data-action="practice" data-id="return_path"><span class="tag">N3</span>Falling return ratio ${icon("chevron")}</button></div>
    <h4>Early warning</h4>
    <div class="choices"><button data-action="scenario" data-id="decline"><span class="tag">N3</span>Declining traffic before a fault ${icon("chevron")}</button></div>
    <h4>Concurrent faults</h4>
    <div class="choices">${Object.entries(config.multiple).map(([key,name])=>`
      <button data-action="scenario" data-id="${key}"><span class="tag">2 faults</span>
      <span>${name}</span>${icon("chevron")}</button>`).join("")}</div>
    <h4>Single fault</h4>
    <div class="choices">${config.faults.map(key=>`
      <button data-action="scenario" data-id="${key}"><span class="tag">${nf(key).toUpperCase()}</span>
      <span>${titleOf(key)}</span>${icon("chevron")}</button>`).join("")}</div>`]
}
function alerts(items){
  return items.length?`<div class="choices">${items.map(e=>`
    <button data-action="incident" data-id="${incidentKey(e)}">
      ${status(e)}<span>${e.title}<small>${time(e.opened)}${e.repair?" · "+repairStages[e.repair.stage][0]:""}</small></span>
      ${icon("chevron")}
    </button>`).join("")}</div>`:empty("No notifications")
}
function openDialog(type,id){
  dialog={type,id}
  const [title,html]=detail(type,id)
  const modal=el("dialog")
  modal.classList.toggle("wide",type==="expand")
  modal.classList.toggle("case-view",type==="causes")
  el("dialog-title").textContent=title
  el("body").innerHTML=html
  if(!modal.open) modal.showModal()
  if(type==="ue-example")modal.querySelector('[aria-pressed="true"]').focus({preventScroll:true})
  modal.scrollTop=0
}
function closeDialog(){
  dialog=null
  el("dialog").close()
}

function sourceChoices(){
  return ["demo","live"].map(mode=>button("source",
    icon(mode==="demo"?"flask":"database")+ (mode==="demo"?"Demo lab":"Live Prometheus") +
    (source===mode?icon("check",16):""),mode,"choice")).join("")
}
function notify(message) {
  clearTimeout(noticeTimer)
  el("notice").textContent=message
  el("notice").hidden=false
  noticeTimer=setTimeout(()=>el("notice").hidden=true,3300)
}
const simulations=createSimulations(el("simulations"),get,icon)
function navigate() {
  const pages={overview:"Network overview",incidents:"Incidents",forecasts:"Predictive maintenance",risk:"Fault risk",functions:"Function forecasts",validation:"Prediction validation",outcomes:"Function validation",trials:"Recovery trials",configuration:"Configuration checks",simulations:"Simulation lab",runbooks:"Runbooks",copilot:"Telecom copilot"}
  pages.drift="Configuration drift"
  pages.remediation="Repair plans"
  const tab=location.hash.slice(1)
  const current=Object.hasOwn(pages,tab)?tab:"overview"
  el("title").textContent=pages[current]
  document.title=pages[current]+" · CoreScope"
  for(const name of Object.keys(pages)) el(name).hidden=name!==current
  const synthetic=current==="simulations"
  const validation=["validation","outcomes","trials","configuration","drift","remediation"].includes(current)
  const forecasting=validation || ["simulations","forecasts","risk","functions"].includes(current)
  el("forecast-tabs").hidden=!forecasting
  el("validation-tabs").hidden=!validation
  el("monitor-actions").hidden=synthetic
  document.body.classList.toggle("synthetic",synthetic)
  simulations(synthetic)
  document.querySelectorAll("nav a,#forecast-tabs a,#validation-tabs a").forEach(a=>{
    if(a.hash==="#"+current || (validation && a.matches('#forecast-tabs [href="#validation"]')) || (forecasting && a.dataset.page==="forecasts")) a.setAttribute("aria-current","page")
    else a.removeAttribute("aria-current")
  })
  window.scrollTo(0,0)
}
function maintenance(){
  renderRemediation(el("remediation"),data,live()&&!offline,config.remediationExamples,icon,sourceLinks)
  renderDrift(el("drift"),el("drift-notice"),data,live()&&!offline,config.driftExamples,icon,sourceLinks)
  renderConfiguration(el("configuration"),data,live(),offline,config.configurationExamples,icon,sourceLinks)
  renderTrials(el("trials"),data,live(),offline,icon,sourceLinks)
  renderOutcomes({panel:el("outcomes"),notice:el("service-notice"),data,selected:selectedFunction,step,live:live(),offline,icon})
  renderFunctions({panel:el("functions"),data,selected:selectedFunction,step,live:live(),offline,icon})
  renderValidation({panel:el("validation"),data,scenario,step,live:live(),offline,icon})
  renderRisk({panel:el("risk"),notice:el("risk-notice"),data,scenario,step,live:live(),offline,icon})
  renderMaintenance({panel:el("forecasts"),notice:el("maintenance-notice"),data,selected:signal,step,live:live(),offline,icon})
}
function render(){
  const unavailable=!Object.keys(metrics()).length
  const count=Object.keys(data.active).length
  el("connection").innerHTML=`<i class="dot ${unavailable?"unknown":"healthy"}"></i>${unavailable?"No telemetry":"Agent online"}`
  el("badge").hidden=!count
  el("badge").textContent=count
  el("unread").hidden=!count || notified===source+data.incidents[0]?.opened
  el("source").innerHTML=icon(live()?"database":"flask")+ (live()?"Live Prometheus":"Demo lab") + icon("down",15)
  el("sources").innerHTML=sourceChoices()
  el("simulation").hidden=live()
  el("probe").hidden=!cloud()
  el("pfcp").hidden=!cloud()
  if(cloud()){
    const [link,peer]=association()
    el("pfcp").innerHTML=`<i class="dot ${link}"></i>N4 · ${peer}`
    const result=metrics().n6_success
    const [state,message]=result==null?["unknown","Unknown"]:result?["healthy","Passing"]:["warning","Failed"]
    el("probe").innerHTML=`<i class="dot ${state}"></i>UE → N6 · ${message}`
  }
  el("updated").textContent=(live()?"Last poll · ":"Simulation time · ")+time(data.time)
  el("banner").hidden=!live() || (!unavailable && !data.unknown.length)
  el("banner").textContent=unavailable?
    "No live metrics available. Check the server’s Prometheus connection and scrape targets. Retrying automatically.":
    "Some checks are unavailable · "+data.unknown.map(id=>id.length===3?id.toUpperCase():id).join(", ")
  cards()
  maintenance()
  memoryPanel()
  const warning=data.forecast
  el("forecast").hidden=!warning
  el("forecast").innerHTML=warning?`${icon("warn",18)}<b>Early warning</b><span>N3 ${warning.direction} down ${warning.drop}% · Traffic still flowing</span><strong>Inspect trend</strong>${icon("right",16)}`:""
  el("map").innerHTML=topology(statuses(),mobile.matches)
  const events=data.timeline || []
  const newest=events.at(-1)
  el("timeline").hidden=!cloud() && (live() || !newest)
  const trial=cloud() && data.repair
  const policy=policyInfo()
  const checking=policy?.mode==="In progress" && policy.trial===trial?.id && trial.stage==="pending"
  el("repair").hidden=!trial
  el("repair").innerHTML=trial?`<button data-action="repair">
    ${icon("settings",18)}<b>${trial.scope.toUpperCase()} repair</b><span>${checking?policy.label:repairStages[trial.stage][0]}${data.session_check?" · New PDU session "+data.session_check.state:""}</span>
    <strong>${data.recommendation && !checking?"Review plan":"View details"}</strong>${icon("right",16)}</button>`:""
  el("timeline").innerHTML=`${icon("clock",17)}<b>${live()?"Event timeline":"Simulated timeline"}</b>
    <span class="tag">${events.length}</span>
    <span>${newest?`${time(newest.time)} · ${newest.source} · ${newest.message}`:"No events available"}</span>
    ${icon("right",17)}`
  el("unknown-key").hidden=!Object.values(statuses()).includes("unknown")
  el("recent").innerHTML=incidentTable(data.incidents.slice(0,4),true)
  results()
  analysis(unavailable)
  copilot.update(data,live()?{source:"live"}:{source:"demo",scenario,step,start:frames[0].time})
  if(dialog && ["incident","causes","metric","expand","node","alerts","timeline","repair","policy","pfcp","history","outcome","forecast"].includes(dialog.type)){
    const pos=el("dialog").scrollTop
    openDialog(dialog.type,dialog.id)
    el("dialog").scrollTop=pos
  }
}
async function get(path){
  const response=await fetch(path,{signal:AbortSignal.timeout(8000)})
  if(!response.ok) throw new Error()
  return response.json()
}
async function load(mode,fault=scenario){
  const ticket=++fetching
  try{
    const next=await get(mode==="live"?"/api/live":"/api/demo?fault="+fault)
    if(ticket!==fetching) return
    if(mode==="live" && !next) {
      notify("Waiting for the first live poll")
      setTimeout(()=>{if(ticket===fetching) load("live")},1200)
      return
    }
    if(source!==mode || mode==="demo"){signal=null; selectedFunction=null}
    source=mode
    offline=false
    if(live()) data=next
    else {frames=next;step=0;scenario=fault;data=frames[0];copilot.clear()}
    render()
  }catch{
    if(ticket!==fetching) return
    offline=true
    el("banner").hidden=false
    if(data && live()){memoryPanel();maintenance()}
    if(dialog?.type==="policy")openDialog("policy")
    el("banner").textContent="Dashboard connection lost. Displayed observations may be stale."
    el("connection").innerHTML='<i class="dot unknown"></i>Disconnected'
  }
}

function menu(open){
  el("sources").hidden=!open
  el("source").setAttribute("aria-expanded",String(open))
}
document.addEventListener("click",async event=>{
  const target=event.target.closest("[data-action]")
  if(!event.target.closest(".source"))menu(false)
  if(!target || !data) return
  const {action,id}=target.dataset
  if(action==="sources"){menu(el("sources").hidden);return}
  if(action==="close"){closeDialog();return}
  if(action==="askcase"){
    closeDialog()
    location.hash="copilot"
    copilot.investigate(byKey(id))
    return
  }
  if(action==="source"){
    menu(false); closeDialog()
    if(source!==id) {filter="all";el("query").value="";await load(id)}
    return
  }
  if(action==="signal"){signal=id;maintenance();return}
  if(action==="review-plan"){
    el("remediation").dataset.selection=id||"lab"
    maintenance()
    location.hash="remediation"
    return
  }
  if(action==="review-drift"){
    if(dialog)closeDialog()
    el("drift").dataset.selection="lab"
    maintenance()
    location.hash="drift"
    return
  }
  if(action==="choose-configuration"){
    el("configuration").dataset.selection=id
    maintenance()
    return
  }
  if(action==="select-outcome"){
    selectedFunction=id
    maintenance()
    if(target.tagName==="BUTTON")el("outcomes").querySelector('[aria-pressed="true"]')?.focus({preventScroll:true})
    return
  }
  if(action==="choose-function"){
    selectedFunction=id
    maintenance()
    if(target.tagName==="BUTTON")el(location.hash==="#outcomes"?"outcomes":"functions").querySelector('[aria-pressed="true"]')?.focus({preventScroll:true})
    return
  }
  if(action==="practice"){
    closeDialog()
    await load("demo",id)
    location.hash=id==="abrupt"?"outcomes":id.startsWith("predict_")?"functions":id==="calibration"?"validation":id.startsWith("risk_")?"risk":"forecasts"
    window.scrollTo(0,0)
    return
  }
  if(action==="next-minute" && !live() && (data.prevention || scenario==="calibration" || scenario==="abrupt")){
    step=(step+1)%frames.length
    data=frames[step]
    signal=null
    render()
    return
  }
  if(action==="filter"){filter=id;results();return}
  if(action==="scenario"){
    closeDialog()
    filter="all";el("query").value=""
    location.hash="overview"
    await load("demo",id)
    if(!offline){
      if(data.forecast)openDialog("forecast")
      else if(awaitingEvidence())openDialog("causes",incidentKey(data.incidents[0]))
      else openDialog("incident",incidentKey(data.incidents[0]))
    }
    return
  }
  if(action==="advance" && !live() && data.forecast){
    closeDialog()
    data=frames[++step]
    render()
    openDialog("incident",incidentKey(data.incidents[0]))
    return
  }
  if(action==="collect" && awaitingEvidence()){
    data=frames[++step]
    render()
    openDialog("causes",incidentKey(data.incidents[0]))
    return
  }
  if(action==="recover" && !live() && !awaitingEvidence() && step<frames.length-1){
    data=frames[++step]
    render()
    const btn=el("body").querySelector('[data-action="recover"]')
    if(btn) btn.focus()
    else el("body").querySelector(".verification").scrollIntoView({block:"center"})
    return
  }
  if(action==="alerts"){
    notified=source+data.incidents[0]?.opened
    el("unread").hidden=true
  }
  if(action==="metric" && id==="count"){
    filter="active";el("query").value="";results();location.hash="incidents";return
  }
  openDialog(action,id)
})
el("dialog").addEventListener("cancel",()=>dialog=null)
el("dialog").addEventListener("click",e=>{
  if(e.target!==el("dialog"))return
  const bounds=e.target.getBoundingClientRect()
  if(e.clientX<bounds.left || e.clientX>bounds.right || e.clientY<bounds.top || e.clientY>bounds.bottom)closeDialog()
})
document.addEventListener("keydown",e=>{
  if(e.key==="Escape")menu(false)
  if((e.key==="Enter"||e.key===" ") && e.target.matches(".node")){
    e.preventDefault()
    openDialog("node",e.target.dataset.id)
  }
})
el("query").oninput=results
el("find").oninput=runbooks
window.addEventListener("hashchange",navigate)
mobile.addEventListener("change",()=>data && render())
navigate()
try{
  config=await get("/api/config")
  runbooks()
  if(config.cloudLab) source="live"
  await load(source)
  setInterval(()=>{if(live()||offline) load(source)},config.interval*1000)
}catch{
  el("banner").hidden=false
  el("banner").textContent="Could not load the agent configuration. Reload to retry."
}
