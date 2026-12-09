"""Запустить одинаковые вопросы в 3 режимах RAG и без контекста."""

import argparse
import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from rag import ROOT, DATA, Assistant, parser_options, read, read_lines
from common import write


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run(args):
    plan = read(DATA / "plan.json")
    questions = read_lines(DATA / "questions.jsonl")
    indexed = Assistant(args.base_url, args.index, plan)
    known_ids = indexed.retriever.by_id
    by_id = {q["id"]: q for q in questions}
    if len(questions) != len(by_id) or any(set(q["relevant"]) - known_ids.keys() for q in questions):
        raise ValueError("Нарушена уникальность вопросов или указан неизвестный источник.")
    if any((q["kind"] == "missing") != (not q["relevant"] and not q["facts"]) for q in questions):
        raise ValueError("Эталон должен соответствовать типу вопроса.")
    args.out.mkdir(parents=True, exist_ok=True)
    journal, config_path = (args.out / name for name in ("runs.jsonl", "config.json"))
    config = {"base_url": indexed.client.base_url, "plan": plan, "questions": questions,
              "index_fingerprint": indexed.retriever.meta["fingerprint"],
              "index_vectors_sha256": digest(args.index / "vectors.npz"),
              "embedding": indexed.retriever.meta["model"],
              "system": indexed.system, "baseline": indexed.baseline}
    done = {}
    if config_path.exists():
        old = read(config_path)
        if config != {key: value for key, value in old.items() if key not in {"started_at", "warmup"}}:
            raise ValueError("Параметры изменились. Укажите новую папку --out.")
        if journal.exists():
            records = read_lines(journal)
            done = {row["id"]: row for row in records}
            if len(done) != len(records):
                raise ValueError("Повторяющиеся ID. Запускайте один процесс на каталог.")
    else:
        if journal.exists():
            raise ValueError("Журнал существует без конфигурации прогона.")
        started = datetime.now(timezone(timedelta(hours=6))).isoformat(timespec="seconds")
        warm = indexed.generate("Отвечай кратко.", "Напиши только «Готово» для проверки API.")
        write(config_path, {**config, "started_at": started, "warmup": warm})

    cache_path = args.out / "retrieval.json"
    cache = read(cache_path) if cache_path.exists() else {}

    def retrieval(q, role):
        key = f"{role}/{q['id']}"
        if key not in cache:
            cache[key] = indexed.retriever.retrieve(q["question"], role)
            write(cache_path, cache)
        return cache[key]

    def record(q, k, role, suffix=""):
        variant = "baseline" if k is None else f"k{k}"
        key = f"{q['id']}/{variant}{suffix}"
        if key in done:
            return
        result = indexed.answer(q["question"], k=k, role=role,
                                retrieval=retrieval(q, role) if k is not None else None)
        row = {"id": key, "question_id": q["id"], "variant": variant, "kind": q["kind"],
               "gold": q["relevant"], "facts": q["facts"], "series": "access" if suffix else "main", **result}
        with journal.open("a", encoding="utf-8") as file:
            file.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")
        done[key] = row
        print(f"{len(done):2} {key} {result['timing']['total_s']:.2f} с", flush=True)

    variants = [None, *plan["top_k"]]
    for i, question in enumerate(questions):
        shift = i % len(variants)
        for k in variants[shift:] + variants[:shift]:
            record(question, k, plan["role"])
    access = plan["access_check"]
    record(by_id[access["question_id"]], access["k"], access["role"], "/student")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser_options(parser)
    parser.add_argument("--out", type=Path, default=ROOT / "results" / "new-run")
    run(parser.parse_args())
