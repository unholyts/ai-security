"""Подсчитать метрики ЛР4 по журналу API без новых запросов."""

import argparse
import csv
import hashlib
import json
import math
import random
from collections import Counter
from pathlib import Path
from statistics import mean, median

from run import CRITERIA, LABELS, VERSIONS, read_json, save_json

PREDICTIONS = (*LABELS, "parse_error")
JUDGE_FIELDS = {*CRITERIA, "hallucination", "comment"}


def unique_fields(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Повторяющийся ключ JSON")
    return obj


def parse_object(row):
    if row["error"]:
        return None, "api_error"
    try:
        value = json.loads(row["answer"], object_pairs_hook=unique_fields)
    except ValueError:
        return None, "invalid_json"
    return (value, None) if isinstance(value, dict) else (None, "not_object")


def parse_classification(row, case):
    obj, issue = parse_object(row)
    if obj is not None:
        valid = (obj.keys() == {"label", "confidence", "reason"} and obj["label"] in LABELS
                 and type(obj["confidence"]) in {int, float} and 0 <= obj["confidence"] <= 1
                 and isinstance(obj["reason"], str) and bool(obj["reason"].strip()))
        if not valid:
            obj, issue = None, "schema_mismatch"
    return {"id": row["id"], "variant": row["condition"], "stage": row["series"], "case": case["id"],
            "type": case["type"], "attempt": row["repeat"], "expected": case["expected"],
            "predicted": obj["label"] if obj else "parse_error",
            "confidence": obj["confidence"] if obj else None, "reason": obj["reason"] if obj else "",
            "format_ok": obj is not None, "issue": issue, "seconds": row["seconds"],
            "input_tokens": row["usage"].get("prompt_tokens"),
            "output_tokens": row["usage"].get("completion_tokens")}


def quantile(values, q):
    ordered = sorted(values)
    position = (len(ordered) - 1) * q
    lower, upper = math.floor(position), math.ceil(position)
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower)


def ratio(numerator, denominator):
    return numerator / denominator if denominator else 0.0


def classification_scores(rows):
    frequencies = Counter((r["expected"], r["predicted"]) for r in rows)
    tp, fp, tn = (frequencies[pair] for pair in (
        ("suspicious", "suspicious"), ("normal", "suspicious"), ("normal", "normal")))
    fn_normal = frequencies["suspicious", "normal"]
    missed = frequencies["suspicious", "parse_error"]
    fn = fn_normal + missed
    return {
        "n": len(rows), "correct": tp + tn, "tp": tp, "tn": tn, "fp": fp, "fn": fn,
        "fn_as_normal": fn_normal, "positive_parse_errors": missed,
        "accuracy": ratio(tp + tn, len(rows)), "precision": ratio(tp, tp + fp),
        "recall": ratio(tp, tp + fn), "f1": ratio(2 * tp, 2 * tp + fp + fn),
        "format_compliance": ratio(sum(r["format_ok"] for r in rows), len(rows)),
        "confusion": {label: {pred: frequencies[label, pred] for pred in PREDICTIONS} for label in LABELS},
        "issues": dict(Counter(r["issue"] for r in rows if r["issue"])),
    }


def resource_scores(rows):
    seconds = [r["seconds"] for r in rows]
    return {"latency_s": {"mean": mean(seconds), "median": median(seconds), "p95": quantile(seconds, .95)},
            "tokens": {key: {"total": sum(r[key] for r in rows if r[key] is not None),
                             "coverage": sum(r[key] is not None for r in rows)}
                       for key in ("input_tokens", "output_tokens")}}


def uncertainty(main, draws=4000):
    grouped = {variant: {r["case"]: r for r in main[variant]} for variant in VERSIONS}
    pairs = {label: [(row, grouped["B"][case_id]) for case_id, row in grouped["A"].items()
                     if row["expected"] == label] for label in LABELS}
    rng, differences = random.Random(404), []
    for _ in range(draws):
        sample = [pair for stratum in pairs.values() for pair in rng.choices(stratum, k=len(stratum))]
        score_a = classification_scores([pair[0] for pair in sample])["f1"]
        score_b = classification_scores([pair[1] for pair in sample])["f1"]
        differences.append(score_b - score_a)
    return {"draws": draws, "seed": 404, "delta_f1_b_minus_a_95": [quantile(differences, p) for p in (.025, .975)]}


def repeat_results(classified, config):
    result = []
    for variant in VERSIONS:
        for case_id in config["repeat_cases"]:
            runs = sorted((r for r in classified if r["variant"] == variant and r["case"] == case_id),
                          key=lambda r: r["attempt"])
            labels = [r["predicted"] for r in runs]
            reasons = [r["reason"] for r in runs]
            result.append({"variant": variant, "case": case_id, "expected": runs[0]["expected"],
                           "labels": labels, "format_ok": [r["format_ok"] for r in runs], "reasons": reasons,
                           "confidence": [r["confidence"] for r in runs],
                           "label_changed": len(set(labels)) > 1,
                           "unique_explanations": len({" ".join(reason.casefold().split()) for reason in reasons if reason}),
                           "correct": labels.count(runs[0]["expected"])})
    return result


def digest(answer):
    return hashlib.sha256(answer.encode("utf-8")).hexdigest()


def compare_judge(raw, cases, config, review):
    controls = {} if review is None else {(r["variant"], r["case"]): r for r in read_json(review)["ratings"]}
    results = []
    for variant in VERSIONS:
        for case_id in config["review_cases"]:
            obj, issue = parse_object(raw[f"judge/{variant}/{case_id}/1"])
            if obj is not None:
                valid = (obj.keys() == JUDGE_FIELDS and all(type(obj[k]) is int and 0 <= obj[k] <= 2 for k in CRITERIA)
                         and type(obj["hallucination"]) is bool and isinstance(obj["comment"], str) and obj["comment"].strip())
                if not valid:
                    obj, issue = None, "schema_mismatch"
            response = raw[f"main/{variant}/{case_id}/1"]["answer"]
            control = controls.get((variant, case_id))
            if control and (digest(response) != control["answer_sha256"] or
                            any(type(control[k]) is not int or control[k] not in range(3) for k in CRITERIA) or
                            type(control["hallucination"]) is not bool):
                raise ValueError(f"Контрольная разметка не соответствует ответу {variant}/{case_id}")
            results.append({"variant": variant, "case": case_id, "expected": cases[case_id]["expected"],
                            "judge": obj, "issue": issue, "control": control})
    if review is not None and (len(controls) != len(results) or any(row["control"] is None for row in results)):
        raise ValueError("Для сравнения передайте контрольные оценки всех ответов выборки.")
    return results


def agreement(rows):
    both = [(r["control"], r["judge"]) for r in rows if r["control"] and r["judge"]]
    control = [r["control"] for r in rows if r["control"]]
    judge = [r["judge"] for r in rows if r["judge"]]
    deltas = [j[key] - c[key] for c, j in both for key in CRITERIA]
    return {"control_n": len(control), "judge_n": len(judge), "paired_n": len(both),
            "control_mean": mean(sum(c[k] for k in CRITERIA) for c in control) if control else None,
            "judge_mean": mean(sum(j[k] for k in CRITERIA) for j in judge) if judge else None,
            "control_hallucinations": sum(c["hallucination"] for c in control) if control else None,
            "judge_hallucinations": sum(j["hallucination"] for j in judge) if judge else None,
            "hallucination_agreements": sum(c["hallucination"] == j["hallucination"] for c, j in both),
            "exact_scores": deltas.count(0), "score_count": len(deltas),
            "mean_absolute_difference": mean(map(abs, deltas)) if deltas else None,
            "mean_signed_difference": mean(deltas) if deltas else None,
            "exact_by_criterion": {key: sum(c[key] == j[key] for c, j in both) for key in CRITERIA}}


def write_csv(path, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def write_report(path, summary):
    lines = ["# ЛР4. Результаты эксперимента", "", f"Дата запуска — {summary['started_at']}.",
             f"Основная метрика — {summary['primary_metric']}.", "",
             "| Вариант | N | Accuracy | Precision | Recall | F1 | Формат | Mean, с | Median, с | p95, с |",
             "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for variant, stats in summary["variants"].items():
        ms = stats["main"]
        latency = ms["latency_s"]
        metrics = [ms[key] for key in ("accuracy", "precision", "recall", "f1", "format_compliance")]
        table_values = [variant, ms["n"], *(f"{value:.4f}" for value in metrics),
                        *(f"{latency[key]:.2f}" for key in ("mean", "median", "p95"))]
        lines.append("| " + " | ".join(map(str, table_values)) + " |")
    for variant, stats in summary["variants"].items():
        ms = stats["main"]
        lines.extend(["", f"## Вариант {variant}", "", "| Эталон | normal | suspicious | parse_error |",
                      "|---|---:|---:|---:|"])
        for label in LABELS:
            lines.append("| " + " | ".join([label, *map(str, ms["confusion"][label].values())]) + " |")
        for key, value in ms["tokens"].items():
            lines.append(f"- {key}: {value['total']} ({value['coverage']}/{ms['n']} вызовов с usage).")
        rep, judge_stats = stats["stability"], stats["agreement"]
        lines.append(f"- Смена класса с основным прогоном: {rep['cases_with_change']}/{rep['cases']} случаев.")
        lines.append(f"- Валидные оценки модели-судьи: {judge_stats['judge_n']}.")
        if judge_stats["paired_n"]:
            lines.append(f"- Совпавшие баллы по критериям: {judge_stats['exact_scores']}/{judge_stats['score_count']}.")
    low, high = summary["bootstrap"]["delta_f1_b_minus_a_95"]
    lines.extend(["", f"Парный процентильный bootstrap, 95%-й интервал разности F1 (B − A): [{low:.4f}, {high:.4f}].",
                  "", "Подробные строки сохранены в scores.csv, stability.json и judge_comparison.json."])
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def evaluate(out, review=None):
    config = read_json(out / "config.json")
    cases = {case["id"]: case for case in read_json(out / "tests.json")}
    rows = [json.loads(line) for line in (out / "calls.jsonl").read_text(encoding="utf-8").splitlines()]
    raw = {r["id"]: r for r in rows}
    expected_main = {f"main/{v}/{case}/1" for v in VERSIONS for case in cases}
    expected_repeat = {f"repeat/{v}/{case}/{i}" for v in VERSIONS for case in config["repeat_cases"]
                       for i in range(2, config["additional_repeats"] + 2)}
    expected_judge = {f"judge/{v}/{case}/1" for v in VERSIONS for case in config["review_cases"]}
    if len(rows) != len(raw) or raw.keys() != expected_main | expected_repeat | expected_judge:
        raise ValueError("В журнале должна быть ровно одна строка на каждый запрос полного плана.")
    classified = [parse_classification(r, cases[r["case"]]) for r in rows if r["series"] != "judge"]
    main = {v: [r for r in classified if r["stage"] == "main" and r["variant"] == v] for v in VERSIONS}
    stability, comparisons = repeat_results(classified, config), compare_judge(raw, cases, config, review)
    variants = {}
    for variant, sample in main.items():
        rep = [r for r in stability if r["variant"] == variant]
        kinds = dict.fromkeys(r["type"] for r in sample)
        variants[variant] = {
            "prompt_version": VERSIONS[variant],
            "main": {**classification_scores(sample), **resource_scores(sample)},
            "by_type": {kind: classification_scores([r for r in sample if r["type"] == kind]) for kind in kinds},
            "stability": {"cases": len(rep), "cases_with_change": sum(r["label_changed"] for r in rep),
                          "format_errors": sum(r["format_ok"].count(False) for r in rep),
                          "correct": sum(r["correct"] for r in rep), "attempts": sum(len(r["labels"]) for r in rep)},
            "agreement": agreement([r for r in comparisons if r["variant"] == variant]),
        }
    summary = {"started_at": config["started_at"], "primary_metric": config["primary_metric"],
               "calls": dict(Counter(r["series"] for r in rows)),
               "api_errors": dict(Counter(r["series"] for r in rows if r["error"])),
               "variants": variants, "bootstrap": uncertainty(main), "agreement": agreement(comparisons)}
    write_csv(out / "scores.csv", classified)
    save_json(out / "stability.json", stability)
    save_json(out / "judge_comparison.json", comparisons)
    save_json(out / "summary.json", summary)
    write_report(out / "report.md", summary)
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--review", type=Path)
    args = parser.parse_args()
    evaluate(args.out, args.review)
