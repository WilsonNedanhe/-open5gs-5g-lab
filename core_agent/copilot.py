"""Answer questions from one published observation, its incidents and local guides."""

import re

from . import access_faults, configuration
from .model import classify
from .policy_status import ACTIVE
from .runbooks import FUNCTIONS, GUIDANCE, GUIDES, METRICS, QUICKSTART, TROUBLE


TOPICS = ("core", *GUIDES)
NAMES = {
    "core": "5G core", "registration": "UE registration", "authentication": "Authentication",
    "association": "N4 association", "reachability": "UE to N6 echo", "session": "PDU sessions",
    "traffic": "N3 traffic", **{nf: nf.upper() for nf in FUNCTIONS},
}
DEFINITIONS = {
    "core": "The 5G core handles UE registration, authentication, session control and packet forwarding.",
    "amf": "The Access and Mobility Management Function handles UE registration, mobility and NAS signaling.",
    "smf": "The Session Management Function manages PDU sessions and programs the UPF over N4.",
    "upf": "The User Plane Function forwards UE traffic between the radio network on N3 and a data network on N6.",
    "pcf": "The Policy Control Function supplies policy decisions for access and session management.",
    "registration": "The UE registers through the gNB and AMF. The N2 interface carries NGAP signaling between them.",
    "authentication": "During registration, the core verifies the subscriber through the AMF, AUSF and UDM.",
    "session": "A PDU session connects a UE to a data network. A registered UE can have no active session.",
    "association": "PFCP is the Packet Forwarding Control Protocol. The SMF uses it over N4 to manage forwarding rules on the UPF.",
    "traffic": "N3 carries user packets in GTP-U tunnels between the gNB and UPF. Ingress and egress are measured at the UPF.",
    "reachability": "N6 connects the UPF to a data network. This lab tests ICMP through the UE tunnel to a private host.",
}
REFERENCES = {METRICS: "Prometheus metrics", TROUBLE: "Troubleshooting", QUICKSTART: "Quickstart",
              QUICKSTART + "#UEInternet": "UE connectivity"}
SIGNALS = {
    "core": ("registered", "sessions", "smf_peers", "upf_peers", "n6_success"),
    "registration": ("registered", "reg_requests_5m", "reg_success_5m"),
    "authentication": ("rejects_5m", "reg_success_5m", "registered"),
    "association": ("smf_peers", "upf_peers", "sessions", "n6_success"),
    "reachability": ("n6_success", "registered", "sessions", "n3_in_pps", "n3_out_pps"),
    "traffic": ("n3_in_pps", "n3_out_pps", "sessions"),
    "session": ("sessions", "registered", "pdu_requests_5m"),
    "amf": ("amf", "registered", "rejects_5m"), "smf": ("smf", "sessions", "smf_peers"),
    "upf": ("upf", "upf_peers", "n3_in_pps", "n3_out_pps"), "pcf": ("pcf",),
}
LABELS = {
    "registered": "Registered UEs", "sessions": "PDU sessions", "n6_success": "UE to N6 echo",
    "smf_peers": "SMF peers", "upf_peers": "UPF peers", "minimum_ues": "Expected UEs",
    "rejects_5m": "Auth rejects · 5 min", "reg_requests_5m": "Registration requests · 5 min",
    "reg_success_5m": "Registrations · 5 min", "pdu_requests_5m": "PDU requests · 5 min",
    "n3_in_pps": "N3 ingress · pkt/s", "n3_out_pps": "N3 egress · pkt/s",
    **{nf: nf.upper() + " scrape" for nf in FUNCTIONS},
}
PROMPTS = ["Is the core healthy?", "What happened most recently?", "Any N3 early warnings?"]


def _topic(text):
    if "smf" in text and "upf" in text and not re.search(r"\b(n6|n3|pdu)\b", text):
        return "association"
    for topic, words in (
        ("reachability", r"n6|echo(?:es)?|ping|reachability|icmp|data path|internet"),
        ("association", r"n4|pfcp|packet forwarding control(?: protocol)?|association|heartbeat"),
        ("traffic", r"n3|gtp[- ]?u|throughput|packets?|traffic"),
        ("session", r"pdu|sessions?|dnn"),
        ("authentication", r"auth(?:entication)?|rejects?|credentials"),
        ("registration", r"n2|ngap|gnb|register(?:ed|ing)?|registrations?|ues?|devices?|subscribers?"),
        *((nf, nf) for nf in FUNCTIONS),
        ("core", r"core|network|overall|lab|system|5gc"),
    ):
        if re.search(r"\b(" + words + r")\b", text):
            return topic


def _intent(text):
    for intent, words in (
        ("linked", r"linked|correlat\w*|related|shared cause|connected faults"),
        ("trend", r"warn\w*|forecast\w*|trend\w*|predict\w*|declin\w*"),
        ("repair", r"repairs?|commits?|rollbacks?|rolled back|approvals?"),
        ("history", r"how often|how many times|recurr\w*|history|median|previous incidents|recent incidents|past faults|how many (?:\w+ )?(?:failures|outages|incidents)"),
        ("verify", r"recover\w*|verif\w*|resolv\w*|how long|back up|restored|confirmation\w*"),
        ("next", r"troubleshoot\w*|what .*check|next step\w*|what .*do next|what next|fix|runbook"),
        ("diagnose", r"why|cause\w*|explain (?:the |this |that )?(?:failure|incident|fault)|what happened|evidence|last (?:incident|failure|outage)|fail(?:ed)?|went wrong"),
        ("status", r"healthy|health|status|right now|currently|how many|active|online|working|up|down|happening|alerts?|alarms?|throughput|talking|flowing|passing|connected"),
        ("guide", r"what (?:is|are) (?:an? |the )?(?:n[2346]|pfcp|gtp[- ]?u|pdu|amf|smf|upf|pcf|gnb|5g core)|what does .* (?:mean|do)|define|purpose|how does .*work"),
    ):
        if re.search(r"\b(" + words + r")\b", text):
            return intent


def route(question, focus, port):
    """Limit model influence to choosing an existing answer and topic."""
    text = question.lower().strip(" ?!.")
    if re.search(r"\b(imsi|supi|msisdn|password|secret|token|opc|private key)\b|\d{8,}", text):
        return "private", "core", "rules"
    action = r"\b(restart|reboot|delete|execute|apply|approve|preapprove|arm|cancel|reject|disable|enable|reconfigure|run|stop|start)\b"
    if re.search(action, text) and not re.search(r"\b(why|did|was|how many|what is|when)\b", text):
        return "action", "core", "rules"
    if re.search(r"\b(remediation|repair plans?|configuration fixes|rehearsals?|proposed (?:fix|correction|repair))\b", text):
        if re.search(r"\b(deploy|launch|trigger|inject|write|modify|set|revert)\b", text):
            return "action", "core", "rules"
        return "remediation", "core", "rules"
    if re.search(r"\b(drift|(?:config(?:uration)?|setting|settings|dnn|slice|plmn|tac) (?:changes?|changed|history|baseline|rollback)"
                 r"|(?:healthy|verified) (?:reference|configuration)|what changed before|roll back (?:the )?(?:settings|configuration))\b", text):
        if re.search(r"\b(edit|write|set|modify|update|restore|revert|roll back|rollback|change)\b", text) and not re.search(
                r"\b(why|should|review|recommend|how|which|what)\b", text):
            return "action", "core", "rules"
        return "drift", _topic(text) or "core", "rules"
    if re.search(r"\b(config(?:uration)?(?:s)?|plmn|tac|s[- ]?nssai|slice mismatch|subscriber profiles?|"
                 r"dnn (?:check|mismatch)|check (?:the )?(?:slice|dnn)|configured dnn)\b", text):
        if re.search(r"\b(edit|write|change|set|modify|update|provision|inject|launch|trigger)\b", text):
            return "action", "core", "rules"
        scopes = set(re.findall(r"\b(n4|n6)\b", text))
        topic = {"n4":"association", "n6":"reachability"}.get(next(iter(scopes)), "core") if len(scopes)==1 else "core"
        return "configuration", topic, "rules"
    reliability = re.search(r"\b(resilience|repeatability|trial (?:series|history|reliability)|"
                            r"recovery (?:series|reliability)|repair reliability|(?:n4|n6) reliability)\b", text)
    if reliability or re.search(r"\b(recovery trials?|fault injection|(?:n4|n6) trials?|trial results?|"
                                r"fresh ue|new (?:ue|subscriber)|service assurance|subscriber trial)\b", text):
        if re.search(r"\b(inject|launch|trigger)\b|^cause\b", text):
            return "action", "core", "rules"
        scopes = set(re.findall(r"\b(n4|n6)\b", text))
        by_scope = {"n4": "association", "n6": "reachability"}
        intent = "resilience" if reliability else "trials"
        return intent, by_scope[next(iter(scopes))] if len(scopes) == 1 else "core", "rules"
    named = set(re.findall(r"\b(amf|smf|upf|pcf)\b", text))
    if (re.search(r"\b(return stall|n3 stall|fast detection|(?:abrupt|sudden) (?:n3|upf|faults?))\b", text)
            or (named or re.search(r"\b(functions?|nfs?)\b", text)) and
            re.search(r"\b(validation|outcomes?|learned|learning|false alarms?|accuracy|misses|recall|precision)\b", text)):
        return "outcomes", next(iter(named)) if len(named) == 1 else "core", "rules"
    if re.search(r"\b(calibrat(?:ion|ed|ing)|shadow (?:mode|rule|thresholds?)|false alarms?|"
                 r"prediction (?:accuracy|validation|precision|recall)|missed warnings?)\b", text):
        return "validation", "core", "rules"
    if re.search(r"\b(simulations?|synthetic (?:tests?|drills?|results?)|simulation lab)\b", text):
        return "simulation", "core", "rules"
    if re.search(r"\b(autonomy|autonomous|automation|automated|automatic|preapproval|armed|(?:repair|remediation) policy|policy (?:status|active))\b", text):
        return "policy", "core", "rules"
    if ((named or re.search(r"\b(functions?|nfs?)\b", text))
            and re.search(r"\b(risks?|forecasts?|predict\w*|confidence|likely to fail)\b", text)
            and not re.search(r"\b(capacity|maintenance|descriptor\w*|headroom)\b", text)):
        return "functions", next(iter(named)) if len(named) == 1 else "core", "rules"
    if re.search(r"\b(multi[- ]?signal|fault risk|heartbeat timeouts?|registration failures?|"
                 r"(?:pdu|session) (?:setup|establishment) (?:time|latency|delay)|process load)\b", text):
        return "risk", "core", "rules"
    if re.search(r"\b(maintenance|capacity|descriptors?|headroom|return ratio|forecasts?|predictions?|predictive)\b", text):
        return "maintenance", _topic(text) or "core", "rules"
    if (re.search(r"\b(n6|echo|ping)\b", text) and re.search(r"\b(n[34]|pfcp|pdu|registered)\b", text)
            and not re.search(r"\b(last|incident|recovered|recovery|internet)\b", text)):
        return "path", "reachability", "rules"
    topic, intent = _topic(text), _intent(text)
    previous = focus.get("topic")
    follow = re.search(r"\b(it|that|this|those|they|its|them|same|then)\b", text)
    if re.search(r"\b(latest|most recent\w*|overall|newest)\b", text):
        previous = None
    if not topic and previous and (follow or intent in ("verify", "next") or text in ("why", "how long")):
        topic = previous
    method = "rules"
    model_topic = model_intent = None
    if port:
        try:
            model_intent, model_topic = classify(question, previous if follow else None, TOPICS, port)
            method = "local_model"
        except ValueError:
            method = "fallback"
    if model_intent == "other" and not topic and intent == "diagnose" and not re.search(
            r"\b(incident|happened|failure|fault|cause|outage|alarm)\b", text):
        return "other", "core", method
    if intent is None and topic and model_intent in (None, "other"):
        intent = "status"
    if not topic and not intent and model_intent == "other":
        return "other", "core", method
    if not topic and intent in ("history", "status", "linked", "trend", "diagnose", "verify", "next"):
        topic = "core"
    return intent or model_intent or "other", topic or model_topic or "core", method


def number(key, value):
    if value is None:
        return "Unavailable"
    if key in FUNCTIONS or key == "n6_success":
        return "Passing" if value else "Failed"
    return f"{value:.3g}" if abs(value) < 1 else f"{value:,.2f}".rstrip("0").rstrip(".")


def answer(data, question, *, source, now, focus=None, port=None, simulation=None):
    """Use one immutable dashboard frame. No fresh poll or model-written facts."""
    focus = focus or {}
    intent, topic, method = route(question, focus, port)
    live = source == "live"
    stale = live and not 0 <= now - data["time"] <= 30
    values = data["series"][-1]["metrics"]
    stamps = data.get("sample_times", {})
    fresh = {k: v for k, v in values.items()
             if not live or (not stale and 0 <= now - stamps.get(k, 0) <= 30)}
    items = [item for item in data["incidents"] if topic == "core" or item["id"] == topic]
    pinned = (intent in ("diagnose", "verify", "next") and focus.get("opened")
              and focus.get("topic") == topic and not re.search(r"\b(last|latest|recent|newest)\b", question.lower()))
    if pinned:
        items = [item for item in items if item["opened"] == focus["opened"]]
    item = items[0] if items else None
    facts = []

    def fact(label, value, at=None):
        facts.append({"label": label, "value": str(value), "time": at})

    def reply(title, *lines, case=None, prompts=None, refs=None):
        key = case["id"] if case else topic
        context = {"topic": key}
        if case:
            context["opened"] = case["opened"]
        if refs is None:
            refs = GUIDES[key].sources if key in GUIDES else (METRICS, TROUBLE)
        return {"source": source, "time": data["time"], "intent": intent, "method": method,
                "title": title, "lines": [line for line in lines if line], "facts": facts,
                "focus": context, "stale": stale,
                "references": [{"label": REFERENCES[url], "url": url} for url in refs if url in REFERENCES],
                "suggestions": PROMPTS if prompts is None else prompts}

    if intent == "private":
        return reply("Keep subscriber data private", "Ask about aggregate network behavior without identifiers or credentials.", refs=())
    if intent == "action":
        return reply("Read-only copilot", "I can explain evidence and verification steps. No network change was issued.", refs=())
    if intent == "remediation":
        plan = data.get("remediation")
        proof = (plan or {}).get("rehearsal", {})
        if (not live or stale or not plan or not 0 <= now-(plan.get("at") or 0) <= configuration.MAX_AGE
                or proof.get("expires", now) < now):
            return reply("No current repair plan", "Check the latest main lab scan and verified reference.", refs=())
        fact("Current matches", f'{plan["matched"]} of {plan["total"]}', plan["at"])
        for edit in plan["edits"]:
            fact(edit["label"], f'{edit["before"]} → {edit["after"]}')
        if proof:
            fact("Isolated test", proof["state"].capitalize(), proof.get("finished"))
        return reply("Main lab repair plan", plan["message"], plan.get("impact"), plan.get("rollback"),
                     "Deployment requires operator review. No change was issued." if plan["edits"] else "",
                     refs=plan["sources"])
    if intent == "drift":
        result = data.get("drift")
        if re.search(r"\b(?:guest|trials?)\b", question.lower()):
            return reply("Drift tracking covers the main lab", "Select a guest under Configuration to inspect its latest settings.", refs=())
        if not live or stale or not result or not result.get("at") or not 0 <= now-result["at"] <= configuration.MAX_AGE:
            return reply("No current drift comparison", "Check the local main lab scan and dashboard history.", refs=())
        if result["baseline"]:
            fact("Reference verified", "Two independent service checks passed", result["baseline"]["checks"][-1])
        for change in result["changes"]:
            fact(change["label"], f'{change["before"]} → {change["after"]}', change["since"])
            fact("Operator review", change["advice"])
            fact("Verify", change["verify"])
        links = [link for link in result["correlations"] if topic == "core" or link["id"] == topic]
        if re.search(r"\b(?:before|preceded|last fault|latest incident)\b", question.lower()):
            latest = max(items, key=lambda case: case["opened"], default=None)
            links = [link for link in links if latest and link["opened"] == latest["opened"]
                     and (topic == "core" or link["id"] == latest["id"])]
        if links:
            event = links[0]
            for field in event["fields"]:
                fact("Prior change", f'{field["label"]} · {field["before"]} → {field["after"]}', field["since"])
            fact("Failed measurement", event["title"], event["sample"])
        return reply("Main lab configuration drift", result["message"],
                     "The timing supports investigation. It cannot prove causation." if links else
                     "No matching earlier change was established for this question.",
                     "The copilot is read-only.", refs=result["sources"],
                     prompts=["Review the lab configuration", "Is the core healthy?"])
    if intent == "configuration":
        scope = {"association": "n4", "reachability": "n6"}.get(topic, "lab")
        report = data.get("configuration", {}).get(scope)
        label = "Ordinary lab" if scope == "lab" else scope.upper()+" guest"
        if not live or stale or not report or not report.get("at") or not 0 <= now-report["at"] <= configuration.MAX_AGE:
            return reply("No current configuration comparison", f"Collect a fresh {label.lower()} snapshot on the local controller.", refs=())
        if report["state"] != "ready" and report["state"] != "blocked":
            return reply(label+" configuration unavailable", report.get("advice", "Collect a fresh snapshot."), refs=())
        for profile in report["profiles"]:
            for row in profile["checks"]:
                fact(profile["profile"]+" · "+row["label"], f'{row["actual"]} · {row["expected"]} · {row["state"]}')
                if row["correction"]:
                    fact("Recommended check", row["correction"])
                    fact("Verify recovery", row["verify"])
        fact("Compared", f'{report["matched"]} of {report["total"]} settings matched', report["at"])
        return reply(label+" configuration", "Resolve the mismatches before recovery." if report["state"]=="blocked"
                     else "The settings agree. Verify registration and application service separately.",
                     "This comparison is read-only.", refs=report["sources"], prompts=["Review N4 configuration", "Review N6 configuration"])
    if intent == "resilience":
        history = data.get("resilience")
        if not live or stale or not history:
            return reply("No current reliability report", "Use the live dashboard with local trial history.", refs=())
        series = history["series"]
        if series and topic == "core":
            fact("Latest series", series["stage"] if "plan" not in series else
                 f'{series["stage"].capitalize()} · {series["verified"]} of {len(series["plan"])} verified',
                 series.get("updated"))
        for scope, guide in (("n4", "association"), ("n6", "reachability")):
            if topic not in (guide, "core"):
                continue
            path = history["paths"][scope]
            name = scope.upper()
            if path.get("unavailable"):
                fact(name, "History unreadable. Inspect local records before repeating.")
                continue
            if not path["attempts"]:
                continue
            fact(name + " recovery", f'{path["verified"]} of {path["injected"]} confirmed injections verified'
                 if path["injected"] else "No confirmed injections")
            if path["excluded"]:
                fact(name + " excluded", f'{path["excluded"]} attempts without a confirmed injection')
            if path["verified"]:
                fact(name + " verified times", f'Median {path["median_seconds"]:g} s · slowest {path["slowest_seconds"]} s')
            if path.get("fresh_attempts"):
                fact(name + " fresh UE", f'{path["fresh_verified"]} of {path["fresh_attempts"]} verified')
            lesson = path["lesson"]
            if lesson:
                outcome = lesson["stage"].replace("_", " ")
                fact(name + " last issue", f'{outcome.capitalize()} · {lesson["occurrences"]} matching. '
                     + lesson["advice"], lesson["updated"])
                fact(name + " follow-up", "Series paused. Verify a standalone trial on this path first."
                     if path["hold"] else f'{path["streak"]} verified since this issue.')
        return reply("Recovery reliability",
                     "Counts cover saved isolated trials. Only verified recoveries contribute timings."
                     if facts else "No completed trials for this scope.",
                     "Guest timer cleanup never counts as an agent repair.",
                     prompts=["Review N4 trial", "Review N6 trial"])
    if intent == "trials":
        trials = data.get("trials")
        if not live or stale or not trials:
            return reply("No current trial report", "Use the live dashboard with local trial history.", refs=())
        sources = {}
        for scope, guide in (("n4", "association"), ("n6", "reachability")):
            if topic not in (guide, "core") or scope not in trials:
                continue
            row = trials[scope]
            fact(scope.upper() + " trial", row["stage"], row.get("updated"))
            if row.get("detected"):
                fact("Initial fault", "The guest isolated N4. Both peers lost association while the UE echo passed."
                     if scope == "n4" else "The private N6 host suppressed echo replies while N4 stayed associated.")
                fact("Combined forecast", "Warning before injection" if row["risk"] == "warning"
                     else "No warning before injection")
                fact("Confirmed fault", f'{row["detected"]-row["injected"]} s after injection')
            if row["stage"] == "verified":
                fact("After guest commit", "Two healthy observations and two new HTTP responses via the UE",
                     row.get("access", {}).get("original", row["updated"]))
            if "access" in row:
                fresh = row["access"]
                if row["stage"] == "verified":
                    fact("Fresh UE", "Authentication challenge, security mode, registration and PDU setup confirmed",
                         fresh["events"]["pdu"])
                    fact("Application service", "Two new HTTP responses on the fresh tunnel with both UEs active",
                         fresh["checks"][-1])
                    fact("After release", "One UE and one session remain. Original HTTP and echo passed.",
                         fresh["final"])
                    fact("Full assurance", f'{row["updated"]-row["injected"]} s from fault injection')
                elif finding := access_faults.diagnose(row):
                    label = scope.upper() + " fresh UE"
                    fact(label, f'{finding["title"]} · {finding["path"]}', finding["at"])
                    fact(finding["basis"], finding["detail"])
                    fact("Next check", finding["advice"])
                    fact("Verify recovery", finding["verify"])
                    sources.update(dict.fromkeys(finding["sources"]))
                else:
                    fact("Fresh UE", f'Incomplete · {len(fresh["checks"])} of 2 dual-UE checks witnessed')
            elif "fresh ue" in question.lower() or "assurance" in question.lower():
                fact("Fresh UE", "No fresh UE evidence for this trial.")
        return reply("Isolated recovery trials",
                     "These tests use separate Open5GS guests. Forced faults are excluded from live learning."
                     if facts else "No recorded exercise for this scope.",
                     "N4 checks PFCP association. N6 checks private echo. Neither proves public Internet access.",
                     refs=tuple(sources) or None,
                     prompts=["Review N4 trial", "Review N6 trial", "Recovery reliability"])
    if intent == "validation":
        result = data.get("validation")
        if not result or stale or (live and not 0 <= now - result["last"] <= 30):
            return reply("Validation unavailable", "Use the cloud lab or the calibration replay.", refs=())
        baseline, shadow, selection = result["baseline"], result["shadow"], result["selection"]
        fact("Scored windows", result["scored"])
        fact("Excluded windows", result["excluded"])
        fact("False alarms · current / shadow", f"{baseline['fp']} / {shadow['fp']}")
        fact("Missed faults · current / shadow", f"{baseline['fn']} / {shadow['fn']}")
        description = result["profiles"][selection["policy"]]
        return reply("Prediction validation" if live else "Calibration replay",
                     f"The shadow comparison uses {description}. Live warning and repair rules are unchanged.",
                     "The candidate missed a fault and the shadow returned to the current rule."
                     if selection["reason"] == "reverted" else "",
                     "No scored faults yet. Recall is unknown." if baseline["recall"] is None else
                     f"Current recall is {baseline['recall']:.1%}. Shadow recall is {shadow['recall']:.1%}.",
                     "An observation is still pending." if result["pending"] else "", refs=())
    if intent == "simulation":
        stale = False
        if not simulation or simulation["status"] != "ready":
            return dict(reply("No simulation results available", "Check the Simulation lab for details.", refs=()), time=now)
        fault, threshold = simulation["fault"], simulation["threshold"]
        fact("Faults predicted", f"{fault['tp']} of {fault['tp'] + fault['fn']}")
        fact("Missed faults", fault["fn"])
        fact("False alarms", fault["fp"])
        fact("Verified recoveries", f"{simulation['verified']} of {simulation['injected']} injected faults")
        result = reply(f"Synthetic tests · Round {simulation['round']}",
                       f"The simulator scored {fault['scored']} cases and excluded {fault['excluded']}. "
                       "These results measure performance on generated telemetry only.",
                       f"The maintenance forecast separately anticipated {threshold['tp']} of "
                       f"{threshold['tp'] + threshold['fn']} planning threshold crossings.", refs=())
        return dict(result, time=simulation["updated"])
    if intent == "policy":
        policy = data.get("policy")
        if stale or not policy or policy["stage"] in ("unavailable", "interrupted"):
            return reply("Policy status unavailable", "Check the local controller and guest before acting.", refs=())
        if policy["stage"] == "off":
            return reply("Automation off", "No local preapproval is recorded.", refs=())
        stage = policy["stage"]
        active = stage in ACTIVE
        if active and now - policy["time"] > 20:
            return reply("Policy status unavailable", "Check the local controller for a fresh observation.", refs=())
        fact("Last policy stage", stage.replace("_", " "), policy["time"])
        fact("Fault observations", f"{policy['checks']} of 2")
        fact("Post-commit checks", f"{policy['proofs']} of 2")
        return reply(f"{policy['scope'].upper()} automation · {'in progress' if active else 'off'}",
                     policy.get("reason"),
                     "A local operator can preapprove one disposable lab repair. Chat cannot grant or withdraw approval.",
                     "Only two fresh service checks after commit count as verified recovery.", refs=())
    if intent == "other":
        return reply("I need a 5G core question", "Ask about UE registration, PDU sessions, N3 traffic, N4 association or the N6 echo test.", refs=())
    if "internet" in question.lower() and intent != "guide":
        if "n6_success" in fresh:
            fact("Private N6 echo", number("n6_success", fresh["n6_success"]), stamps["n6_success"])
        return reply("Internet access is unverified",
                     "The UE echo test only covers the lab’s private N6 host. It cannot establish public Internet reachability.")
    if intent == "path":
        for key in ("registered", "sessions", "smf_peers", "upf_peers", "n3_in_pps", "n3_out_pps", "n6_success"):
            fact(LABELS[key], number(key, fresh.get(key)), stamps.get(key) if key in fresh else None)
        return reply("Session control and packet delivery",
                     "Registration lets a UE request a PDU session. N4 carries PFCP control messages between the SMF and UPF.",
                     "N3 carries user traffic to the UPF. Reaching the private N6 host also requires forwarding, a return route and a host that answers ICMP.",
                     "A session can stay active while its echo test fails. An existing tunnel may also keep working after N4 peer loss.",
                     prompts=["Why did the last N6 echo fail?", "Is N4 healthy?"])
    if intent == "guide":
        return reply(NAMES[topic], DEFINITIONS[topic],
                     GUIDES[topic].recovery if topic in GUIDES else "CoreScope observes the configured lab through Prometheus.",
                     refs=(QUICKSTART, METRICS, TROUBLE))
    if intent == "history":
        counts = data["memory"]["by_fault"]
        for name, stats in counts.items():
            if topic == "core" or topic == name:
                fact(NAMES[name], f"{stats['count']} recovered · median {stats['median_seconds']:g} s")
        resolved = [e for e in items if e.get("resolved")]
        return reply(f"{NAMES[topic]} history",
                     f"{len(resolved)} recovered and {len(items)-len(resolved)} open in this source.",
                     "Durations include monitoring gaps. History retains the latest 64 recoveries.",
                     case=item, prompts=["What caused it?", "How long did recovery take?"] if item else PROMPTS)
    if intent == "repair":
        audits = data["memory"].get("repairs")
        if not audits:
            return reply("No repair records available", "Only the local cloud lab audit can establish prior repair outcomes.")
        for scope, counts in audits.items():
            if topic not in ("core", {"n4": "association", "n6": "reachability"}[scope]):
                continue
            fact(scope.upper() + " approvals", f"{counts['approved']} approved · {counts['committed']} committed")
            fact(scope.upper() + " outcomes", f"{counts['rolled_back']} rolled back · {counts['unconfirmed']} unconfirmed")
            if scope == "n4":
                fact("New session tests", f"{counts['passed']} passed · {counts['failed']} failed · {counts['incomplete']} incomplete")
        return reply("Repair history", "These totals include development drills. A commit alone cannot verify a new PDU session."
                     if facts else "No matching approved repairs are recorded.")
    if intent == "linked":
        if stale or not fresh or len(fresh) != len(values):
            return reply("Current correlation unavailable", "Wait for fresh telemetry.")
        for group in data["investigations"]:
            fact(" + ".join(NAMES[k] for k in (group["lead"], *group["related"])), group["reason"])
        return reply("Concurrent faults", "Each fault requires its own recovery checks." if facts else
                     "No concurrent failures are grouped in this observation.")
    if intent == "outcomes":
        result = data.get("function_validation")
        if not result or stale or live and not 0 <= now - result["last"] <= 30:
            return reply("Function validation unavailable", "Wait for a fresh cloud lab poll or try the N3 replay.",
                         refs=())
        items = result["items"]
        watch = result["watch"]
        n3 = watch["n3"]
        note = {"stall": f"N3 return stall. {n3.get('packets')} packets arrived without returns. "
                         "This is a detection after the change.",
                "checking": "N3 return traffic resumed once. Waiting for another independent reading.",
                "watch": "One-way N3 activity needs more evidence.",
                "flowing": "N3 counters are advancing in both directions."}.get(n3["state"],
                    "The rapid N3 check lacks a continuous two-way baseline.")
        for nf, item in items.items():
            if topic in ("core", nf):
                b = item["baseline"]
                state = watch["targets"][nf]["state"]
                if nf == "upf" and state == "clear" and n3["state"] in ("stall", "watch", "checking"):
                    state = n3["state"]
                fact(nf.upper() + " · " + state,
                     f"{b['tp']} hits · {b['fp']} false alarms · {b['fn']} misses · {b['tn']} correct negatives")
        if topic in items:
            item = items[topic]
            p, b, shadow = item["pending"], item["baseline"], item["shadow"]
            return reply(topic.upper() + " · function validation",
                         f"{item['scored']} scored windows. {sum(item['excluded'].values())} excluded in total.",
                         f"Pending scores are {p['score']*100:.1f} current and {p['shadow']*100:.1f} in shadow."
                         if p else "No pending forecast.",
                         "Recall is unknown until a target event occurs." if b["recall"] is None else
                         f"Recall is {b['recall']:.1%} current and {shadow['recall']:.1%} in shadow.",
                         f"Shadow learning applied to {item['adapted']} scored windows. Live rules are unchanged.",
                         note if topic == "upf" else "", refs=())
        return reply("Function validation", note,
                     "Only the original forecasts count toward live prediction scores. Rapid observations cannot earn a hit.",
                     prompts=[f"Review {nf.upper()} outcomes" for nf in FUNCTIONS], refs=())
    if intent == "functions":
        plan = data.get("prevention") or {}
        result = plan.get("functions")
        if not result or stale or (live and not 0 <= now - result["end"] <= 90):
            return reply("Function forecasts unavailable",
                         "Wait for a fresh cloud lab reading or choose a function replay.", refs=())
        rows = [r for r in result["items"] if topic in ("core", r["id"])]
        for r in rows:
            score = r["score"]
            value = f"{score*100:.1f}/100 · {r['state']}" if score is not None else "Unavailable"
            fact(r["id"].upper() + " · " + r["title"], value, result["end"])
        if len(rows) == 1:
            item = rows[0]
            conf = item["confidence"]
            agreement = (f"In the same simulated score band, {conf['correct']} of {conf['count']} "
                         f"decisions matched the outcome ({conf['rate']:.1%})." if conf else "")
            trace = plan.get("trace")
            return reply(topic.upper() + " · 15-minute forecast", "Target event — " + item["target"],
                         item["reason"], item["check"], item["alternative"], agreement,
                         "Scores are trained on simulations. Live accuracy is unknown.",
                         "The replay keeps the original prediction visible." if trace else "",
                         refs=GUIDANCE[item["guide"]].sources)
        return reply("15-minute function forecasts",
                     "Each score reflects a different service event. The models are trained on simulations.",
                     "Choose a function to review the supporting measurements and other possible causes.",
                     prompts=[f"What is the {nf.upper()} risk?" for nf in FUNCTIONS])
    if intent == "risk":
        risk = (data.get("prevention") or {}).get("risk")
        if not risk or stale or (live and not 0 <= now - risk["end"] <= 90):
            return reply("Risk assessment unavailable", "A live reading needs current, clear telemetry. "
                         "Use Fault risk under Forecasts to try a replay.")
        for reading in risk["signals"]:
            fact(reading["title"], f"{reading['value']} · {reading['detail']}", risk["end"])
        checks = [s["action"] for s in risk["signals"] if s["alert"]]
        return reply("Fault risk · " + risk["state"].title(), risk["message"], *checks,
                     "This is advisory. Only monitored failures can open incidents.")
    if intent == "maintenance":
        plan = data.get("prevention")
        if not plan or stale or (live and not 0 <= now - plan["end"] <= 90):
            return reply("Forecast unavailable", "Use a current cloud lab observation or a maintenance replay.")
        if plan["state"] == "paused":
            return reply("Forecast paused", "Resolve active incidents, incomplete telemetry or the current exercise first.")
        if not plan.get("items"):
            return reply("History unavailable", "Wait for the next historical query before assessing risk.")
        key = "n3" if topic == "traffic" else topic
        signals = [i for i in plan["items"] if key == "core" or i["id"] == key]
        if not signals:
            return reply("No matching forecast", "Ask about N3 return traffic or Open5GS process capacity.")
        for signal in signals:
            current = signal["current"]
            reading = "No reading" if current is None else f"{current:.1f}%"
            fact(signal["title"], reading + " · " + signal["state"], plan["end"])
        first = signals[0]
        if first["state"] == "learning":
            return reply("Insufficient history", "The forecast needs 31 continuous minutes and a comparable workload.")
        if len(signals) > 1 and not plan["attention"] and first["state"] == "stable":
            return reply("No confirmed maintenance warning",
                         f"{plan['ready']} of 5 signals assessed over the latest hour. A sudden failure may have no precursor.")
        timing = ""
        if first["due"]:
            minutes = (first["due"] - plan["end"]) // 60
            timing = (f"If this trend continues, the {first['boundary']:g}% threshold could be reached "
                      f"in {minutes} minutes from the observation.")
        if first["episode"]:
            fact("Improvement checks", f"{first['episode']['passes']} of 2")
        return reply(first["title"] + " · " + first["state"], timing, first["action"], first["verify"],
                     "The return ratio alone cannot establish packet loss." if first["id"] == "n3"
                     else "The 80% planning threshold is specific to this lab.", refs=(METRICS, TROUBLE))
    if intent == "trend":
        topic = "traffic"
        if not {"n3_in_pps", "n3_out_pps"} <= fresh.keys():
            return reply("N3 rates unavailable", "Both directions need fresh measurements before assessing a decline.")
        warning = data.get("forecast")
        if not warning:
            return reply("No active N3 early warning", "The monitor needs 12 healthy, distinct readings and steady demand. Sudden losses may arrive without warning.")
        fact("Baseline", f"{warning['baseline']:g} pkt/s")
        fact("Latest rate", f"{warning['current']:g} pkt/s", warning["observed"])
        return reply(f"N3 {warning['direction']} down {warning['drop']}%",
                     f"If the slope holds, the rate could reach zero in about {warning['seconds']} seconds. Check offered traffic before treating this as a fault.")
    if intent == "status":
        for key in SIGNALS[topic]:
            if key in fresh:
                fact(LABELS[key], number(key, fresh[key]), stamps.get(key))
        if not fresh or stale:
            return reply("Current health unknown", "The latest telemetry is missing or stale. Recovery cannot be verified from it.")
        if topic == "core":
            active = ", ".join(NAMES[k] for k in data["active"])
            unknown = ", ".join(NAMES[k] for k in data["unknown"])
            partial = unknown or len(fresh) != len(values)
            return reply("Open incidents" if active else "Partial visibility" if partial else "Enabled checks are clear",
                         f"Open · {active}." if active else "No open incidents in this observation.",
                         f"Unavailable · {unknown}." if unknown else "",
                         "Some measurements have aged out." if len(fresh) != len(values) else "",
                         "An N3 early warning is active." if data.get("forecast") else "",
                         "Multiple risk signals need review." if
                         ((data.get("prevention") or {}).get("risk") or {}).get("state") == "warning" else "",
                         "A maintenance signal needs review." if (data.get("prevention") or {}).get("attention") else "",
                         case=item if active else None,
                         prompts=["What caused it?", "What should I check next?"] if active else PROMPTS[1:])
        key = SIGNALS[topic][0]
        required = {"association": ("smf_peers", "upf_peers"), "traffic": ("n3_in_pps", "n3_out_pps")}
        if topic in data["unknown"] or not set(required.get(topic, (key,))) <= fresh.keys():
            return reply(f"{NAMES[topic]} status unknown", "The required check is unavailable or blocked by another dependency.")
        if topic in data["active"]:
            return reply(f"{NAMES[topic]} incident open", f"{data['active'][topic]} of 2 fresh recovery checks passed.",
                         case=item, prompts=["What caused it?", "What should I check next?"])
        summary = {
            "registration": f"The AMF reports {number(key, fresh[key])} registered UE{'s' if fresh[key]!=1 else ''}.",
            "session": f"The SMF reports {number(key, fresh[key])} active PDU session{'s' if fresh[key]!=1 else ''}.",
            "authentication": f"Estimated authentication rejects over five minutes · {number(key, fresh[key])}.",
            "association": "Both sides report an active PFCP peer." if fresh.get("smf_peers") and fresh.get("upf_peers") else "At least one side reports no active PFCP peer.",
            "traffic": "N3 traffic is moving in both directions." if fresh.get("n3_in_pps") and fresh.get("n3_out_pps") else "At least one N3 direction shows zero packets.",
            "reachability": "The UE reached the private N6 host." if fresh.get("n6_success") else "The UE received no echo reply.",
        }
        return reply(f"{NAMES[topic]} measurements", summary.get(topic, DEFINITIONS[topic]),
                     "A passing scrape only confirms that Prometheus reached the endpoint." if topic in FUNCTIONS else "")

    if not item:
        if pinned:
            return reply("Incident no longer available", "The selected source no longer retains that record.")
        if topic in GUIDES:
            guide = GUIDES[topic]
            return reply(f"No recorded {NAMES[topic]} incident", "I cannot attribute a cause or confirm a recovery without an incident.",
                         guide.recovery if intent == "verify" else guide.checks[0])
        return reply("No incident to investigate", "There are no matching records in this source.")

    name = item["id"]
    guide = GUIDES[name]
    resolved = item.get("resolved")
    root = item.get("root_cause")
    finding = item.get("follow_up") or item.get("diagnosis")
    fact("Detected", guide.title, item["opened"])
    if live and not stale and intent in ("diagnose", "next"):
        for link in data.get("drift", {}).get("correlations", []):
            if link["id"] == name and link["opened"] == item["opened"]:
                for field in link["fields"]:
                    fact("Earlier change", f'{field["label"]} · {field["before"]} → {field["after"]}', field["since"])
                fact("Configuration drift", "A possible contributor. Compare the recorded change with the approved settings.")
    if resolved:
        fact("Verified recovery", f"{resolved-item['opened']} s after detection", resolved)
    else:
        fact("Recovery checks", f"{data['active'][name]} of 2", data["time"])
    if intent == "verify":
        if resolved:
            for key, value in item["after"].items():
                fact(LABELS.get(key, key), number(key, value), item["confirmed_at"][key])
            return reply(f"{NAMES[name]} recovery verified", "Two independent observations passed. " + guide.recovery,
                         case=item, prompts=["What caused it?", "How often has this happened?"])
        return reply("Recovery is still unverified", guide.recovery,
                     "Fresh telemetry is required." if stale or name in data["unknown"] else "",
                     case=item, prompts=["What should I check next?"])
    if intent == "next":
        return reply(f"Checks for {NAMES[name]}", root["next_check"] if root else item["first_check"],
                     guide.recovery, "This is a recovered incident." if resolved else "",
                     case=item, prompts=["How is recovery verified?"])
    if root:
        for check in root["checks"]:
            if root["attempts"]:
                fact(check["label"], number("", check["value"]), check["time"])
        leader = root["leading"]
        reasons = root["candidates"][0]["support"]
        explanation = " ".join(reasons) if leader else "The available evidence does not establish a single cause."
        return reply(leader or "Cause unresolved", explanation, ("Runbook check · " if resolved else "Next check · ") + root["next_check"],
                     case=item, prompts=["Was recovery verified?", "How often has this happened?"])
    return reply(finding["title"] if finding else "Cause unresolved",
                 finding["explanation"] if finding else guide.meaning, item["first_check"],
                 case=item, prompts=["Was recovery verified?"])
