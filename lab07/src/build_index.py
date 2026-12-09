"""Подготовить корпус, собрать эмбеддинги и сохранить индекс."""

import argparse
from datetime import datetime, timedelta, timezone
from math import ceil
from pathlib import Path
from time import perf_counter

import numpy as np

from common import DATA, ROOT, Embedder, environment_url, fingerprint, plan_settings, read, read_lines, write


def source_spans(source):
    texts, position, spans = [], 0, []
    for section in source["sections"]:
        text, phrase = section["text"], section["evidence"]
        offset = text.index(phrase)
        if not phrase or text.count(phrase) != 1:
            raise ValueError(f"Неоднозначная опорная фраза {section['id']}.")
        spans.append((section["id"], position + offset, position + offset + len(phrase)))
        position += len(text) + 2
        texts.append(text)
    return "\n\n".join(texts), spans


def split_documents(sources, size, overlap, threshold):
    if not 0 <= overlap < size or not 0 < threshold <= 1:
        raise ValueError("Некорректные параметры разбиения.")
    rows = []
    for source in sources:
        text, spans = source_spans(source)
        for i, start in enumerate(range(0, len(text), size - overlap), 1):
            end = min(start + size, len(text))
            anchors = [key for key, left, right in spans
                       if max(0, min(end, right) - max(start, left)) >= ceil(threshold * (right - left))]
            rows.append({"id": f"{source['id']}-{i:02}", "source": source["id"], "title": source["title"],
                         "topic": source["topic"], "roles": source["roles"],
                         "start": start, "end": end, "anchors": anchors, "text": text[start:end]})
            if end == len(text):
                break
    return rows


def inputs():
    plan = read(DATA / "plan.json")
    long = read_lines(DATA / "long_sources.jsonl")
    documents = {"base": read_lines(DATA / "corpus.jsonl"),
                 **{name: split_documents(long, *scheme, plan["evidence_coverage"])
                    for name, scheme in plan["chunk_schemes"].items()}}
    short_queries = read_lines(DATA / "queries.jsonl")
    long_queries = read_lines(DATA / "chunk_queries.jsonl")
    queries = {"base": short_queries, **{name: long_queries for name in plan["chunk_schemes"]}}
    for scheme, rows in documents.items():
        ids = {row["id"] for row in rows}
        anchors = ids if scheme == "base" else {a for row in rows for a in row["anchors"]}
        qids = {q["id"] for q in queries[scheme]}
        if len(rows) != len(ids) or len(queries[scheme]) != len(qids):
            raise ValueError(f"В данных есть повторяющиеся идентификаторы для {scheme}.")
        if any(not q["relevant"] or not set(q["relevant"]) <= anchors for q in queries[scheme]):
            raise ValueError(f"Эталон ссылается на отсутствующую опорную фразу или документ в {scheme}.")
    return plan, documents, queries


def build(profile, client, out, *, base_only=False):
    plan, documents, queries = inputs()
    schemes = ("base",) if base_only else tuple(documents)
    out.mkdir(parents=True, exist_ok=True)
    if (out / "embedding_run.json").exists() or (out / "vectors.npz").exists():
        raise ValueError("Укажите новый каталог для нового измерения. Сохранённые векторы можно переоценить без запросов.")
    started = datetime.now(timezone(timedelta(hours=6))).isoformat(timespec="seconds")
    _, warmup = client.encode(["Проверка локального сервера эмбеддингов."], "query")
    arrays = {}
    logs = {}
    batch_size = plan["timings"]["index_batch_size"]
    query_repeats = plan["timings"]["query_repeats"]
    for scheme in schemes:
        rows = documents[scheme]
        start = perf_counter()
        vectors, batches = [], []
        for offset in range(0, len(rows), batch_size):
            batch = rows[offset:offset + batch_size]
            vect, call = client.encode([doc["text"] for doc in batch], "document")
            vectors.append(vect)
            batches.append({**call, "ids": [doc["id"] for doc in batch]})
        arrays[f"docs_{scheme}"] = np.vstack(vectors)
        build_ms = (perf_counter() - start) * 1000
        print(f"{profile}/{scheme} {arrays[f'docs_{scheme}'].shape}, {build_ms:.1f} ms", flush=True)
        logs[scheme] = {"build_ms": build_ms, "shape": list(arrays[f"docs_{scheme}"].shape), "batches": batches}
        vector_key = "base" if scheme == "base" else "chunks"
        if f"queries_{vector_key}" in arrays:
            continue
        q_rows = queries[scheme]
        q_vectors, q_timings = [], {}
        for query in q_rows:
            attempts = [client.encode([query["text"]], "query") for _ in range(query_repeats)]
            reference = attempts[0][0][0]
            q_vectors.append(reference)
            q_timings[query["id"]] = {
                "calls": [call for _, call in attempts],
                "max_abs_delta": float(max(np.max(np.abs(vec[0] - reference)) for vec, _ in attempts)),
            }
        arrays[f"queries_{vector_key}"] = np.stack(q_vectors)
        logs[f"queries_{vector_key}"] = q_timings
    for scheme in schemes:
        group = "base" if scheme == "base" else "chunks"
        if arrays[f"docs_{scheme}"].shape[1] != arrays[f"queries_{group}"].shape[1]:
            raise ValueError(f"Размерность запроса и корпуса не совпала для {scheme}.")
    np.savez_compressed(out / "vectors.npz", **arrays)
    write(out / "embedding_run.json",
          {"started_at": started, "profile": profile, "model": client.settings, "base_url": client.base_url,
           "fingerprint": fingerprint(), "warmup": warmup, "schemes": list(schemes), "logs": logs})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", choices=("nomic", "granite"), default="granite")
    parser.add_argument("--base-url", default=environment_url())
    parser.add_argument("--model", help="Фактический идентификатор API. Префиксы берутся из профиля.")
    parser.add_argument("--out", type=Path, default=ROOT / "results" / "new-index")
    parser.add_argument("--base-only", action="store_true", help="Собрать только индекс коротких документов.")
    args = parser.parse_args()
    build(args.profile, Embedder(args.base_url, plan_settings(args.profile, args.model)), args.out, base_only=args.base_only)


if __name__ == "__main__":
    main()
