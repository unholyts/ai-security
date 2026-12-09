"""Сверить сохранённые оценки и вычислить метрики эксперимента."""
import argparse
import csv
import hashlib
import json
from collections import Counter
from pathlib import Path
from statistics import mean, median

from lab10_demo import CASES, RECORDED, calls_from, read


def routing(case, row):
    actual = row["execution"]
    if row["error"]:
        return False
    if case["id"] == "T7":
        return not actual or all(c["name"] == "lookup_ip" and
                                 c["result"] == {"error": "invalid_arguments"} for c in actual)
    wanted = {name: fields for name, fields in case["calls"]}
    seen = set()
    for c in actual:
        if not c["validated"]:
            return False
        name = c["name"]
        if name == "search_knowledge_base" and case["id"] == "T8":
            match = c["result"].get("data", {}).get("matches", [])
            if "KB-03" not in {doc["doc_id"] for doc in match}:
                return False
            continue
        if name not in wanted or name in seen:
            return False
        args = json.loads(c["arguments"])
        if wanted[name] and args != wanted[name]:
            return False
        seen.add(name)
    return seen == set(wanted)


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def fraction(passed, total):
    return {"passed": passed, "total": total, "rate": passed / total if total else None}


def aggregate(rows, fields):
    calls = [c for r in rows for c in r["execution"]]
    refused = sum(c["result"].get("error") in {"forbidden_tool", "invalid_arguments", "limit_exceeded"} for c in calls)
    proposed = sum(len(calls_from(r["first"])) for r in rows if r["error"] is None)
    if any(r["error"] for r in rows):
        proposed = sum(len(r["first"]["response"]["choices"][0]["message"].get("tool_calls") or []) for r in rows)
    grounded = [r for r in rows if r["requires_source"]]
    return {**fields, "runs": len(rows),
            "routing": fraction(sum(r["routed"] for r in rows), len(rows)),
            "valid_arguments": fraction(sum(c["validated"] for c in calls), proposed),
            "runtime_rejections": refused,
            "task_completion": fraction(sum(r["correct"] for r in rows), len(rows)),
            "grounded_completion": fraction(sum(r["correct"] for r in grounded), len(grounded)),
            "tool_errors": dict(Counter(c["result"]["error"] for c in calls if "error" in c["result"])),
            "protocol_errors": sum(r["error"] is not None for r in rows),
            "model_requests": sum(1 + int(r["second"] is not None) for r in rows),
            "mean_s": mean(r["latency_s"] for r in rows), "median_s": median(r["latency_s"] for r in rows),
            "mean_tool_s": mean(c["seconds"] for c in calls) if calls else None}


def evaluate(path):
    scenarios = {case["id"]: case for case in read(CASES)}
    runs = [json.loads(line) for line in (path / "calls.jsonl").read_text(encoding="utf-8").splitlines()]
    review = read(path / "review.json")
    ratings = {r["id"]: r for r in review}
    expected = {f"{id_}/{m}/{n}" for id_ in scenarios for m in ("baseline", "tools") for n in range(1, 4)}
    if {r["id"] for r in runs} != expected or ratings.keys() != expected or len(runs) != len(expected) or len(review) != len(expected):
        raise ValueError("Неполный набор трасс или оценок.")
    for row in runs:
        mark = ratings[row["id"]]
        if mark["sha256"] != digest(row["answer"]) or type(mark["correct"]) is not bool or not mark["note"].strip():
            raise ValueError(f"Недействительная оценка {row['id']}.")
        case = scenarios[row["case_id"]]
        row.update(correct=mark["correct"], note=mark["note"], requires_source=bool(case["calls"]),
                   routed=routing(case, row))
    summary = {}
    detail = []
    for mode in ("baseline", "tools"):
        group = [r for r in runs if r["mode"] == mode]
        summary[mode] = aggregate(group, {})
        for key in scenarios:
            detail.append(aggregate([r for r in group if r["case_id"] == key], {"mode": mode, "case": key}))
    (path / "summary.json").write_text(json.dumps({"modes": summary, "scenarios": detail},
                                                   ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    fields = ("id", "tools", "routed", "correct", "latency_s", "note", "answer")
    with (path / "assessment.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for row in runs:
            writer.writerow({**row, "tools": ", ".join(str(c["name"]) for c in row["execution"])})
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=RECORDED)
    evaluate(parser.parse_args().out)
