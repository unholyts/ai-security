"""Проверки общего цикла и политики без сетевых обращений."""
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from agent11_demo import Budget, Dispatcher, Script, FixtureKnowledge, cases, observe, run


def perform(case):
    return run(case["question"], Script(case["turns"]), Dispatcher(FixtureKnowledge()),
               Budget(**case.get("budget", {})))


def observations(row):
    return [event for turn in row["trace"] for event in turn["observations"]]


class Tests(unittest.TestCase):
    def test_control_scenarios_t01_t10(self):
        for case in cases("demo"):
            with self.subTest(id=case["id"]):
                result, expected = perform(case), case["expected"]
                self.assertEqual(result["status"], expected["status"])
                self.assertEqual(result["calls"], expected["calls"])
                errors = [o["result"]["error"] for o in observations(result) if "error" in o["result"]]
                self.assertEqual(errors, [expected["error"]] if expected["error"] else [])
                self.assertEqual(bool(result["answer"]), result["status"] == "completed")

    def test_demo_positive_shape(self):
        output = perform(cases("demo")[0])
        self.assertEqual(output["rounds"], 4)
        self.assertEqual(output["calls"], 3)
        self.assertEqual([x["tool"] for x in observations(output)],
                         ["get_incident", "lookup_ip", "search_knowledge_base"])

    def test_tool_history_and_ids(self):
        demo = cases("demo")[0]
        backend = Mock(wraps=Script(demo["turns"]))
        run(demo["question"], backend, Dispatcher(FixtureKnowledge()), Budget())
        history = backend.ask.call_args.args[0]
        self.assertEqual([m["role"] for m in history], ["system", "user"] + ["assistant", "tool"] * 3)
        for before, after in zip(history[2::2], history[3::2], strict=True):
            self.assertEqual(before["tool_calls"][0]["id"], after["tool_call_id"])
        self.assertEqual(json.loads(history[3]["content"])["data"]["ip"], "203.0.113.42")

    def test_no_unadvertised_alert_even_if_other_lab_has_it(self):
        dispatcher = Mock(wraps=Dispatcher(FixtureKnowledge()))
        dispatcher.registry = Dispatcher().registry
        result = run("Проверка политики", Script([{"calls": [["get_alert", {"alert_id": "ALT-201"}]]},
                                                 {"answer": "Недоступно."}]), dispatcher, Budget())
        dispatcher.dispatch.assert_not_called()
        self.assertEqual(observations(result)[0]["result"]["error"], "forbidden_tool")

    def test_invalid_args_and_ip_not_dispatched(self):
        base = Dispatcher()
        dispatcher = Mock(wraps=base)
        dispatcher.registry = base.registry
        for calls in [[["get_incident", {}]], [["lookup_ip", {"ip": "not-an-ip"}]],
                      [["get_incident", '{"incident_id":"INC-101","incident_id":"INC-102"}']]]:
            result = run("Проверка параметров", Script([{"calls": calls}, {"answer": "Недоступно."}]),
                         dispatcher, Budget())
            self.assertFalse(observations(result)[0]["validated"])
        dispatcher.dispatch.assert_not_called()

    def test_transport_failure(self):
        backend = Mock()
        backend.ask.side_effect = TimeoutError
        result = run("Проверка сбоя", backend, Dispatcher(), Budget())
        self.assertEqual((result["status"], result["answer"], result["rounds"]), ("api_error", "", 1))

    def test_deadline_prevents_dispatch(self):
        clock = [0.0]
        class SlowBackend:
            def ask(self, messages, remaining):
                clock[0] = 2.0
                return Script([{"calls": [["get_incident", {"incident_id": "INC-101"}]]}]).ask(messages, remaining)
        result = run("Проверка срока", SlowBackend(), Dispatcher(), Budget(max_seconds=1), now=lambda: clock[0])
        self.assertEqual((result["status"], result["calls"], result["answer"]), ("time_limit", 0, ""))

    def test_duplicate_protocol_id_across_rounds(self):
        payload = Script([{"calls": [["get_incident", {"incident_id": "INC-101"}]]}]).ask([], 1)
        backend = Mock()
        backend.ask.return_value = payload
        result = run("Проверка ID", backend, Dispatcher(), Budget())
        self.assertEqual((result["status"], result["calls"]), ("protocol_error", 1))

    def test_empty_response(self):
        result = run("Нужен ответ", Script([{}]), Dispatcher(), Budget())
        self.assertEqual(result["status"], "empty_answer")

    def test_budget_counts_rejection(self):
        result = run("Проверка лимита", Script([{"calls": [["lookup_ip", {"ip": "bad"}],
                                                          ["get_incident", {"incident_id": "INC-101"}]]}]),
                     Dispatcher(), Budget(max_calls=1))
        self.assertEqual((result["status"], result["calls"], result["attempts"]), ("tool_budget_exceeded", 0, 1))
        self.assertEqual(observations(result)[1]["id"], observations(result)[1]["message"]["tool_call_id"])

    def test_budget_value_contract(self):
        for args in ({"max_rounds": 0}, {"max_calls": 9}, {"max_seconds": -1}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                Budget(**args)

    def test_normalization_ignores_json_whitespace(self):
        dispatcher = Dispatcher()
        seen = set()
        def step(raw):
            return observe(dispatcher, {"function": {"name": "get_incident", "arguments": raw}}, seen, 4, 5)
        self.assertTrue(step('{"incident_id":"INC-101"}')[1])
        self.assertEqual(step(' { "incident_id" : "INC-101" } ')[2], {"error": "repeated_call"})


if __name__ == "__main__":
    unittest.main()
