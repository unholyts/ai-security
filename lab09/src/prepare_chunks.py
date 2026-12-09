"""Подготовить общий корпус и переиндексировать схемы разбиения ЛР9."""

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path
from time import perf_counter

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent
sys.path.insert(0, str(REPO / "lab07" / "src"))
from common import Embedder, environment_url, plan_settings, read, read_lines, write

DEFAULT_OUT = ROOT / "results" / "new-run"
TOPICS = dict(zip(("Печать", "Состояния", "Материалы", "Модель", "Заказы", "Контроль", "Данные", "Обслуживание"),
                  ("PRINT", "STATE", "MAT", "MODEL", "ORDER", "QC", "DATA", "MAINT"), strict=True))


def stamp():
    return datetime.now(timezone(timedelta(hours=6))).isoformat(timespec="seconds")


def signature(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":")).encode("utf-8")).hexdigest()


def inputs():
    plan = read(ROOT / "configs" / "experiments.json")
    old_questions = read_lines(REPO / "lab08" / "data" / "questions.jsonl")
    atoms = read_lines(REPO / "lab07" / "data" / "corpus.jsonl")
    documents, parent = {}, {}
    for topic, doc_id in TOPICS.items():
        sections = [row for row in atoms if row["topic"] == topic]
        text, spans = "", []
        for row in sections:
            if text:
                text += "\n\n"
            start = len(text)
            text += " ".join(row["text"].split())
            spans.append({"id": row["id"], "start": start, "end": len(text), "roles": row["roles"]})
            parent[row["id"]] = doc_id
        if not spans:
            raise ValueError(f"Нет разделов для {doc_id}.")
        documents[doc_id] = {"doc_id": doc_id, "title": topic, "text": text, "spans": spans}
    if len(parent) != len(atoms):
        raise ValueError("Исходные фрагменты должны иметь уникальные ID и известные темы.")
    questions = []
    for row in old_questions + read_lines(ROOT / "data" / "extra_questions.jsonl"):
        questions.append({**row, "gold_doc_ids": sorted({parent[id_] for id_ in row["relevant"]})})
    if len({q["id"] for q in questions}) != len(questions):
        raise ValueError("Повторяющийся вопрос.")
    return plan, documents, questions


def split(documents, size, overlap):
    if not 0 <= overlap < size:
        raise ValueError("Требуется 0 ≤ overlap < size.")
    chunks = []
    for doc in documents.values():
        text = doc["text"]
        start, serial = 0, 0
        while start < len(text):
            end = min(start + size, len(text))
            if end < len(text) and not text[end].isspace():
                boundary = max(text.rfind(" ", start + size // 2, end),
                               text.rfind("\n", start + size // 2, end))
                if boundary > start:
                    end = boundary
            spans = [s for s in doc["spans"] if s["start"] < end and start < s["end"]]
            role_set = set.intersection(*(set(span["roles"]) for span in spans))
            serial += 1
            chunks.append({"id": f"{doc['doc_id']}:{serial:02}", "doc_id": doc["doc_id"],
                           "title": doc["title"], "source": f"УЦП/{doc['doc_id']}",
                           "start": start, "end": end, "source_ids": [s["id"] for s in spans],
                           "roles": sorted(role_set), "text": text[start:end]})
            if end == len(text):
                break
            # Move the next start forward to the next word. Overlap is an upper bound.
            next_start = max(start + 1, end - overlap)
            while next_start < end and next_start > 0 and not text[next_start - 1].isspace():
                next_start += 1
            while next_start < len(text) and text[next_start].isspace():
                next_start += 1
            start = next_start
    return chunks


def schema_key(size, overlap):
    return f"s{size}_o{overlap}"


def prepare(out, base_url):
    plan, documents, questions = inputs()
    out.mkdir(parents=True, exist_ok=True)
    if (out / "index.json").exists():
        raise ValueError("Для новой индексации укажите пустой каталог.")
    model = Embedder(base_url, plan_settings(plan["embedding_profile"]))
    _, warmup = model.encode(["Проверка локальных эмбеддингов мастерской."], "query")
    matrices, chunks, stats = {}, {}, {}
    for size, overlap in sorted({(x["size"], x["overlap"]) for x in plan["configs"]}):
        key = schema_key(size, overlap)
        rows = split(documents, size, overlap)
        start = perf_counter()
        vectors, batches = [], []
        for offset in range(0, len(rows), 8):
            batch = rows[offset:offset + 8]
            vec, call = model.encode([r["text"] for r in batch], "document")
            vectors.append(vec)
            batches.append({**call, "ids": [r["id"] for r in batch]})
        matrices[key] = np.vstack(vectors)
        chunks[key] = rows
        stats[key] = {"shape": list(matrices[key].shape), "matrix_bytes": matrices[key].nbytes,
                      "build_ms": (perf_counter() - start) * 1000, "batches": batches}
        print(f"{key}: {len(rows)} фрагментов, {stats[key]['build_ms']:.1f} мс", flush=True)
    q_arr, q_calls = [], {}
    for question in questions:
        v, meta = model.encode([question["question"]], "query")
        q_arr.append(v[0])
        q_calls[question["id"]] = meta
    matrices["queries"] = np.stack(q_arr)
    if any(v.shape[1] != matrices["queries"].shape[1] for v in matrices.values()):
        raise ValueError("Размерности документов и запросов не совпадают.")
    np.savez_compressed(out / "vectors.npz", **matrices)
    write(out / "index.json", {"started_at": stamp(), "base_url": model.base_url, "model": model.settings,
                               "signature": signature([plan, documents, questions]),
                               "warmup": warmup, "chunks": chunks, "stats": stats, "query_calls": q_calls,
                               "question_ids": [q["id"] for q in questions]})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--base-url", default=environment_url())
    args = parser.parse_args()
    prepare(args.out, args.base_url)
