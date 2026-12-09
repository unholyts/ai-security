"""Подключить Gemma из ЛР8 к фиксированным результатам поиска."""

import argparse
import json
import sys
from pathlib import Path

from prepare_chunks import ROOT, REPO, DEFAULT_OUT, inputs, signature, stamp, read, read_lines, write, environment_url

sys.path.insert(0, str(REPO / "lab08" / "src"))
from rag import Assistant, REFUSAL, CITATION_FALLBACK, DEFAULT_INDEX, validate_citations


def schedule(plan, queries, selected):
    main = []
    for i, question in enumerate(queries):
        chosen = selected["generated"] if question["id"] in plan["answerable_for_generation"] else (
            selected["main"] if not question["relevant"] else [])
        if chosen:
            shift = i % len(chosen)
            main.extend((config, question["id"], 1) for config in chosen[shift:] + chosen[:shift])
    return [*main, *((config, q, i) for i in range(2, 2 + plan["repeat_count"])
                      for q in plan["repeated_questions"] for config in selected["main"])]


def run(out, base_url):
    plan, _, queries = inputs()
    answer_plan = read(REPO / plan["generation_plan"])
    app = Assistant(base_url, DEFAULT_INDEX, answer_plan)
    selected = read(out / "selection.json")
    search = read_lines(out / "search_runs.jsonl")
    cached = {(r["experiment_id"], r["question_id"]): r for r in search}
    schedule_rows = schedule(plan, queries, selected)
    meta = {"schedule": schedule_rows, "selection": selected,
            "generation_plan": answer_plan, "prompt_version": plan["prompt_version"], "system": app.system,
            "search_signature": signature([{"experiment_id": r["experiment_id"], "question_id": r["question_id"],
                                             "context": r["context"]} for r in search]),
            "base_url": app.client.base_url}
    journal, config_path = (out / name for name in ("answer_runs.jsonl", "generation.json"))
    if config_path.exists():
        old = read(config_path)
        if signature(meta) != signature({key: value for key, value in old.items()
                                         if key not in {"started_at", "warmup"}}):
            raise ValueError("Контекст или настройки изменились. Укажите новую папку эксперимента.")
        stored = read_lines(journal) if journal.exists() else []
    else:
        if journal.exists():
            raise ValueError("Журнал существует без конфигурации.")
        started = stamp()
        warm = app.generate("Отвечай кратко.", "Напиши «Готово» для проверки API.")
        write(config_path, {**meta, "started_at": started, "warmup": warm})
        stored = []
    done = {r["id"] for r in stored}
    if len(done) != len(stored):
        raise ValueError("Журнал содержит повторяющиеся строки.")
    if not (out / "legacy_smoke.json").exists():
        prompt = read_lines(REPO / "lab08" / "data" / "questions.jsonl")[0]
        old = app.answer(prompt["question"], k=4, role=plan["role"])
        write(out / "legacy_smoke.json", old)
    for config, qid, repetition in schedule_rows:
        key = f"{config}/{qid}/{repetition}"
        if key in done:
            continue
        row = cached[config, qid]
        if row["offered"]:
            raw = app.generate(app.system, f"CONTEXT\n{row['context']}\n\nQUESTION\n{row['question']}")
            text = raw["answer"]
        else:
            raw, text = None, REFUSAL
        citations = validate_citations(text, row["offered"])
        record = {"id": key, "experiment_id": config, "question_id": qid, "repeat": repetition,
                  "raw_answer": text, "answer": text if citations["accepted"] else CITATION_FALLBACK,
                  "citations": citations, "api": raw, "context_chars": len(row["context"]),
                  "rank_ms": row["rank_ms"], "embedding_ms": row["embedding_ms"]}
        with journal.open("a", encoding="utf-8") as file:
            file.write(json.dumps(record, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n")
        done.add(key)
        print(f"{len(done):2}/{len(schedule_rows)} {key} {raw['seconds'] if raw else 0:.2f} с", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--base-url", default=environment_url())
    args = parser.parse_args()
    run(args.out, args.base_url)
