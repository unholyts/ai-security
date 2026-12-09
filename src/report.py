"""Собрать отчёт ЛР1 из сохранённых данных и проверенных оценок."""

import argparse
import re
from datetime import datetime
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.opc.constants import RELATIONSHIP_TYPE
from docx.shared import Cm, Pt, RGBColor

from analyze import CRITERIA, parse_json
from cases import CASES

TITLE = "Первое знакомство с большими языковыми моделями через API"

QUESTIONS = [
    ("Что такое API и зачем он нужен в AI-приложении?",
     "API задаёт правила, по которым программа отправляет сообщения модели и получает ответ. "
     "Один и тот же протокол позволяет встроить генерацию в приложение, измерять время и сохранять результаты."),
    ("Чем вызов API отличается от работы в чате?",
     "В чате запросы вводятся вручную, а интерфейс может добавлять историю и настройки. "
     "Клиент API явно задаёт сообщения и параметры, получает идентификатор модели, статистику и статус ошибки."),
    ("Какова роль системного сообщения?",
     "Оно задаёт общие правила поведения, например краткость и язык. Строгий формат всё равно проверяет "
     "приложение. В Т04 одинаковая системная инструкция не гарантировала чистый JSON."),
    ("Почему одного запроса недостаточно для сравнения?",
     "У моделей разные сильные стороны. Правильный JSON не гарантирует понимания зависимостей задач "
     "или безопасных рекомендаций. Нужен набор разнообразных заранее размеченных заданий."),
    ("Почему ответы на один запрос могут различаться?",
     "При ненулевой temperature механизм выборки может выбрать другие токены. Также влияют шаблон "
     "диалога, квантование и версия сервера. Разные тексты могут выполняться по одной и той же схеме."),
    ("Что такое latency и почему она важна?",
     "Это время от начала до окончания измеряемого этапа. Здесь замерена сквозная задержка до получения "
     "полного ответа, включая сеть, ожидание на сервере и генерацию."),
    ("Почему ключ нельзя хранить в публичном коде?",
     "Ключ даёт доступ к сервису от имени владельца. Он может остаться в истории Git после удаления файла. "
     "Ключ передаётся через переменную окружения и при утечке подлежит замене."),
    ("Какие данные требуют ограничений при передаче внешней LLM?",
     "Учётные данные, персональные сведения, внутренние документы и секреты передают только при наличии "
     "оснований и согласованных мер защиты. В эксперименте использованы вымышленные записи."),
    ("Какие метрики классического машинного обучения применимы?",
     "Accuracy, Precision и Recall подходят для классификации с размеченными классами. "
     "Для объяснений, писем и кода дополнительно оценивают правильность фактов, формат и пригодность "
     "решения в рамках задания."),
    ("Почему высокая скорость не гарантирует качество?",
     "Скорость измеряет работу выбранной конфигурации, а корректность проверяется по эталону. "
     "Быстрый неверный ответ требует доработки и может увеличить общее время решения задачи."),
    ("Какие ошибки API нужно обрабатывать?",
     "Возможны недоступность сервера, тайм-аут, ошибки авторизации, ограничения количества запросов "
     "и неверный формат ответа. Клиент записывает причину, продолжает серию и отличает ошибку "
     "транспорта от неверного ответа самой модели."),
    ("Какие критерии важны при корпоративном выборе модели?",
     "Стоит учесть защиту данных, ресурсы, стоимость, языки, устойчивость JSON, лицензирование, "
     "повторяемость и работу под ожидаемой нагрузкой. Значимость критериев зависит от сценария."),
]


def new_document(author, student_group, year):
    doc = Document()
    doc.core_properties.author = author
    doc.core_properties.title = f"Лабораторная работа № 1. {TITLE}"
    section = doc.sections[0]
    section.page_width, section.page_height = Cm(21), Cm(29.7)
    section.left_margin, section.right_margin = Cm(3), Cm(1.5)
    section.top_margin, section.bottom_margin = Cm(2), Cm(2)
    section.different_first_page_header_footer = True
    for name in ("Normal", "Title", "Heading 1", "Heading 2", "Caption", "Footer", "List Bullet"):
        style = doc.styles[name]
        style.font.name = "Times New Roman"
        style.font.color.rgb = RGBColor.from_string("000000")
        style.font.size = Pt({"Title": 18, "Heading 1": 15, "Heading 2": 13,
                              "Caption": 10, "Footer": 10}.get(name, 12))
        fonts = style.element.get_or_add_rPr().rFonts
        for key in ("asciiTheme", "hAnsiTheme", "eastAsiaTheme", "cstheme"):
            fonts.attrib.pop(qn(f"w:{key}"), None)
        for key in ("ascii", "hAnsi", "eastAsia", "cs"):
            fonts.set(qn(f"w:{key}"), "Times New Roman")
        style.paragraph_format.line_spacing = 1.13
        style.paragraph_format.space_after = Pt(6)
    doc.styles["Caption"].paragraph_format.keep_with_next = True
    doc.styles["Heading 2"].paragraph_format.space_before = Pt(7)
    for border in doc.styles["Title"].element.xpath("./w:pPr/w:pBdr/w:bottom"):
        border.set(qn("w:val"), "nil")
    institution = (
        "Министерство науки и высшего образования Российской Федерации",
        "Федеральное государственное бюджетное образовательное учреждение высшего образования",
        "«Сибирский государственный автомобильно-дорожный университет (СибАДИ)»",
        "Институт информационных систем, экономики и управления",
        "Кафедра информационной безопасности",
    )
    for line in institution:
        p = doc.add_paragraph(line)
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p = doc.add_paragraph("ОТЧЁТ", "Title")
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_before = Pt(81)
    p = doc.add_paragraph("по лабораторной работе № 1", "Heading 1")
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    for line in (TITLE, "по дисциплине «Искусственный интеллект и защита информации»"):
        doc.add_paragraph(line).alignment = WD_ALIGN_PARAGRAPH.CENTER
    p = doc.add_paragraph()
    p.paragraph_format.left_indent = Cm(8.7)
    p.paragraph_format.space_before = Pt(64)
    p.add_run(f"Выполнил студент группы {student_group or '__________'}\n{author}").bold = True
    p.add_run("\n\nПреподаватель В. А. Мазур\n«___» _____________ 2026 г.")
    p = doc.add_paragraph(f"Омск {year}")
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_before = Pt(75)
    footer = section.footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
    page_number = OxmlElement("w:fldSimple")
    page_number.set(qn("w:instr"), "PAGE")
    footer._p.append(page_number)
    doc.add_page_break()
    return doc


def text(doc, *paragraphs):
    for paragraph in paragraphs:
        doc.add_paragraph(paragraph)


def source_link(doc, label, url):
    p = doc.add_paragraph(style="List Bullet")
    relation = p.part.relate_to(url, RELATIONSHIP_TYPE.HYPERLINK, is_external=True)
    link = OxmlElement("w:hyperlink")
    link.set(qn("r:id"), relation)
    run = OxmlElement("w:r")
    label_node = OxmlElement("w:t")
    label_node.text = label
    run.append(label_node)
    link.append(run)
    p._p.append(link)


def head(doc, heading, level=1):
    doc.add_heading(heading, level=level)


def table(doc, caption, titles, rows, widths):
    doc.add_paragraph(caption, "Caption")
    result = doc.add_table(rows=1, cols=len(titles))
    result.style = "Table Grid"
    result.autofit = False
    for column, width in zip(result.columns, widths, strict=True):
        column.width = Cm(width)
    header = result.rows[0]
    header._tr.get_or_add_trPr().append(OxmlElement("w:tblHeader"))
    for index, title in enumerate(titles):
        header.cells[index].text = title
        shade = OxmlElement("w:shd")
        shade.set(qn("w:fill"), "E8EEF4")
        header.cells[index]._tc.get_or_add_tcPr().append(shade)
    for values in rows:
        row = result.add_row()
        row._tr.get_or_add_trPr().append(OxmlElement("w:cantSplit"))
        for index, value in enumerate(values):
            row.cells[index].text = str(value)
    for row_index, row in enumerate(result.rows):
        for index, cell in enumerate(row.cells):
            cell.width = Cm(widths[index])
            for p in cell.paragraphs:
                p.paragraph_format.space_before = Pt(3)
                p.paragraph_format.space_after = Pt(3)
                p.paragraph_format.line_spacing = 1.06
                p.paragraph_format.keep_with_next = row_index == 0
                for run in p.runs:
                    run.font.size = Pt(10.5)
                    run.bold = row_index == 0
    spacer = doc.add_paragraph()
    spacer.paragraph_format.line_spacing = Pt(5)
    spacer.paragraph_format.space_after = Pt(2)


def number(value, places=2):
    return f"{value:.{places}f}".replace(".", ",") if value is not None else "—"


def brief(text, width=220):
    compact = re.sub(r"\s+", " ", text.strip())
    return compact[:width].rstrip() + ("…" if len(compact) > width else "")


def build(args):
    experiment = args.root / "experiment"
    config = parse_json((experiment / "config.json").read_text(encoding="utf-8"))
    rows = parse_json((experiment / "calls.json").read_text(encoding="utf-8"))
    summary = parse_json((args.root / "summary.json").read_text(encoding="utf-8"))
    day = datetime.fromisoformat(rows[0]["timestamp"])
    overview = summary["overview"]
    lookup = {(row["model_label"], row["case"]): row for row in rows if row["series"] == "main"}
    inventory = {row["key"]: row for row in config["inventory"]}
    labels = [row["model_label"] for row in overview]
    qwen, gemma, large = labels
    doc = new_document(args.author, args.group, day.year)

    head(doc, "1. Цель работы")
    text(doc, "Освоить полный цикл взаимодействия с LLM через API и сравнить три локальные модели "
         "на одинаковых заданиях. Для этого составлен тестовый набор, подготовлен программный клиент, "
         "измерена задержка, проверены ответы и сопоставлены четыре критерия качества.",
         "Прикладной контекст — учебная медиатека. Все обращения, идентификаторы и даты в заданиях "
         "синтетические. Такой набор позволяет заранее определить правильные признаки ответа и "
         "проверить несколько видов задач, встречающихся в информационных системах.")

    head(doc, "2. Модели и условия")
    text(doc, f"Эксперимент начат {day:%d.%m.%Y}. Python-клиент обращался к OpenAI-совместимому API "
         f"Bionic по адресу {config['base_url']}. Сервер Bionic доступен на компьютере клиента. "
         "На стенде настроен LM Link для выполнения моделей на мощном ПК.")
    table(doc, "Таблица 1 — Установленные модели и их идентификаторы",
          ["Модель", "Идентификатор, возвращённый API", "Квантование", "Файл, ГиБ"],
          [(label, key, (inventory.get(key, {}).get("quantization") or {}).get("name", "—"),
            number(inventory[key]["size_bytes"] / 2**30) if key in inventory else "—")
           for label, key in config["models"]], (3.0, 7.7, 3.0, 2.8))
    settings = config["settings"]
    text(doc, f"Для всех моделей применялись одна системная инструкция, temperature {number(settings['temperature'], 1)}, "
         f"top_p {number(settings['top_p'], 1)}, лимит {settings['max_tokens']} токена вывода и "
         f"тайм-аут {config['timeout']} с. Запросы шли последовательно, без истории и без потока. "
         "В каждом запросе после задания передавался одинаковый суффикс /no_think.",
         f"Системная инструкция: «{config['system']}»",
         "Qwen3 0.6B и Gemma 4 E4B получали сообщения через POST /v1/chat/completions "
         "с параметром reasoning_effort=none. Для Qwen3.5 9B применён POST /v1/completions "
         "с теми же сообщениями, вручную оформленными в шаблон Qwen3.5 с пустым блоком рассуждения. "
         "Это различие учитывается при интерпретации задержки и качества.",
         "Для каждой рабочей конфигурации сделан пробный запрос. Его задержка вынесена из основного сравнения. "
         "Модели запускались последовательно. Измерение относится к данному порядку прогонов, а не к "
         "нагрузочному тестированию или отдельному замеру времени работы GPU.")
    table(doc, "Таблица 2 — Пробный запрос «Сколько минут в одном часе?»",
          ["Модель", "Ответ", "Задержка, с"],
          [(r["model_label"], brief(r["warmup_answer"] or "—", 95), number(r["warmup_seconds"]))
           for r in overview], (3.6, 9.0, 3.9))
    diagnostic = next((row for row in rows if row["series"] == "diagnostic"), None)
    if diagnostic:
        reasoning = diagnostic["usage"].get("completion_tokens_details", {}).get("reasoning_tokens", "—")
        text(doc, f"Во время диагностики Qwen3.5 9B ответила «{diagnostic['answer'].strip()}» через "
             f"chat/completions за {number(diagnostic['seconds'])} с. Сервер учёл {reasoning} токенов "
             "рассуждения, несмотря на запрошенный режим none. Для основной серии этой модели выбран "
             "текстовый endpoint с пустым блоком рассуждения. Диагностический запрос сохранён отдельно.")

    head(doc, "3. Тестовый набор")
    text(doc, "В основном блоке десять заданий. Числа, форматы и содержательные признаки эталона "
         "зафиксированы до отправки запросов. Полные тексты и настройки сохранены в config.json.")
    table(doc, "Таблица 3 — Задания и эталонные признаки",
          ["№ и тип", "Текст задания", "Что проверяется"],
          [(f"{case['id']}\n{case['kind']}", case["prompt"], case["reference"]) for case in CASES],
          (2.65, 8.15, 5.7))

    head(doc, "4. Реализация программы")
    text(doc, "Модуль src/run.py проверяет список моделей через GET /v1/models. Для каждого "
         "пункта он формирует системное и пользовательское сообщения, отправляет POST на выбранный endpoint "
         "и фиксирует задержку методом perf_counter(). Ответ, причина завершения, счётчики токенов "
         "и ошибки записываются с идентификатором задания. Запись журнала обновляется после каждого вызова.",
         "При ошибке HTTP или транспорта попытка остаётся в журнале, и клиент переходит к следующему заданию. "
         "Полные результаты выгружаются в JSON и CSV. Скрипт src/analyze.py сверяет покрытие всех пар "
         "модель / задание и соединяет журнал с размеченными оценками.")
    doc.add_paragraph("Листинг 1 — Отправка запроса и измерение задержки", "Caption")
    code = ('started = time.perf_counter()\n'
            'try:\n'
            '    result = send(f"{base_url}/{endpoint}",\n'
            '                  payload=payload, timeout=timeout)\n'
            '    choice = result["choices"][0]\n'
            'except (URLError, TimeoutError) as exc:\n'
            '    row["error"] = {"kind": "connection", "summary": str(exc)}\n'
            'row["seconds"] = round(time.perf_counter() - started, 4)')
    p = doc.add_paragraph()
    p.paragraph_format.left_indent = Cm(0.35)
    p.paragraph_format.line_spacing = 1.08
    run = p.add_run(code)
    run.font.name, run.font.size = "Consolas", Pt(10)
    text(doc, "Чтобы воспроизвести блок и контрольные повторы, из корня репозитория запускается "
         "python -X utf8 src/run.py --out results/new-run --repeats 5. Команда python -X utf8 src/analyze.py "
         "пересчитывает сводку по сохранённому эксперименту и выставленным оценкам. Разбор нового прогона "
         "требует новой оценки ответов. API-ключ в исходники не записывается.")

    head(doc, "5. Результаты эксперимента")
    head(doc, "5.1. Задержка ответа", 2)
    table(doc, "Таблица 4 — Время каждого вызова основной серии, с",
          ["Задание", *labels], [(case["id"], *(number(lookup[label, case["id"]]["seconds"])
                                               for label in labels)) for case in CASES],
          (3.0, 4.5, 4.5, 4.5))
    table(doc, "Таблица 5 — Среднее, медиана и диапазон для десяти вызовов",
          ["Модель", "Среднее, с", "Медиана, с", "Мин.–макс., с", "Сред. токены вывода"],
          [(r["model_label"], number(r["mean_seconds"]), number(r["median_seconds"]),
            f"{number(r['min_seconds'])}–{number(r['max_seconds'])}", number(r["mean_completion_tokens"], 1))
           for r in overview], (3.4, 2.8, 2.8, 3.7, 3.8))
    text(doc, "Задержка включает передачу запроса, ожидание на сервере и получение полного ответа. "
         "Количество токенов взято из поля usage, если его вернул API. Среднее и медиана "
         "вычислены по успешным вызовам основной серии. Ни прогрев, ни контрольные повторы в них не входят.")

    head(doc, "5.2. Оценка качества ответов", 2)
    text(doc, "Для каждого ответа выставлены четыре отдельные оценки от 0 до 2. Два балла означают, "
         "что критерий выполнен, один — выполнен частично, ноль — не выполнен. Максимум за ответ составляет 8.",
         "К — правильность фактов или результата. П — наличие всех значимых частей. "
         "И — соблюдение формата, ограничения объёма или других явных указаний. "
         "ПП — пригодность ответа в исходной задаче без дополнительной проверки или правок. "
         "Оценки выставлены по сопоставлению каждого текста с эталоном. Программные фрагменты "
         "прочитаны и прослежены на контрольных входах без выполнения сгенерированного кода.")
    for index, label in enumerate(labels, 6):
        assessed = [r for r in summary["details"] if r["model_label"] == label]
        table(doc, f"Таблица {index} — Оценки {label}",
              ["№", "К", "П", "И", "ПП", "Σ", "Основание оценки"],
              [(r["case"], *(r[name] for name in CRITERIA), r["total"], r["comment"]) for r in assessed],
              (1.25, 0.8, 0.8, 0.8, 1.15, 0.8, 10.9))
    doc.add_page_break()
    head(doc, "5.3. Сводное сравнение", 2)
    table(doc, "Таблица 9 — Балл, задержка и технические исходы",
          ["Модель", "Баллы / 8", "Медиана, с", "Ошибки API", "Пустые", "По лимиту"],
          [(r["model_label"], number(r["mean_quality"]), number(r["median_seconds"]), r["errors"],
            r["empty"], r["truncated"]) for r in overview], (3.6, 2.5, 2.6, 2.7, 2.4, 2.7))
    table(doc, "Таблица 10 — Средние оценки по критериям",
          ["Модель", "К из 2", "П из 2", "И из 2", "ПП из 2"],
          [(r["model_label"], *(number(r["criterion_means"][k]) for k in CRITERIA))
           for r in overview], (4.5, 3.0, 3.0, 3.0, 3.0))

    head(doc, "5.4. Контрольные повторы", 2)
    text(doc, "Т04, Т07 и Т10 заданы каждой модели по пять раз с одинаковыми параметрами. "
         "В Т04 проверено точное соответствие ключей, значений и типов без удаления Markdown. "
         "В Т07 скрипт ищет шесть эталонных границ времени по порядку. "
         "В Т10 сверяются три строки и итоговая сумма. Число уникальных строковых ответов "
         "показывает вариативность записи и служит дополнением к числу прошедших проверку.")
    table(doc, "Таблица 11 — Стабильность на проверяемых заданиях",
          ["Модель", "Задание", "Прошло / попытки", "Уникальных текстов", "Медиана, с"],
          [(r["model_label"], r["case"], f"{r['pass']}/{r['attempts']}", r["distinct_texts"],
            number(r["median_seconds"])) for r in summary["stability"]], (3.7, 2.2, 4.0, 4.0, 2.6))
    checks_passed = {label: sum(row["pass"] for row in summary["stability"] if row["model_label"] == label)
                     for label in labels}
    checks_total = {label: sum(row["attempts"] for row in summary["stability"] if row["model_label"] == label)
                    for label in labels}
    text(doc, "Сопоставление трёх автоматических проверок даёт следующие итоги: "
         + ", ".join(f"{label} — {checks_passed[label]} из {checks_total[label]}" for label in labels)
         + ". Похожие по содержанию ответы могут отличаться при посимвольной проверке формата.")
    if checks_passed.get(large) == 12 and checks_total.get(large) == 15:
        text(doc, "Qwen3.5 9B в одном повторе Т04 обернула правильный объект в Markdown. "
             "В двух повторах Т07 модель сохранила порядок C–A–B, но указала 16:15 и 11:40 вместо 10:40. "
             "Во втором случае суммарная длительность в 100 минут была рассчитана верно.")

    head(doc, "6. Обнаруженные ошибки и ограничения")
    text(doc, f"В T04 {qwen} сохранила корректные значения внутри JSON, но предварила их "
         "разметкой Markdown. Это требует отдельного преобразования перед загрузкой объекта. "
         f"{gemma} в основной попытке вернула чистый JSON.",
         f"В T05 у {qwen} условие фильтра совпало с заданием, но функция вернула список, тогда как "
         "ожидалось целое число. В T07 та же модель нарушила порядок работ. "
         "Формат расписания выглядел правдоподобно, но расчёт времени был неверен.",
         f"В T08 {qwen} предложила небезопасную повторную проверку пароля на подозрительном сайте. "
         f"{gemma} предложила уведомление службы безопасности и смену пароля, но пропустила сохранение "
         "письма как материала расследования. Для такого класса ответов нужна проверка человеком.")
    third_details = [r for r in summary["details"] if r["model_label"] == large]
    weakest = sorted(third_details, key=lambda row: row["total"])[:2]
    for row in weakest:
        text(doc, f"{large}, {row['case']}. {row['comment']}")
    text(doc, "Эксперимент охватывает десять задач на одном стенде. Суждения о качестве связаны "
         "с конкретными эталонами, квантованием и шаблонами трёх моделей. Значения задержки "
         "не переносятся автоматически на другое оборудование. Различие между chat completions и text "
         "completions не позволяет приписать всю наблюдаемую разницу только весам модели. Пять повторов позволяют увидеть "
         "нарушения формата, но не дают точной оценки долгосрочной частоты ошибок.")

    best = max(overview, key=lambda item: item["mean_quality"])
    fastest = min((item for item in overview if item["median_seconds"] is not None),
                  key=lambda item: item["median_seconds"])
    close = sorted(overview, key=lambda item: item["mean_quality"], reverse=True)[1]
    head(doc, "7. Вывод")
    text(doc, f"На этом наборе наибольшая средняя оценка у {best['model_label']} — "
         f"{number(best['mean_quality'])} из 8. Самая низкая медианная задержка составила "
         f"{number(fastest['median_seconds'])} с у {fastest['model_label']}. "
         f"{close['model_label']} набрала {number(close['mean_quality'])} из 8 при медиане "
         f"{number(close['median_seconds'])} с, поэтому её стоит отдельно учитывать при выборе "
         "модели для коротких интерактивных задач. "
         "Для интеграции с другим кодом приоритет имеет соблюдение формата, поэтому результаты "
         "Т04 и Т10 необходимо рассматривать вместе с общим баллом. Для задач с логическими зависимостями "
         "полезен независимый расчёт, что показал тест с расписанием. Выдачу рекомендаций по ИБ "
         "следует проверять по регламенту даже у модели с наиболее высоким средним баллом. "
         "Сохранённые запросы и ответы позволяют повторить сравнение при другой конфигурации без "
         "замены тестового набора.")

    head(doc, "8. Ответы на контрольные вопросы")
    for index, (question, response) in enumerate(QUESTIONS, 1):
        head(doc, f"{index}. {question}", 2)
        text(doc, response)
    head(doc, "Материалы для воспроизведения")
    text(doc, "Методические указания СибАДИ к лабораторной работе № 1. "
         "Основные файлы программы и измерений приведены в репозитории.")
    source_link(doc, "Репозиторий с программой и результатами", "https://github.com/unholyts/ai-security")
    source_link(doc, "LM Studio — режим текстовых завершений без применения шаблона",
                "https://lmstudio.ai/docs/developer/openai-compat/completions")
    source_link(doc, "Qwen3.5-9B — шаблон с пустым блоком рассуждения",
                "https://huggingface.co/Qwen/Qwen3.5-9B/blob/main/chat_template.jinja")
    text(doc, "Исходники находятся в src/cases.py, src/run.py и src/analyze.py. В results/experiment "
         "сохранены config.json, calls.csv и calls.json. Выставленные баллы и расчёты находятся "
         "в results/rubric.json, results/scores.csv и results/summary.json.")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    doc.save(args.output)
    print(args.output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("results"))
    parser.add_argument("--author", required=True)
    parser.add_argument("--group", default="")
    parser.add_argument("--output", type=Path, required=True)
    build(parser.parse_args())


if __name__ == "__main__":
    main()
