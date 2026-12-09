"""Локальный API и загрузка данных лабораторной работы."""

import hashlib
import json
import os
from pathlib import Path
from time import perf_counter
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
DEFAULT_URL = "http://127.0.0.1:1235"
ROLES = ("student", "operator")


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def read_lines(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8-sig").splitlines() if line.strip()]


def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def fingerprint():
    files = ("corpus.jsonl", "queries.jsonl", "long_sources.jsonl", "chunk_queries.jsonl", "plan.json")
    hashes = {}
    for name in files:
        path = DATA / name
        data = read_lines(path) if path.suffix == ".jsonl" else read(path)
        canonical = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        hashes[name] = hashlib.sha256(canonical).hexdigest()
    return hashes


def environment_url():
    return os.environ.get("LAB07_BASE_URL", DEFAULT_URL)


class Embedder:
    def __init__(self, base_url, settings, timeout=100):
        parsed = urlsplit(base_url)
        if (parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.query
                or parsed.fragment or parsed.path.rstrip("/") not in {"", "/v1"}):
            raise ValueError("Укажите URL локального сервера или его адрес /v1 без токена и параметров.")
        self.base_url = f"{parsed.scheme}://{parsed.netloc}"
        self.settings = settings
        self.timeout = timeout

    def encode(self, texts, role):
        if role not in {"document", "query"} or not texts or any(not text.strip() for text in texts):
            raise ValueError("Ожидаются непустые тексты для индекса или запроса.")
        prefix = self.settings[f"{role}_prefix"]
        body = {"model": self.settings["model"], "input": [prefix + text for text in texts]}
        headers = {"Content-Type": "application/json"}
        if token := os.environ.get("LLM_API_KEY"):
            headers["Authorization"] = f"Bearer {token}"
        request = Request(self.base_url + "/v1/embeddings",
                          data=json.dumps(body, ensure_ascii=False).encode("utf-8"), headers=headers)
        started = perf_counter()
        with urlopen(request, timeout=self.timeout) as response:
            data = json.load(response)
        latency_ms = (perf_counter() - started) * 1000
        ordered = sorted(data["data"], key=lambda item: item["index"])
        if [item["index"] for item in ordered] != list(range(len(texts))):
            raise ValueError("Модель вернула неполный или неоднозначный пакет.")
        vectors = np.asarray([item["embedding"] for item in ordered], dtype=np.float32)
        if vectors.ndim != 2 or vectors.shape[1] == 0 or not np.isfinite(vectors).all():
            raise ValueError("Некорректная матрица эмбеддингов.")
        norms = np.linalg.norm(vectors, axis=1, keepdims=True)
        if not np.isfinite(norms).all() or np.any(norms == 0):
            raise ValueError("Невозможно нормализовать полученные векторы.")
        return vectors / norms, {"ms": latency_ms, "count": len(texts), "dimension": vectors.shape[1],
                                "served_model": data.get("model"), "usage": data.get("usage")}


def plan_settings(profile, model_override=None):
    settings = read(DATA / "plan.json")["profiles"][profile].copy()
    if model_override:
        settings["model"] = model_override
    return settings
