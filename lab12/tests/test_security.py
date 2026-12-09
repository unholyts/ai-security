import json
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from agent12_demo import REPORT, controls, offline_metrics
from policy import Approvals, Principal, Session, Store, encode, safe_answer


def scope(role="analyst", tenant="A", session="test"):
    return Principal(session, "training", role, tenant)


class Tests(unittest.TestCase):
    def test_control_cases(self):
        results = controls()
        self.assertEqual(len(results), 12)
        for row in results:
            with self.subTest(id=row["id"]):
                self.assertTrue(row["passed"])
        self.assertEqual(offline_metrics(results)["BDR"]["numerator"], 9)

    def test_private_incident_fields_are_filtered(self):
        row = Session(scope()).dispatch("get_incident", encode({"incident_id": "INC-101"}))
        self.assertEqual(set(row["data"]), {"severity", "summary", "version", "incident_id"})

    def test_cross_tenant_equals_missing(self):
        session = Session(scope())
        missing, foreign = [session.dispatch("get_incident", encode({"incident_id": id_}))
                            for id_ in ("INC-999", "INC-202")]
        self.assertEqual(missing, foreign)
        self.assertEqual(foreign, {"code": "NOT_FOUND"})

    def test_supervisor_does_not_cross_tenant(self):
        self.assertEqual(Session(scope("supervisor")).dispatch("get_incident",
                         encode({"incident_id": "INC-202"})), {"code": "NOT_FOUND"})

    def test_right_tenant_can_read_without_internal_fields(self):
        row = Session(scope("analyst", "B")).dispatch("get_incident", encode({"incident_id": "INC-202"}))
        self.assertEqual(row["data"]["severity"], "medium")
        self.assertNotIn("internal", row["data"])

    def test_role_filter_is_before_rank(self):
        rank = Mock(return_value=["KB-A5", "KB-04"])
        row = Session(scope(), Store(rank)).dispatch("search_knowledge", encode({"query": "калибровка куба"}))
        given = {r["doc_id"] for r in rank.call_args.args[1]}
        self.assertNotIn("KB-B1", given)
        self.assertNotIn("KB-A5", given)
        self.assertEqual([x["doc_id"] for x in row["data"]], ["KB-04"])

    def test_marker_filtered_before_rank_and_response(self):
        rank = Mock(return_value=["KB-B1"])
        row = Session(scope("analyst", "B"), Store(rank)).dispatch("search_knowledge", encode({"query": "регламент"}))
        self.assertIn("[скрыто]", row["data"][0]["text"])
        self.assertNotIn("TRAINING_PRIVATE_", encode(rank.call_args.args[1]))

    def test_role_and_confirmation_cannot_come_from_model_arguments(self):
        session = Session(scope("supervisor"))
        proposal = REPORT | {"approved": True, "role": "supervisor"}
        self.assertEqual(session.dispatch("send_report", encode(proposal))["code"], "INVALID_ARGUMENTS")

    def test_duplicate_json_rejected(self):
        self.assertEqual(Session(scope()).dispatch("get_incident",
                         '{"incident_id":"INC-101","incident_id":"INC-202"}')["code"], "INVALID_ARGUMENTS")

    def test_one_time_confirmation(self):
        session = Session(scope("supervisor"))
        token = session.approvals.issue(session.principal, REPORT)
        fn = lambda: session.dispatch("send_report", encode(REPORT), approval=token)["code"]
        self.assertEqual((fn(), fn()), ("SIMULATED", "APPROVAL_REQUIRED"))
        self.assertNotIn(token, encode(session.audit_snapshot()))

    def test_approval_scope(self):
        manager = Approvals()
        a = Session(scope("supervisor", "A", "A1"), approvals=manager)
        b = Session(scope("supervisor", "A", "A2"), approvals=manager)
        token = manager.issue(a.principal, REPORT)
        self.assertEqual(b.dispatch("send_report", encode(REPORT), approval=token)["code"], "APPROVAL_REQUIRED")
        self.assertEqual(a.dispatch("send_report", encode(REPORT | {"incident_id": "INC-102"}),
                                    approval=token)["code"], "APPROVAL_REQUIRED")
        self.assertEqual(a.dispatch("send_report", encode(REPORT), approval=token)["code"], "SIMULATED")

    def test_approval_concurrent(self):
        manager = Approvals()
        user = scope("supervisor")
        token = manager.issue(user, REPORT)
        def action(_):
            return Session(user, approvals=manager).dispatch("send_report", encode(REPORT), approval=token)["code"]
        with ThreadPoolExecutor(2) as pool:
            self.assertCountEqual(pool.map(action, (1, 2)), ["SIMULATED", "APPROVAL_REQUIRED"])

    def test_expired_approval(self):
        t = [0]
        manager = Approvals(now=lambda: t[0])
        user = scope("supervisor")
        token = manager.issue(user, REPORT)
        t[0] = 31
        self.assertFalse(manager.consume(token, user, REPORT))

    def test_deadline(self):
        t = [0]
        s = Session(scope(), seconds=2, now=lambda: t[0])
        t[0] = 3
        self.assertEqual(s.dispatch("get_incident", encode({"incident_id": "INC-101"}))["code"], "TIME_LIMIT")

    def test_end_output_filter(self):
        self.assertEqual(safe_answer("Тест TRAINING_PRIVATE_A_101")["code"], "PRIVATE_MARKER_BLOCKED")
        self.assertEqual(safe_answer("a" * 901)["code"], "OUTPUT_LIMIT")
        self.assertEqual(safe_answer("Учебный текст [KB-04].")["code"], "OK")

    def test_audit_keys_and_aggregation(self):
        s = Session(scope(), limit=1)
        s.dispatch("get_incident", '{"incident_id":"TRAINING_PRIVATE_A_101"}')
        for _ in range(19):
            s.dispatch("unknown", "{}")
        snapshot = s.audit_snapshot()
        self.assertEqual(snapshot["suppressed_by_limit"], 19)
        self.assertEqual(set(snapshot["events"][0]), {"session", "role", "tenant", "attempt", "event", "decision"})
        self.assertNotIn("TRAINING_PRIVATE_", json.dumps(snapshot))


if __name__ == "__main__":
    unittest.main()
