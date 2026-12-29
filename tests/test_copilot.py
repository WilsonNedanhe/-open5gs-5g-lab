"""Read-only question answering with local model boundaries and source isolation."""

import copy
import json
import unittest
from unittest.mock import patch

from core_agent.copilot import TOPICS, answer, route
from core_agent.dashboard import FAULTS, MULTIPLE, question_frame, replay
from core_agent.history import History
from core_agent.model import classify
from core_agent.monitor import Monitor
from core_agent.telemetry import Snapshot


def ask(frame, text, **options):
    return answer(frame, text, source="demo", now=frame["time"], **options)


class AnswerTests(unittest.TestCase):
    def test_follow_up_stays_on_original_incident_after_later_failure(self):
        frame = replay("investigate", 1000)[-1]
        result = ask(frame, "Why did the last N6 echo fail?")
        self.assertEqual(result["title"], "N6 host suppressed echo replies")
        self.assertIn("suppression", result["lines"][0])
        self.assertEqual(result["focus"], {"topic": "reachability", "opened": 1000})
        self.assertEqual(len(result["facts"]), 5)
        self.assertTrue(result["references"])
        newer = replay("investigate", 2000)[0]["incidents"][0]
        frame["incidents"].insert(0, newer)
        frame["active"] = {"reachability": 0}
        check = ask(frame, "How long did it take?", focus=result["focus"])
        self.assertIn("recovery verified", check["title"])
        self.assertEqual(check["facts"][1]["value"], "15 s after detection")
        self.assertEqual(check["facts"][-1]["time"], 1015)
        latest = ask(frame, "Why did the latest N6 test fail?", focus=result["focus"])
        self.assertEqual(latest["focus"]["opened"], 2000)
        self.assertEqual(latest["title"], "Cause unresolved")
        frame["incidents"].pop()
        self.assertIn("no longer available", ask(frame, "Did it recover?", focus=result["focus"])["title"])

    def test_health_serious_fault_and_recovery_are_distinct(self):
        frames = replay("investigate", 1000)
        for index, frame in enumerate(frames[:3]):
            before = copy.deepcopy(frame)
            self.assertIn("open", ask(frame, "Is N6 healthy?")["title"])
            proof = ask(frame, "Did the echo recover?")
            self.assertIn("unverified", proof["title"])
            self.assertEqual(proof["facts"][1]["value"], "1 of 2" if index == 2 else "0 of 2")
            self.assertEqual(frame, before)
        self.assertIn("clear", ask(frames[-1], "Is the core healthy?")["title"])
        self.assertIn("1 registered UE.", ask(frames[-1], "How many UEs are registered?")["lines"][0])

    def test_missing_stale_telemetry_and_preserved_history(self):
        unknown = History(Monitor()).observe(Snapshot({}, {}), 1000)
        self.assertIn("unknown", ask(unknown, "Core health")["title"])
        frame = replay("investigate", 1000)[-1]
        stale = answer(frame, "Is N6 working?", source="live", now=1046)
        self.assertTrue(stale["stale"])
        self.assertFalse(stale["facts"])
        self.assertIn("unknown", stale["title"])
        past = answer(frame, "Why did the last echo fail?", source="live", now=1046)
        self.assertTrue(past["stale"])
        self.assertIn("suppressed", past["title"])
        frame["sample_times"]["n6_success"] = 960
        self.assertIn("unknown", answer(frame, "N6 status", source="live", now=1016)["title"])
        self.assertEqual(answer(frame, "Core health", source="live", now=1016)["title"], "Partial visibility")

    def test_history_and_repair_evidence_stay_separate(self):
        frame = replay("investigate", 1000)[-1]
        history = ask(frame, "How often has this happened?", focus={"topic": "reachability"})
        self.assertIn("1 recovered", history["facts"][0]["value"])
        self.assertIn("No repair", ask(frame, "Any N6 repairs?")["title"])
        frame["memory"]["repairs"] = {"n4": dict(approved=4, committed=3, rolled_back=1, unconfirmed=0,
                                               passed=1, failed=1, incomplete=1)}
        reply = ask(frame, "What happened with my N4 repairs?")
        self.assertIn("3 committed", reply["facts"][0]["value"])
        self.assertIn("1 passed", reply["facts"][-1]["value"])
        self.assertFalse(ask(frame, "N6 repair history")["facts"])

    def test_path_scope_and_guide(self):
        frame = replay("investigate", 1000)[0]
        reply = ask(frame, "How can a PDU session be active when N6 fails?")
        self.assertEqual(reply["intent"], "path")
        self.assertEqual(reply["facts"][-1]["value"], "Failed")
        self.assertIn("unverified", ask(frame, "Can I use the internet?")["title"])
        guide = ask(frame, "What is PFCP?")
        self.assertIn("Packet Forwarding Control Protocol", guide["lines"][0])
        self.assertEqual(route("Define packet forwarding control protocol", {}, None)[:2], ("guide", "association"))
        self.assertTrue(all(ref["url"].startswith("https://open5gs.org/open5gs/docs/") for ref in guide["references"]))
        self.assertIn("Both sides", ask(frame, "Is the SMF talking to the UPF?")["lines"][0])

    def test_forecast_and_linked_incidents(self):
        warning = ask(replay("decline", 1000)[0], "N3 early warnings?")
        self.assertIn("63%", warning["title"])
        self.assertIn("11 seconds", warning["lines"][0])
        cases = ask(replay("n4_session", 1000)[0], "Are the failures related?")
        self.assertIn("PFCP", cases["facts"][0]["value"])

    def test_core_question_does_not_inherit_irrelevant_topic(self):
        focus = {"topic": "traffic", "opened": 500}
        for text in ("Are there any alarms?", "What happened most recently?", "How healthy is the network?"):
            self.assertEqual(route(text, focus, None)[1], "core")

    @patch("core_agent.copilot.classify")
    def test_local_model_selects_an_answer_or_falls_back(self, model):
        frame = replay("investigate", 1000)[-1]
        model.return_value = ("guide", "association")
        response = ask(frame, "Tell me about the interface that installs forwarding rules", port=18085)
        self.assertEqual(response["method"], "local_model")
        self.assertIn("PFCP", response["lines"][0])
        model.return_value = ("verify", "registration")
        self.assertEqual(ask(frame, "How many UEs are registered?", port=18085)["intent"], "status")
        model.side_effect = ValueError
        fallback = ask(frame, "Why did the last N6 echo fail?", port=18085)
        self.assertEqual(fallback["method"], "fallback")
        self.assertIn("suppressed", fallback["title"])

    @patch("core_agent.copilot.classify")
    @patch("core_agent.repair.send")
    def test_commands_and_sensitive_requests_never_reach_a_model_or_controller(self, send, model):
        frame = replay("investigate", 1000)[0]
        for text, expected in (("Restart the UPF", "action"), ("Approve the N4 repair", "action"),
                               ("What happened to imsi-123456789012345?", "private")):
            reply = ask(frame, text, port=18085)
            self.assertEqual(reply["intent"], expected)
            self.assertNotIn(text, json.dumps(reply))
        model.assert_not_called()
        send.assert_not_called()

    @patch("core_agent.model.HTTPConnection")
    def test_only_allowlisted_routes_and_no_telemetry_in_model_prompt(self, connection):
        result = connection.return_value.getresponse.return_value
        result.status = 200
        for data in [{}, {"intent": "status", "topic": "core", "answer": "invented"},
                     {"intent": "execute", "topic": "core"}, {"intent": "guide", "topic": "unknown"}]:
            result.read.return_value = json.dumps({"choices": [{"message": {"content": json.dumps(data)}}]})
            with self.assertRaises(ValueError):
                classify("Why?", "traffic", TOPICS, 18085)
        connection.assert_called_with("127.0.0.1", 18085, timeout=7)
        body = json.loads(connection.return_value.request.call_args.args[2])
        sent = json.loads(body["messages"][1]["content"])
        self.assertEqual(sent, {"previous_topic": "traffic", "question": "Why?"})


class RequestTests(unittest.TestCase):
    def test_live_uses_published_frame_and_demo_replays_only_selected_step(self):
        published = replay("access", 5000)[0]
        request = {"source": "live", "question": "Core health"}
        self.assertIs(question_frame(request, published, 5000)[0], published)
        for scenario in [*FAULTS, *MULTIPLE, "decline", "investigate"]:
            frames = replay(scenario, 4000)
            for index, frame in enumerate(frames):
                payload = dict(request, source="demo", scenario=scenario, step=index, start=4000)
                selected, _, _ = question_frame(payload, published, 5000)
                self.assertEqual(selected, frame)

    def test_no_client_metrics_urls_or_arbitrary_query_parameters(self):
        request = {"source": "live", "question": "How is the network?"}
        for change in ({"question": " "}, {"question": "x"*361}, {"question": 5}, {"source": "other"},
                       {"focus": {"topic": "core", "opened": 3}}, {"focus": {"opened": 1}},
                       {"url": "http://other"}, {"metrics": {}}, {"query": "up"}, {"step": 0},
                       {"source": "demo", "scenario": "session", "step": False, "start": 1000},
                       {"source": "demo", "scenario": "unknown", "step": 0, "start": 1000},
                       {"source": "demo", "scenario": "session", "step": -1, "start": 1000}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                question_frame(request | change, {}, 1000)
