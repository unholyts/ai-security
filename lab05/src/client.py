"""HTTP-клиент локального Bionic/LM Studio и короткий интерактивный режим."""

import argparse
import json
import os
from time import perf_counter
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

DEFAULT_URL = "http://127.0.0.1:1235"
GEMMA = "google/gemma-4-e4b"


class Client:
    def __init__(self, base_url=DEFAULT_URL, timeout=120):
        parsed = urlsplit(base_url)
        if (parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username
                or parsed.query or parsed.fragment or parsed.path not in {"", "/", "/v1", "/v1/"}):
            raise ValueError("Нужен адрес сервера, например http://127.0.0.1:1235.")
        self.base_url = f"{parsed.scheme}://{parsed.netloc}"
        self.timeout = timeout

    def request(self, path, payload=None):
        headers = {"Content-Type": "application/json"}
        token = os.environ.get("LLM_API_KEY")
        if token:
            headers["Authorization"] = f"Bearer {token}"
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
        start = perf_counter()
        with urlopen(Request(self.base_url + path, data=raw, headers=headers), timeout=self.timeout) as response:
            body = json.load(response)
        return body, round(perf_counter() - start, 6)

    def models(self):
        return self.request("/api/v1/models")[0]["models"]

    def chat(self, model, text, *, system=None, temperature=0.1, top_p=0.9, max_tokens=300, reasoning=None):
        payload = {"model": model, "input": text, "temperature": temperature, "top_p": top_p,
                   "max_output_tokens": max_tokens, "stream": False, "store": False}
        if system is not None:
            payload["system_prompt"] = system
        if reasoning is not None:
            payload["reasoning"] = reasoning
        return self.exchange("/api/v1/chat", payload)

    def exchange(self, endpoint, payload):
        raw, seconds = self.request(endpoint, payload)
        if endpoint == "/api/v1/chat":
            message = "\n".join(x["content"] for x in raw["output"] if x["type"] == "message")
        else:
            message = raw["choices"][0]["message"]["content"] or ""
        return {"endpoint": endpoint, "request": payload, "response": raw, "seconds": seconds, "answer": message}


def connection_options(parser):
    parser.add_argument("--base-url", default=os.environ.get("LM_BASE_URL", DEFAULT_URL))
    parser.add_argument("--model", default=GEMMA)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    connection_options(parser)
    parser.add_argument("prompt", nargs="?")
    parser.add_argument("--temperature", type=float, default=0.1)
    args = parser.parse_args()
    client = Client(args.base_url)

    def send(prompt):
        result = client.chat(args.model, prompt, temperature=args.temperature,
                             reasoning="off" if args.model == GEMMA else None)
        stats = result["response"].get("stats", {})
        print(result["answer"])
        print(f"API: {result['seconds']:.3f} с, {stats.get('total_output_tokens', '—')} токенов, "
              f"{stats.get('tokens_per_second', '—')} токен/с")

    if args.prompt:
        send(args.prompt)
        return
    print("Локальный диалог. Пустая строка завершает работу. Каждый запрос независим.")
    while True:
        try:
            prompt = input("> ").strip()
        except EOFError:
            break
        if not prompt:
            break
        send(prompt)


if __name__ == "__main__":
    main()
