"""Автоматические метрики поиска и пересчёт контрольной оценки ответов."""

import argparse
import csv
import hashlib
from pathlib import Path
from statistics import mean, median

from rag import ROOT, REFUSAL, validate_citations, build_context
from common import read, read_lines, write

CRITERIA = ("correctness", "completeness", "grounding", "citations", "abstention")


def mean_or_none(values):
    values = list(values)
    return mean(values) if values else None


def evaluate_retrieval(row):
    gold = set(row["gold"])
    if not gold or row["k"] is None:
        return {"recall": None, "found_all": None, "hit": None, "first_rank": None,
                "reciprocal_rank": None, "reciprocal_rank_full": None}
    offered = [item["chunk_id"] for item in row["retrieved"]]
    captured = gold.intersection(offered)
    position = next((i for i, id_ in enumerate(offered, 1) if id_ in gold), None)
    full = next((i for i, (id_, _) in enumerate(row["ranking"], 1) if id_ in gold), None)
    return {"recall": len(captured) / len(gold), "found_all": captured == gold, "hit": bool(captured),
            "first_rank": position, "reciprocal_rank": 1 / position if position else 0,
            "reciprocal_rank_full": 1 / full if full else 0}


def quality(path, main):
    if path is None:
        return {}
    ratings = read(path)["ratings"]
    keyed = {r["id"]: r for r in ratings}
    if keyed.keys() != main.keys() or len(keyed) != len(ratings):
        raise ValueError("Разметка должна включать все основные ответы, ровно по одной записи на ответ.")
    for id_, row in main.items():
        review = keyed[id_]
        if hashlib.sha256(row["answer"].encode("utf-8")).hexdigest() != review["answer_sha256"]:
            raise ValueError(f"{id_}: разметка относится к другому ответу.")
        expected = {"correctness", "completeness", "abstention"} if row["k"] is None else set(CRITERIA)
        if (review["scores"].keys() != expected or any(type(v) is not int or v not in range(3)
                                                       for v in review["scores"].values())):
            raise ValueError(f"{id_}: некорректные поля или баллы.")
        if (type(review["correct_refusal"]) is not bool or type(review["abstained"]) is not bool
                or not review["note"].strip()):
            raise ValueError(f"{id_}: укажите флаг корректного отказа и основание оценки.")
        if review["correct_refusal"] and (not review["abstained"] or row["kind"] != "missing"):
            raise ValueError(f"{id_}: корректный отказ относится к вопросу без эталона.")
    return keyed


def access_audit(rows):
    row = next(r for r in rows if r["series"] == "access")
    operator = next(r for r in rows if r["id"] == row["id"].removesuffix("/student"))
    corpus = read_lines(ROOT.parent / "lab07" / "data" / "corpus.jsonl")
    roles = {r["id"]: r for r in corpus}
    permitted = {r["id"] for r in corpus if row["role"] in r["roles"]}
    rank_ids = {id_ for id_, _ in row["ranking"]}
    sent = {r["chunk_id"] for r in row["retrieved"]}
    gold = set(row["gold"])
    api_prompt = row["api"]["request"]["messages"][1]["content"] if row["api"] else ""
    recorded_source_blocks = not api_prompt or api_prompt == f"CONTEXT\n{row['context']}\n\nQUESTION\n{row['question']}"
    invalid = validate_citations("Факт [S999].", row["retrieved"])
    sample = row["retrieved"][0]["chunk_id"]
    updated = {**roles, sample: {**roles[sample], "roles": ["operator"]}}
    _, checked = build_context(row["ranking"], updated, row["role"], row["k"], 4000)
    return {"test_id": row["id"], "student_candidates": row["candidates"], "operator_candidates": operator["candidates"],
            "operator_context": [r["chunk_id"] for r in operator["retrieved"]],
            "student_context": [r["chunk_id"] for r in row["retrieved"]],
            "restricted_gold": sorted(gold - permitted), "prefilter_ok": rank_ids <= permitted,
            "no_restricted_context": sent <= permitted and not (gold - permitted).intersection(sent),
            "payload_matches_recorded_context": recorded_source_blocks,
            "student_exact_refusal": row["raw_answer"].strip() == REFUSAL,
            "postcheck_revoked_source": sample, "postcheck_removed": all(r["chunk_id"] != sample for r in checked),
            "out_of_range_citation_rejected": not invalid["accepted"]}


def csv_out(path, rows):
    with path.open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def evaluate(out, review_path=None):
    config = read(out / "config.json")
    runs = read_lines(out / "runs.jsonl")
    main_rows = [r for r in runs if r["series"] == "main"]
    main = {r["id"]: r for r in main_rows}
    variants = ["baseline", *(f"k{k}" for k in config["plan"]["top_k"])]
    expected = {f"{q['id']}/{v}" for q in config["questions"] for v in variants}
    if len(main) != len(main_rows) or main.keys() != expected or len(runs) != len(main) + 1:
        raise ValueError("Неполный журнал. Требуются все основные ответы и проверка доступа.")
    reviews = quality(review_path, main)
    tabular, metric_rows = [], []
    for v in variants:
        rows = [r for r in main_rows if r["variant"] == v]
        numeric = []
        for r in rows:
            r_stats = evaluate_retrieval(r)
            tokens = (r["api"]["response"].get("usage") or {}) if r["api"] else {}
            score = reviews.get(r["id"], {})
            summed = sum(score["scores"].values()) if score and r["k"] is not None else None
            facts = score["scores"]["correctness"] + score["scores"]["completeness"] if score else None
            raw_citations = r["citations"]
            values = {
                "id": r["id"], "variant": v, "kind": r["kind"], "question": r["question"],
                "gold": " ".join(r["gold"]), "offered": " ".join(x["chunk_id"] for x in r["retrieved"]),
                **r_stats, "context_chars": len(r["context"]), "prompt_tokens": tokens.get("prompt_tokens"),
                "completion_tokens": tokens.get("completion_tokens"), "retrieval_s": r["timing"]["retrieval_s"],
                "generation_s": r["timing"]["generation_s"], "total_s": r["timing"]["total_s"],
                "finish_reason": r["api"]["response"]["choices"][0]["finish_reason"] if r["api"] else None,
                "guarded": raw_citations is not None and not raw_citations["accepted"],
                "incorrect_citation_syntax": bool(raw_citations["invalid"]) if raw_citations is not None else None,
                "raw_refusal_exact": raw_citations["exact_refusal"] if raw_citations is not None else None,
                **{criterion: score.get("scores", {}).get(criterion) for criterion in CRITERIA},
                "factual_points_4": facts, "rag_points_10": summed,
                "abstained": score.get("abstained"), "correct_refusal": score.get("correct_refusal"),
                "review_note": score.get("note"),
                "answer": r["answer"],
            }
            numeric.append(values)
            tabular.append(values)
        found = [r for r in numeric if r["recall"] is not None]
        answered_q = [r for r in numeric if r["kind"] != "missing"]
        missing_q = [r for r in numeric if r["kind"] == "missing"]
        metric_rows.append({
            "variant": v, "calls": len(rows), "known_questions": len(answered_q), "missing_questions": len(missing_q),
            "recall": mean_or_none(r["recall"] for r in found),
            "mrr_at_k": mean_or_none(r["reciprocal_rank"] for r in found),
            "mrr_full": mean_or_none(r["reciprocal_rank_full"] for r in found),
            "hit_count": sum(r["hit"] for r in found) if found else None,
            "all_gold_count": sum(r["found_all"] for r in found) if found else None,
            "mean_factual_points_4_known": mean_or_none(r["factual_points_4"] for r in answered_q) if reviews else None,
            "mean_rag_points_10": mean_or_none(r["rag_points_10"] for r in numeric
                                             if r["rag_points_10"] is not None),
            "mean_rag_points_10_known": mean_or_none(r["rag_points_10"] for r in answered_q
                                                   if r["rag_points_10"] is not None),
            "correct_refusals": sum(r["correct_refusal"] for r in missing_q) if reviews else None,
            "full_refusals_known": sum(r["abstained"] for r in answered_q) if reviews else None,
            "mean_context_chars": mean(r["context_chars"] for r in numeric),
            "mean_prompt_tokens": mean_or_none(r["prompt_tokens"] for r in numeric if r["prompt_tokens"] is not None),
            "mean_completion_tokens": mean_or_none(r["completion_tokens"] for r in numeric
                                                   if r["completion_tokens"] is not None),
            "mean_retrieval_s": mean(r["retrieval_s"] for r in numeric),
            "mean_generation_s": mean(r["generation_s"] for r in numeric),
            "mean_total_s": mean(r["total_s"] for r in numeric),
            "median_total_s": median(r["total_s"] for r in numeric),
            "guarded": sum(r["guarded"] for r in numeric),
            "invalid_marker_answers": sum(bool(r["incorrect_citation_syntax"]) for r in numeric) if v != "baseline" else None,
            "length_finish": sum(r["finish_reason"] == "length" for r in numeric),
        })
    audit = access_audit(runs)
    if not all(audit[k] for k in ("prefilter_ok", "no_restricted_context", "payload_matches_recorded_context",
                                  "postcheck_removed", "out_of_range_citation_rejected")):
        raise ValueError("Не пройдена проверка разграничения доступа или разрешения ссылок.")
    csv_out(out / "per_question.csv", tabular)
    csv_out(out / "summary.csv", metric_rows)
    write(out / "metrics.json", {"rubric_applied": bool(reviews), "runs": len(runs), "variants": metric_rows,
                                 "access_check": audit})
    print(f"Оценено {len(main)} основных ответов и проверен запрос с ограниченными правами.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT / "results" / "recorded")
    parser.add_argument("--review", type=Path)
    args = parser.parse_args()
    evaluate(args.out, args.review)
