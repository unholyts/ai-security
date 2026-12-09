"""Выполнить план ЛР2 через Chat Completions и сохранить исходные ответы."""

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

from design import MODEL, build_plan, build_validation_plan

ROOT = Path(__file__).resolve().parents[1]


def request(url, timeout, data=None):
    headers = {"Content-Type": "application/json"}
    token = os.environ.get("LLM_API_KEY")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    payload = None if data is None else json.dumps(data, ensure_ascii=False).encode("utf-8")
    with urlopen(Request(url, data=payload, headers=headers), timeout=timeout) as response:
        return json.load(response)


def save_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def execute(base_url, model, item, timeout):
    payload = {"model": model, "messages": item["messages"], **item["settings"]}
    row = {**item, "model": model, "request": payload,
           "timestamp": datetime.now().astimezone().isoformat(timespec="seconds"),
           "answer": "", "error": None, "finish_reason": None, "usage": {}, "reasoning_chars": 0}
    started = time.perf_counter()
    try:
        response = request(f"{base_url}/chat/completions", timeout, payload)
        choice = response["choices"][0]
        message = choice["message"]
        row.update(answer=message.get("content") or "", usage=response.get("usage") or {},
                   reasoning_chars=len(message.get("reasoning_content") or ""),
                   finish_reason=choice.get("finish_reason"), served_model=response.get("model"))
    except HTTPError as exc:
        row["error"] = {"kind": "http", "status": exc.code,
                        "summary": exc.read(1000).decode("utf-8", errors="replace")}
    except (URLError, TimeoutError) as exc:
        row["error"] = {"kind": "connection", "summary": str(exc)}
    except (IndexError, KeyError, TypeError, ValueError) as exc:
        row["error"] = {"kind": "response", "summary": str(exc)}
    row["seconds"] = round(time.perf_counter() - started, 4)
    return row


def export_rows(out, rows):
    save_json(out / "calls.json", rows)
    fields = ("id", "series", "condition", "repeat", "model", "temperature", "top_p", "max_tokens",
              "format", "seconds", "finish_reason", "prompt_tokens", "completion_tokens", "reasoning_tokens",
              "answer", "error")
    with (out / "calls.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            settings, usage = row["settings"], row["usage"]
            values = {key: row.get(key) for key in fields}
            values.update(temperature=settings.get("temperature"), top_p=settings.get("top_p"),
                          max_tokens=settings.get("max_tokens"),
                          format=settings.get("response_format", {}).get("type"),
                          prompt_tokens=usage.get("prompt_tokens"),
                          completion_tokens=usage.get("completion_tokens"),
                          reasoning_tokens=(usage.get("completion_tokens_details") or {}).get("reasoning_tokens"),
                          error=json.dumps(row["error"], ensure_ascii=False) if row["error"] else "")
            writer.writerow(values)


def run(args):
    base_url = args.base_url.rstrip("/")
    address = urlsplit(base_url)
    if address.scheme not in {"http", "https"} or not address.hostname or address.username or address.query:
        raise SystemExit("Укажите HTTP(S)-адрес API без логина и параметров. Ключ задаётся через LLM_API_KEY.")
    plan = build_validation_plan() if args.validation else build_plan()
    args.out.mkdir(parents=True, exist_ok=True)
    journal = args.out / "calls.jsonl"
    config_path = args.out / "config.json"
    settings = {"base_url": base_url, "model": args.model, "timeout": args.timeout, "plan": plan}
    rows = []
    if journal.exists():
        if not args.resume:
            raise SystemExit("Журнал уже существует. Укажите новый --out или используйте --resume.")
        stored = json.loads(config_path.read_text(encoding="utf-8"))
        if any(stored[key] != value for key, value in settings.items()):
            raise SystemExit("Условия продолжения не совпадают с исходным экспериментом.")
        rows = [json.loads(line) for line in journal.read_text(encoding="utf-8").splitlines()]
    else:
        available = request(f"{base_url}/models", args.timeout)
        if args.model not in {model["id"] for model in available["data"]}:
            raise SystemExit("Указанная модель отсутствует в /v1/models.")
        try:
            inventory = request(f"{base_url.removesuffix('/v1')}/api/v1/models", args.timeout)
            settings["inventory"] = next(({
                key: model.get(key) for key in ("key", "display_name", "format", "quantization",
                                                "size_bytes", "capabilities")
            } for model in inventory.get("models", []) if model.get("key") == args.model), {})
        except (HTTPError, URLError, TimeoutError, ValueError):
            settings["inventory"] = {}
        save_json(config_path, settings)
    observed = {row["id"] for row in rows}
    with journal.open("a", encoding="utf-8") as handle:
        for item in plan:
            if item["id"] in observed:
                continue
            row = execute(base_url, args.model, item, args.timeout)
            rows.append(row)
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
            handle.flush()
            status = row["error"]["kind"] if row["error"] else row["finish_reason"]
            print(f"{row['id']}  {row['seconds']:.2f} s  {len(row['answer'])} chars  {status}", flush=True)
    export_rows(args.out, rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default=os.environ.get("LLM_BASE_URL", "http://127.0.0.1:1235/v1"))
    parser.add_argument("--model", default=os.environ.get("LAB02_MODEL", MODEL))
    parser.add_argument("--out", type=Path, default=ROOT / "results" / "new-run")
    parser.add_argument("--timeout", type=int, default=180)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--validation", action="store_true", help="проверить уточнённый system prompt")
    try:
        run(parser.parse_args())
    except (HTTPError, URLError, TimeoutError) as exc:
        raise SystemExit(f"API недоступен на этапе подготовки: {exc}") from exc


if __name__ == "__main__":
    main()
