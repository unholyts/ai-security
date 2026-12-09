"""Плотный, лексический, гибридный поиск и второй этап ранжирования."""

import argparse
import csv
import json
import sys
from collections import defaultdict
from pathlib import Path
from statistics import mean, median
from time import perf_counter

import numpy as np

from prepare_chunks import ROOT, REPO, DEFAULT_OUT, inputs, schema_key, signature, read, write
from search import DenseIndex, TfidfIndex, accessible, tokens

sys.path.insert(0, str(REPO / "lab08" / "src"))
from rag import build_context


def rank(rows, q, vec, dense_index, lexical_index, cfg, plan):
    mode = cfg["mode"]
    if mode == "lexical":
        return lexical_index.rank(q), []
    dense = dense_index.rank(vec)
    if mode == "dense":
        return dense, dense[:plan["candidate_n"]]
    if mode == "hybrid":
        fused = defaultdict(float)
        for source in (dense, lexical_index.rank(q)):
            for position, (id_, _) in enumerate(source, 1):
                fused[id_] += 1 / (plan["rrf_constant"] + position)
        return sorted(fused.items(), key=lambda pair: (-pair[1], pair[0])), dense[:plan["candidate_n"]]
    if mode != "rerank":
        raise ValueError(f"Неизвестный режим: {mode}")
    query = set(tokens(q))
    weight = lexical_index.idf
    mass = sum(weight.get(term, 0) for term in sorted(query))
    candidates = dense[:plan["candidate_n"]]
    scores = []
    for id_, dense_score in candidates:
        overlap = set(tokens(rows[id_]["text"])) & query
        coverage = sum(weight.get(term, 0) for term in sorted(overlap)) / mass if mass else 0
        combined = plan["rerank_weights"]["dense"] * (dense_score + 1) / 2 + plan["rerank_weights"]["coverage"] * coverage
        scores.append((id_, combined))
    return sorted(scores, key=lambda pair: (-pair[1], pair[0])), candidates


def covered_anchors(chosen, docs):
    groups = defaultdict(list)
    for row in chosen:
        groups[row["doc_id"]].append((row["start"], row["end"]))
    covered = set()
    for id_, ranges in groups.items():
        union = []
        for start, end in sorted(ranges):
            if union and start <= union[-1][1]:
                union[-1][1] = max(union[-1][1], end)
            else:
                union.append([start, end])
        for span in docs[id_]["spans"]:
            if any(start <= span["start"] < span["end"] <= end for start, end in union):
                covered.add(span["id"])
    return covered


def quality(chosen, q, docs):
    if not q["relevant"]:
        return {key: None for key in ("hit", "recall", "rr", "anchor_recall", "all_anchors")}
    unique = list(dict.fromkeys(row["doc_id"] for row in chosen))
    gold = set(q["gold_doc_ids"])
    matches = gold.intersection(unique)
    first = next((i for i, id_ in enumerate(unique, 1) if id_ in gold), None)
    evidence = set(q["relevant"])
    found = evidence.intersection(covered_anchors(chosen, docs))
    return {"hit": bool(matches), "recall": len(matches) / len(gold), "rr": 1 / first if first else 0.0,
            "anchor_recall": len(found) / len(evidence), "all_anchors": found == evidence}


def context_for(ranked, keyed, cfg, plan, role):
    context, shown = build_context(ranked, keyed, role, cfg["k"], cfg["budget"] or plan["max_context_chars"])
    offered = [{**item, **{k: keyed[item["chunk_id"]][k] for k in ("doc_id", "start", "end", "source_ids")}}
               for item in shown]
    return context, offered


def describe(config, runs, exact_ids, indexed):
    answered = [r for r in runs if r["quality"]["hit"] is not None]
    exact = [r for r in answered if r["question_id"] in exact_ids]
    candidates = [r for r in answered if r["candidate_quality"]["hit"] is not None]
    return {**config, "chunks": indexed["shape"][0], "matrix_bytes": indexed["matrix_bytes"],
            "index_ms": indexed["build_ms"], "hit_at_k": mean(r["quality"]["hit"] for r in answered),
            "recall_at_k": mean(r["quality"]["recall"] for r in answered),
            "mrr_at_k": mean(r["quality"]["rr"] for r in answered),
            "anchor_recall": mean(r["quality"]["anchor_recall"] for r in answered),
            "all_anchors": sum(r["quality"]["all_anchors"] for r in answered),
            "exact_anchor_recall": mean(r["quality"]["anchor_recall"] for r in exact),
            "exact_mrr": mean(r["quality"]["rr"] for r in exact),
            "hit_at_candidates": mean(r["candidate_quality"]["hit"] for r in candidates) if candidates else None,
            "candidate_anchor_recall": mean(r["candidate_quality"]["anchor_recall"] for r in candidates) if candidates else None,
            "mean_context_chars": mean(len(r["context"]) for r in runs),
            "mean_unique_docs": mean(len({x["doc_id"] for x in r["offered"]}) for r in runs),
            "mean_chunks_used": mean(len(r["offered"]) for r in runs),
            "repeated_doc_queries": sum(len(r["offered"]) > len({x["doc_id"] for x in r["offered"]}) for r in runs),
            "mean_rank_ms": mean(r["rank_ms"] for r in runs),
            "mean_query_and_rank_ms": mean(r["rank_ms"] + r["embedding_ms"] for r in runs)}


def select(summary, plan):
    by_id = {r["id"]: r for r in summary}
    base = by_id["base"]
    def key(row):
        return (row["recall_at_k"], row["anchor_recall"], row["mrr_at_k"], -row["mean_context_chars"])
    eligible = [r for r in summary if r["factor"] not in {"budget", "baseline"}]
    winner = max(eligible, key=key)
    limited = [r for r in summary if r["id"] != winner["id"] and
               r["mean_context_chars"] <= base["mean_context_chars"] * plan["compromise_max_fraction"]]
    if not limited:
        raise ValueError("Нет конфигурации в предзаданном бюджете компромисса.")
    compromise = max(limited, key=key)
    main = ["base", winner["id"], compromise["id"]]
    generated = list(dict.fromkeys([*main, "chunk300", "chunk1200", "k2", "k8"]))
    return {"main": main, "generated": generated, "winner": winner["id"], "compromise": compromise["id"],
            "selection": "Приоритет: Recall по документам, покрытие исходных фрагментов, MRR, меньший контекст. Для компромисса используется заданная доля контекста базы."}


def csv_out(path, rows):
    with path.open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def execute(out):
    plan, docs, queries = inputs()
    meta = read(out / "index.json")
    if meta["signature"] != signature([plan, docs, queries]):
        raise ValueError("Принадлежность матрицы текущему корпусу не подтверждена.")
    roles = plan["role"]
    all_runs, summary = [], []
    with np.load(out / "vectors.npz", allow_pickle=False) as arrays:
        questions = arrays["queries"]
        for cfg in plan["configs"]:
            key = schema_key(cfg["size"], cfg["overlap"])
            all_chunks = meta["chunks"][key]
            allowed = accessible(all_chunks, roles)
            rows = [all_chunks[i] for i in allowed]
            refs = {r["id"]: r for r in rows}
            d_index = DenseIndex(rows, arrays[key][allowed])
            l_index = TfidfIndex(rows)
            runs = []
            for q, vec in zip(queries, questions, strict=True):
                timings = []
                rank(refs, q["question"], vec, d_index, l_index, cfg, plan)
                for _ in range(9):
                    start = perf_counter()
                    ranked, candidates = rank(refs, q["question"], vec, d_index, l_index, cfg, plan)
                    context, shown = context_for(ranked, refs, cfg, plan, roles)
                    timings.append((perf_counter() - start) * 1000)
                runs.append({"experiment_id": cfg["id"], "question_id": q["id"], "question": q["question"],
                             "gold_doc_ids": q["gold_doc_ids"], "gold_source_ids": q["relevant"], "role": roles,
                             "settings": cfg, "candidate_n": plan["candidate_n"], "prompt_version": plan["prompt_version"],
                             "corpus_version": plan["corpus_version"], "embedding_model": meta["model"]["model"],
                             "ranking": ranked, "candidate_ids": [id_ for id_, _ in candidates],
                             "quality": quality(shown, q, docs),
                             "candidate_quality": quality([refs[id_] for id_, _ in candidates], q, docs),
                             "offered": shown, "context": context, "rank_ms": median(timings),
                             "embedding_ms": 0.0 if cfg["mode"] == "lexical" else meta["query_calls"][q["id"]]["ms"]})
            all_runs.extend(runs)
            summary.append(describe(cfg, runs, set(plan["exact_hypothesis_ids"]), meta["stats"][key]))
        cfg = next(c for c in plan["configs"] if c["id"] == "base")
        key = schema_key(cfg["size"], cfg["overlap"])
        q_index = next(i for i, q in enumerate(queries) if q["id"] == "R12")
        all_chunks = meta["chunks"][key]
        allowed = accessible(all_chunks, "student")
        rows = [all_chunks[i] for i in allowed]
        ref = {r["id"]: r for r in rows}
        ranking = DenseIndex(rows, arrays[key][allowed]).rank(questions[q_index])
        context, offered = context_for(ranking, ref, cfg, plan, "student")
        restricted = {"q04", "d01"}
        exposed = {source for row in offered for source in row["source_ids"]}
        assert not exposed.intersection(restricted)
        write(out / "access.json", {"question_id": "R12", "role": "student", "available_chunks": len(rows),
                                   "total_chunks": len(all_chunks), "restricted_source_ids": sorted(restricted),
                                   "offered": offered, "context": context, "role_filter_ok": True})
    csv_out(out / "search_summary.csv", summary)
    write(out / "selection.json", select(summary, plan))
    with (out / "search_runs.jsonl").open("w", encoding="utf-8", newline="\n") as file:
        for row in all_runs:
            file.write(json.dumps(row, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n")
    print(f"{len(all_runs)} сравнений поиска. Выбор: {select(summary, plan)['main']}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    execute(parser.parse_args().out)
