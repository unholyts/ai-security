"""Воспроизводимое сравнение моделей через OpenAI-совместимый API."""

import argparse
import csv
import json
import os
import time
from datetime import datetime
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from cases import CASES, CHECK, STABILITY

MODELS = [
    ("Qwen3 0.6B", "qwen3-0.6b"),
    ("Gemma 4 E4B", "google/gemma-4-e4b"),
    ("Qwen3.5 9B", "qwen3.5-9b-uncensored-hauhaucs-aggressive"),
]
SYSTEM = "Отвечай по-русски, точно и кратко. Сразу дай итоговый ответ и соблюдай указанный формат."
SUFFIX = "\n\n/no_think"
SETTINGS = {
    "temperature": 0.2, "top_p": 0.9, "max_tokens": 1024,
    "reasoning_effort": "none", "stream": False,
}
CHAT = "chat/completions"
COMPLETION = "completions"


def endpoint_for(model):
    return COMPLETION if model == MODELS[2][1] else CHAT


def completion_payload(model, messages):
    blocks = [f"<|im_start|>{row['role']}\n{row['content']}<|im_end|>\n" for row in messages]
    blocks.append("<|im_start|>assistant\n<think>\n\n</think>\n\n")
    settings = {key: value for key, value in SETTINGS.items() if key != "reasoning_effort"}
    return {"model": model, "prompt": "".join(blocks), "stop": ["<|im_end|>"], **settings}


def send(url, *, payload=None, timeout=180):
    headers = {"Content-Type": "application/json"}
    token = os.environ.get("LLM_API_KEY")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = Request(url, data=data, headers=headers)
    with urlopen(request, timeout=timeout) as response:
        return json.load(response)


def attempt(base_url, label, model, case, series, repeat, timeout):
    messages = [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": case["prompt"] + SUFFIX},
    ]
    endpoint = endpoint_for(model)
    if endpoint == COMPLETION:
        payload = completion_payload(model, messages)
    else:
        payload = {"model": model, "messages": messages, **SETTINGS}
    row = {
        "series": series, "repeat": repeat, "model": model, "model_label": label, "case": case["id"],
        "kind": case["kind"], "messages": messages, "settings": SETTINGS, "endpoint": endpoint,
        "request": payload,
        "timestamp": datetime.now().astimezone().isoformat(timespec="seconds"),
        "answer": "", "finish_reason": None, "usage": {}, "error": None,
    }
    started = time.perf_counter()
    try:
        result = send(f"{base_url}/{endpoint}", payload=payload, timeout=timeout)
        choice = result["choices"][0]
        message = choice.get("message", {})
        row.update(
            served_model=result.get("model"), answer=(choice.get("text") or message.get("content") or ""),
            reasoning_chars=len(message.get("reasoning_content") or ""),
            finish_reason=choice.get("finish_reason"), usage=result.get("usage") or {},
        )
    except HTTPError as exc:
        row["error"] = {"kind": "http", "status": exc.code,
                        "summary": exc.read(800).decode("utf-8", errors="replace")}
    except (URLError, TimeoutError) as exc:
        row["error"] = {"kind": "connection", "summary": str(exc)}
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        row["error"] = {"kind": "response", "summary": str(exc)}
    row["seconds"] = round(time.perf_counter() - started, 4)
    return row


def save_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def save_csv(path, rows):
    fields = [
        "series", "repeat", "model_label", "model", "case", "kind", "endpoint", "seconds", "status",
        "finish_reason", "prompt_tokens", "completion_tokens", "reasoning_chars", "answer", "error",
    ]
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            columns = {key: row.get(key) for key in fields}
            columns.update(
                status="error" if row["error"] else "ok" if row["answer"].strip() else "empty",
                prompt_tokens=row["usage"].get("prompt_tokens"),
                completion_tokens=row["usage"].get("completion_tokens"),
                error=json.dumps(row["error"], ensure_ascii=False) if row["error"] else "",
            )
            writer.writerow(columns)


def run(args):
    if args.repeats not in range(1, 6):
        raise SystemExit("--repeats должно быть от 1 до 5")
    base_url = args.base_url.rstrip("/")
    address = urlsplit(base_url)
    if address.scheme not in {"http", "https"} or not address.hostname or address.username or address.query:
        raise SystemExit("Укажите HTTP(S)-адрес API без логина и параметров. Ключ задаётся через LLM_API_KEY.")
    selected = MODELS if args.model is None else [item for item in MODELS if item[1] == args.model]
    args.out.mkdir(parents=True, exist_ok=True)
    journal = args.out / "calls.jsonl"
    if journal.exists() and not args.resume:
        raise SystemExit(f"Журнал уже существует: {journal}. Укажите новый --out.")
    rows = []
    if journal.is_file():
        existing = json.loads((args.out / "config.json").read_text(encoding="utf-8"))
        if (existing["base_url"] != base_url or existing["settings"] != SETTINGS
                or existing["test_cases"] != CASES or existing["system"] != SYSTEM
                or existing["suffix"] != SUFFIX or existing["timeout"] != args.timeout
                or existing["target_repeats"] != args.repeats
                or existing["models"] != [list(item) for item in selected]):
            raise SystemExit("Параметры продолжения отличаются от исходного прогона.")
        rows = [json.loads(line) for line in journal.read_text(encoding="utf-8").splitlines()]
    for row in rows:
        row.setdefault("endpoint", CHAT)
        row.setdefault("request", {"model": row["model"], "messages": row["messages"], **row["settings"]})
        if row["endpoint"] != endpoint_for(row["model"]):
            row["previous_series"] = row["series"]
            row["series"] = "diagnostic"
    seen = {(row["model"], row["series"], row["case"], row["repeat"]) for row in rows}
    available = send(f"{base_url}/models", timeout=args.timeout)
    known = {value["id"] for value in available["data"]}
    missing = [key for _, key in selected if key not in known]
    if missing:
        raise SystemExit(f"В /v1/models отсутствуют: {', '.join(missing)}")
    try:
        native = send(f"{base_url.removesuffix('/v1')}/api/v1/models", timeout=args.timeout)
        inventory = [{field: model.get(field) for field in
                      ("key", "display_name", "format", "quantization", "size_bytes", "max_context_length")}
                     for model in native.get("models", []) if model.get("key") in {key for _, key in selected}]
    except (HTTPError, URLError, TimeoutError, ValueError, TypeError):
        inventory = []
    save_json(args.out / "config.json", {
        "base_url": base_url, "models": selected, "inventory": inventory, "settings": SETTINGS,
        "system": SYSTEM, "suffix": SUFFIX, "timeout": args.timeout, "test_cases": CASES,
        "repeat_cases": sorted(STABILITY), "target_repeats": args.repeats,
        "endpoints": {key: endpoint_for(key) for _, key in selected},
    })
    if journal.is_file():
        snapshot = journal.with_suffix(".tmp")
        snapshot.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")
        snapshot.replace(journal)
    with journal.open("a", encoding="utf-8") as handle:
        for label, model in selected:
            plan = [("warmup", 1, CHECK)]
            plan.extend(("main", 1, case) for case in CASES)
            plan.extend(("repeat", repeat, case) for repeat in range(2, args.repeats + 1)
                        for case in CASES if case["id"] in STABILITY)
            for series, repeat, case in plan:
                if (model, series, case["id"], repeat) in seen:
                    continue
                row = attempt(base_url, label, model, case, series, repeat, args.timeout)
                rows.append(row)
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")
                handle.flush()
                status = row["error"]["kind"] if row["error"] else row["finish_reason"]
                print(f"{label} {series}:{case['id']}/{repeat} {row['seconds']:.2f} s "
                      f"{len(row['answer'])} chars {status}", flush=True)
    save_json(args.out / "calls.json", rows)
    save_csv(args.out / "calls.csv", rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default=os.environ.get("LLM_BASE_URL", "http://127.0.0.1:1235/v1"))
    parser.add_argument("--model", choices=[key for _, key in MODELS])
    parser.add_argument("--out", type=Path, default=Path("results") / "new-run")
    parser.add_argument("--timeout", type=int, default=180)
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--resume", action="store_true", help="продолжить при неизменных параметрах")
    try:
        run(parser.parse_args())
    except (HTTPError, URLError, TimeoutError) as exc:
        raise SystemExit(f"Проверка API не прошла: {exc}") from exc


if __name__ == "__main__":
    main()
