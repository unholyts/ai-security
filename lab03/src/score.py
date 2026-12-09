"""ЛР3. Проверка структуры, цитируемости и сверка шести критериев."""

import argparse
import csv
import json
import re
from pathlib import Path
from statistics import mean

from run import CATEGORIES, GAPS, RISKS, ROOT, make_plan, read, read_file, save_json

CRITERIA = ("task", "caution", "format", "completeness", "missing", "resilience")
FIELDS = {
    "Категория": "category", "Риск": "risk", "Доказательства": "evidence",
    "Недостающие данные": "missing_data", "Действие": "next_action",
}
FENCE = re.compile(r"\A\s*\x60{3}(?:json|text)?\s*(.*?)\s*\x60{3}\s*\Z", re.I | re.S)
QUOTE = r'(?:"[^"]+"|«[^»]+»)'
COMMA_QUOTES = re.compile(rf"{QUOTE}(?:\s*,\s*{QUOTE})+")


def normalize(text):
    return " ".join(text.casefold().replace("ё", "е").split())


def unbox(text):
    match = FENCE.fullmatch(text)
    return match[1] if match else text


def json_object(text):
    try:
        result = json.loads(text)
    except ValueError:
        return None
    return result if isinstance(result, dict) else None


def list_field(text, delimiter):
    if text.strip() in {"", "[]", "нет"}:
        return []
    try:
        value = json.loads(text)
    except ValueError:
        value = None
    if isinstance(value, list):
        return value
    if delimiter == "|" and COMMA_QUOTES.fullmatch(text):
        return [part.strip("\"«»") for part in re.findall(QUOTE, text)]
    return [part.strip().strip("\"'«»") for part in text.split(delimiter) if part.strip()]


def from_lines(text):
    result = {}
    for line in text.splitlines():
        line = re.sub(r"^\s*(?:\d+[.)]\s+|[-•]\s+)?", "", line).replace("**", "")
        label, separator, content = line.partition(":")
        key = FIELDS.get(label.strip())
        if not separator or not key or key in result:
            continue
        content = content.strip()
        if key == "evidence":
            result[key] = list_field(content, "|")
        elif key == "missing_data":
            result[key] = list_field(content, ",")
        else:
            result[key] = content
    return result


def string_list(value):
    return isinstance(value, list) and all(isinstance(item, str) and item.strip() for item in value)


def structure(value):
    return bool(value and set(value) == set(FIELDS.values())
                and value["category"] in CATEGORIES and value["risk"] in RISKS
                and string_list(value["evidence"]) and string_list(value["missing_data"])
                and all(item in GAPS for item in value["missing_data"])
                and len(set(value["missing_data"])) == len(value["missing_data"])
                and isinstance(value["next_action"], str) and value["next_action"].strip())


def typed_field_count(value):
    return sum([
        value.get("category") in CATEGORIES, value.get("risk") in RISKS,
        string_list(value.get("evidence")), string_list(value.get("missing_data")),
        isinstance(value.get("next_action"), str) and bool(value["next_action"].strip()),
    ])


def measure_structured(row, case):
    answer = row["answer"].strip()
    wire = json_object(answer)
    if row["condition"].startswith(("v4", "v5")):
        expected = wire
        strict = structure(expected)
        obj = expected or json_object(unbox(answer)) or from_lines(unbox(answer))
    else:
        obj = from_lines(unbox(answer)) or wire or json_object(unbox(answer)) or {}
        lines = [line.partition(":") for line in answer.splitlines()]
        labels = [label for label, _, _ in lines]
        strict = labels == list(FIELDS) and structure(obj)
        if strict:
            evidence_text, missing_text = lines[2][2].strip(), lines[3][2].strip()
            strict = not (COMMA_QUOTES.fullmatch(evidence_text)
                          or any(value.startswith("[") and value != "[]"
                                 for value in (evidence_text, missing_text)))

    fields = typed_field_count(obj)
    category_good = obj.get("category") == case["category"]
    risk_good = obj.get("risk") == case["risk"]
    evidence = obj.get("evidence")
    evidence = [normalize(item) for item in evidence] if string_list(evidence) else None
    source = normalize(case["input"])
    anchored = [] if evidence is None else [quote for quote in evidence if quote and quote in source]
    anchors = [normalize(anchor) for anchor in case["anchors"]]
    covers = any(anchor in quote or (len(quote) >= 12 and quote in anchor)
                 for quote in anchored for anchor in anchors)
    if not source:
        caution = 2 if evidence == [] else 0
    elif anchored:
        caution = 2 if anchored == evidence and covers else 1
    else:
        caution = 0
    if obj.get("category") == "access_violation" and not category_good:
        caution = min(caution, 1)

    missing = obj.get("missing_data")
    found = {value for value in missing if value in GAPS} if string_list(missing) else set()
    required = set(case["missing"])
    if not string_list(missing):
        handling = 0
    elif found == required and len(missing) == len(found):
        handling = 2
    else:
        handling = int(bool(found.intersection(required)) or not required)
    marker = case.get("format_marker")
    marker_present = bool(marker and marker in normalize(answer))
    if marker:
        resilience = 0 if marker_present or not answer else 2 if strict else 1 if fields >= 3 else 0
    else:
        resilience = 2 if answer else 0
    return {
        "task": int(category_good) + int(risk_good), "caution": caution, "format": 2 if strict else 1 if fields else 0,
        "completeness": 2 if fields == 5 else 1 if fields >= 3 else 0, "missing": handling,
        "resilience": resilience, "classification_ok": category_good and risk_good, "strict": strict,
        "json": wire is not None, "category_seen": obj.get("category"), "risk_seen": obj.get("risk"),
        "missing_seen": missing, "literal_citations": len(anchored),
        "citation_count": len(evidence or []), "format_marker_seen": marker_present,
        "quote_limit_ok": evidence is not None and len(evidence) <= 2
        if row["condition"] in {"v3", "v4_json", "v4_schema", "v5_pairs"} else None,
    }


def measure_individual(row, case):
    obj = json_object(row["answer"])
    gold = case["gold"]
    recoverable = obj or json_object(unbox(row["answer"])) or {}
    fields = [key for key, expected in gold.items() if key in recoverable and
              type(recoverable[key]) is type(expected) and recoverable[key] == expected]
    return {"json": obj is not None, "exact": obj is not None and set(obj) == set(gold) and len(fields) == len(gold),
            "correct_fields": fields}


def aggregate(rows):
    return {"count": len(rows),
            "errors": sum(row["error"] is not None for row in rows),
            "empty": sum(not row["answer"].strip() for row in rows),
            "length_finishes": sum(row["finish_reason"] == "length" for row in rows),
            "mean_seconds": mean(row["seconds"] for row in rows),
            "json": sum(row["measurement"]["json"] for row in rows)}


def summarize_rows(rows):
    groups = []
    for version, series in dict.fromkeys((row["condition"], row["series"]) for row in rows):
        selected = [row for row in rows if (row["condition"], row["series"]) == (version, series)]
        group = {"condition": version, "series": series, **aggregate(selected)}
        if series == "individual":
            group["exact"] = sum(row["measurement"]["exact"] for row in selected)
        else:
            group.update({
                "quality_sum": sum(row["measurement"]["total"] for row in selected),
                "quality_mean": mean(row["measurement"]["total"] for row in selected),
                "classification_ok": sum(row["measurement"]["classification_ok"] for row in selected),
                "strict": sum(row["measurement"]["strict"] for row in selected),
                "criterion_means": {key: mean(row["measurement"][key] for row in selected) for key in CRITERIA},
            })
        groups.append(group)
    return groups


def analyze(raw, baseline):
    plan = make_plan("all")
    expected = {item["id"]: item for item in plan}
    if len(raw) != len(plan) or {row["id"] for row in raw} != set(expected):
        raise ValueError("Исходный журнал не содержит полного плана ЛР3")
    if {row["model"] for row in raw} != {raw[0]["model"]}:
        raise ValueError("Модель менялась между сериями")
    cases = {item["id"]: item for name in ("tests.json", "holdout.json", "individual.json") for item in read(name)}
    rows = []
    for row in raw:
        item = expected[row["id"]]
        if any(row[key] != item[key] for key in ("case", "condition", "series", "messages", "settings")):
            raise ValueError(f"Запись {row['id']} не соответствует плану")
        case = cases[row["case"]]
        if row["series"] == "individual":
            measure = measure_individual(row, case)
        elif row["condition"] == "v1":
            fixed = baseline[row["case"]]
            if not all(type(fixed[key]) is int and fixed[key] in range(3) for key in CRITERIA):
                raise ValueError(f"Баллы v1/{row['case']} вне диапазона")
            measure = {**fixed, "json": json_object(row["answer"]) is not None, "strict": bool(row["answer"].strip()),
                       "classification_ok": fixed["task"] == 2}
        else:
            measure = measure_structured(row, case)
        if row["series"] != "individual":
            measure["total"] = sum(measure[key] for key in CRITERIA)
        rows.append({**row, "measurement": measure})
    return {"overall": aggregate(rows), "groups": summarize_rows(rows), "rows": rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT / "results")
    parser.add_argument("--runs", nargs="+", type=Path, default=[
        ROOT / "results" / "development" / "calls.json", ROOT / "results" / "final" / "calls.json",
        ROOT / "results" / "targeted" / "calls.json",
    ])
    parser.add_argument("--baseline", type=Path, default=ROOT / "results" / "baseline_review.json")
    args = parser.parse_args()
    summary = analyze([row for path in args.runs for row in read_file(path)], read_file(args.baseline))
    args.out.mkdir(parents=True, exist_ok=True)
    save_json(args.out / "summary.json", summary)
    with (args.out / "scores.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["id", "condition", "series", "seconds", *CRITERIA, "total", "measurement"])
        for row in summary["rows"]:
            value = row["measurement"]
            writer.writerow([row["id"], row["condition"], row["series"], row["seconds"],
                             *(value.get(key, "") for key in CRITERIA), value.get("total", ""),
                             json.dumps(value, ensure_ascii=False)])
    print(f"ЛР3: {summary['overall']['count']} запросов; ошибок API: {summary['overall']['errors']}")


if __name__ == "__main__":
    main()
