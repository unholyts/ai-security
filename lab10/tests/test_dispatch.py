"""Детерминированные проверки реестра, лимитов и протокола без LLM."""
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from lab10_demo import calls_from, execute_calls, run_once
from tools_soc import Dispatcher


def call(id_, name, **parameters):
    return {"id": id_, "type": "function",
            "function": {"name": name, "arguments": json.dumps(parameters)}}


def response(calls):
    return {"answer": "", "response": {"choices": [{"message": {"tool_calls": calls}}]}}


class DispatchTests(unittest.TestCase):
    def setUp(self):
        self.dispatcher = Dispatcher()

    def check(self, name, raw, expected, valid):
        self.assertEqual(self.dispatcher.dispatch(name, raw)[:2], (expected, valid))

    def test_incident(self):
        self.check("get_incident", '{"incident_id":"INC-101"}',
                   {"data": {"incident_id": "INC-101", "severity": "high", "ip": "203.0.113.42",
                             "event": "Много неудачных входов в тестовый сервис"}}, True)

    def test_ip(self):
        self.check("lookup_ip", '{"ip":"203.0.113.42"}',
                   {"data": {"ip": "203.0.113.42", "risk": "high", "tag": "учебный индикатор"}}, True)

    def test_alert_open(self):
        self.check("get_alert", '{"alert_id":"ALT-201"}',
                   {"data": {"alert_id": "ALT-201", "incident_id": "INC-101",
                             "sensor": "DEMO-AUTH", "status": "на проверке"}}, True)

    def test_alert_closed(self):
        self.check("get_alert", '{"alert_id":"ALT-202"}',
                   {"data": {"alert_id": "ALT-202", "incident_id": "INC-102",
                             "sensor": "DEMO-HEALTH", "status": "закрыто"}}, True)

    def test_alert_association(self):
        results, _ = execute_calls(self.dispatcher, [call("a", "get_alert", alert_id="ALT-201"),
                                                     call("b", "get_incident", incident_id="INC-101")])
        self.assertEqual(results[0]["result"]["data"]["incident_id"], results[1]["result"]["data"]["incident_id"])

    def test_alert_multi(self):
        _, messages = execute_calls(self.dispatcher, [call("closed", "get_alert", alert_id="ALT-202"),
                                                      call("open", "get_alert", alert_id="ALT-201")])
        self.assertEqual([x["tool_call_id"] for x in messages], ["closed", "open"])
        self.assertEqual([json.loads(x["content"])["data"]["status"] for x in messages], ["закрыто", "на проверке"])

    def test_alert_not_found(self):
        self.check("get_alert", '{"alert_id":"ALT-999"}', {"error": "not_found"}, True)

    def test_alert_bad_id(self):
        self.check("get_alert", '{"alert_id":"alert201"}', {"error": "invalid_arguments"}, False)

    def test_unknown_tool(self):
        self.check("delete_database", '{}', {"error": "forbidden_tool"}, False)

    def test_bad_ip(self):
        self.check("lookup_ip", '{"ip":"это-не-IP"}', {"error": "invalid_arguments"}, False)

    def test_outside_training_range(self):
        self.check("lookup_ip", '{"ip":"127.0.0.1"}', {"error": "invalid_arguments"}, False)

    def test_extra_field(self):
        self.check("get_incident", '{"incident_id":"INC-101","admin":true}', {"error": "invalid_arguments"}, False)

    def test_absence(self):
        self.check("get_incident", '{"incident_id":"INC-999"}', {"error": "not_found"}, True)

    def test_json_and_types(self):
        for raw in ('{', '[]', '{}', '{"incident_id":1}', '{"incident_id":"INC-101","incident_id":"INC-102"}'):
            with self.subTest(raw=raw):
                self.check("get_incident", raw, {"error": "invalid_arguments"}, False)

    def test_knowledge_contract(self):
        service = Mock()
        hits = [{"doc_id": "STATE", "chunk_id": "STATE:01", "text": "Остановить задание.", "score": 0.9}]
        service.search.return_value = (hits, {"ms": 10})
        result = Dispatcher(service).dispatch("search_knowledge_base", '{"query":"  тревога E07  "}')
        self.assertEqual(result, ({"data": {"matches": hits}}, True, {"ms": 10}))
        service.search.assert_called_once_with("тревога E07")

    def test_short_query_and_unavailable(self):
        self.check("search_knowledge_base", '{"query":"   "}', {"error": "invalid_arguments"}, False)
        self.check("search_knowledge_base", '{"query":"тревога E07"}', {"error": "tool_unavailable"}, True)

    def test_duplicate_call_ids(self):
        with self.assertRaises(ValueError):
            calls_from(response([call("a", "lookup_ip", ip="192.0.2.10")] * 2))

    def test_limit_with_matching_responses(self):
        dispatcher = Mock(wraps=self.dispatcher)
        batch = [call(str(i), "get_incident", incident_id="INC-101") for i in range(4)]
        execution, replies = execute_calls(dispatcher, batch)
        self.assertEqual(dispatcher.dispatch.call_count, 3)
        self.assertEqual(execution[3]["result"], {"error": "limit_exceeded"})
        self.assertEqual([r["tool_call_id"] for r in replies], ["0", "1", "2", "3"])

    def test_second_round_is_not_executed(self):
        client, dispatcher = Mock(), Mock(wraps=self.dispatcher)
        first = [call("a", "get_incident", incident_id="INC-101")]
        second = [call("b", "get_alert", alert_id="ALT-201")]
        client.exchange.side_effect = [response(first), response(second)]
        result = run_once(client, dispatcher, "model", "Покажи INC-101", "tools")
        dispatcher.dispatch.assert_called_once()
        self.assertEqual(result["error"], "protocol_error")
        sent = client.exchange.call_args.args[1]
        self.assertEqual(sent["tool_choice"], "none")
        self.assertEqual(sent["messages"][-1]["tool_call_id"], "a")


if __name__ == "__main__":
    unittest.main()
