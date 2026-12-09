"""Пересчитать рубрики, разнообразие, покрытие и пригодность структуры."""

import argparse
import csv
import json
import re
from pathlib import Path
from statistics import mean, median

from design import STAGES, build_plan, build_validation_plan
from experiment import ROOT, save_json

NAME = re.compile(r"[а-яё]+(?:[-‑][а-яё]+)*(?: [а-яё]+(?:[-‑][а-яё]+)*){0,2}", re.I)
LABEL = re.compile(r"^(?:" + "|".join(STAGES) + r")\b", re.I)
FAULT = re.compile(r"\b(?:типичная\s+)?ошибка\s*[:–—-]\s*(.+)", re.I)
LEADING_MARKUP = re.compile(r"^\s*(?:\d+[.)]\s+|[-•]\s+)?")
FENCE = re.compile(r"\A\s*\x60{3}(?:json)?\s*(.*?)\s*\x60{3}\s*\Z", re.I | re.S)


def compact(value):
    return " ".join(value.split())


def read_object(content):
    try:
        value = json.loads(content)
    except (TypeError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def diagnostic_object(content):
    match = FENCE.fullmatch(content)
    return read_object(match[1]) if match else None


def creative_check(answer):
    lines = [line.strip() for line in answer.splitlines() if line.strip()]
    names = []
    for line in lines:
        value = LEADING_MARKUP.sub("", line).strip('*"«»')
        normalized = compact(value)
        if NAME.fullmatch(normalized) and not re.match(r"^(вот|итог|варианты|названия)\b", normalized, re.I):
            names.append(normalized)
    unique = len({name.casefold() for name in names})
    return {
        "names": names, "name_count": len(names), "local_unique": unique,
        "correctness": 2 if len(lines) == len(names) == 5 else 1 if names else 0,
        "completeness": 2 if unique == 5 else 1 if unique else 0,
        "instruction": 2 if len(lines) == 5 and all(NAME.fullmatch(line) for line in lines)
        and unique == 5 else 1 if unique else 0,
        "strict": len(answer.splitlines()) == 5 and len(lines) == 5 and unique == 5
        and all(NAME.fullmatch(line) for line in answer.splitlines()),
    }


def length_check(answer, truncated=False):
    seen = []
    filled = []
    lines = answer.rstrip().splitlines()
    for index, line in enumerate(lines):
        line = LEADING_MARKUP.sub("", line).replace("**", "").strip()
        match = LABEL.search(line)
        if not match:
            continue
        stage = match.group().upper()
        if stage not in seen:
            seen.append(stage)
        detail = FAULT.search(line)
        if truncated and index == len(lines) - 1 and not line.endswith((".", "!", "?")):
            continue
        if detail is not None and compact(detail[1]) and compact(line[match.end():detail.start()]).strip(" —–:-"):
            if stage not in filled:
                filled.append(stage)
    return {
        "stages": seen, "complete_stages": filled, "coverage": len(seen), "complete": len(filled),
        "ordered": seen == list(STAGES), "chars": len(answer),
    }


def practice_check(answer, gold):
    value = read_object(answer)
    content = value if value is not None else diagnostic_object(answer)
    correct = [key for key, target in gold.items() if content is not None
               and key in content and type(content[key]) is type(target) and content[key] == target]
    has_shape = value is not None and set(value) == set(gold) and all(
        field is None or isinstance(field, str) for field in value.values()
    )
    return {"parse": value is not None, "shape": has_shape, "correct_fields": correct,
            "semantic_fields": len(correct), "exact": has_shape and len(correct) == len(gold),
            "stripped_fence": value is None and content is not None}


def mean_if(rows, callback):
    values = [value for row in rows if (value := callback(row)) is not None]
    return mean(values) if values else None


def aggregate(rows):
    accepted = [row for row in rows if row["error"] is None]
    return {
        "count": len(rows),
        "errors": len(rows) - len(accepted),
        "length_finishes": sum(r["finish_reason"] == "length" for r in accepted),
        "empty": sum(not r["answer"].strip() for r in accepted),
        "mean_seconds": mean_if(accepted, lambda r: r["seconds"]),
        "median_seconds": median([r["seconds"] for r in accepted]) if accepted else None,
        "mean_output_tokens": mean_if(accepted, lambda r: r["usage"].get("completion_tokens")),
        "reasoning_tokens": sum((r["usage"].get("completion_tokens_details") or {}).get("reasoning_tokens", 0)
                                or 0 for r in accepted),
    }


def round_group(rows, series):
    result = []
    for condition in dict.fromkeys(row["condition"] for row in rows):
        selected = [row for row in rows if row["condition"] == condition]
        summary = {"series": series, "condition": condition, **aggregate(selected)}
        if series in {"temperature", "top_p"}:
            summary.update(
                distinct_outputs=len({compact(row["answer"]).casefold() for row in selected if row["answer"].strip()}),
                distinct_names=len({n.casefold() for row in selected for n in row["measurement"]["names"]}),
                strict_count=sum(row["measurement"]["strict"] for row in selected),
                mean_instruction=mean(row["measurement"]["instruction"] for row in selected),
            )
        elif series == "length":
            summary.update(
                mean_coverage=mean(row["measurement"]["coverage"] for row in selected),
                mean_complete=mean(row["measurement"]["complete"] for row in selected),
                full_count=sum(row["measurement"]["complete"] == len(STAGES) for row in selected),
            )
        elif series in {"practice", "validation"}:
            summary.update(
                valid_json=sum(row["measurement"]["parse"] for row in selected),
                valid_shape=sum(row["measurement"]["shape"] for row in selected),
                exact_cases=sum(row["measurement"]["exact"] for row in selected),
                correct_fields=sum(row["measurement"]["semantic_fields"] for row in selected),
            )
        result.append(summary)
    return result


def analyze(raw, review, validation=None):
    expected = build_plan()
    if len(raw) != len(expected) or {row["id"] for row in raw} != {item["id"] for item in expected}:
        raise ValueError("Исходный журнал не содержит полного плана ЛР2")
    if validation is not None:
        expected = build_validation_plan()
        if (len(validation) != len(expected)
                or {row["id"] for row in validation} != {item["id"] for item in expected}):
            raise ValueError("Журнал уточнённой инструкции не содержит полный контрольный набор")
    rows = []
    for row in [*raw, *(validation or [])]:
        series, answer = row["series"], row["answer"]
        if series in {"baseline", "system"}:
            measurement = review[row["id"]]
            if not all(type(measurement[name]) is int and measurement[name] in range(3)
                       for name in ("correctness", "completeness", "instruction")):
                raise ValueError(f"Недопустимый балл: {row['id']}")
            measurement = {**measurement, "parse_json": read_object(answer) is not None}
        elif series in {"temperature", "top_p"}:
            measurement = creative_check(answer)
        elif series == "length":
            measurement = length_check(answer, row["finish_reason"] == "length")
        else:
            measurement = practice_check(answer, row["gold"])
        rows.append({**row, "measurement": measurement})
    groups = [part for series in dict.fromkeys(row["series"] for row in rows)
              for part in round_group([row for row in rows if row["series"] == series], series)]
    validation_sets = {subset: metric
                       for subset in ("retest", "holdout")
                       for metric in round_group(
                           [row for row in rows if row.get("subset") == subset], "validation"
                       )}
    return {"overall": aggregate(rows), "groups": groups, "validation_sets": validation_sets, "rows": rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=ROOT / "results" / "experiment" / "calls.json")
    parser.add_argument("--review", type=Path, default=ROOT / "results" / "review.json")
    parser.add_argument("--validation-data", type=Path, default=ROOT / "results" / "validation" / "calls.json")
    parser.add_argument("--out", type=Path, default=ROOT / "results")
    args = parser.parse_args()
    validation = (json.loads(args.validation_data.read_text(encoding="utf-8"))
                  if args.validation_data.is_file() else None)
    summary = analyze(json.loads(args.data.read_text(encoding="utf-8")),
                      json.loads(args.review.read_text(encoding="utf-8")), validation)
    args.out.mkdir(parents=True, exist_ok=True)
    save_json(args.out / "summary.json", summary)
    with (args.out / "evaluation.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["id", "series", "condition", "repeat", "seconds", "finish", "measurement"])
        for row in summary["rows"]:
            writer.writerow([row["id"], row["series"], row["condition"], row["repeat"], row["seconds"],
                             row["finish_reason"], json.dumps(row["measurement"], ensure_ascii=False)])
    print(f"ЛР2: {len(summary['rows'])} запросов; ошибок API: {summary['overall']['errors']}")


if __name__ == "__main__":
    main()
