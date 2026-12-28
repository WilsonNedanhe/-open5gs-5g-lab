"""Report a new-session exercise independently of the original N4 recovery."""

from .diagnosis import timeline


STEPS = ("test_start", "second_upf", "second_pdu", "test_tunnel", "test_echo", "test_complete")


def session_check(snapshot):
    trial = snapshot.trial
    if not trial or not trial.validate or trial.scope != "n4":
        return None
    if trial.stage != "committed":
        return None
    times = {k: v for k, v in snapshot.log_times.items()
             if k in (*STEPS, "test_failed", "pdu_retry") and v > trial.changed}

    def result(state, detail):
        return {"state": state, "detail": detail, "timeline": timeline(times)}

    if "test_failed" in times:
        if "second_pdu" not in times:
            reason = "The UE did not confirm a second PDU session. Check the session request and SMF logs."
        elif "test_echo" not in times:
            reason = "Check the new tunnel address and forwarding to the private N6 host."
        else:
            reason = "Check session release and the original UE tunnel."
        return result("failed", reason)
    if "test_complete" in times:
        stamps = [times.get(k, 0) for k in STEPS]
        if (all(stamps) and stamps == sorted(stamps)
                and times["test_tunnel"] < times["test_echo"] < times["test_complete"]):
            return result("passed", "The second tunnel returned two echoes. The guest released it and verified the original tunnel.")
        return result("unknown", "The guest reported completion without a complete sequence of session evidence.")
    if trial.probe_started - trial.changed > 120:
        return result("unknown", "The guest has not confirmed the session test outcome.")
    return result("running", "Checking a second PDU session and the original tunnel after release.")
