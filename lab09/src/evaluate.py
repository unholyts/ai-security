"""Пересчитать генеративные метрики и обобщить повторные прогоны."""

import argparse
import hashlib
from pathlib import Path
from statistics import mean

from prepare_chunks import ROOT, DEFAULT_OUT, inputs, read, read_lines, write
from run_answers import schedule
from run_search import csv_out


def mean_present(values):
    numbers = [x for x in values if x is not None]
    return mean(numbers) if numbers else None


def get_review(path, rows):
    if path is None:
        return {}
    ratings = read(path)["ratings"]
    keyed = {r["id"]: r for r in ratings}
    if len(keyed) != len(ratings) or keyed.keys() != rows.keys():
        raise ValueError("Разметка должна соответствовать каждому сохранённому ответу.")
    for id_, row in rows.items():
        review = keyed[id_]
        if review["answer_sha256"] != hashlib.sha256(row["answer"].encode("utf-8")).hexdigest():
            raise ValueError(f"{id_}: разметка относится к другому ответу.")
        if type(review["correctness"]) is not int or review["correctness"] not in (0, 1, 2):
            raise ValueError(f"{id_}: оценка корректности вне шкалы.")
        if any(type(review[key]) is not bool for key in ("grounded", "citations_valid", "correct_refusal")):
            raise ValueError(f"{id_}: флаги качества должны быть логическими.")
        if not review["note"].strip():
            raise ValueError(f"{id_}: отсутствует основание оценки.")
    return keyed


def aggregate(config, data):
    first = [r for r in data if r["repeat"] == 1 and r["experiment_id"] == config]
    known = [r for r in first if r["answerable"]]
    missing = [r for r in first if not r["answerable"]]
    return {
        "experiment_id": config, "known": len(known), "missing": len(missing),
        "correctness_0_2": mean_present(r["correctness"] for r in known),
        "fully_correct": sum(r["correctness"] == 2 for r in known) if known[0]["correctness"] is not None else None,
        "grounded_rate": mean_present(r["grounded"] for r in known),
        "citation_rate": mean_present(r["citations_valid"] for r in known),
        "correct_refusals": sum(r["correct_refusal"] for r in missing) if missing and missing[0]["correct_refusal"] is not None else None,
        "refusal_rate": mean_present(r["correct_refusal"] for r in missing),
        "context_chars_known": mean(r["context_chars"] for r in known),
        "prompt_tokens_known": mean_present(r["prompt_tokens"] for r in known),
        "completion_tokens_known": mean_present(r["completion_tokens"] for r in known),
        "generation_s_known": mean(r["generation_s"] for r in known),
        "total_s_known": mean(r["total_s"] for r in known),
        "guarded_first": sum(r["guarded"] for r in first),
        "length_first": sum(r["finish_reason"] == "length" for r in first),
    }


def stability(plan, selected, rows):
    lookup = {r["id"]: r for r in rows}
    scenarios = []
    for config in selected["main"]:
        for qid in plan["repeated_questions"]:
            group = [lookup[f"{config}/{qid}/{i}"] for i in range(1, plan["repeat_count"] + 2)]
            labels = [r["correctness"] for r in group]
            scenarios.append({"experiment_id": config, "question_id": qid,
                              "correctness": labels, "grounded": [r["grounded"] for r in group],
                              "citation_valid": [r["citations_valid"] for r in group],
                              "different_answers": len({r["answer"].strip() for r in group}),
                              "changed_score": len(set(labels)) > 1})
    return scenarios


def evaluate(out, review_path):
    plan, _, questions = inputs()
    by_id = {q["id"]: q for q in questions}
    selection = read(out / "selection.json")
    raw = read_lines(out / "answer_runs.jsonl")
    search = {(r["experiment_id"], r["question_id"]): r for r in read_lines(out / "search_runs.jsonl")}
    rows = {r["id"]: r for r in raw}
    expected = {f"{cfg}/{qid}/{i}" for cfg, qid, i in schedule(plan, questions, selection)}
    if rows.keys() != expected or len(rows) != len(raw):
        raise ValueError("Журнал ответов не соответствует зафиксированному расписанию.")
    reviews = get_review(review_path, rows)
    grades = []
    for row in raw:
        q = by_id[row["question_id"]]
        traced = search[row["experiment_id"], q["id"]]
        result = row["api"]
        if result is not None:
            text = f"CONTEXT\n{traced['context']}\n\nQUESTION\n{q['question']}"
            if text != result["request"]["messages"][1]["content"]:
                raise ValueError(f"{row['id']}: фактический запрос не совпадает с сохранённым поиском.")
        usage = (result["response"].get("usage") or {}) if result else {}
        generation = result["seconds"] if result else 0.0
        review = reviews.get(row["id"], {})
        if review.get("correct_refusal") and q["relevant"]:
            raise ValueError(f"{row['id']}: корректный отказ относится к неответимому вопросу.")
        grades.append({
            "id": row["id"], "experiment_id": row["experiment_id"], "question_id": q["id"],
            "repeat": row["repeat"], "answerable": bool(q["relevant"]), "question": q["question"],
            "gold_doc_ids": " ".join(q["gold_doc_ids"]), "found": " ".join(x["chunk_id"] for x in traced["offered"]),
            "anchor_recall": traced["quality"]["anchor_recall"], "doc_recall": traced["quality"]["recall"],
            **{k: review.get(k) for k in ("correctness", "grounded", "citations_valid", "correct_refusal", "note")},
            "guarded": not row["citations"]["accepted"], "invalid_markers": " ".join(row["citations"]["invalid"]),
            "context_chars": row["context_chars"], "prompt_tokens": usage.get("prompt_tokens"),
            "completion_tokens": usage.get("completion_tokens"), "generation_s": generation,
            "total_s": generation + (row["rank_ms"] + row["embedding_ms"]) / 1000,
            "finish_reason": result["response"]["choices"][0]["finish_reason"] if result else None,
            "answer": row["answer"],
        })
    summary = [aggregate(cfg, grades) for cfg in selection["generated"]]
    csv_out(out / "answer_review.csv", grades)
    csv_out(out / "answer_summary.csv", summary)
    write(out / "stability.json", stability(plan, selection, grades))
    print(f"Оценено {len(grades)} ответов по {len(summary)} конфигурациям.", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--review", type=Path)
    args = parser.parse_args()
    evaluate(args.out, args.review)
