"""Эксперимент ЛР5: два удалённых локальных LLM, повторы, температура и прототип."""

import argparse
import csv
import json
import os
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import mean
from urllib.error import HTTPError, URLError

from client import Client, DEFAULT_URL, GEMMA
from normalize import normalize, validate

ROOT = Path(__file__).resolve().parents[1]


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def installed(models, key):
    return next((model for model in models if model["key"] == key), None)


def build_summary(out):
    rows = [json.loads(line) for line in (out / "calls.jsonl").read_text(encoding="utf-8").splitlines()]
    groups = defaultdict(list)
    flattened = []
    for row in rows:
        reply = row.get("response") or {}
        stats = reply.get("stats") or {}
        groups[row["series"], row["model"]].append(row)
        flattened.append({
            "id": row["id"], "series": row["series"], "model": row["model"],
            "temperature": (row.get("request") or {}).get("temperature"), "seconds_client": row.get("seconds"),
            "input_tokens": stats.get("input_tokens", reply.get("usage", {}).get("prompt_tokens")),
            "output_tokens": stats.get("total_output_tokens", reply.get("usage", {}).get("completion_tokens")),
            "reasoning_tokens": stats.get("reasoning_output_tokens"), "tokens_per_second_api": stats.get("tokens_per_second"),
            "ttft_seconds_api": stats.get("time_to_first_token_seconds"), "load_seconds_api": stats.get("model_load_time_seconds"),
            "error": row.get("error"), "answer": row.get("answer", ""),
        })
    for name, subset in (("calls.csv", flattened), ("benchmark.csv", [r for r in flattened if r["series"] == "benchmark"])):
        if subset:
            with (out / name).open("w", newline="", encoding="utf-8-sig") as file:
                writer = csv.DictWriter(file, fieldnames=list(flattened[0]))
                writer.writeheader()
                writer.writerows(subset)

    def average(values):
        valid = [value for value in values if value is not None]
        return mean(valid) if valid else None

    def metrics(subset):
        ok = [r for r in subset if not r.get("error")]
        return {"attempts": len(subset), "api_success": len(ok), "nonempty_answers": sum(bool(r["answer"].strip()) for r in ok),
                "mean_client_seconds": average(r["seconds"] for r in ok),
                "mean_tokens_per_second_api": average(r["response"].get("stats", {}).get("tokens_per_second") for r in ok)}

    summary = {"total_calls": len(rows), "groups": {
        f"{series}/{model}": metrics(group) for (series, model), group in groups.items()}}
    if benchmark := [r for r in rows if r["series"] == "benchmark"]:
        summary["benchmark_first"] = metrics(benchmark[:1])
        summary["benchmark_repeats"] = metrics(benchmark[1:])
    prototypes = [r for r in rows if r["series"] == "prototype"]
    summary["prototype"] = {"attempts": len(prototypes),
                            "valid": sum(row.get("validated") is not None for row in prototypes)}
    for row in prototypes:
        if result := row.get("validated"):
            row["matched_exact_fields"] = [key for key, value in row["expected"].items() if result[key] == value]
    write(out / "prototype.json", prototypes)
    write(out / "summary.json", summary)
    return summary


def run(args):
    plan = read(ROOT / "data" / "plan.json")
    cases = read(ROOT / "data" / "cases.json")
    fixtures = read(ROOT / "data" / "fixtures.json")
    client = Client(args.base_url)
    active = client.models()
    models = plan["remote_models"]
    if any(installed(active, key) is None for key in models.values()):
        raise SystemExit("Bionic не видит обе модели из data/plan.json.")
    args.out.mkdir(parents=True, exist_ok=True)
    journal = args.out / "calls.jsonl"
    if journal.exists():
        raise SystemExit("Для нового эксперимента укажите пустую папку --out.")
    snapshots = [{key: value for key, value in row.items()
                  if key in {"key", "display_name", "format", "publisher", "params_string", "quantization",
                             "size_bytes", "max_context_length", "loaded_instances", "type"}}
                 for row in active if row["key"] in models.values()]
    write(args.out / "config.json", {"started_at": datetime.now(timezone(timedelta(hours=6))).isoformat(timespec="seconds"),
          "base_url": client.base_url, "plan": plan, "cases": cases, "fixtures": fixtures, "initial_models": snapshots})

    def record(id_, series, model, prompt, temperature=plan["temperature"], reference=None, expected=None):
        row = {"id": id_, "series": series, "model": model, "reference": reference, "expected": expected}
        try:
            if series == "prototype":
                row.update(normalize(client, model, prompt))
                try:
                    row["validated"] = validate(row["answer"])
                except ValueError as exc:
                    row["validation_error"] = str(exc)
            else:
                row.update(client.chat(model, prompt, system=plan["system"], temperature=temperature,
                                       top_p=plan["top_p"], max_tokens=plan["max_output_tokens"],
                                       reasoning="off" if model == GEMMA else None))
        except HTTPError as exc:
            row["error"] = {"status": exc.code, "message": exc.read(1000).decode("utf-8", errors="replace")}
        except (URLError, TimeoutError, ValueError, KeyError, TypeError) as exc:
            row["error"] = {"message": str(exc)}
        with journal.open("a", encoding="utf-8") as file:
            file.write(json.dumps(row, ensure_ascii=False) + "\n")
        print(id_, model, row.get("seconds", row.get("error")), flush=True)

    gemma = models["gemma"]
    for number in range(1, plan["repeated"] + 1):
        record(f"B{number:02}", "benchmark", gemma, plan["bench"])
    for case in cases:
        record(f"G-{case['id']}", "comparison", gemma, case["prompt"], reference=case["reference"])
    for temperature in plan["temperatures"]:
        for repetition in range(1, plan["creative_repeats"] + 1):
            record(f"C{int(temperature * 10):02}-{repetition}", "creative", gemma, plan["creative"], temperature)
    for case in fixtures:
        record(case["id"], "prototype", gemma, case["text"], expected=case["expected"])
    for case in cases:
        record(f"Q-{case['id']}", "comparison", models["qwen"], case["prompt"], reference=case["reference"])
    build_summary(args.out)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default=os.environ.get("LM_BASE_URL", DEFAULT_URL))
    parser.add_argument("--out", type=Path, default=ROOT / "results" / "new-run")
    parser.add_argument("--summarize", action="store_true", help="Пересчитать результаты без запросов.")
    args = parser.parse_args()
    if args.summarize:
        build_summary(args.out)
    else:
        run(args)
