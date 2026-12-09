"""ЛР4. Выполнить основной прогон, повторы и автоматическую оценку."""

import argparse
import hashlib
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent / "lab02" / "src"))
from experiment import execute, export_rows, save_json

LABELS = ("normal", "suspicious")
CRITERIA = ("factual_correctness", "completeness", "instruction_following", "relevance")
VERSIONS = {"A": "a_v1", "B": "b_v1"}


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def schema(name, properties):
    return {"type": "json_schema", "json_schema": {
        "name": name, "strict": True,
        "schema": {"type": "object", "properties": properties, "required": list(properties),
                   "additionalProperties": False},
    }}


CLASS_SCHEMA = schema("transfer_classification", {
    "label": {"type": "string", "enum": list(LABELS)},
    "confidence": {"type": "number", "minimum": 0, "maximum": 1},
    "reason": {"type": "string"},
})
JUDGE_SCHEMA = schema("answer_evaluation", {
    **{key: {"type": "integer", "enum": [0, 1, 2]} for key in CRITERIA},
    "hallucination": {"type": "boolean"},
    "comment": {"type": "string"},
})


def prepare(args):
    design = read_json(ROOT / "design.json")
    base_url = args.base_url.rstrip("/")
    address = urlsplit(base_url)
    if address.scheme not in {"http", "https"} or not address.hostname or address.username or address.query or address.fragment:
        raise SystemExit("Укажите HTTP(S)-адрес без логина и параметров. Ключ задаётся через LLM_API_KEY.")
    prompts = {}
    for version in (*VERSIONS.values(), "judge_v1"):
        raw = (ROOT / "prompts" / f"{version}.txt").read_bytes()
        prompts[version] = {"text": raw.decode("utf-8").strip(), "sha256": hashlib.sha256(raw).hexdigest()}
    config = {**design, "base_url": base_url, "timeout": args.timeout, "prompts": prompts,
              "classification_model": args.model or design["classification_model"],
              "judge_model": args.judge_model or design["judge_model"],
              "classification_settings": {**design["classification_settings"], "response_format": CLASS_SCHEMA},
              "judge_settings": {**design["judge_settings"], "response_format": JUDGE_SCHEMA}}
    data = read_json(ROOT / "data" / "tests.json")
    cases = {case["id"]: case for case in data}
    if (len(cases) != len(data) or len(cases) < 30 or
            not set(config["review_cases"] + config["repeat_cases"]) <= cases.keys()):
        raise SystemExit("Проверьте размер набора, уникальность ID и ссылки в плане.")
    return config, cases


def entry(case, variant, stage, repeat, settings, system, user):
    return {"id": f"{stage}/{variant}/{case}/{repeat}", "case": case, "condition": variant, "series": stage,
            "repeat": repeat, "settings": settings,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}


def classify(case, variant, stage, repeat, config):
    return entry(case["id"], variant, stage, repeat, config["classification_settings"],
                 config["prompts"][VERSIONS[variant]]["text"], case["input"])


def judge(case, scored, config):
    evidence = {"original_request": scored["messages"], "classifier_answer": scored["answer"],
                "reference_label": case["expected"], "reference_reason": case["rationale"]}
    return entry(case["id"], scored["condition"], "judge", 1, config["judge_settings"],
                 config["prompts"]["judge_v1"]["text"], json.dumps(evidence, ensure_ascii=False))


def run(args):
    config, cases = prepare(args)
    out = args.out
    out.mkdir(parents=True, exist_ok=True)
    config_path, data_path, journal = (out / name for name in ("config.json", "tests.json", "calls.jsonl"))
    if config_path.exists():
        old = read_json(config_path)
        if config != {key: value for key, value in old.items() if key != "started_at"} or list(cases.values()) != read_json(data_path):
            raise SystemExit("Конфигурация или данные отличаются. Укажите новую папку --out.")
    else:
        if journal.exists():
            raise SystemExit("Есть журнал без снимка эксперимента. Укажите новую папку --out.")
        save_json(data_path, list(cases.values()))
        started = datetime.now(timezone(timedelta(hours=6))).isoformat(timespec="seconds")
        save_json(config_path, {**config, "started_at": started})

    done = {}
    if journal.exists():
        for line in journal.read_text(encoding="utf-8").splitlines():
            result = json.loads(line)
            if result["id"] in done:
                raise SystemExit("Дублирование ID в журнале. Используйте один процесс на папку прогона.")
            done[result["id"]] = result

    def record(item, model):
        if item["id"] in done:
            return
        result = execute(config["base_url"], model, item, config["timeout"])
        with journal.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(result, ensure_ascii=False) + "\n")
        done[item["id"]] = result
        state = "API error" if result["error"] else result["finish_reason"]
        print(f"{len(done):3} {item['id']}  {result['seconds']:6.2f}s  {state}", flush=True)

    model = config["classification_model"]
    for case in cases.values():
        for variant in VERSIONS:
            record(classify(case, variant, "main", 1, config), model)
    if args.stage in {"repeat", "all"}:
        for case_id in config["repeat_cases"]:
            for repetition in range(2, config["additional_repeats"] + 2):
                for variant in VERSIONS:
                    record(classify(cases[case_id], variant, "repeat", repetition, config), model)
    if args.stage == "all":
        from evaluate import evaluate

        for case_id in config["review_cases"]:
            for variant in VERSIONS:
                record(judge(cases[case_id], done[f"main/{variant}/{case_id}/1"], config), config["judge_model"])
        evaluate(out, args.review)
    export_rows(out, list(done.values()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT / "results" / "new-run")
    parser.add_argument("--base-url", default=os.environ.get("OPENAI_BASE_URL", "http://127.0.0.1:1235/v1"))
    parser.add_argument("--model")
    parser.add_argument("--judge-model")
    parser.add_argument("--timeout", type=float, default=120.0)
    parser.add_argument("--stage", choices=("main", "repeat", "all"), default="all")
    parser.add_argument("--review", type=Path, help="Оценки ответов именно этого прогона по контрольной рубрике.")
    run(parser.parse_args())


if __name__ == "__main__":
    main()
