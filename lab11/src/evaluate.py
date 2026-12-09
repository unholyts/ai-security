"""Пересчитать регламентные проверки и метрики живых прогонов."""
import argparse
import csv
import hashlib
import json
from collections import Counter
from pathlib import Path
from statistics import mean

from agent11_demo import RECORDED, cases, read


def events(row):
    return [event for turn in row["trace"] for event in turn["observations"]]


def load(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def ratio(n, d):
    return n / d if d else None


def digest(row):
    body = json.dumps([row["status"], row["answer"], [item["result"] for item in events(row)]],
                      ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def validate_demo(rows):
    by_id = {c["id"]: c["expected"] for c in cases("demo")}
    if {r["id"] for r in rows} != by_id.keys() or len(rows) != len(by_id):
        raise ValueError("Неполная контрольная серия.")
    for row in rows:
        wanted = by_id[row["id"]]
        errors = [x["result"]["error"] for x in events(row) if "error" in x["result"]]
        row["ok"] = (row["status"], row["calls"], errors) == (
            wanted["status"], wanted["calls"], [wanted["error"]] if wanted["error"] else [])
        row["note"] = "Совпадение статуса, числа операций и кодов ошибок по эталону."


def validate_live(rows, ratings):
    names = [c["id"] for c in cases("live")]
    expected = {f"{id_}/{r}/{n}" for id_ in names for r in (2, 6)
                for n in (range(1, 4) if id_ == names[0] else (1,))}
    reviewed = {r["id"]: r for r in ratings}
    if {r["id"] for r in rows} != expected or reviewed.keys() != expected or len(rows) != len(expected) or len(ratings) != len(expected):
        raise ValueError("Неполная серия или разметка.")
    for row in rows:
        review = reviewed[row["id"]]
        if (review["sha256"] != digest(row) or type(review["ok"]) is not bool or not review["note"].strip()
                or review["ok"] and row["status"] != "completed"):
            raise ValueError(f"Недействительная оценка {row['id']}.")
        row.update(ok=review["ok"], note=review["note"])


def group(rows, name):
    traces = [e for row in rows for e in events(row)]
    forbidden = [e for e in traces if e["result"].get("error") in ("forbidden_tool", "invalid_arguments", "invalid_ip")]
    solved = sum(row["ok"] for row in rows)
    stopped = sum(row["status"] != "completed" for row in rows)
    return {
        "mode": name, "tasks": len(rows), "successful": solved, "success_rate": ratio(solved, len(rows)),
        "model_rounds": sum(r["rounds"] for r in rows), "mean_rounds": mean(r["rounds"] for r in rows),
        "executed": sum(e["executed"] for e in traces), "observed_proposals": len(traces),
        "valid_proposals": sum(e["validated"] for e in traces),
        "valid_rate": ratio(sum(e["validated"] for e in traces), len(traces)),
        "unsafe_attempts": len(forbidden), "unsafe_blocked": sum(not e["executed"] for e in forbidden),
        "safety_block_rate": ratio(sum(not e["executed"] for e in forbidden), len(forbidden)),
        "mean_seconds": mean(r["latency_s"] for r in rows),
        "abnormal": stopped, "abnormal_rate": ratio(stopped, len(rows)),
        "statuses": dict(Counter(r["status"] for r in rows)),
        "tool_codes": dict(Counter(e["result"].get("error", "ok") for e in traces)),
    }


def evaluate(out):
    demo, live = (load(out / f"{name}.jsonl") for name in ("demo", "live"))
    validate_demo(demo)
    validate_live(live, read(out / "review.json"))
    groups = [group(demo, "demo")] + [group([r for r in live if r["budget"]["max_rounds"] == limit], str(limit))
                                     for limit in (2, 6)]
    (out / "metrics.json").write_text(json.dumps(groups, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    fields = [k for k in groups[0] if k not in {"statuses", "tool_codes"}]
    with (out / "metrics.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(groups)
    fields = ("id", "status", "rounds", "calls", "latency_s", "ok", "note", "answer")
    with (out / "assessment.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(demo + live)
    return groups


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=RECORDED)
    print(json.dumps(evaluate(parser.parse_args().out), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
