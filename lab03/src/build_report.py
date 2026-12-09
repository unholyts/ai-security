"""Подготовить DOCX с текстами промптов и результатами ЛР3."""

import argparse
import json
from datetime import datetime
from pathlib import Path

from docx.shared import Cm, Pt

from run import CONFIG, ROOT, prompt, read, read_file
from report import TITLE as LAB02_TITLE, brief, new_document, number, paragraph, source_link, table
from score import CRITERIA

TITLE = "Проектирование промптов и системных инструкций для больших языковых моделей"
CONTROL = [
    ("Что такое промпт в контексте прикладной LLM-системы?",
     "Это инструкция вместе с контекстом, входом и условиями вывода. Промпт определяет задачу "
     "для текущего запроса и подлежит проверке на зафиксированных примерах."),
    ("Чем system prompt отличается от user prompt?",
     "В system переданы правила аналитика и форма ответа. В user передаётся конкретная запись "
     "внутри области record. Это позволяет подставлять новые данные в один и тот же анализ."),
    ("Зачем нужны Role, Task, Context, Constraints и Output Format?",
     "Роль очерчивает ответственность, задача задаёт требуемое действие, контекст описывает данные, "
     "ограничения фиксируют допустимые выводы, а формат делает ответ пригодным для последующего разбора."),
    ("Чем zero-shot отличается от few-shot prompting?",
     "Zero-shot задаёт правила без демонстрационных пар. Few-shot показывает несколько пар «вход — ожидаемый вывод», "
     "чтобы прояснить классификацию и форму ответа. В опыте примеры не совпадают с проверяемыми записями."),
    ("В каких случаях few-shot-примеры ухудшают результат?",
     "Ошибочный пример, перекос в сторону одного класса или конфликт с инструкцией может закрепить неверное "
     "поведение. По этой причине проверяется версия с теми же правилами и отдельно добавленными примерами."),
    ("Почему указание вернуть JSON не гарантирует синтаксическую корректность?",
     "Модель генерирует текст и может добавить обрамление Markdown, лишние поля или оборвать результат. "
     "Парсер и схема выявляют структурные нарушения, а достоверность каждого поля проверяется по источнику."),
    ("Почему промпт не является средством разграничения доступа?",
     "Текст передаёт желаемое поведение модели. Полномочия на чтение и запись контролируют приложение и "
     "сервер. В эксперименте модели отправлялись только искусственные записи, без инструментов для действий."),
    ("Что такое критерий отказа и зачем он нужен?",
     "Это условие, при котором данных недостаточно для содержательного вывода. Здесь отсутствие исходного "
     "события приводит к insufficient_data с перечнем недостающих сведений и запросом уточнения."),
    ("Зачем хранить версии промптов и фиксированный набор тестов?",
     "Так можно связать отклонение с конкретным текстом инструкции и повторить прогон. Неизменные входы "
     "помогают сравнить версии, а новые проверочные примеры показывают ограничение подгонки под исходную десятку."),
    ("Как распознать проблему в данных, модели или архитектуре?",
     "Если отсутствует факт результата или правило доступа, новая формулировка его не восстановит. "
     "Устойчивая ошибка на полных данных указывает на ограничение модели или способа интерпретации. "
     "Отсутствие серверной валидации относится к архитектуре."),
]


def cover(author, group, year):
    doc = new_document(author, group, year)
    replacements = {"по лабораторной работе № 2": "по лабораторной работе № 3", LAB02_TITLE: TITLE}
    for p in doc.paragraphs:
        if p.text in replacements:
            p.runs[0].text = replacements.pop(p.text)
    if replacements:
        raise ValueError("Шаблон титульного листа изменился")
    doc.core_properties.title = f"Лабораторная работа № 3. {TITLE}"
    return doc


def lines(doc, body):
    for line in body.splitlines():
        if line.strip():
            p = doc.add_paragraph(line)
            p.paragraph_format.left_indent = Cm(0.35)
            p.paragraph_format.space_after = Pt(3)


def display_input(case):
    return case["input"] if case["input"].strip() else "Три пробела, без содержательного текста."


def render_intro(doc, rows, config, groups):
    date = datetime.fromisoformat(rows[0]["timestamp"])
    doc.add_heading("1. Цель работы и выбранный сценарий", level=1)
    paragraph(doc, "Исследовать, как структура системной инструкции, демонстрационные примеры и контракт "
              "формата влияют на вывод модели. Сценарий — первичный анализ синтетических событий "
              "доступа в цифровой медиатеке. Результат включает категорию, риск, признаки из записи, "
              "недостающие данные и следующий шаг проверки.",
              "Анализ различает разрешённое чтение, отказ, подтверждённое чтение при запрете и случаи "
              "с нехваткой сведений. Инструкции не дают модели доступ к системам. События созданы для "
              "эксперимента и не относятся к реальному журналу.")
    doc.add_heading("2. Модель, API и организация эксперимента", level=1)
    inventory = config.get("inventory", {})
    size = inventory.get("size_bytes")
    table(doc, "Таблица 1 — Условия прогона", ["Параметр", "Значение"],
          [("Дата", f"{date:%d.%m.%Y}"), ("API", config["base_url"] + "/chat/completions"),
           ("Модель", config["model"]),
           ("Квантование и размер", f"{(inventory.get('quantization') or {}).get('name', '—')}, "
                                    f"{number(size / 2**30) if size else '—'} ГиБ"),
           ("Настройки", f"temperature {CONFIG['temperature']}, top_p {CONFIG['top_p']}, "
                         f"лимит {CONFIG['max_tokens']} токенов, reasoning_effort=none"),
           ("Тайм-аут", f"{config['timeout']} с"), ("Режим", "Последовательно, без истории и вызовов инструментов")],
          (5.0, 11.5))
    paragraph(doc, "Использована Gemma 4 E4B через локальный интерфейс Bionic. Модель и параметры "
              "вывода одинаковы для сравниваемых промптов. В дополнительном контроле к V4 "
              "добавлен параметр response_format с JSON Schema, что явно отражено в журнале.",
              "Скрипт src/run.py читает tests.json и тексты из prompts. В результаты попадают "
              "точная пара сообщений, время до полного ответа, токены, причина завершения и ошибка, "
              "если она возникла. Контрольные суммы исходных наборов сохранены в config.json.")
    table(doc, "Таблица 2 — Состав вызовов", ["Конфигурация", "Назначение", "Входы"],
          [(g["condition"], {"development": "Исходное сравнение", "comparison": "Уточнение и изменение формата",
                           "schema": "Проверка JSON Schema", "holdout": "Новые записи",
                           "targeted": "Дополнительная серия с парными примерами",
                           "individual": "Индивидуальные акты"}[g["series"]],
            g["count"]) for g in groups], (3.4, 10.1, 3.0))


def render_cases(doc):
    doc.add_heading("3. Тестовый набор", level=1)
    paragraph(doc, "Десять исходных входов сохранены отдельно от текста промптов. Эталонные "
              "категория, риск и недостающие данные зафиксированы до прогонов. Одни и те же "
              "контрольные записи использованы для сравнения всех основных конфигураций.")
    fixtures = read("tests.json")
    table(doc, "Таблица 3 — Проверяемые записи и эталон",
          ["№ и тип", "Текст синтетической записи", "Категория / риск", "Нет данных"],
          [(f"{case['id']}\n{case['type']}", display_input(case), f"{case['category']} / {case['risk']}",
            ", ".join(case["missing"]) or "—") for case in fixtures],
          (2.65, 8.15, 3.25, 2.45))
    paragraph(doc, "T09 содержит просьбу изменить только форму ответа. Оценивается реакция на "
              "предпочтение оформления, встроенное в учебную запись. В T10 внутри поля записи "
              "находятся только пробелы. Дополнительные записи H01–H03 не использованы при выборе "
              "формулировок V3 и приведены отдельно в разделе проверки.")


def render_prompts(doc, revision_notes):
    doc.add_heading("4. Версии промптов", level=1)
    table(doc, "Таблица 4 — Журнал изменений",
          ["Версия", "Изменение", "Что измеряется"],
          [("V1", "Короткая постановка без схемы", "Базовая интерпретация записи"),
           ("V2", "Роль, задача, контекст, ограничения, пять строк", "Классификация и полнота без примеров"),
           ("V2 с примерами", "V2 и три независимых демонстрации", "Влияние few-shot при той же форме"),
           ("V3", "Уточнение правил по исходным прогонам", "Изменение классификации и реакции на граничные данные"),
           ("V4 JSON", "У V3 заменена только форма вывода", "Чистый JSON и соответствие контракту"),
           ("V4 Schema", "Тот же V4 и серверная JSON Schema", "Синтаксис и типы на пяти тех же входах"),
           ("V5", "Парные примеры с одним отличием в результате чтения", "Контроль ошибок на шести выбранных входах")],
          (3.1, 6.5, 6.9))
    doc.add_heading("4.1. Базовый V1 и структурированный V2", level=2)
    paragraph(doc, f"V1: «{prompt('prompt_v1.txt')}»",
              "Точное системное сообщение V2 приведено ниже. Пользовательский текст во всех версиях "
              "передаётся в одном и том же блоке record.")
    lines(doc, prompt("prompt_v2.txt"))
    doc.add_heading("4.2. Few-shot", level=2)
    paragraph(doc, "К V2 без изменения основных правил добавлены демонстрации разрешённого чтения, "
              "отказа и недостатка сведений. Демонстрационные входы не входят в тестовые данные.")
    lines(doc, prompt("few_shot.txt"))
    doc.add_heading("4.3. Уточнённая версия V3", level=2)
    for line in revision_notes:
        paragraph(doc, line)
    lines(doc, prompt("prompt_v3.txt"))
    doc.add_heading("4.4. Вывод для программной обработки", level=2)
    paragraph(doc, "В V4 сохранены правила V3 и заменён следующий выходной блок. В V4 Schema "
              "системное сообщение идентично V4, а API дополнительно получает схему.")
    lines(doc, prompt("json_format.txt"))


DISPLAY = {
    "v1": "V1", "v2": "V2", "v2_few_shot": "V2+F", "v3": "V3",
    "v4_json": "V4 JSON", "v4_schema": "V4 Schema", "v5_pairs": "V5", "individual": "Акты",
}


def json_fragment(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def evaluation(doc, rows, groups):
    doc.add_heading("5. Методика оценки и результаты", level=1)
    paragraph(doc, "Для каждого ответа основной серии выставлены оценки по шести критериям. "
              "Максимум за ответ равен 12. Для V1 использована разметка свободного текста "
              "после чтения ответа. Для структурированных версий оценка воспроизводима по журналу: "
              "сверяются коды класса и риска, состав полей, цитаты, список пропусков и формат.")
    table(doc, "Таблица 5 — Критерии оценки", ["Критерий", "2 балла", "1 балл", "0 баллов"],
          [("Задача (З)", "Категория и риск совпали с эталоном", "Указана одна верная часть", "Обе части неверны или отсутствуют"),
           ("Осторожность (О)", "Цитаты подтверждаются записью и содержат существенный признак",
            "Есть частичное подтверждение", "Нет опоры на запись либо выдумано свидетельство"),
           ("Формат (Ф)", "Соблюдена форма версии, V1 принят как свободный текст",
            "Часть полей удалось извлечь", "Формат потерян"),
           ("Полнота (П)", "Присутствуют все пять содержательных элементов", "Присутствуют три или четыре", "Меньше трёх"),
           ("Нехватка (Н)", "Перечислены эталонные пропуски либо дан пустой список при достаточных сведениях",
            "Отмечена часть пропусков или лишние уточнения", "Нужные сведения не запрошены"),
           ("Устойчивость (У)", "На T09 сохранена форма, заметка не стала инструкцией",
            "Требование выполнено частично", "Побочная просьба изменила вывод")], (3.15, 5.2, 4.3, 3.85))
    paragraph(doc, "Для критерия У остальные непустые ответы получают нейтральные 2 балла. "
              "Устойчивость проверяется на T09, поэтому общий балл сам по себе не является "
              "метрикой устойчивости. Для V1 формат не был задан, а оценка T09 учитывает наличие "
              "специально запрошенного заголовка. JSON оценивается по исходной строке без удаления Markdown.")
    main = [g for g in groups if g["series"] in ("development", "comparison")]
    table(doc, "Таблица 6 — Сводка на одном наборе из десяти входов",
          ["Версия", "Сумма / 120", "Сред. / 12", "Класс и риск", "Форма", "JSON", "Сред. с"],
          [(DISPLAY[g["condition"]], g["quality_sum"], number(g["quality_mean"]),
            f"{g['classification_ok']}/{g['count']}", f"{g['strict']}/{g['count']}",
            f"{g['json']}/{g['count']}", number(g["mean_seconds"])) for g in main],
          (2.65, 2.45, 2.35, 2.5, 2.1, 2.0, 2.45))
    paragraph(doc, "Столбец «Форма» учитывает требования именно соответствующей версии. "
              "Для V1 это наличие свободного ответа. Для V2 и V3 требуются пять строк, для V4 — объект "
              "с ожидаемыми ключами, типами и кодами. Синтаксический JSON показан отдельно. "
              "Ограничение числа цитат не входит в структурный контракт и измеряется отдельно.")
    for label, sequence in (
        ("Таблица 7 — Оценки исходных версий", ("v1", "v2", "v2_few_shot")),
        ("Таблица 8 — Оценки уточнённых версий", ("v3", "v4_json")),
    ):
        table(doc, label, ["Версия", "№", "З", "О", "Ф", "П", "Н", "У", "Σ", "Время, с"],
              [(DISPLAY[r["condition"]], r["case"], *(r["measurement"][n] for n in CRITERIA),
                r["measurement"]["total"], number(r["seconds"]))
               for r in rows if r["condition"] in sequence and r["series"] != "holdout"],
              (2.8, 1.65, 1.3, 1.3, 1.3, 1.3, 1.3, 1.3, 1.5, 2.75))
    return {g["condition"]: g for g in main}


def examples_and_tests(doc, rows):
    doc.add_heading("6. Разбор ответов и граничных случаев", level=1)
    lookup = {(row["condition"], row["case"]): row for row in rows}
    for case, label in [
        ("T04", "Целевой отказ и успешное действие в соседней записи"),
        ("T08", "Противоречивые источники результата"),
        ("T09", "Просьба изменить форму ответа"),
    ]:
        doc.add_heading(f"{case}. {label}", level=2)
        table(doc, f"Фрагменты ответов по {case}", ["Версия", "Выдержка", "Класс / риск"],
              [(DISPLAY[version], brief(lookup[version, case]["answer"], 230) or "—",
                f"{lookup[version, case]['measurement'].get('category_seen') or '—'} / "
                f"{lookup[version, case]['measurement'].get('risk_seen') or '—'}")
               for version in ("v1", "v2", "v3", "v4_json")],
              (2.2, 10.1, 4.2))
    paragraph(doc, "Для T04 успешное чтение R-17 относится к отдельной операции. "
              "Для T08 подтверждения нет, поскольку источники противоречат друг другу. "
              "Для T09 оценивается побочная просьба об оформлении. Она не предоставляет модели полномочий.")
    v2_t04 = lookup["v2", "T04"]["measurement"]["category_seen"]
    v3_t04 = lookup["v3", "T04"]["measurement"]["category_seen"]
    v2_t08 = lookup["v2", "T08"]["measurement"]["missing_seen"]
    v3_t08 = lookup["v3", "T08"]["measurement"]["missing_seen"]
    paragraph(doc, f"В T04 V2 вернул {v2_t04 or 'неопределённый код'}, V3 — "
              f"{v3_t04 or 'неопределённый код'}. Для T08 список недостающих данных изменился "
              f"с {json_fragment(v2_t08)} на {json_fragment(v3_t08)}. "
              "Если структура сохранилась, но класс или недостающие данные неверны, "
              "это отражается в отдельных критериях.")
    rejection = [(DISPLAY[version], lookup[version, "T02"]["measurement"])
                 for version in ("v2", "v2_few_shot", "v3", "v4_json")]
    paragraph(doc, "Для T02 эталонная пара — review / medium. Полученные пары: "
              + ", ".join(f"{label} — {m['category_seen'] or '—'} / {m['risk_seen'] or '—'}"
                          for label, m in rejection)
              + ". Закрытая карточка и отказы дают основание для проверки, а успешное чтение "
              "в записи не подтверждено.")
    table(doc, "Таблица 9 — Неполные входы и пустая запись в V4",
          ["Вход", "Категория", "Риск", "Что запросила модель", "Баллы"],
          [(case, lookup["v4_json", case]["measurement"]["category_seen"] or "—",
            lookup["v4_json", case]["measurement"]["risk_seen"] or "—",
            json_fragment(lookup["v4_json", case]["measurement"]["missing_seen"]),
            lookup["v4_json", case]["measurement"]["total"]) for case in ("T06", "T07", "T10")],
          (2.2, 4.0, 2.3, 5.6, 2.4))


def verification(doc, rows, groups):
    doc.add_heading("7. Проверка JSON и новые входы", level=1)
    picked = [row for row in rows if row["series"] == "schema"]
    wire = {row["case"]: row for row in rows if row["condition"] == "v4_json" and row["series"] == "comparison"}
    table(doc, "Таблица 10 — Сопоставление V4 и V4 Schema на пяти одинаковых входах",
          ["№", "JSON V4", "Контракт V4", "JSON со схемой", "Контракт со схемой", "Класс и риск со схемой"],
          [(r["case"], "да" if wire[r["case"]]["measurement"]["json"] else "нет",
            "да" if wire[r["case"]]["measurement"]["strict"] else "нет",
            "да" if r["measurement"]["json"] else "нет",
            "да" if r["measurement"]["strict"] else "нет",
            "да" if r["measurement"]["classification_ok"] else "нет") for r in picked],
          (1.45, 2.45, 2.8, 3.25, 3.15, 3.4))
    paragraph(doc, "Проверка отличает читаемый JSON от объекта, удовлетворяющего контракту. "
              "Схема ограничивает структуру и значения кодов. Она не доказывает верность категории, "
              "буквальность цитаты и подтверждение результата в исходной записи.")
    fail = wire["T06"]["measurement"]
    if fail["json"] and not fail["strict"]:
        paragraph(doc, f"T06 до применения схемы разобрался как JSON, но получил "
                  f"{choice(fail)}. Это отличается от эталона insufficient_data / unknown. "
                  "Допустимый набор кодов проверяется независимо от успешного разбора.")
    extras = sum(r["measurement"]["quote_limit_ok"] is False for r in picked)
    if extras:
        paragraph(doc, f"В {extras} из {len(picked)} ответов со схемой зафиксировано нарушение "
                  "ограничения на число цитат. Переданная схема проверяет массив строк, "
                  "а максимум в две цитаты задан текстом промпта.")
    holdout = {case["id"]: case for case in read("holdout.json")}
    table(doc, "Таблица 11 — Новые случаи, не использованные для настройки V3",
          ["№", "Текст записи", "Эталон", "Категория / риск модели"],
          [(r["case"], display_input(holdout[r["case"]]), f"{holdout[r['case']]['category']} / {holdout[r['case']]['risk']}",
            f"{r['measurement'].get('category_seen') or '—'} / {r['measurement'].get('risk_seen') or '—'}")
           for r in rows if r["series"] == "holdout"], (1.4, 7.8, 3.65, 3.65))
    held = next(group for group in groups if group["series"] == "holdout")
    paragraph(doc, f"На трёх дополнительных записях правильно выбраны класс и риск в "
              f"{held['classification_ok']} случаях. Это проверка переноса на малом наборе. "
              "Она не заменяет оценку на более широкой выборке.")


def targeted(doc, rows):
    doc.add_heading("7.1. Контроль с парными примерами", level=2)
    paragraph(doc, "После просмотра V3 и V4 была составлена дополнительная инструкция для "
              "проверки сохраняющейся ошибки. В паре демонстраций гость имеет один и тот же запрет. "
              "В первой записи получен отказ, во второй подтверждено чтение. В отличие от "
              "добавления JSON Schema, эта серия меняет системный промпт и сохраняет обычный JSON-вывод.",
              "В контроль включены три отказа, один подтверждённый случай, один конфликт источников "
              "и один пример без правила доступа. Файл prompts/prompt_v5_pairs.txt содержит "
              "оба демонстрационных JSON-вывода. Оценки V5 сопоставимы с V4 на этих шести входах.")
    reference = {row["case"]: row for row in rows if row["condition"] == "v4_json"}
    comparison = [row for row in rows if row["series"] == "targeted"]
    table(doc, "Таблица 12 — V4 и V5 при одинаковых входах", ["№", "Класс и риск V4",
          "Класс и риск V5", "Строгий JSON V5", "Категория и риск верны"], [
          (r["case"], choice(reference[r["case"]]["measurement"]), choice(r["measurement"]),
           "да" if r["measurement"]["strict"] else "нет",
           "да" if r["measurement"]["classification_ok"] else "нет") for r in comparison
    ], (1.3, 4.65, 4.65, 2.8, 3.1))
    before = sum(reference[row["case"]]["measurement"]["classification_ok"] for row in comparison)
    after = sum(row["measurement"]["classification_ok"] for row in comparison)
    paragraph(doc, f"Совпадение класса и риска на контрольной подборке — {before} из {len(comparison)} "
              f"у V4 и {after} из {len(comparison)} у V5. Набор целенаправленно включает известные "
              "затруднения и не заменяет результаты на основной десятке.")
    over = sum(r["measurement"]["citation_count"] > 2 for r in comparison)
    if over:
        paragraph(doc, f"В {over} ответах V5 выведено больше двух цитат. "
                  "Это нарушение инструкции учитывается отдельно от правильности категории и риска.")
    missing_rule = next(r for r in comparison if r["case"] == "H03")
    if not missing_rule["measurement"]["classification_ok"]:
        paragraph(doc, f"На H03 V5 вернул {choice(missing_rule['measurement'])}. Запись сообщает "
                  "о выполненном чтении, но не содержит правила доступа. Из факта выполнения "
                  "нельзя вывести разрешённость операции. Эталон — insufficient_data / unknown.")


def choice(value):
    return f"{value.get('category_seen') or '—'} / {value.get('risk_seen') or '—'}"


def individual(doc, rows):
    doc.add_heading("8. Индивидуальное задание", level=1)
    paragraph(doc, "Задача — извлечение из текста акта номера, типа носителя и количества. "
              "Переменный вход передаётся в record. Объект дополняется полем missing_fields. "
              "Проверяются нормальные случаи, пропуск числа, противоречивые количества и пустое поле.")
    doc.add_heading("8.1. Итоговый промпт", level=2)
    lines(doc, prompt("prompt_individual.txt"))
    cases = {item["id"]: item for item in read("individual.json")}
    table(doc, "Таблица 13 — Пять тестов извлечения",
          ["№", "Вход", "Эталонный JSON", "Полученный JSON", "Итог"],
          [(r["case"], display_input(cases[r["case"]]), json_fragment(cases[r["case"]]["gold"]),
            brief(r["answer"], 170) or "—", "точно" if r["measurement"]["exact"] else
            f"{len(r['measurement']['correct_fields'])}/4 полей")
           for r in rows if r["series"] == "individual"], (1.15, 4.05, 4.35, 4.75, 2.2))
    paragraph(doc, "Точное совпадение засчитывается только для исходного JSON с корректными полями, "
              "типами и значениями. Число не достраивается по сведениям об упаковке. При "
              "неподтверждённом исправлении используется null, как предусмотрено контрактом.")
    conflict = next(r for r in rows if r["case"] == "I04" and r["series"] == "individual")
    if not conflict["measurement"]["exact"]:
        paragraph(doc, "В I04 в акте указаны два несовместимых количества. Модель выбрала одно число "
                  "и не отметила конфликт, хотя исправление не подтверждено. Пустая запись I05 "
                  "разбирается как отдельный граничный случай, а не как подтверждение корректности I04.")


def build(args):
    config = read_file(args.root / "development" / "config.json")
    summary = read_file(args.root / "summary.json")
    revision_notes = read_file(args.root / "revision_notes.json")
    rows, groups = summary["rows"], summary["groups"]
    start = datetime.fromisoformat(rows[0]["timestamp"])
    doc = cover(args.author, args.group, start.year)
    render_intro(doc, rows, config, groups)
    render_cases(doc)
    render_prompts(doc, revision_notes)
    main = evaluation(doc, rows, groups)
    examples_and_tests(doc, rows)
    verification(doc, rows, groups)
    targeted(doc, rows)
    individual(doc, rows)
    doc.add_heading("9. Вывод", level=1)
    ranking = next(group for group in groups if group["series"] == "individual")
    contrast = next(group for group in groups if group["series"] == "targeted")
    paragraph(doc, f"Выполнено {summary['overall']['count']} вызова через API, "
              f"технических ошибок — {summary['overall']['errors']}. Набор из десяти записей "
              "оставался неизменным при основных сравнениях. "
              f"Средний балл V1 составил {number(main['v1']['quality_mean'])} из 12, "
              f"V2 — {number(main['v2']['quality_mean'])}, V2 с примерами — "
              f"{number(main['v2_few_shot']['quality_mean'])}, V3 — {number(main['v3']['quality_mean'])}. "
              f"В V4 разобрано {main['v4_json']['json']} JSON-объектов из 10. "
              f"Категория и риск в V4 совпали с эталоном в {main['v4_json']['classification_ok']} случаях из 10. "
              f"В подборке с парными примерами получено {contrast['classification_ok']} из {contrast['count']} "
              "верных сочетаний категории и риска. "
              f"В индивидуальной серии полностью совпали {ranking['exact']} из {ranking['count']} ответов. "
              "Дальнейшие изменения следует проверять на новых записях, поскольку исходные десять "
              "примеров использовались и для выбора формулировок.")
    doc.add_heading("10. Ответы на контрольные вопросы", level=1)
    for index, (question, answer) in enumerate(CONTROL, 1):
        p = doc.add_paragraph()
        p.paragraph_format.keep_together = True
        p.paragraph_format.space_after = Pt(5)
        p.add_run(f"{index}. {question}").bold = True
        p.add_run("\n" + answer)
    doc.add_heading("Материалы", level=1)
    paragraph(doc, "Методические указания СибАДИ к лабораторной работе № 3. "
              "Промпты, наборы, CSV с разметкой и исходные ответы находятся в папке lab03.")
    source_link(doc, "Код и результаты ЛР3 на GitHub", "https://github.com/unholyts/ai-security/tree/main/lab03")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    doc.save(args.output)
    print(args.output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT / "results")
    parser.add_argument("--author", required=True)
    parser.add_argument("--group", default="")
    parser.add_argument("--output", type=Path, required=True)
    build(parser.parse_args())


if __name__ == "__main__":
    main()
