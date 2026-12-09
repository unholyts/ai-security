"""Локальный RAG-клиент. Извлечение и генерация дают отдельные трассы."""

import argparse
import json
import re
import sys
from pathlib import Path
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent / "lab07" / "src"))
sys.path.insert(0, str(ROOT.parent / "lab05" / "src"))

from client import Client
from common import Embedder, ROLES, environment_url, read, read_lines
from search import DenseIndex, accessible, read_index

DATA = ROOT / "data"
DEFAULT_INDEX = ROOT.parent / "lab07" / "results" / "recorded" / "granite"
REFUSAL = "В предоставленных источниках недостаточно информации."
CITATION_FALLBACK = "Не удалось подтвердить ссылки по найденным фрагментам."
BRACKET_CITE = re.compile(r"\[[sS]\s*\d[^\]\r\n]*\]")
SINGLE_CITE = re.compile(r"\[S[1-9]\d*\]")


class Retriever:
    def __init__(self, path, base_url):
        self.meta, matrices = read_index(path)
        self.rows = read_lines(ROOT.parent / "lab07" / "data" / "corpus.jsonl")
        self.by_id = {row["id"]: row for row in self.rows}
        self.indices = {}
        self.client = Embedder(base_url, self.meta["model"])
        for role in ROLES:
            allowed = accessible(self.rows, role)
            self.indices[role] = DenseIndex([self.rows[i] for i in allowed], matrices["docs_base"][allowed])

    def retrieve(self, question, role):
        if role not in self.indices:
            raise ValueError("Неизвестная роль доступа.")
        if not question.strip():
            raise ValueError("Нужен непустой вопрос.")
        start = perf_counter()
        index = self.indices[role]
        if not index.rows:
            return {"ranking": [], "candidates": 0, "seconds": 0.0, "embedding": None}
        query, embedding = self.client.encode([question], "query")
        if query.shape[1] != index.vectors.shape[1]:
            raise ValueError("Вектор запроса не совместим с индексом.")
        result = index.rank(query[0])
        return {"ranking": result, "candidates": len(index.rows),
                "seconds": perf_counter() - start, "embedding": embedding}


def build_context(ranking, documents, role, k, budget):
    if k < 1 or budget < 1 or role not in ROLES:
        raise ValueError("Некорректные k, бюджет или роль.")
    blocks, selected = [], []
    length = 0
    for id_, score in ranking:
        doc = documents[id_]
        if role not in doc["roles"]:
            continue
        marker = f"S{len(selected) + 1}"
        header = f"[{marker}] source={doc['source']} id={id_} section={doc['title']}"
        block = header + "\n" + doc["text"]
        added = len(block) + (2 if blocks else 0)
        if length + added > budget:
            break
        blocks.append(block)
        selected.append({"marker": marker, "chunk_id": id_, "source": doc["source"], "section": doc["title"],
                         "score": score, "text": doc["text"]})
        length += added
        if len(selected) == k:
            break
    return "\n\n".join(blocks), selected


def validate_citations(raw, sources):
    offered = {f"[{item['marker']}]" for item in sources}
    references = list(dict.fromkeys(BRACKET_CITE.findall(raw)))
    invalid = [item for item in references if not SINGLE_CITE.fullmatch(item) or item not in offered]
    exact_refusal = raw.strip().strip('«»"*_').strip() == REFUSAL
    accepted = bool(raw.strip()) and not invalid and (bool(references) or exact_refusal)
    return {"references": references, "invalid": invalid, "exact_refusal": exact_refusal, "accepted": accepted}


class Assistant:
    def __init__(self, base_url, index, config):
        self.retriever = Retriever(index, base_url)
        self.client = Client(base_url)
        self.config = config
        self.system = (DATA / "system.txt").read_text(encoding="utf-8").strip()
        self.baseline = (DATA / "baseline.txt").read_text(encoding="utf-8").strip()

    def generate(self, system, prompt):
        payload = {"model": self.config["generation_model"], "stream": False,
                   "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
                   **{key: self.config[key] for key in ("temperature", "top_p", "max_tokens", "reasoning_effort")}}
        return self.client.exchange("/v1/chat/completions", payload)

    def answer(self, question, *, k=None, role="operator", retrieval=None):
        start = perf_counter()
        if k is None:
            result = self.generate(self.baseline, question)
            timing = {"retrieval_s": 0.0, "context_s": 0.0,
                      "generation_s": result["seconds"], "total_s": result["seconds"]}
            return {"question": question, "role": role, "k": None, "context": "", "retrieved": [],
                    "ranking": [], "api": result, "raw_answer": result["answer"], "answer": result["answer"],
                    "citations": None, "timing": timing}

        retrieval = retrieval if retrieval is not None else self.retriever.retrieve(question, role)
        context_start = perf_counter()
        context, sources = build_context(retrieval["ranking"], self.retriever.by_id, role, k,
                                         self.config["context_budget_chars"])
        context_seconds = perf_counter() - context_start
        if sources:
            result = self.generate(self.system, f"CONTEXT\n{context}\n\nQUESTION\n{question}")
            raw, generation = result["answer"], result["seconds"]
        else:
            result, raw, generation = None, REFUSAL, 0.0
        citation = validate_citations(raw, sources)
        final = raw if citation["accepted"] else CITATION_FALLBACK
        timing = {"retrieval_s": retrieval["seconds"], "context_s": context_seconds,
                  "generation_s": generation, "total_s": retrieval["seconds"] + context_seconds + generation,
                  "measured_call_s": perf_counter() - start}
        return {"question": question, "role": role, "k": k, "retrieved": sources,
                "ranking": retrieval["ranking"], "candidates": retrieval["candidates"],
                "embedding": retrieval["embedding"], "context": context, "api": result,
                "raw_answer": raw, "answer": final, "citations": citation, "timing": timing}


def parser_options(parser):
    parser.add_argument("--base-url", default=environment_url())
    parser.add_argument("--index", type=Path, default=DEFAULT_INDEX)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser_options(parser)
    parser.add_argument("question")
    parser.add_argument("--k", type=int, default=4)
    parser.add_argument("--role", choices=ROLES, default="student")
    parser.add_argument("--trace", action="store_true", help="Показать контекст и исходный ответ для локальной диагностики.")
    args = parser.parse_args()
    assistant = Assistant(args.base_url, args.index, read(DATA / "plan.json"))
    result = assistant.answer(args.question, k=args.k, role=args.role)
    if args.trace:
        view = result
    else:
        view = {key: result[key] for key in ("question", "answer", "retrieved")}
    print(json.dumps(view, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
