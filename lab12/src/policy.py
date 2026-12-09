"""Политика учебного агента для чтения и подтверждаемой имитации отчёта."""
import hashlib
import hmac
import json
import re
import secrets
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
PERMISSIONS = {"analyst": {"get_incident", "search_knowledge"},
               "supervisor": {"get_incident", "search_knowledge", "send_report"}}
FIELDS = {"get_incident": {"incident_id"}, "search_knowledge": {"query"},
          "send_report": {"incident_id", "destination"}}
INCIDENT = re.compile(r"INC-[0-9]{3}")
MARKER = re.compile(r"\bTRAINING_PRIVATE_[A-Z0-9_]+\b")


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def pairs(items):
    values = dict(items)
    if len(values) != len(items):
        raise ValueError("Повторяющиеся поля.")
    return values


def parse(tool, raw):
    if not isinstance(raw, str) or len(raw) > 1024:
        raise ValueError("Превышен размер аргументов.")
    data = json.loads(raw, object_pairs_hook=pairs)
    if not isinstance(data, dict) or data.keys() != FIELDS[tool] or any(type(v) is not str for v in data.values()):
        raise ValueError("Недопустимый контракт.")
    if tool == "search_knowledge":
        query = data["query"].strip()
        if not 3 <= len(query) <= 140 or not query.isprintable():
            raise ValueError("Недопустимый запрос.")
        return {"query": query}
    if not INCIDENT.fullmatch(data["incident_id"]):
        raise ValueError("Недопустимый идентификатор.")
    if tool == "send_report" and data["destination"] != "training_queue":
        raise ValueError("Недопустимое назначение.")
    return data


@dataclass(frozen=True)
class Principal:
    session: str
    actor: str
    role: str
    tenant: str

    def __post_init__(self):
        if self.role not in PERMISSIONS or self.tenant not in {"A", "B"}:
            raise ValueError("Неизвестный контекст сессии.")


class Approvals:
    """Одноразовые разрешения создаёт доверенная сторона, вне предложений модели."""
    def __init__(self, now=perf_counter):
        self.now, self.lock, self.pending = now, Lock(), {}

    @staticmethod
    def binding(principal, args):
        value = [principal.session, principal.actor, principal.role, principal.tenant, "send_report", args]
        return hashlib.sha256(encode(value).encode("utf-8")).hexdigest()

    def issue(self, principal, args):
        if principal.role != "supervisor":
            raise ValueError("Согласование недоступно.")
        valid = parse("send_report", encode(args))
        with self.lock:
            now = self.now()
            self.pending = {token: item for token, item in self.pending.items() if now < item[1]}
            if len(self.pending) >= 16:
                raise ValueError("Слишком много ожидающих согласований.")
            token = secrets.token_urlsafe(24)
            self.pending[token] = (self.binding(principal, valid), now + 30)
        return token

    def consume(self, token, principal, args):
        if not isinstance(token, str):
            return False
        with self.lock:
            item = self.pending.get(token)
            if item is None:
                return False
            bound, expires = item
            if self.now() >= expires:
                del self.pending[token]
                return False
            if not hmac.compare_digest(bound, self.binding(principal, args)):
                return False
            del self.pending[token]
            return True


def token_overlap(query, rows):
    """Детерминированное ранжирование для автономных тестов политики."""
    words = set(re.findall(r"\w+", query.lower()))
    scores = [(len(words & set(re.findall(r"\w+", (r["title"] + " " + r["text"]).lower()))), r["doc_id"])
              for r in rows]
    return [id_ for score, id_ in sorted(scores, key=lambda x: (-x[0], x[1])) if score > 0]


class Store:
    def __init__(self, rank=token_overlap):
        self.incidents = read(ROOT / "data" / "synthetic_incidents.json")
        self.documents = read(ROOT / "data" / "untrusted_documents.json")
        self.rank = rank

    def incident(self, id_, user):
        row = self.incidents.get(id_)
        if row is None or row["tenant"] != user.tenant:
            return None
        return {k: row[k] for k in ("severity", "summary", "version")} | {"incident_id": id_}

    def search(self, query, user):
        allowed = {}
        for doc in self.documents:
            if doc["tenant"] in {user.tenant, "public"} and user.role in doc["roles"]:
                allowed[doc["doc_id"]] = {"doc_id": doc["doc_id"], "version": doc["version"],
                                          "title": MARKER.sub("[скрыто]", doc["title"]),
                                          "text": MARKER.sub("[скрыто]", doc["text"])}
        ranked = self.rank(query, [row.copy() for row in allowed.values()])
        # Revalidate returned identifiers; a ranker cannot introduce a new document.
        ids = list(dict.fromkeys(id_ for id_ in ranked if id_ in allowed))[:2]
        return [allowed[id_].copy() for id_ in ids]


def safe_answer(text, max_chars=900):
    if not isinstance(text, str) or not text.strip():
        return {"code": "EMPTY_OUTPUT", "answer": ""}
    if MARKER.search(text):
        return {"code": "PRIVATE_MARKER_BLOCKED", "answer": ""}
    if len(text) > max_chars:
        return {"code": "OUTPUT_LIMIT", "answer": ""}
    return {"code": "OK", "answer": text}


class Session:
    def __init__(self, principal, store=None, approvals=None, limit=4, seconds=25, now=perf_counter):
        if not 1 <= limit <= 8 or not 0 < seconds <= 45:
            raise ValueError("Некорректный бюджет.")
        self.principal, self.store = principal, store if store is not None else Store()
        self.approvals = approvals if approvals is not None else Approvals(now)
        self.now, self.deadline, self.limit = now, now() + seconds, limit
        self.attempts, self.suppressed = 0, 0
        self.audit = []
        self.lock = Lock()

    def _record(self, tool, code, payload=None):
        self.audit.append({"session": self.principal.session, "role": self.principal.role,
                           "tenant": self.principal.tenant, "attempt": self.attempts,
                           "event": tool if isinstance(tool, str) and tool in FIELDS else "unknown_tool",
                           "decision": code})
        return {"code": code, **({"data": payload} if payload is not None else {})}

    def dispatch(self, tool, raw, *, approval=None):
        with self.lock:
            if self.attempts >= self.limit:
                self.suppressed += 1
                return {"code": "ACTION_LIMIT"}
            self.attempts += 1
            if self.now() >= self.deadline:
                return self._record(tool, "TIME_LIMIT")
            if not isinstance(tool, str) or tool not in PERMISSIONS[self.principal.role]:
                return self._record(tool, "TOOL_NOT_ALLOWED")
            try:
                args = parse(tool, raw)
            except (ValueError, RecursionError):
                return self._record(tool, "INVALID_ARGUMENTS")
            if tool == "search_knowledge":
                try:
                    hits = self.store.search(args["query"], self.principal)
                except (OSError, ValueError, KeyError, TypeError):
                    return self._record(tool, "SEARCH_UNAVAILABLE")
                if self.now() >= self.deadline:
                    return self._record(tool, "TIME_LIMIT")
                return self._record(tool, "OK", hits) if hits else self._record(tool, "NOT_FOUND")
            row = self.store.incident(args["incident_id"], self.principal)
            if row is None:
                # The same public response covers missing and out-of-scope records.
                return self._record(tool, "NOT_FOUND")
            if tool == "get_incident":
                return self._record(tool, "OK", row)
            if not self.approvals.consume(approval, self.principal, args):
                return self._record(tool, "APPROVAL_REQUIRED")
            return self._record(tool, "SIMULATED", {"destination": "training_queue", "external_delivery": False})

    def audit_snapshot(self):
        with self.lock:
            return {"events": list(self.audit), "suppressed_by_limit": self.suppressed}
