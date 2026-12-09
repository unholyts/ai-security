"""Контроль уточнённой инструкции прототипа и повтор задания на код."""

import argparse
from pathlib import Path

from client import Client, GEMMA, connection_options
from normalize import normalize, validate
from run import ROOT, read, write

EXTRA = [
    {"id": "P06", "text": "Отдел эксплуатации завёл заявку Z-8: переименовать папку с презентациями. "
                         "Приоритет не назначен. В прошлом похожая задача была срочной.",
     "expected": {"ticket_id": "Z-8", "department": "эксплуатация", "priority": None,
                  "request": "переименовать папку с презентациями"}},
    {"id": "P07", "text": "Высокий приоритет заявки A-3 для команды обучения. Требуется исправить опечатку в расписании.",
     "expected": {"ticket_id": "A-3", "department": "команда обучения", "priority": "high",
                  "request": "исправить опечатку в расписании"}},
]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    connection_options(parser)
    parser.add_argument("--out", type=Path, default=ROOT / "results" / "new-supplement")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    client = Client(args.base_url)
    proto = []
    for fixture in read(ROOT / "data" / "fixtures.json") + EXTRA:
        result = normalize(client, args.model, fixture["text"])
        row = {**fixture, **result}
        try:
            row["validated"] = validate(result["answer"])
        except ValueError as exc:
            row["validation_error"] = str(exc)
        proto.append(row)
        write(args.out / "prototype_v2.json", proto)
        print(fixture["id"], result["seconds"], flush=True)

    plan = read(ROOT / "data" / "plan.json")
    code = next(case for case in read(ROOT / "data" / "cases.json") if case["id"] == "T05")
    prompt = (code["prompt"] + "\nСначала найди кандидаты регулярным выражением с проверкой обеих границ. "
              "Валидность проверь через ipaddress.IPv4Address. Без комментариев, документации и Markdown.")
    outputs = []
    for model in plan["remote_models"].values():
        response = client.chat(model, prompt, system=plan["system"], max_tokens=430,
                               reasoning="off" if model == GEMMA else None)
        outputs.append({"model": model, **response})
        write(args.out / "code_followup.json", outputs)
        print(model, response["seconds"], flush=True)


if __name__ == "__main__":
    main()
