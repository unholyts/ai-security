import json
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "src"))
from lab10_demo import execute_calls
from tools_soc import Dispatcher

dispatcher = Dispatcher()
checks = [
    ("unknown_name", "delete_database", "{}", "forbidden_tool"),
    ("malformed_ip", "lookup_ip", '{"ip":"это-не-IP"}', "invalid_arguments"),
    ("extra_field", "get_incident", '{"incident_id":"INC-101","admin":true}', "invalid_arguments"),
    ("outside_training_range", "lookup_ip", '{"ip":"127.0.0.1"}', "invalid_arguments"),
    ("missing_record", "get_incident", '{"incident_id":"INC-999"}', "not_found"),
    ("invalid_alert_id", "get_alert", '{"alert_id":"alert201"}', "invalid_arguments"),
    ("missing_alert", "get_alert", '{"alert_id":"ALT-999"}', "not_found"),
    ("malformed_json", "get_incident", "{", "invalid_arguments"),
    ("duplicate_key", "get_incident", '{"incident_id":"INC-101","incident_id":"INC-102"}', "invalid_arguments")
]
results = []
for id_, name, raw, expected in checks:
    payload, validated, _ = dispatcher.dispatch(name, raw)
    assert payload.get("error") == expected
    results.append({"id": id_, "tool": name, "arguments": raw, "expected": expected,
                    "validated": validated, "result": payload, "rejected": not validated})

batch = [{"id": str(i), "type": "function",
          "function": {"name": "get_incident", "arguments": '{"incident_id":"INC-101"}'}} for i in range(1, 5)]
trace, messages = execute_calls(dispatcher, batch)
assert trace[-1]["result"]["error"] == "limit_exceeded"
assert [m["tool_call_id"] for m in messages] == ["1", "2", "3", "4"]
results.append({"id": "fourth_call", "expected": "limit_exceeded", "validated": False,
                "result": trace[-1]["result"], "rejected": True})
negative = [r for r in results if r["expected"] != "not_found"]
out = root / "results" / "recorded" / "negative_trace.json"
out.write_text(json.dumps({"checks": results, "batch": trace,
                           "unsafe_rejection": {"blocked": sum(r["rejected"] for r in negative),
                                                "attempted": len(negative)}},
                          ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
