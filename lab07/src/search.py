"""Точный косинусный и TF-IDF поиск по доступным фрагментам."""

import argparse
import json
import re
from collections import Counter
from math import log, sqrt
from pathlib import Path
from time import perf_counter

import numpy as np

from build_index import inputs
from common import ROOT, ROLES, Embedder, fingerprint, read

TOKEN = re.compile(r"[^\W_]+", re.UNICODE)


def tokens(text):
    return TOKEN.findall(text.casefold().replace("ё", "е"))


def accessible(rows, role):
    return [i for i, row in enumerate(rows) if role in row["roles"]]


def norm(weights):
    scale = sqrt(sum(weight * weight for weight in weights.values()))
    return {term: weight / scale for term, weight in weights.items()} if scale else {}


class TfidfIndex:
    def __init__(self, rows):
        self.rows = rows
        counts = [Counter(tokens(row["text"])) for row in rows]
        df = Counter(term for doc in counts for term in doc)
        self.idf = {term: 1 + log((1 + len(rows)) / (1 + frequency)) for term, frequency in df.items()}
        self.weights = [norm({term: count * self.idf[term] for term, count in doc.items()}) for doc in counts]

    def rank(self, query):
        q = norm({term: count * self.idf[term] for term, count in Counter(tokens(query)).items() if term in self.idf})
        scores = [sum(weight * doc.get(term, 0) for term, weight in q.items()) for doc in self.weights]
        return sorted(((self.rows[i]["id"], score) for i, score in enumerate(scores) if score > 0),
                      key=lambda pair: (-pair[1], pair[0]))


class DenseIndex:
    def __init__(self, rows, vectors):
        if len(rows) != len(vectors) or vectors.ndim != 2:
            raise ValueError("Матрица и метаданные содержат разное число записей.")
        self.rows = rows
        self.vectors = vectors

    def rank(self, query):
        scores = self.vectors @ query
        return sorted(((row["id"], float(score)) for row, score in zip(self.rows, scores, strict=True)),
                      key=lambda pair: (-pair[1], pair[0]))


def read_index(path):
    meta = read(path / "embedding_run.json")
    if meta["fingerprint"] != fingerprint():
        raise ValueError("Индекс построен на другой версии данных. Перестройте его.")
    with np.load(path / "vectors.npz", allow_pickle=False) as archive:
        matrices = {key: archive[key] for key in archive.files}
    return meta, matrices


def present(rows, ranked, role, k):
    output = []
    for id_, score in ranked[:k]:
        row = rows[id_]
        if role in row["roles"]:
            output.append({"id": id_, "score": score, "source": row["source"], "text": row["text"]})
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("query")
    parser.add_argument("--index", type=Path, default=ROOT / "results" / "recorded" / "granite")
    parser.add_argument("--scheme", choices=("base", "small", "large"), default="base")
    parser.add_argument("--method", choices=("dense", "tfidf"), default="dense")
    parser.add_argument("--role", choices=ROLES, default="student")
    parser.add_argument("--base-url", help="По умолчанию используется адрес, записанный при построении индекса.")
    parser.add_argument("--k", type=int, default=3)
    args = parser.parse_args()
    if args.k < 1 or not args.query.strip():
        parser.error("Нужны непустой запрос и k ≥ 1.")
    _, documents, _ = inputs()
    selected = documents[args.scheme]
    allowed = accessible(selected, args.role)
    scoped = [selected[i] for i in allowed]
    if not scoped:
        print(json.dumps({"results": []}, ensure_ascii=False))
        return
    elapsed_ms = 0.0
    if args.method == "dense":
        meta, matrices = read_index(args.index)
        index = DenseIndex(scoped, matrices[f"docs_{args.scheme}"][allowed])
        client = Embedder(args.base_url or meta["base_url"], meta["model"])
        vector, call = client.encode([args.query], "query")
        if vector.shape[1] != index.vectors.shape[1]:
            raise ValueError("Запрос и индекс имеют разные размерности.")
        elapsed_ms = call["ms"]
        query = vector[0]
    else:
        index = TfidfIndex(scoped)
        query = args.query
    start = perf_counter()
    ranked = index.rank(query)
    elapsed_ms += (perf_counter() - start) * 1000
    result = present({row["id"]: row for row in scoped}, ranked, args.role, args.k)
    print(json.dumps({"query_and_rank_ms": elapsed_ms, "results": result}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
