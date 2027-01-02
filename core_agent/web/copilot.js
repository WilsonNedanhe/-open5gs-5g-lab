// Questions and answers stay in this tab. Only a topic and incident time carry over.
export function createCopilot({el,icon,when,age}){
  const input=el("question"), send=el("ask-form").querySelector("button")
  const messages=el("messages"), scroll=el("chat-scroll")
  let source, frame, focus={}, pending=null
  function node(tag,cls="",text=""){
    const element=document.createElement(tag)
    element.className=cls
    element.textContent=text
    return element
  }
  function symbol(name,size=16){
    const span=node("span","chat-icon")
    span.innerHTML=icon(name,size)
    return span
  }
  function choice(text,select,cls=""){
    const button=node("button",cls,text)
    button.type="button"
    button.addEventListener("click",select)
    return button
  }
  function showFocus(){
    const record=frame?.incidents.find(e=>e.id===focus.topic && e.opened===focus.opened)
    const bar=el("chat-focus")
    bar.replaceChildren()
    bar.hidden=!record
    if(record){
      const reset=choice("",()=>{focus={}; showFocus(); input.focus()})
      reset.append(symbol("close",15))
      reset.setAttribute("aria-label","Clear incident context")
      bar.append(symbol("activity"),node("span","","Following · "+record.title+" · "+when(record.opened)),reset)
    }
  }
  function refresh(){
    input.style.height="auto"
    input.style.height=Math.min(94,input.scrollHeight)+"px"
    send.disabled=!!pending || !input.value.trim() || !frame
    el("chat-start").hidden=!!messages.childElementCount
    el("new-chat").disabled=!messages.childElementCount && !input.value
  }
  function clear(){
    pending?.abort()
    pending=null
    focus={}
    messages.replaceChildren()
    input.value=""
    showFocus()
    refresh()
  }
  function update(data,context){
    if(source && (context.source!==source.source || context.scenario!==source.scenario || context.start!==source.start))clear()
    if(pending && context.step!==source?.step)clear()
    source=context
    frame=data
    const demo=source.source==="demo"
    el("chat-source").textContent=demo?"Demo lab · Simulated":"Live Prometheus"
    const metrics=data.series.at(-1).metrics
    const vitals=el("context-vitals")
    vitals.replaceChildren()
    for(const [label,value] of [["Registered UEs",metrics.registered],["PDU sessions",metrics.sessions],
                                ["Open incidents",Object.keys(data.active).length],["Last observation",when(data.time)]]){
      const row=node("div")
      row.append(node("span","",label),node("strong","",value??"Unavailable"))
      vitals.append(row)
    }
    const cases=el("context-incidents")
    cases.replaceChildren()
    // Show different fault types when a reboot interrupted several metric scrapes.
    const recent=data.incidents.filter((e,i,a)=>a.findIndex(r=>r.id===e.id)===i).slice(0,5)
    for(const record of recent){
      const button=choice("",()=>investigate(record))
      const text=node("span")
      text.append(node("strong","",record.title),node("small","",(record.resolved?"Recovered":"Open")+" · "+age(record.resolved || record.opened)))
      button.append(symbol(record.resolved?"done":"warn",16),text,symbol("chevron",14))
      cases.append(button)
    }
    if(!recent.length)cases.append(node("p","","No incidents recorded."))
    const active=data.incidents.find(e=>!e.resolved)
    const echo=data.incidents.find(e=>e.id==="reachability")
    const selected=active || echo || recent[0]
    const prompts=[
      ["activity","Is the core healthy?",()=>ask("Is the core healthy?")],
      ["search",active?"Explain the active fault":echo?"Why did the last N6 echo fail?":"Review the latest incident",
        ()=>selected?investigate(selected):ask("What happened most recently?")],
      ["traffic","Check for N3 early warnings",()=>ask("Are there any N3 early warnings?")],
      data.prevention?.items?["trend","Review maintenance forecasts",()=>ask("Any maintenance forecasts?")]:
        ["book","What does PFCP do?",()=>ask("What does PFCP do?")]
    ]
    const starters=el("starter-questions")
    starters.replaceChildren()
    for(const [name,text,select] of prompts){
      const button=choice("",select)
      button.append(symbol(name,19),node("span","",text),symbol("right",15))
      starters.append(button)
    }
    showFocus()
    send.disabled=!!pending || !input.value.trim()
  }
  function renderReply(container,answer){
    const mode={local_model:"Local AI + rules",rules:"Local rules",fallback:"Rule fallback"}[answer.method]
    const label=answer.intent==="simulation"?"Synthetic drills":answer.source==="demo"?"Simulated":
      ["configuration","drift","remediation"].includes(answer.intent)?"Lab configuration":"Prometheus"
    const head=node("div","chat-meta")
    head.append(symbol("sparkle",17),node("strong","","CoreScope"),node("span","",mode+" · "+label+" · "+when(answer.time)))
    container.replaceChildren(head,node("h3","",answer.title))
    if(answer.stale)container.append(node("p","stale","This observation is stale. Only saved evidence is available."))
    for(const line of answer.lines)container.append(node("p","",line))
    if(answer.facts.length){
      const list=node("dl","chat-facts"+(answer.facts.length>2?" multiple":""))
      for(const f of answer.facts){
        const row=node("div"), value=node("dd","",f.value)
        if(f.time)value.append(node("small","",when(f.time)))
        row.append(node("dt","",f.label),value)
        list.append(row)
      }
      container.append(list)
    }
    const links=node("div","refs")
    if(answer.intent==="remediation"){
      const link=node("a","","Review repair plan")
      link.href="#remediation"
      link.dataset.action="review-plan"
      link.append(symbol("right",14))
      links.append(link)
    }
    if(answer.intent==="drift"){
      const link=node("a","","Review drift history")
      link.href="#drift"
      link.dataset.action="review-drift"
      link.append(symbol("right",14))
      links.append(link)
    }
    if(answer.intent==="configuration"){
      const link=node("a","","Review configuration")
      link.href="#configuration"
      link.dataset.action="choose-configuration"
      link.dataset.id={association:"n4",reachability:"n6"}[answer.focus.topic]||"lab"
      link.append(symbol("right",14))
      links.append(link)
    }
    if(answer.intent==="trials" || answer.intent==="resilience"){
      const link=node("a","","Review recovery trials")
      link.href="#trials"
      link.append(symbol("right",14))
      links.append(link)
    }
    if(answer.intent==="outcomes"){
      const link=node("a","","Review function validation")
      link.href="#outcomes"
      link.dataset.action="choose-function"
      link.dataset.id=answer.focus.topic
      link.append(symbol("right",14))
      links.append(link)
    }
    if(answer.intent==="functions"){
      const link=node("a","","Review function forecasts")
      link.href="#functions"
      link.dataset.action="choose-function"
      link.dataset.id=answer.focus.topic
      link.append(symbol("right",14))
      links.append(link)
    }
    if(answer.intent==="validation"){
      const link=node("a","","Review prediction validation")
      link.href="#validation"
      link.append(symbol("right",14))
      links.append(link)
    }
    if(answer.intent==="risk"){
      const link=node("a","","Review fault risk")
      link.href="#risk"
      link.append(symbol("right",14))
      links.append(link)
    }
    if(answer.intent==="simulation"){
      const link=node("a","","View simulation lab")
      link.href="#simulations"
      link.append(symbol("right",14))
      links.append(link)
    }
    if(answer.focus.opened){
      const link=node("button","text-link","Open incident")
      link.prepend(symbol("activity",14))
      link.dataset.action="incident"
      link.dataset.id=answer.focus.topic+"-"+answer.focus.opened
      links.append(link)
    }
    for(const ref of answer.references){
      const link=node("a","",ref.label)
      link.href=ref.url
      link.target="_blank"
      link.rel="noopener noreferrer"
      link.prepend(symbol("book",14))
      link.append(symbol("external",13))
      links.append(link)
    }
    if(links.childElementCount)container.append(links)
    const next=node("div","chat-suggestions")
    for(const text of answer.suggestions)next.append(choice(text,()=>ask(text,answer.focus)))
    container.append(next)
  }
  async function ask(text,context=focus){
    if(!frame || !text || pending)return
    const request=new AbortController()
    pending=request
    const turn=node("article","turn"), response=node("div","chat-response")
    const loading=node("div","chat-meta")
    loading.append(symbol("sparkle"),node("span","","Checking network evidence…"))
    response.append(loading)
    turn.append(node("p","user-message",text),response)
    messages.querySelector(".chat-suggestions")?.remove()
    messages.append(turn)
    if(messages.childElementCount>12)messages.firstChild.remove()
    refresh()
    scroll.scrollTop=scroll.scrollHeight
    const timer=setTimeout(()=>request.abort(),12000)
    try{
      const result=await fetch("/api/ask",{method:"POST",headers:{"Content-Type":"application/json"},
        body:JSON.stringify({...source,question:text,focus:context}),signal:request.signal})
      if(!result.ok)throw new Error()
      const answer=await result.json()
      if(pending!==request || answer.source!==source.source)return
      renderReply(response,answer)
      focus=answer.focus
      showFocus()
    }catch{
      if(pending!==request)return
      response.replaceChildren(node("p","","I couldn’t retrieve an answer. Check the dashboard connection and try again."),
                               choice("Try again",()=>ask(text,context),"text-link"))
    }finally{
      clearTimeout(timer)
      if(pending===request){
        pending=null
        refresh()
        scroll.scrollTop+=turn.getBoundingClientRect().top-scroll.getBoundingClientRect().top-12
      }
    }
  }
  function investigate(record){
    if(!record || pending)return
    const question=record.id==="reachability"?"Why did this N6 echo fail?":"What caused this incident?"
    ask(question,{topic:record.id,opened:record.opened})
  }
  el("new-chat").addEventListener("click",()=>{clear();input.focus()})
  input.addEventListener("input",refresh)
  input.addEventListener("keydown",event=>{
    if(event.key==="Enter" && !event.shiftKey && !event.isComposing){
      event.preventDefault()
      if(!send.disabled)el("ask-form").requestSubmit()
    }
  })
  el("ask-form").addEventListener("submit",event=>{
    event.preventDefault()
    if(send.disabled)return
    const question=input.value.trim()
    input.value=""
    ask(question)
  })
  refresh()
  return {update,clear,investigate}
}
