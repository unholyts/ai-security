"""Общий последовательный эксперимент локальной и облачной LLM."""
import argparse
import ctypes
import hashlib
import json
import os
import platform
import threading
import time
import urllib.error
from datetime import datetime
from pathlib import Path
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "results" / "recorded"


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def signature(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def request(url, body=None, token=None, timeout=100):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    with urlopen(Request(url, data=data, headers=headers), timeout=timeout) as response:
        return json.load(response)


class Memory(ctypes.Structure):
    _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong),
                *[(name, ctypes.c_ulonglong) for name in
                  ("total", "available", "page_total", "page_available", "virtual_total", "virtual_available", "extended")]]


class Monitor:
    """Системные CPU/RAM именно клиента, где запущен скрипт."""
    def __init__(self):
        self.stop = threading.Event()
        self.rows = []
        self.previous = None
        self.phase = "setup"

    def snapshot(self):
        memory = Memory()
        memory.length = ctypes.sizeof(memory)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(memory)):
            raise OSError("Не удалось измерить память Windows.")
        idle, kernel, user = (ctypes.c_ulonglong() for _ in range(3))
        if not ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
            raise OSError("Не удалось измерить CPU Windows.")
        current = (idle.value, kernel.value + user.value)
        cpu = None
        if self.previous is not None:
            di, dt = (x - y for x, y in zip(current, self.previous, strict=True))
            if dt > 0:
                cpu = max(0, min(100, 100 * (1 - di / dt)))
        self.previous = current
        return {"timestamp": datetime.now().astimezone().isoformat(timespec="seconds"),
                "phase": self.phase, "client_cpu_percent": cpu, "client_ram_used_gib": (memory.total - memory.available) / 2**30,
                "client_ram_total_gib": memory.total / 2**30}

    def sample(self):
        try:
            while not self.stop.is_set():
                self.rows.append(self.snapshot())
                self.stop.wait(.5)
        except OSError as exc:
            self.rows.append({"measurement_error": str(exc)})

    def __enter__(self):
        self.thread = threading.Thread(target=self.sample, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.stop.set()
        self.thread.join()


def exchange(plan, side, case, timeout):
    cfg = plan[side]
    payload = {"model": cfg["model"], "messages": [
        {"role": "system", "content": plan["system"]}, {"role": "user", "content": case["prompt"]}],
        "temperature": plan["temperature"], "top_p": plan["top_p"], "max_tokens": plan["max_tokens"],
        "stream": False}
    if side == "local":
        payload["reasoning_effort"] = cfg["reasoning_effort"]
    token = os.environ.get(cfg.get("key_env", "LOCAL_API_KEY"))
    start = time.perf_counter()
    result = {"request": payload, "answer": "", "error": None}
    try:
        raw = request(cfg["url"] + "/chat/completions", payload, token, timeout)
        message = raw["choices"][0]["message"]
        result.update(answer=message.get("content") or "", usage=raw.get("usage", {}),
                      finish_reason=raw["choices"][0]["finish_reason"], served_model=raw.get("model"),
                      response_id=raw.get("id"), provider=raw.get("provider"))
        if not result["answer"]:
            result["error"] = "empty_visible_answer"
    except urllib.error.HTTPError as error:
        # Keep the HTTP code. Provider error bodies may carry account identifiers.
        result.update(error=f"http_{error.code}", retry_after=error.headers.get("Retry-After"))
    except (OSError, ValueError, KeyError, IndexError, TypeError) as error:
        result.update(error=type(error).__name__)
    result["seconds"] = time.perf_counter() - start
    return result


def schedule(plan, cases):
    for i, case in enumerate(cases):
        for repeat in range(1, 4 if case["id"] in plan["repeats"] else 2):
            order = ("local", "cloud") if (i + repeat) % 2 else ("cloud", "local")
            for side in order:
                yield case, repeat, side


def run(out):
    plan = read(ROOT / "configs" / "plan.json")
    cases = read(ROOT / "data" / "cases.json")
    digest = signature([plan, cases])
    out.mkdir(parents=True, exist_ok=True)
    if not os.environ.get(plan["cloud"]["key_env"]):
        raise ValueError("Нужен OPENROUTER_API_KEY в окружении.")
    metadata = out / "environment.json"
    old = read(metadata) if metadata.exists() else None
    if old and old["signature"] != digest:
        raise ValueError("Исходные задания или план изменились.")
    done = {}
    file = out / "calls.jsonl"
    if file.exists():
        for line in file.read_text(encoding="utf-8").splitlines():
            item = json.loads(line)
            done[item["id"]] = item
    if not old:
        catalog = request("https://openrouter.ai/api/v1/models")
        selected = next(m for m in catalog["data"] if m["id"] == plan["cloud"]["model"])
        if any(float(selected["pricing"][p]) != 0 for p in ("prompt", "completion")):
            raise ValueError("Выбранная модель перестала быть бесплатной.")
        write(out / "cloud_model.json", selected)
        local = request(plan["local"]["url"].removesuffix("/v1") + "/api/v1/models")
        selected_local = [m for m in local["models"] if m.get("key") == plan["local"]["model"]]
        smoke = {}
        for side in ("local", "cloud"):
            smoke[side] = exchange(plan, side, {"prompt": "Ответь одним словом: готов."}, 120)
            print("warmup", side, smoke[side].get("error"), flush=True)
            if smoke[side]["error"]:
                write(out / "warmup_failure.json", smoke)
                raise RuntimeError("Пробный запрос не завершён.")
        write(metadata, {"signature": digest, "started_at": datetime.now().astimezone().isoformat(timespec="seconds"),
                         "python": platform.python_version(), "platform": platform.platform(),
                         "local_models": selected_local, "warmup": smoke,
                         "cloud_catalog_date": datetime.now().astimezone().isoformat(),
                         "telemetry_scope": "Windows CPU/RAM клиента. GPU/RAM узла LM Link через API не измеряются.",
                         "remote_host": {"os": "Windows", "gpu": "RX 6600", "vram_gib": 8, "ram_gib": 16,
                                         "source": "Сведения владельца, текущая аппаратная телеметрия не доступна."}})
    previous_cloud = 0
    with Monitor() as monitor, file.open("a", encoding="utf-8", newline="\n") as stream:
        monitor.phase = "idle"
        time.sleep(2)
        for case, repeat, side in schedule(plan, cases):
            id_ = f"{case['id']}/{side}/{repeat}"
            if id_ in done:
                continue
            if side == "cloud":
                time.sleep(max(0, plan["min_cloud_interval_s"] - (time.monotonic() - previous_cloud)))
            monitor.phase = side
            started = datetime.now().astimezone().isoformat(timespec="seconds")
            attempts = []
            for attempt in range(2):
                result = exchange(plan, side, case, plan["timeout_s"])
                attempts.append(result)
                if side == "cloud":
                    previous_cloud = time.monotonic()
                if result["error"] not in {"http_429", "http_502", "http_503", "http_504"} or attempt:
                    break
                monitor.phase = "retry_wait"
                time.sleep(6)
                monitor.phase = side
            record = {"id": id_, "case_id": case["id"], "type": case["type"], "side": side,
                      "repeat": repeat, "started_at": started, "attempts": attempts, **result,
                      "total_attempt_s": sum(a["seconds"] for a in attempts)}
            stream.write(json.dumps(record, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n")
            stream.flush()
            print(id_, result["error"] or result["finish_reason"], f'{result["seconds"]:.2f} с', flush=True)
            if result["error"] in {"http_401", "http_402", "http_403"}:
                break
        monitor.phase = "idle"
        time.sleep(2)
    prior = read(out / "client_resources.json") if (out / "client_resources.json").exists() else []
    write(out / "client_resources.json", prior + monitor.rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=OUT)
    run(parser.parse_args().out)
