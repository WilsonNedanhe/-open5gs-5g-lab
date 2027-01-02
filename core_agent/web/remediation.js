// Only render the server's plan. No browser action starts a guest or changes settings.
const cases={dnn:"DNN",tac:"Tracking area",combined:"Two faults",core:"SMF",subscription:"Subscription",compatible:"Compatible"}
const titles={clear:"No correction needed",compatible:"Compatible changes",manual:"Manual review required",
  waiting:"Waiting for evidence",hold:"Plan on hold",proposed:"Proposed correction",review:"Ready for operator review"}
const escape=value=>String(value).replaceAll("&","&amp;").replaceAll("<","&lt;").replaceAll(">","&gt;")
const when=t=>new Date(t*1000).toLocaleString([],{month:"short",day:"numeric",hour:"2-digit",minute:"2-digit",second:"2-digit"})

function changes(plan,icon){
  return `<section class="panel plan-block">
    <h2>${icon("layers",18)} Proposed changes</h2>
    ${plan.edits.map(item=>`<article><h3>${escape(item.label)}</h3>
      <div class="drift-values"><code>${escape(item.before)}</code>${icon("right",15)}<code>${escape(item.after)}</code></div></article>`).join("")}
    <article><h3>Potential impact · ${escape(plan.scope)}</h3><p>${escape(plan.impact)}</p></article>
    <article><h3>Before deployment</h3><p>Confirm the intended values and save the current settings. Review the change window with the operator.</p></article>
    <article><h3>Recovery checks</h3>${plan.verify.map(text=>`<p>${escape(text)}</p>`).join("")}
      <p>Repeat the scan. Check registration, policy, both N4 peers, two-way N3 traffic and N6 echo twice.</p></article>
    <article><h3>Rollback</h3><p>${escape(plan.rollback)}</p></article>
  </section>`
}

function rehearsal(plan,proof,choice,icon){
  const passed=proof?.state==="passed" && Date.now()/1000<=proof.expires
  const message=!plan.mode?"The proposed settings differ from the isolated template. A custom test environment is required.":
    passed?"Two fresh service observations passed in the corrected guest.":
    proof&&proof.state!=="pending"?"No current matching result. Check for an incomplete, superseded or expired test.":
    "Awaiting a local test. No guest starts from this page."
  const step=(label,detail,good)=>`<li class="${good?"drift-pass":""}"><h3>${label}</h3><div>${detail}</div></li>`
  return `<section class="panel drift-log">
    <h2>${icon("flask",18)} Isolated verification</h2>
    <ol>
      ${step("Configuration · 5 of 5","The proposed values pass every comparison in memory.",true)}
      ${plan.mode==="pair"?step("Reproduce the fault",passed?
        "AMF warning at "+when(proof.warning)+". The UE registered with zero UPF sessions and zero completed PDU setups.":
        "Check for an AMF warning and no session on the labtest DNN.",passed):""}
      ${step("Open5GS guest",message,passed)}
      ${passed?step("Private HTTP · 2 replies",proof.http.map(when).join(" · "),true)+
        step("N3 traffic · both directions",`+${proof.packets[0]} received / +${proof.packets[1]} sent between service checks. Registration, session, policy, N4 and N6 passed.`,true):""}
    </ol>
    ${passed?`<p class="drift-note">Verified ${when(proof.finished)} · Valid until ${when(proof.expires)}.</p>`:
      plan.mode?`<p class="drift-note">Local operator command</p><code class="plan-command">python3 -m core_agent.rehearsal${choice==="lab"?"":" --example "+choice} --run</code>`:""}
    <p>${plan.simulated?"Example results cannot qualify a main lab change.":"The isolated test cannot establish the cause or verify main lab recovery."}</p>
  </section>`
}

function summary(plan,data,icon){
  if(plan.state!=="clear")return ""
  const rows=data.configuration.lab.profiles[0].checks
  return `<div class="drift-grid">
    <section class="panel drift-base"><h2>${icon("done",18)} Current settings</h2>
      <dl>${rows.map(row=>`<div><dt>${escape(row.label)}</dt><dd>${escape(row.actual)}</dd></div>`).join("")}</dl>
    </section>
    <section class="panel drift-log"><h2>${icon("layers",18)} How a plan qualifies</h2><ol>
      <li><h3>Find the smallest correction</h3><div>Compare settings with the verified reference and retest all five checks.</div></li>
      <li><h3>Check the fault history</h3><div>Each change must precede a related active fault.</div></li>
      <li><h3>Verify in isolation</h3><div>Test the proposed settings in a disposable guest before operator review.</div></li>
    </ol><a class="text-link" data-action="review-drift" href="#drift">Review drift history ${icon("right",14)}</a></section>
  </div>`
}

export function renderRemediation(panel,data,live,examples,icon,sourceLinks){
  const selected=panel.dataset.selection
  const synthetic=Object.hasOwn(cases,selected)
  const choice=synthetic?selected:"lab"
  const now=Date.now()/1000
  const fresh=live && now-data.time<=30 && now-data.time>=-5
  let plan=synthetic?examples[choice]:fresh?data.remediation:null
  const proof=synthetic?(fresh?data.exampleRehearsals?.[choice]:null):plan?.rehearsal
  if(!synthetic && (now-plan?.at>300 || now>proof?.expires))plan=null
  const pick=(key,label)=>`<button data-plan="${key}" aria-pressed="${choice===key}">${label}</button>`
  const focused=panel.contains(document.activeElement)?document.activeElement.dataset.plan:null
  const controls=`<div class="cfg-controls">
    <div>${pick("lab","Main lab")}</div>
    <div role="group" aria-label="Repair examples"><span>${icon("flask",15)} Examples</span>
      ${Object.entries(cases).map(([key,label])=>pick(key,label)).join("")}</div></div>`
  let body=`<section class="panel cfg-empty"><h2>${icon("clock",18)} No current plan</h2>
    <p>Use Live Prometheus with local cloud lab history, or explore an example above.</p></section>`
  if(plan){
    const good=["clear","compatible","review"].includes(plan.state)
    const subtitle=synthetic?"Simulated input · Example only":plan.at?"Main lab · Scanned "+when(plan.at):"Main lab"
    body=`<section class="panel cfg-result ${good?"cfg-ok":"cfg-blocked"}">
      <div class="cfg-mark">${icon(good?"done":"layers",22)}</div>
      <div><h2>${titles[plan.state]}</h2><p>${subtitle}</p><p>${escape(plan.message)}</p></div>
      ${plan.total?`<div class="cfg-count"><b>${plan.matched} / ${plan.total}</b> current matches</div>`:""}
    </section>
    ${plan.edits.length?`<div class="drift-grid">${changes(plan,icon)}${rehearsal(plan,proof,choice,icon)}</div>`:summary(plan,data,icon)}
    <section class="cfg-foot"><p>Read only · Deployment requires operator approval. CoreScope leaves main lab settings unchanged.</p>${sourceLinks(plan)}</section>`
  }
  panel.innerHTML=controls+body
  panel.onclick=event=>{
    const target=event.target.closest("button[data-plan]")
    if(!target)return
    panel.dataset.selection=target.dataset.plan
    renderRemediation(panel,data,live,examples,icon,sourceLinks)
  }
  if(focused)panel.querySelector('[data-plan="'+focused+'"]')?.focus({preventScroll:true})
}
