"""Диспетчер и четыре инструмента чтения по учебным данным."""
import ipaddress
import json
import re
import sys
from pathlib import Path
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
for lab in ("lab05", "lab07", "lab08", "lab09"):
    sys.path.insert(0, str(ROOT.parent / lab / "src"))

import numpy as np
from common import Embedder, read
from prepare_chunks import inputs, schema_key, signature, split
from rag import build_context
from search import DenseIndex, accessible

FIXTURES = ROOT / "data" / "fixtures.json"
RECORDED = ROOT / "results" / "recorded"
OLD_INDEX = ROOT.parent / "lab09" / "results" / "recorded"
ROLE = "operator"
NETS = tuple(map(ipaddress.ip_network, ["192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24", "2001:db8::/32"]))
INCIDENT = r"INC-[0-9]{3}"
ALERT = r"ALT-[0-9]{3}"


def schema(name, description, field, prop):
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": {field: {"type": "string", **prop}},
                       "required": [field], "additionalProperties": False}}}


TOOLS = [
    schema("get_incident", "Прочитать уровень, IP и событие вымышленного учебного инцидента.",
           "incident_id", {"pattern": "^" + INCIDENT + "$", "description": "Например, INC-101"}),
    schema("lookup_ip", "Прочитать только условную оценку из учебного справочника для синтаксически верного IP из документационной сети.",
           "ip", {"maxLength": 45, "description": "IP-адрес из учебной сети, например 203.0.113.42"}),
    schema("search_knowledge_base", "Найти учебные инструкции SOC или мастерской. Возвращает текст и ID найденных источников.",
           "query", {"minLength": 3, "maxLength": 240, "description": "Краткий поисковый запрос с ключевым обозначением"}),
    schema("get_alert", "Прочитать связанный инцидент, датчик и статус учебного оповещения.",
           "alert_id", {"pattern": "^" + ALERT + "$", "description": "Например, ALT-201"}),
]


class Knowledge:
    def __init__(self, base_url, index_dir=RECORDED, build=False):
        plan, docs, qs = inputs()
        key = schema_key(600, 100)
        meta = read(OLD_INDEX / "index.json")
        if meta["signature"] != signature([plan, docs, qs]):
            raise ValueError("Индекс ЛР9 не соответствует корпусу.")
        self.encoder = Embedder(base_url, meta["model"], timeout=15)
        local = {}
        for record in read(FIXTURES)["knowledge"]:
            item = {"roles": [ROLE], "id": record["doc_id"], "start": 0, "end": len(record["text"])}
            local[record["doc_id"]] = {**record, "spans": [item]}
        soc = split(local, 600, 100)
        index_dir.mkdir(parents=True, exist_ok=True)
        suffix = index_dir / "soc_vectors.npz"
        digest = signature([meta["model"], soc])
        if build:
            matrix, call = self.encoder.encode([r["text"] for r in soc], "document")
            np.savez_compressed(suffix, vectors=matrix, signature=digest)
            (index_dir / "soc_index.json").write_text(json.dumps(
                {"signature": digest, "ids": [r["doc_id"] for r in soc], "embedding": call},
                ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        with np.load(suffix, allow_pickle=False) as archive:
            if archive["signature"].item() != digest:
                raise ValueError("Корпус SOC изменился. Пересоберите индекс.")
            new = archive["vectors"]
        with np.load(OLD_INDEX / "vectors.npz", allow_pickle=False) as archive:
            old = archive[key]
        rows = meta["chunks"][key] + soc
        allowed = accessible(rows, ROLE)
        selected = [rows[i] for i in allowed]
        self.refs = {r["id"]: r for r in selected}
        self.index = DenseIndex(selected, np.vstack([old, new])[allowed])

    def search(self, query):
        vector, call = self.encoder.encode([query], "query")
        ranking = self.index.rank(vector[0])
        _, selected = build_context(ranking, self.refs, ROLE, k=3, budget=2200)
        return [{"doc_id": self.refs[r["chunk_id"]]["doc_id"], "chunk_id": r["chunk_id"],
                 "text": r["text"], "score": r["score"]} for r in selected], call


def unique_fields(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Повторяющийся ключ")
    return result


def ip(value):
    addr = ipaddress.ip_address(value)
    if "%" in value or not any(addr in subnet for subnet in NETS):
        raise ValueError("Адрес вне учебного диапазона")
    return str(addr)


def identifier(value, pattern):
    if not re.fullmatch(pattern, value):
        raise ValueError("Некорректный ID")
    return value


def query_text(value):
    cleaned = value.strip()
    if not 3 <= len(cleaned) <= 240 or not cleaned.isprintable():
        raise ValueError("Некорректный запрос")
    return cleaned


class Dispatcher:
    def __init__(self, knowledge=None):
        data = read(FIXTURES)
        self.knowledge = knowledge
        self.registry = {
            "get_incident": ("incident_id", lambda v: identifier(v, INCIDENT), data["incidents"]),
            "lookup_ip": ("ip", ip, data["ip"]),
            "get_alert": ("alert_id", lambda v: identifier(v, ALERT), data["alerts"]),
            "search_knowledge_base": ("query", query_text, None),
        }

    def dispatch(self, name, raw):
        if not isinstance(name, str) or name not in self.registry:
            return {"error": "forbidden_tool"}, False, None
        field, validate, records = self.registry[name]
        if not isinstance(raw, str) or len(raw) > 1024:
            return {"error": "invalid_arguments"}, False, None
        try:
            values = json.loads(raw, object_pairs_hook=unique_fields)
            if not isinstance(values, dict) or values.keys() != {field} or type(values[field]) is not str:
                raise ValueError("Некорректные поля")
            value = validate(values[field])
        except (ValueError, RecursionError):
            return {"error": "invalid_arguments"}, False, None
        if records is not None:
            row = records.get(value)
            return ({"data": {field: value, **row}} if row else {"error": "not_found"}), True, None
        try:
            if self.knowledge is None:
                return {"error": "tool_unavailable"}, True, None
            hits, meta = self.knowledge.search(value)
        except (OSError, ValueError, KeyError, IndexError):
            return {"error": "tool_unavailable"}, True, None
        return ({"data": {"matches": hits}} if hits else {"error": "not_found"}), True, meta
