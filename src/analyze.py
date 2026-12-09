"""Сводка задержек, внешний протокол оценок и проверки формата."""

import argparse
import csv
import json
import re
from pathlib import Path
from statistics import mean, median

from cases import CASES, STABILITY
from run import MODELS, save_json

CRITERIA = ("correctness", "completeness", "instruction", "utility")


def parse_json(text):
    try:
        return json.loads(text)
    except ValueError:
        return None


def automatic_check(case, text):
    if case == "T04":
        obj = parse_json(text)
        return (isinstance(obj, dict) and set(obj) == {"id", "issued_on", "days", "renewed"}
                and obj["id"] == "MD-247" and obj["issued_on"] == "2026-12-09"
                and type(obj["days"]) is int and obj["days"] == 5 and obj["renewed"] is False)
    if case == "T07":
        observed = [
            60 * int(hours) + int(minutes)
            for hours, minutes in re.findall(r"(?<!\d)([01]?\d|2[0-3]):([0-5]\d)(?!\d)", text)
        ]
        stream = iter(observed)
        return all(any(value == expected for value in stream)
                   for expected in [540, 560, 570, 605, 615, 640])
    if case == "T10":
        return text.splitlines() == ["ГОТОВО=7", "ОШИБКИ=2", "ИТОГО=9"]
    raise ValueError(f"Нет автоматической проверки для {case}")


def avg_or_none(numbers):
    return mean(numbers) if numbers else None


def stats(rows):
    accepted = [row for row in rows if row["error"] is None]
    elapsed = [row["seconds"] for row in accepted]
    return {
        "runs": len(rows),
        "successful_http": len(accepted),
        "errors": len(rows) - len(accepted),
        "empty": sum(not row["answer"].strip() for row in accepted),
        "truncated": sum(row["finish_reason"] == "length" for row in accepted),
        "mean_seconds": avg_or_none(elapsed),
        "median_seconds": median(elapsed) if elapsed else None,
        "min_seconds": min(elapsed) if elapsed else None,
        "max_seconds": max(elapsed) if elapsed else None,
        "mean_completion_tokens": avg_or_none([row["usage"]["completion_tokens"] for row in accepted
                                               if "completion_tokens" in row["usage"]]),
        "reasoning_visible": sum(bool(row["reasoning_chars"]) for row in accepted),
    }


def validated_scores(raw, expected):
    data = {}
    for model, entries in raw.items():
        for case, (values, comment) in entries.items():
            if not isinstance(comment, str) or not comment or len(values) != len(CRITERIA):
                raise ValueError(f"Неполная оценка {model}/{case}")
            if not all(type(value) is int and value in (0, 1, 2) for value in values):
                raise ValueError(f"Баллы вне шкалы {model}/{case}")
            data[model, case] = {**dict(zip(CRITERIA, values, strict=True)),
                                 "total": sum(values), "comment": comment}
    if set(data) != expected:
        raise ValueError("Оценки должны покрывать все пары модель / задание основной серии")
    return data


def analyze(data_file, rubric_file):
    rows = json.loads(data_file.read_text(encoding="utf-8"))
    graders = json.loads(rubric_file.read_text(encoding="utf-8"))
    base = [row for row in rows if row["series"] == "main"]
    expected = {(label, case["id"]) for label, _ in MODELS for case in CASES}
    found = {(row["model_label"], row["case"]) for row in base}
    if len(base) != len(expected) or found != expected:
        raise ValueError("Не найден полный основной блок из 30 вызовов")
    assessments = validated_scores(graders, expected)
    overview = []
    details = []
    stability = []
    for label, model in MODELS:
        runs = [row for row in base if row["model_label"] == label]
        evaluated = [assessments[label, row["case"]] for row in runs]
        warmups = [row for row in rows if row["model_label"] == label and row["series"] == "warmup"]
        overview.append({
            "model_label": label, "model": model, **stats(runs),
            "mean_quality": mean(row["total"] for row in evaluated),
            "criterion_means": {key: mean(row[key] for row in evaluated) for key in CRITERIA},
            "warmup_seconds": warmups[0]["seconds"] if warmups else None,
            "warmup_answer": warmups[0]["answer"] if warmups else None,
        })
        for row in runs:
            details.append({"model_label": label, "case": row["case"], "seconds": row["seconds"],
                            "finish_reason": row["finish_reason"], **assessments[label, row["case"]]})
        for case in sorted(STABILITY):
            repeats = [row for row in rows if row["model_label"] == label and row["case"] == case]
            stability.append({
                "model_label": label, "case": case, "attempts": len(repeats),
                "pass": sum(row["error"] is None and automatic_check(case, row["answer"]) for row in repeats),
                "distinct_texts": len({row["answer"].strip() for row in repeats if row["answer"].strip()}),
                "median_seconds": stats(repeats)["median_seconds"],
            })
    return {"overview": overview, "details": details, "stability": stability, "calls": len(rows)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("results/experiment/calls.json"))
    parser.add_argument("--rubric", type=Path, default=Path("results/rubric.json"))
    parser.add_argument("--out", type=Path, default=Path("results"))
    args = parser.parse_args()
    summary = analyze(args.data, args.rubric)
    args.out.mkdir(parents=True, exist_ok=True)
    save_json(args.out / "summary.json", summary)
    with (args.out / "scores.csv").open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(summary["details"][0]))
        writer.writeheader()
        writer.writerows(summary["details"])
    for model in summary["overview"]:
        elapsed = model["median_seconds"]
        latency_label = f"{elapsed:.2f} s" if elapsed is not None else "unavailable"
        print(f"{model['model_label']}: {model['mean_quality']:.2f}/8, "
              f"median {latency_label}, "
              f"{model['errors']} errors, {model['empty']} empty")


if __name__ == "__main__":
    main()
