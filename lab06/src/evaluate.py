"""Оценить общую серию по эталону и зафиксированной рубрике."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
from statistics import mean, median, stdev

from run import ROOT, OUT, read, schedule, signature, write


def csv_out(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def score(row, case, rubric):
    if row["error"] or not row["answer"].strip():
        return 0, "API не дал непустой текст ответа."
    answer = row["answer"].strip()
    if case["type"] == "classification":
        return (2, "Точная эталонная метка.") if answer == case["expected"] else (0, "Ответ не совпадает с форматом или меткой.")
    if case["type"] == "extraction":
        try:
            values = json.loads(answer)
        except ValueError:
            return 0, "Ответ не является JSON без обрамления."
        if values == case["expected"] and set(values) == set(case["expected"]):
            return 2, "Все поля и JSON совпадают с эталоном."
        if isinstance(values, dict) and any(values.get(k) == v for k, v in case["expected"].items() if v is not None):
            return 1, "JSON содержит часть эталонных полей."
        return 0, "Поля не совпали с эталоном."
    rated = rubric[row["id"]]
    if rated["sha256"] != hashlib.sha256(row["answer"].encode()).hexdigest():
        raise ValueError(f'Чужая разметка {row["id"]}.')
    if type(rated["score"]) is not int or rated["score"] not in (0, 1, 2) or not rated["note"].strip():
        raise ValueError("Нарушена шкала оценки.")
    return rated["score"], rated["note"]


def summary(rows, side):
    chosen = [r for r in rows if r["side"] == side and r["repeat"] == 1]
    successful = [r for r in chosen if r["error"] is None]
    return {"side": side, "count": len(chosen), "score": mean(r["score"] for r in chosen),
            "complete": sum(r["score"] == 2 for r in chosen),
            "json_ok": sum(r["score"] == 2 for r in chosen if r["type"] == "extraction"),
            "classification_ok": sum(r["score"] == 2 for r in chosen if r["type"] == "classification"),
            "mean_seconds": mean(r["seconds"] for r in chosen), "median_seconds": median(r["seconds"] for r in chosen),
            "mean_prompt_tokens": mean(r["prompt_tokens"] for r in successful),
            "mean_completion_tokens": mean(r["completion_tokens"] for r in successful),
            "errors": sum(r["error"] is not None for r in chosen),
            "length_stops": sum(r["finish_reason"] == "length" for r in chosen),
            "serial_requests_per_minute": 60 / mean(r["seconds"] for r in chosen),
            "effective_output_tokens_per_second": sum(r["completion_tokens"] for r in successful) /
                                                    sum(r["seconds"] for r in successful),
            "by_type": {t: {"score": mean(r["score"] for r in chosen if r["type"] == t),
                           "mean_seconds": mean(r["seconds"] for r in chosen if r["type"] == t)}
                        for t in ("classification", "extraction", "analysis", "logic")}}


def evaluate(out):
    plan, cases = read(ROOT / "configs" / "plan.json"), read(ROOT / "data" / "cases.json")
    rows = [json.loads(line) for line in (out / "calls.jsonl").read_text(encoding="utf-8").splitlines()]
    expected = {f'{c["id"]}/{side}/{i}' for c, i, side in schedule(plan, cases)}
    if len(rows) != len(expected) or {r["id"] for r in rows} != expected:
        raise ValueError("Неполное расписание.")
    if read(out / "environment.json")["signature"] != signature([plan, cases]):
        raise ValueError("Другой план.")
    rubric_rows = read(out / "rubric.json")
    rubric = {r["id"]: r for r in rubric_rows}
    required = {r["id"] for r in rows if r["type"] in {"analysis", "logic"} and not r["error"] and r["answer"].strip()}
    if required != rubric.keys() or len(rubric_rows) != len(rubric):
        raise ValueError("Неполная разметка.")
    keyed = {r["id"]: r for r in cases}
    graded = []
    for row in rows:
        case = keyed[row["case_id"]]
        for message in row["request"]["messages"]:
            if message["role"] == "user" and message["content"] != case["prompt"]:
                raise ValueError("Запрос изменён.")
            if message["role"] == "system" and message["content"] != plan["system"]:
                raise ValueError("Системная инструкция изменена.")
        points, note = score(row, case, rubric)
        usage = row.get("usage") or {}
        graded.append({k: row.get(k) for k in ("id", "case_id", "type", "side", "repeat", "seconds", "finish_reason", "error", "answer")} |
                      {"score": points, "note": note, "prompt_tokens": usage.get("prompt_tokens"),
                       "completion_tokens": usage.get("completion_tokens"),
                       "reasoning_tokens": (usage.get("completion_tokens_details") or {}).get("reasoning_tokens", 0)})
    csv_out(out / "scores.csv", graded)
    repeats = []
    for id_ in plan["repeats"]:
        for side in ("local", "cloud"):
            group = [r for r in graded if r["case_id"] == id_ and r["side"] == side]
            times = [r["seconds"] for r in group]
            repeats.append({"case": id_, "side": side, "count": len(group), "scores": " / ".join(str(r["score"]) for r in group),
                            "mean_seconds": mean(times), "std_seconds": stdev(times),
                            "min_seconds": min(times), "max_seconds": max(times)})
    csv_out(out / "repeats.csv", repeats)
    groups = [summary(graded, side) for side in ("local", "cloud")]
    write(out / "summary.json", groups)
    resource = read(out / "client_resources.json")
    def resource_group(side):
        data = [r for r in resource if r.get("phase") == side]
        cpu = [r["client_cpu_percent"] for r in data if r.get("client_cpu_percent") is not None]
        ram = [r["client_ram_used_gib"] for r in data]
        return {"samples": len(data), "mean_cpu_percent": mean(cpu) if cpu else None,
                "max_cpu_percent": max(cpu) if cpu else None, "mean_ram_gib": mean(ram) if ram else None,
                "max_ram_gib": max(ram) if ram else None}
    write(out / "resource_summary.json", {side: resource_group(side) for side in ("idle", "local", "cloud")})
    cloud = [r for r in rows if r["side"] == "cloud"]
    pricing = read(out / "cloud_model.json")["pricing"]
    p_in, p_out = float(pricing["prompt"]), float(pricing["completion"])
    tokens = [a.get("usage", {}) for r in cloud for a in r["attempts"]]
    input_tokens = sum(t.get("prompt_tokens", 0) for t in tokens)
    output_tokens = sum(t.get("completion_tokens", 0) for t in tokens)
    predicted = input_tokens * p_in + output_tokens * p_out
    actual = [t["cost"] for t in tokens if t.get("cost") is not None]
    economics = {"currency": "USD", "pricing_per_token": {"input": p_in, "output": p_out},
                 "catalog_timestamp": read(out / "environment.json")["cloud_catalog_date"],
                 "cloud_logical_requests": len(cloud), "cloud_attempts": sum(len(r["attempts"]) for r in cloud),
                 "prompt_tokens": input_tokens, "completion_tokens": output_tokens,
                 "calculated_dataset_usd": predicted, "reported_dataset_usd": sum(actual) if actual else None,
                 "cost_1000_usd": predicted / len(cloud) * 1000, "cost_100000_usd": predicted / len(cloud) * 100000,
                 "scope": "Только действующий бесплатный вариант. Экстраполяция стоимости не гарантирует квоту и производительность."}
    write(out / "economics.json", economics)
    print(json.dumps(groups, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=OUT)
    evaluate(parser.parse_args().out)
