"""Оценить поиск по сохранённым эмбеддингам и сопоставить реализации индекса."""

import argparse
import csv
import platform
from pathlib import Path
from statistics import mean, median
from time import perf_counter

import numpy as np

from build_index import inputs
from common import ROOT, write
from search import DenseIndex, TfidfIndex, accessible, present, read_index


def latency(call, repeats):
    results = []
    for _ in range(repeats):
        begin = perf_counter()
        ranking = call()
        results.append((perf_counter() - begin) * 1000)
    return ranking, results


def measures(ranking, gold, query, keyed, k_values, scheme):
    first = next((pos for pos, (id_, _) in enumerate(ranking, 1) if id_ in gold), None)
    values = {}
    gold_anchors = set(query["relevant"])
    for k in k_values:
        selected = {id_ for id_, _ in ranking[:k]}
        hits = len(selected & gold)
        values[f"precision_at_{k}"] = hits / k
        values[f"recall_at_{k}"] = hits / len(gold)
        values[f"hit_at_{k}"] = int(hits > 0)
        found = selected if scheme == "base" else {a for id_ in selected for a in keyed[id_]["anchors"]}
        values[f"evidence_recall_at_{k}"] = len(found & gold_anchors) / len(gold_anchors)
        values[f"precision_ceiling_at_{k}"] = min(k, len(gold)) / k
    return first, {"reciprocal_rank": 1 / first if first else 0.0, **values}


def evaluate_one(scheme, rows, queries, plan, index, q_vectors=None, calls=None):
    keyed = {row["id"]: row for row in rows}
    out = []
    repeats = plan["timings"]["ranking_repeats"]
    k_values = plan["k_values"]
    for n, query in enumerate(queries):
        expected = set(query["relevant"])
        gold = expected if scheme == "base" else {r["id"] for r in rows if expected.intersection(r["anchors"])}
        if not gold or not gold <= keyed.keys():
            raise ValueError(f"{query['id']}: эталон содержит недоступный документ.")
        q = q_vectors[n] if q_vectors is not None else query["text"]
        index.rank(q)
        ranking, ranking_timings = latency(lambda: index.rank(q), repeats)
        embedding_timings = [call["ms"] for call in calls[query["id"]]["calls"]] if calls is not None else []
        total = [ms + median(ranking_timings) for ms in embedding_timings] if calls is not None else ranking_timings
        first, quality = measures(ranking, gold, query, keyed, k_values, scheme)
        output = {"query_id": query["id"], "query": query["text"], "kind": query.get("kind", "anchor"),
                  "gold": sorted(gold), "gold_evidence": query["relevant"], "first_relevant_rank": first,
                  "quality": quality, "ranking_ms": ranking_timings, "embedding_ms": embedding_timings,
                  "total_ms": total, "ranking": ranking}
        out.append(output)
    return out


def mean_quality(results):
    names = results[0]["quality"]
    return {key: mean(r["quality"][key] for r in results) for key in names}


def aggregate(results):
    total = [ms for r in results for ms in r["total_ms"]]
    ranks = [ms for r in results for ms in r["ranking_ms"]]
    enc = [ms for r in results for ms in r["embedding_ms"]]
    return {"queries": len(results), **mean_quality(results), "latency": {
        "total_samples": len(total), "mean_total_ms": mean(total), "median_total_ms": median(total),
        "p95_total_ms": float(np.quantile(total, .95)), "mean_rank_ms": mean(ranks),
        "mean_encode_ms": mean(enc) if enc else None,
    }, "by_kind": {kind: mean_quality([r for r in results if r["kind"] == kind])
                   for kind in sorted({r["kind"] for r in results})}}


def write_csv(path, rows):
    with path.open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def compare_faiss(doc_rows, vectors, queries, reference):
    import faiss

    faiss.omp_set_num_threads(1)
    vectors = np.ascontiguousarray(vectors, dtype=np.float32)
    queries = np.ascontiguousarray(queries, dtype=np.float32)
    start = perf_counter()
    native = faiss.IndexFlatIP(vectors.shape[1])
    native.add(vectors)
    build_ms = (perf_counter() - start) * 1000
    numpy_index = DenseIndex(doc_rows, vectors)
    reference_by_id = {row["id"]: n for n, row in enumerate(doc_rows)}
    details = []
    for n, row in enumerate(reference):
        q = queries[n:n + 1]
        native.search(q, 3)
        numpy_index.rank(q[0])
        pair, native_times = latency(lambda: native.search(q, 3), 100)
        _, numpy_times = latency(lambda: numpy_index.rank(q[0])[:3], 100)
        values, indexes = pair
        expected = [id_ for id_, _ in row["ranking"][:3]]
        predicted = [doc_rows[i]["id"] for i in indexes[0]]
        matched = sum(a == b for a, b in zip(expected, predicted, strict=True))
        score_delta = max(abs(float(value) - float(vectors[reference_by_id[id_]] @ q[0]))
                          for id_, value in zip(predicted, values[0], strict=True))
        details.append({"query_id": row["query_id"], "numpy_top3": expected, "faiss_top3": predicted,
                        "same_positions": matched, "max_abs_score_delta": score_delta,
                        "faiss_median_us": median(native_times) * 1000, "numpy_median_us": median(numpy_times) * 1000})
    return {"faiss_version": faiss.__version__, "backend": "IndexFlatIP", "vectors": len(vectors),
            "dimension": vectors.shape[1], "repeats_per_query": 100, "threads": 1, "build_ms": build_ms,
            "identical_top3": sum(r["same_positions"] == 3 for r in details), "queries": len(details),
            "max_abs_score_delta": max(r["max_abs_score_delta"] for r in details),
            "faiss_median_us": median(r["faiss_median_us"] for r in details),
            "numpy_median_us": median(r["numpy_median_us"] for r in details),
            "details": details}


def acl_check(rows, vectors, queries, q_vectors):
    q_position = next(i for i, query in enumerate(queries) if query["id"] == "q14")
    role = "student"
    allowed = accessible(rows, role)
    scoped = [rows[i] for i in allowed]
    ranking = DenseIndex(scoped, vectors[allowed]).rank(q_vectors[q_position])
    all_ids = {row["id"] for row in scoped}
    scoped_by_id = {row["id"]: row for row in scoped}
    initial = present(scoped_by_id, ranking, role, 3)
    revoked = initial[0]["id"]
    updated = {**scoped_by_id, revoked: {**scoped_by_id[revoked], "roles": ["operator"]}}
    after = present(updated, ranking, role, 3)
    prefilter_ok = all(id_ in all_ids for id_, _ in ranking)
    postfilter_ok = all(row["id"] != revoked for row in after)
    assert prefilter_ok and postfilter_ok
    return {"query_id": "q14", "role": role, "total_candidates": len(rows), "scored_candidates": len(scoped),
            "prefilter_ok": prefilter_ok, "returned_before": [row["id"] for row in initial], "revoked_id": revoked,
            "returned_after": [row["id"] for row in after], "postfilter_ok": postfilter_ok}


def evaluate(out, profiles, use_faiss):
    plan, documents, queries = inputs()
    metadata, arrays = {}, {}
    for profile in profiles:
        metadata[profile], arrays[profile] = read_index(out / profile)
    metrics, per_query, top_rows, raw = {}, [], [], {}
    role = plan["eval_role"]
    for scheme, rows in documents.items():
        indexes = accessible(rows, role)
        rows = [rows[i] for i in indexes]
        q_rows = queries[scheme]
        keyed = {row["id"]: row for row in rows}
        group = "base" if scheme == "base" else "chunks"
        results = {"tfidf": evaluate_one(scheme, rows, q_rows, plan, TfidfIndex(rows))}
        for profile in profiles:
            if scheme in metadata[profile]["schemes"]:
                corpus_vecs = arrays[profile][f"docs_{scheme}"][indexes]
                query_vecs = arrays[profile][f"queries_{group}"]
                calls = metadata[profile]["logs"][f"queries_{group}"]
                results[profile] = evaluate_one(scheme, rows, q_rows, plan, DenseIndex(rows, corpus_vecs), query_vecs, calls)
        metrics[scheme] = {method: aggregate(result) for method, result in results.items()}
        raw[scheme] = results
        for method, result in results.items():
            for record in result:
                context = {"scheme": scheme, "method": method, "query_id": record["query_id"]}
                per_query.append({**context, "kind": record["kind"], "query": record["query"],
                                  "gold": " ".join(record["gold"]), "gold_evidence": " ".join(record["gold_evidence"]),
                                  "first_relevant_rank": record["first_relevant_rank"],
                                  "top_3": " ".join(id_ for id_, _ in record["ranking"][:3]),
                                  **record["quality"], "mean_total_ms": mean(record["total_ms"])})
                for position, (id_, score) in enumerate(record["ranking"][:max(plan["k_values"])], 1):
                    doc = keyed[id_]
                    top_rows.append({**context, "position": position, "document_id": id_, "score": score,
                                     "relevant": id_ in record["gold"], "source": doc["source"], "title": doc["title"],
                                     "anchors": " ".join(doc.get("anchors", [])), "text": doc["text"].strip()})
    index_stats = {profile: {scheme: {
        **{key: metadata[profile]["logs"][scheme][key] for key in ("shape", "build_ms")},
        "matrix_bytes": arrays[profile][f"docs_{scheme}"].nbytes,
    } for scheme in metadata[profile]["schemes"]} for profile in profiles}
    profiles_used = {profile: {key: meta[key] for key in ("started_at", "model", "base_url", "schemes")}
                     for profile, meta in metadata.items()}
    run = {"python": platform.python_version(), "numpy": np.__version__, "role": role, "metrics": metrics,
           "indexes": index_stats, "model_profiles": profiles_used, "k_values": plan["k_values"]}
    write(out / "metrics.json", run)
    write(out / "rankings.json", raw)
    write_csv(out / "search_results.csv", top_rows)
    write_csv(out / "per_query.csv", per_query)
    profile = "granite" if "granite" in profiles else profiles[0]
    dense = arrays[profile]
    write(out / "acl_check.json", acl_check(documents["base"], dense["docs_base"], queries["base"], dense["queries_base"]))
    if use_faiss:
        write(out / "faiss.json", compare_faiss(documents["base"], dense["docs_base"],
                                              dense["queries_base"], raw["base"][profile]))
    print(f"Оценено {len(per_query)} пар запрос–метод. Сводка: {out / 'metrics.json'}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT / "results" / "recorded")
    parser.add_argument("--profiles", nargs="+", choices=("nomic", "granite"), default=["nomic", "granite"])
    parser.add_argument("--faiss", action="store_true")
    args = parser.parse_args()
    evaluate(args.out, args.profiles, args.faiss)


if __name__ == "__main__":
    main()
