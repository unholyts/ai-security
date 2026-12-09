"""ЛР3. Прогон версий промпта по зафиксированному набору входов."""

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent / "lab02" / "src"))
from experiment import execute, export_rows, request, save_json

DEFAULT_MODEL = "google/gemma-4-e4b"
CONFIG = {"temperature": 0.2, "top_p": 0.9, "max_tokens": 500, "reasoning_effort": "none"}
CATEGORIES = ("normal", "review", "access_violation", "insufficient_data")
RISKS = ("low", "medium", "high", "unknown")
GAPS = ("operation", "role", "permission", "result", "source")
SCHEMA_CASES = {"T02", "T05", "T06", "T08", "T09"}
CONTRAST_CASES = {"T02", "T03", "T04", "T08", "T09", "H03"}


def json_schema(name, properties):
    return {"type": "json_schema", "json_schema": {
        "name": name, "strict": True,
        "schema": {"type": "object", "properties": properties, "required": list(properties),
                   "additionalProperties": False},
    }}


EVENT_SCHEMA = json_schema("archive_event", {
    "category": {"type": "string", "enum": list(CATEGORIES)},
    "risk": {"type": "string", "enum": list(RISKS)},
    "evidence": {"type": "array", "items": {"type": "string"}},
    "missing_data": {"type": "array", "items": {"type": "string", "enum": list(GAPS)}},
    "next_action": {"type": "string"},
})


def read(name):
    return json.loads((ROOT / name).read_text(encoding="utf-8"))


def prompt(name):
    return (ROOT / "prompts" / name).read_text(encoding="utf-8").strip()


def make_plan(phase):
    cases = read("tests.json")
    system2 = prompt("prompt_v2.txt")
    config = []
    if phase in ("development", "all"):
        config.extend([
            ("v1", "development", prompt("prompt_v1.txt"), cases, None),
            ("v2", "development", system2, cases, None),
            ("v2_few_shot", "development", f"{system2}\n\n{prompt('few_shot.txt')}", cases, None),
        ])
    if phase in ("final", "all"):
        revised = prompt("prompt_v3.txt")
        json_prompt = revised.split("\nФОРМАТ.", 1)[0].rstrip() + "\n\n" + prompt("json_format.txt")
        config.extend([
            ("v3", "comparison", revised, cases, None),
            ("v4_json", "comparison", json_prompt, cases, None),
            ("v4_schema", "schema", json_prompt, [c for c in cases if c["id"] in SCHEMA_CASES], EVENT_SCHEMA),
            ("v4_json", "holdout", json_prompt, read("holdout.json"), None),
            ("individual", "individual", prompt("prompt_individual.txt"), read("individual.json"), None),
        ])
    if phase in ("targeted", "all"):
        config.append(("v5_pairs", "targeted", prompt("prompt_v5_pairs.txt"),
                       [c for c in cases + read("holdout.json") if c["id"] in CONTRAST_CASES], None))
    plan = []
    for version, series, system, fixtures, schema in config:
        for case in fixtures:
            params = {**CONFIG}
            if schema is not None:
                params["response_format"] = schema
            plan.append({
                "id": f"{version}/{case['id']}", "condition": version, "repeat": 1, "series": series,
                "case": case["id"], "test_type": case["type"], "settings": params,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": f"Запись для анализа:\n<record>\n{case['input']}\n</record>"},
                ],
            })
    return plan


def run(args):
    base_url = args.base_url.rstrip("/")
    address = urlsplit(base_url)
    if address.scheme not in {"http", "https"} or not address.hostname or address.username or address.query:
        raise SystemExit("Укажите HTTP(S)-адрес без логина и параметров. Ключ задаётся через LLM_API_KEY.")
    plan = make_plan(args.phase)
    args.out.mkdir(parents=True, exist_ok=True)
    config_path, journal = args.out / "config.json", args.out / "calls.jsonl"
    settings = {"base_url": base_url, "model": args.model, "timeout": args.timeout, "phase": args.phase,
                "plan": plan}
    rows = []
    if journal.exists():
        if not args.resume:
            raise SystemExit("Журнал уже существует. Выберите новый --out или используйте --resume.")
        stored = read_file(config_path)
        if any(stored[key] != value for key, value in settings.items()):
            raise SystemExit("Состав запросов или параметры изменились. Укажите новый --out.")
        rows = [json.loads(line) for line in journal.read_text(encoding="utf-8").splitlines()]
    else:
        model_list = request(f"{base_url}/models", args.timeout)
        if args.model not in {row["id"] for row in model_list["data"]}:
            raise SystemExit("Модель не найдена в списке /v1/models.")
        try:
            native = request(f"{base_url.removesuffix('/v1')}/api/v1/models", args.timeout)
            settings["inventory"] = next(({
                key: value.get(key) for key in ("key", "display_name", "format", "quantization", "size_bytes")
            } for value in native.get("models", []) if value.get("key") == args.model), {})
        except (HTTPError, URLError, TimeoutError, ValueError):
            settings["inventory"] = {}
        settings["corpus_sha256"] = {
            path: hashlib.sha256((ROOT / path).read_bytes()).hexdigest()
            for path in ("tests.json", "holdout.json", "individual.json")
        }
        save_json(config_path, settings)
    done = {row["id"] for row in rows}
    with journal.open("a", encoding="utf-8") as handle:
        for item in plan:
            if item["id"] in done:
                continue
            row = execute(base_url, args.model, item, args.timeout)
            rows.append(row)
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
            handle.flush()
            status = row["error"]["kind"] if row["error"] else row["finish_reason"]
            print(f"{row['id']}  {row['seconds']:.2f} s  {len(row['answer'])} chars  {status}", flush=True)
    export_rows(args.out, rows)


def read_file(path):
    return json.loads(path.read_text(encoding="utf-8"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phase", choices=("development", "final", "targeted", "all"), required=True)
    parser.add_argument("--base-url", default=os.environ.get("LLM_BASE_URL", "http://127.0.0.1:1235/v1"))
    parser.add_argument("--model", default=os.environ.get("LAB03_MODEL", DEFAULT_MODEL))
    parser.add_argument("--out", type=Path, default=ROOT / "results" / "new-run")
    parser.add_argument("--timeout", type=int, default=180)
    parser.add_argument("--resume", action="store_true")
    try:
        run(parser.parse_args())
    except (HTTPError, URLError, TimeoutError) as exc:
        raise SystemExit(f"API недоступен на этапе подготовки: {exc}") from exc


if __name__ == "__main__":
    main()
