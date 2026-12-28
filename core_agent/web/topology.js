// Isometric symbols share a common light source, perspective and connector plane.
export const nodes = {
  ue: ["UE", "User equipment", "A simulated device registers with the core and requests a data session through the gNB."],
  gnb: ["gNB", "5G base station", "The gNB carries control messages over N2 to the AMF and user traffic over N3 to the UPF."],
  amf: ["AMF", "Access and mobility management", "Handles UE registration, access and mobility. Coordinates authentication with AUSF and UDM."],
  smf: ["SMF", "Session management", "Creates PDU sessions, selects a UPF and controls forwarding over N4."],
  pcf: ["PCF", "Policy control", "Supplies the SMF with session policy and charging rules over N7."],
  upf: ["UPF", "User plane", "Forwards packets between the gNB and the data network over N3 and N6."],
  dn: ["Data network", "External data network", "Destinations reached through the UPF. Test traffic through the UE tunnel to verify end-to-end connectivity."],
}

const colors = {
  normal: ["#a193ff","#6847f4","#4325ce","#e8e6ff","#f7f6ff"],
  warning: ["#ffc555","#ff980c","#e96908","#ffe7af","#fff6d9"],
  offline: ["#ff9598","#f25364","#c92c48","#ffd8dc","#fff3f3"],
  unknown: ["#c5cadb","#a1a9bf","#7b829c","#e9ebf0","#f7f8fb"]
}

const diamond = "M-38 -3 L-6 -19 Q0 -22 6 -19 L38 -3 Q44 0 38 3 L6 19 Q0 22 -6 19 L-38 3 Q-44 0 -38 -3Z"
const side = "M-41 0V8 Q-41 10 -38 11 L-6 27 Q0 30 6 27 L38 11 Q41 10 41 8 V0Z"

function defs() {
  return `<defs>
    <linearGradient id="base" x2="0.85" y2="1">
      <stop stop-color="white"/><stop offset=".56" stop-color="#f4f4ff"/><stop offset="1" stop-color="#d8d9fc"/>
    </linearGradient>
    <linearGradient id="edge">
      <stop stop-color="#a4a6eb"/><stop offset=".46" stop-color="#cbcafa"/><stop offset=".54" stop-color="#9593df"/><stop offset="1" stop-color="#b4b4f2"/>
    </linearGradient>
    <linearGradient id="purple" x2="0.8" y2="1">
      <stop stop-color="#afa3ff"/><stop offset=".64" stop-color="#7556ff"/><stop offset="1" stop-color="#5730e4"/>
    </linearGradient>
    <linearGradient id="cloud-top" x2=".3" y2="1">
      <stop stop-color="#fafaff"/><stop offset="1" stop-color="#c6c4ff"/>
    </linearGradient>
    <filter id="shadow" x="-60%" y="-60%" width="220%" height="240%">
      <feGaussianBlur stdDeviation="4"/>
    </filter>
    <g id="platform">
      <path d="${diamond}" transform="translate(0 8) scale(1.06)" fill="#5d52cb" opacity=".24" filter="url(#shadow)"/>
      <path d="${side}" fill="url(#edge)"/>
      <path d="${diamond}" fill="url(#base)" stroke="#bebdf7" stroke-width="1"/>
    </g>
    ${Object.entries(colors).map(([id,c])=>`
      <linearGradient id="${id}-side"><stop stop-color="${c[1]}"/><stop offset=".47" stop-color="${c[0]}"/><stop offset=".55" stop-color="${c[2]}"/><stop offset="1" stop-color="${c[1]}"/></linearGradient>
      <linearGradient id="${id}-top" x2="1" y2=".6"><stop stop-color="white"/><stop offset=".8" stop-color="${c[4]}"/><stop offset="1" stop-color="${c[3]}"/></linearGradient>`).join("")}
  </defs>`
}

function server(state) {
  const id = state === "healthy" ? "normal" : state
  const c = colors[id]
  return `<g transform="translate(0 13)">
    <path d="${diamond}" transform="translate(0 10) scale(1.12)" fill="${c[1]}" opacity=".26" filter="url(#shadow)"/>
    ${[0,-13,-26].map(y=>`<g transform="translate(0 ${y})">
      <path d="${side}" fill="url(#${id}-side)"/>
      <path d="${diamond}" fill="url(#${id}-top)" stroke="${c[0]}" stroke-width=".85"/>
      <path d="M-40 1.5L-5 19 Q0 21.5 5 19L40 1.5" fill="none" stroke="#fff" stroke-opacity=".86" stroke-width="1.5"/>
      <g fill="#fff">
        <circle cx="-32" cy="9" r="1.4"/><circle cx="-27" cy="11.5" r="1.4"/>
        <path d="M20 15L34 8V10L20 17Z" opacity=".75"/>
      </g>
    </g>`).join("")}
    <g transform="translate(0 -26) scale(.54)">
      <path d="${diamond}" fill="${c[3]}" stroke="${c[0]}" stroke-width="1.8"/>
      <path d="M-20 -3L0 -13L20 -3L0 7Z M-20 3L0 13L20 3" fill="${c[1]}" stroke="${c[1]}" stroke-width="3" stroke-linejoin="round"/>
    </g>
  </g>`
}

function endpoint(key) {
  const base = `<use href="#platform" y="15"/>`
  if (key === "ue") return base + `
    <g transform="translate(1 -3) skewY(24)">
      <rect x="-14" y="-34" width="33" height="62" rx="6" fill="#452cbd"/>
      <rect x="-19" y="-30" width="34" height="61" rx="6" fill="#8b82ee"/>
      <rect x="-19" y="-32" width="34" height="61" rx="6" fill="#f8f9ff" stroke="#938cf5"/>
      <rect x="-16" y="-29" width="28" height="55" rx="4" fill="url(#purple)"/>
      <path d="M-16 -25Q-16 -29 -12 -29H8Q12 -29 12 -25V-19L-16 8Z" fill="#fff" opacity=".15"/>
      <path d="M-6 -28H2 M-6 23H2" stroke="#fff" stroke-width="2.4" stroke-linecap="round"/>
      <g fill="#fff"><rect x="-10" y="2" width="3" height="5" rx="1"/><rect x="-5" y="-2" width="3" height="9" rx="1"/><rect y="-6" width="3" height="13" rx="1"/><rect x="5" y="-10" width="3" height="17" rx="1"/></g>
    </g>`
  if (key === "gnb") return base + `
    <g fill="none" stroke-linecap="round" stroke-linejoin="round">
      <path d="M-16 22L0 -30L16 22 M-13 12L7 -6H-7L13 12H-13" stroke="#5944dc" stroke-width="3.5"/>
      <path d="M0 -26V16 M0 16L16 22 M0 16L-16 22" stroke="#9587ff" stroke-width="2.6"/>
      <path d="M-11 -41Q-20 -31 -11 -21 M11 -41Q20 -31 11 -21 M-19 -48Q-34 -31 -19 -14 M19 -48Q34 -31 19 -14" stroke="#7655ff" stroke-width="3.6"/>
      <circle cy="-31" r="6" fill="url(#purple)"/>
    </g>`
  const cloud = "M-23 9 C-41 7 -42 -14 -28 -20 C-28 -43 4 -51 11 -30 C24 -35 30 -23 29 -17 C45 -12 40 9 26 9Z"
  return base + `
    <path d="${cloud}" transform="translate(3 -3)" fill="#9c96ff" stroke="#a49dff" stroke-width="1.5"/>
    <path d="${cloud}" transform="translate(1 1)" fill="#6b51e9"/>
    <path d="${cloud}" transform="translate(-3 4)" fill="url(#cloud-top)" stroke="#998df3" stroke-width="1.2"/>
    <path d="M-9 -6L-1 -14L7 -6 M-1 -13V2" fill="none" stroke="#8878f8" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/>`
}

const wide = {
  ue:[78,142], gnb:[293,142], amf:[520,66], smf:[752,66], pcf:[989,66],
  upf:[752,215], dn:[989,215]
}
const compact = {
  ue:[68,58], gnb:[68,218], amf:[68,378], smf:[222,378], pcf:[222,538],
  upf:[222,218], dn:[222,58]
}
const links = [
  ["ue","gnb","Uu"], ["gnb","amf","N2"], ["gnb","upf","N3"],
  ["amf","smf","N11"], ["smf","pcf","N7"], ["smf","upf","N4"], ["upf","dn","N6"]
]

export function topology(states, mobile) {
  const points = mobile ? compact : wide
  const paths = links.map(([a,b,title], i) => {
    const [x,y]=points[a], [u,v]=points[b]
    let path=`M${x} ${y} L${u} ${v}`
    let tx=(x+u)/2, ty=(y+v)/2
    if(!mobile && (i===1 || i===2)) {
      const s=i===1?-1:1
      path=`M${x} ${y}H340 Q357 ${y} 370 ${y+s*15}L410 ${v-s*15}Q423 ${v} 440 ${v}H${u}`
      tx=i===1?390:548
      if(i===2) ty=v
    }
    if(x===u) ty+=13
    const link=states[title.toLowerCase()]
    const dim=link==="unknown" || link==="warning" || [states[a],states[b]].some(s=>s==="unknown" || s==="offline")
    const warning=link==="warning"?"warning":""
    return `<path class="link ${dim?'dim':''} ${warning}" d="${path}"/>
      ${dim?"":`<circle r="3.2" fill="#8269ff"><animateMotion dur="${i===2?6:4}s" repeatCount="indefinite" begin="-${i*.69}s" path="${path}"/></circle>`}
      <g transform="translate(${tx} ${ty})" class="interface ${warning}">
        <rect x="-18" y="-10" width="36" height="20" rx="6"/>
        <text y="4">${title}</text>
      </g>`
  }).join("")
  const symbols = Object.entries(points).map(([id,[x,y]])=>{
    const state=states[id], label=nodes[id][0]
    const color={healthy:"#11b783", warning:"#fa9a12", offline:"#ee4f60",unknown:"#939bb0"}[state]
    return `<g role="button" tabindex="0" aria-label="${label} details" data-action="node" data-id="${id}" class="node" transform="translate(${x} ${y})">
      <title>${nodes[id][1]}${state?' · '+state:''}</title>
      <rect x="-57" y="-53" width="114" height="126" rx="12" class="hit"/>
      ${state ? server(state) : endpoint(id)}
      <g class="node-name" transform="translate(0 57)">
        <rect x="${id==='dn'?-58:-35}" y="-13" width="${id==='dn'?116:70}" height="25" rx="8" fill="#fff" fill-opacity=".94"/>
        ${state?`<circle cx="-20" r="4.3" fill="${color}"/>`:""}
        <text y="5" x="${state?7:0}">${label}</text>
      </g>
    </g>`
  }).join("")
  return `<svg aria-label="5G standalone network topology" viewBox="${mobile?'0 0 290 622':'0 0 1070 298'}" xmlns="http://www.w3.org/2000/svg">${defs()}${paths}${symbols}</svg>`
}
