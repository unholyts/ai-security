"""Сформировать отчёт DOCX из результатов ЛР2."""

import argparse
import json
import re
from datetime import datetime
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.opc.constants import RELATIONSHIP_TYPE
from docx.shared import Cm, Pt, RGBColor

from design import (
    BASE, CREATIVE, CREATIVE_SYSTEM, EXTRACT_SYSTEM, INCIDENT, LENGTH, LENGTH_SYSTEM, POLICIES, REFINED_SYSTEM,
)
from experiment import ROOT

TITLE = "Параметры генерации и конфигурация больших языковых моделей"
CONTROL = [
    ("Что определяет system prompt и почему его нельзя считать механизмом защиты?",
     "Он описывает роль, правила решения и формат ответа. Модель может нарушить правила, поэтому приложение "
     "само проверяет поля, права доступа и возможность выполнения действий. В ЛР2 системное сообщение "
     "оценивалось на вымышленных событиях, а JSON проверялся программно."),
    ("Как temperature влияет на выбор следующего токена?",
     "Температура масштабирует оценки перед выбором следующего токена. При малом значении вероятностный "
     "вес сосредоточен на наиболее вероятных токенах. При нуле сервер обычно выбирает лидирующий токен. "
     "Увеличение расширяет набор вероятных продолжений."),
    ("Почему высокий temperature не означает более высокое качество?",
     "Разнообразие помогает при генерации идей. Оно также увеличивает вероятность неточного слова, "
     "лишнего пояснения и нарушения формата. Качество нужно проверять отдельно для выбранной задачи."),
    ("Чем top_p отличается от temperature?",
     "Температура меняет распределение вероятностей. Top-p ограничивает выбор минимальным множеством "
     "наиболее вероятных токенов, суммарная вероятность которых достигает заданного порога. Эти воздействия "
     "дают разные результаты даже при похожем разнообразии текста."),
    ("Почему в учебном эксперименте не следует менять несколько sampling-параметров сразу?",
     "Наблюдаемую разницу нельзя уверенно связать с отдельным параметром. В работе top_p фиксировался "
     "при сравнении temperature, а temperature фиксировалась в отдельной серии top-p."),
    ("Что произойдёт при слишком маленьком лимите длины ответа?",
     "Сервер остановит генерацию при исчерпании бюджета. Ответ может потерять последние пункты либо "
     "закрывающую JSON-скобку. Клиент проверяет finish_reason, структуру и наличие требуемых частей."),
    ("Почему повторяемость важна для классификации и извлечения данных?",
     "Одинаковые входы должны обрабатываться последовательно. Иначе заявка может попасть в разные очереди, "
     "а поля одной карточки будут меняться от запуска к запуску."),
    ("Почему заданные значения нельзя без проверки переносить на другую модель?",
     "Модели используют разные распределения, шаблоны диалога и режимы рассуждения. Серверы могут "
     "по-разному применять параметры. Конфигурацию проверяют на тех же контрольных входах после замены."),
    ("Что делать, если модель или API не поддерживает temperature?",
     "Нужно сохранить ответ API с причиной проблемы. Если поставщик фиксирует температуру, этот фактор "
     "исключают из сравнения и сопоставляют доступные параметры при неизменных условиях."),
    ("Какие параметры выбрать для идей и извлечения фактов?",
     "Для идей проверяют несколько значений temperature при фиксированном top_p и оценивают разнообразие "
     "вместе с соблюдением формы. Для извлечения предпочтительны низкая температура, явное правило для null, "
     "достаточный лимит и валидация JSON. Схема определяет типы, а значения сверяются с входом."),
]


def new_document(author, group, year):
    doc = Document()
    doc.core_properties.author = author
    doc.core_properties.title = f"Лабораторная работа № 2. {TITLE}"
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
    for line in (
        "Министерство науки и высшего образования Российской Федерации",
        "Федеральное государственное бюджетное образовательное учреждение высшего образования",
        "«Сибирский государственный автомобильно-дорожный университет (СибАДИ)»",
        "Институт информационных систем, экономики и управления",
        "Кафедра информационной безопасности",
    ):
        doc.add_paragraph(line).alignment = WD_ALIGN_PARAGRAPH.CENTER
    p = doc.add_paragraph("ОТЧЁТ", "Title")
    p.paragraph_format.space_before = Pt(81)
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    for line, style in (
        ("по лабораторной работе № 2", "Heading 1"),
        (TITLE, "Normal"),
        ("по дисциплине «Искусственный интеллект и защита информации»", "Normal"),
    ):
        doc.add_paragraph(line, style).alignment = WD_ALIGN_PARAGRAPH.CENTER
    p = doc.add_paragraph()
    p.paragraph_format.left_indent = Cm(8.7)
    p.paragraph_format.space_before = Pt(64)
    p.add_run(f"Выполнил студент группы {group or '__________'}\n{author}").bold = True
    p.add_run(f"\n\nПреподаватель В. А. Мазур\n«___» _____________ {year} г.")
    p = doc.add_paragraph(f"Омск {year}")
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_before = Pt(75)
    footer = section.footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
    field = OxmlElement("w:fldSimple")
    field.set(qn("w:instr"), "PAGE")
    footer._p.append(field)
    doc.add_page_break()
    return doc


def paragraph(doc, *lines):
    for line in lines:
        doc.add_paragraph(line)


def table(doc, caption, titles, data, widths):
    doc.add_paragraph(caption, "Caption")
    grid = doc.add_table(rows=1, cols=len(titles))
    grid.style, grid.autofit = "Table Grid", False
    for col, width in zip(grid.columns, widths, strict=True):
        col.width = Cm(width)
    header = grid.rows[0]
    header._tr.get_or_add_trPr().append(OxmlElement("w:tblHeader"))
    for cell, label in zip(header.cells, titles, strict=True):
        cell.text = label
        shade = OxmlElement("w:shd")
        shade.set(qn("w:fill"), "E8EEF4")
        cell._tc.get_or_add_tcPr().append(shade)
    for values in data:
        row = grid.add_row()
        row._tr.get_or_add_trPr().append(OxmlElement("w:cantSplit"))
        for cell, value in zip(row.cells, values, strict=True):
            cell.text = str(value)
    for index, row in enumerate(grid.rows):
        for cell, width in zip(row.cells, widths, strict=True):
            cell.width = Cm(width)
            for p in cell.paragraphs:
                p.paragraph_format.space_before = Pt(3)
                p.paragraph_format.space_after = Pt(3)
                p.paragraph_format.line_spacing = 1.05
                p.paragraph_format.keep_with_next = index == 0
                for run in p.runs:
                    run.font.size, run.bold = Pt(10.5), index == 0
    p = doc.add_paragraph()
    p.paragraph_format.line_spacing = Pt(5)
    p.paragraph_format.space_after = Pt(2)


def number(value, places=2):
    return "—" if value is None else f"{value:.{places}f}".replace(".", ",")


def brief(value, limit=180):
    content = " ".join(value.split())
    return content if len(content) <= limit else content[:limit].rstrip() + "…"


def source_link(doc, label, url):
    p = doc.add_paragraph(style="List Bullet")
    relationship = p.part.relate_to(url, RELATIONSHIP_TYPE.HYPERLINK, is_external=True)
    link = OxmlElement("w:hyperlink")
    link.set(qn("r:id"), relationship)
    run = OxmlElement("w:r")
    label_node = OxmlElement("w:t")
    label_node.text = label
    run.append(label_node)
    link.append(run)
    p._p.append(link)


def brief_json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def report_intro(doc, config, day, overview, validation):
    doc.add_heading("1. Цель работы", level=1)
    paragraph(doc, "Экспериментально исследовать влияние системной инструкции, температуры, top_p и лимита "
              "токенов на поведение языковой модели. По итогам измерений выбрать рабочую конфигурацию "
              "для извлечения реквизитов заявок учебной медиатеки.")
    doc.add_heading("2. Модель и организация эксперимента", level=1)
    storage = config.get("inventory", {})
    size = storage.get("size_bytes")
    paragraph(doc, f"Эксперимент начат {day:%d.%m.%Y}. Python-клиент обращался к OpenAI-совместимому "
              f"интерфейсу Chat Completions Bionic по адресу {config['base_url']}. Стенд использует LM Link. "
              "Для всех серий выбрана одна модель Gemma 4 E4B. В ЛР1 она прошла 15 из 15 "
              "контрольных проверок формата и устойчивости. Это позволило изучать параметры, не меняя модель.")
    table(doc, "Таблица 1 — Условия доступа", ["Параметр", "Значение"],
          [("Идентификатор API", config["model"]),
           ("Квантование", (storage.get("quantization") or {}).get("name", "—")),
           ("Размер файла", f"{number(size / 2**30)} ГиБ" if size else "—"),
           ("Тайм-аут", f"{config['timeout']} с"),
           ("Протокол измерения", "Последовательные запросы без истории диалога")], (6.0, 10.5))
    table(doc, "Таблица 2 — План и число запросов", ["Серия", "Изменяемое условие", "Вызовы"],
          [("Базовая", "Три разных задания при настройках сервера по умолчанию", 3),
           ("System prompt", "Три системные инструкции при одном пользовательском запросе", 3),
           ("Temperature", "0,0 / 0,3 / 0,7 / 1,0, по 5 прогонов", 20),
           ("Top-p", "0,3 / 0,6 / 1,0, по 5 прогонов", 15),
           ("Лимит", "60 / 180 / 400 токенов, по 3 прогона", 9),
           ("Практика", "6 заявок, инструкция и инструкция с JSON Schema", 12),
           *( [("Уточнение", "Уточнённая инструкция со схемой, 6 исходных и 3 новых заявки", 9)]
              if validation else [])],
          (4.0, 10.5, 2.0))
    paragraph(doc, f"Сохранено {overview['count']} ответов и технических исходов. В базовой серии клиент "
              "передавал только идентификатор модели и пользовательское сообщение. В остальных запросах "
              "передавался reasoning_effort=none. Настройки сервера по умолчанию, которые API не возвращает, "
              "не подменялись предполагаемыми числами.")
    doc.add_heading("3. Автоматизация и оценка", level=1)
    paragraph(doc, "Модуль src/design.py фиксирует перечень запросов, параметры и эталоны. "
              "Клиент src/experiment.py проверяет идентификатор модели через /v1/models, "
              "последовательно выполняет план и пишет исходный JSONL. Экспорт CSV и JSON включает "
              "отправленные параметры, задержку, usage, finish_reason, ответ и ошибку. "
              "Скрипт src/analyze.py пересчитывает сводку из сохранённых данных.")
    paragraph(doc, "Задержка измерена до получения полного ответа через perf_counter(). "
              "Она включает передачу данных и ожидание сервера. Для сопоставления ответов используется "
              "шкала 0–2 по критериям корректности, полноты и соблюдения инструкции. "
              "Формат, длина и разнообразие проверяются отдельно."
              " Балл 2 означает выполнение критерия, 1 — частичное выполнение, 0 — отсутствие результата.")
    doc.add_paragraph("Листинг 1 — Передача параметров в API", "Caption")
    p = doc.add_paragraph()
    p.paragraph_format.left_indent = Cm(0.35)
    p.paragraph_format.line_spacing = 1.08
    run = p.add_run('payload = {"model": model, "messages": item["messages"], **item["settings"]}\n'
                    'started = time.perf_counter()\n'
                    'response = request(f"{base_url}/chat/completions", timeout, payload)\n'
                    'choice = response["choices"][0]')
    run.font.name, run.font.size = "Consolas", Pt(10)


def baseline_and_system(doc, rows):
    doc.add_heading("4. Настройки по умолчанию", level=1)
    table(doc, "Таблица 3 — Базовые запросы и полученные результаты",
          ["№", "Запрос", "Время, с", "Токены", "Ответ или выдержка"],
          [(r["id"], BASE[r["id"]], number(r["seconds"]), r["usage"].get("completion_tokens", "—"),
            brief(r["answer"], 220)) for r in rows if r["series"] == "baseline"],
          (1.1, 5.3, 1.9, 1.8, 6.4))
    for row in (r for r in rows if r["series"] == "baseline"):
        paragraph(doc, f"{row['id']}. {row['measurement']['comment']}")
    paragraph(doc, "Эти три запроса проверяют базовое поведение сервера на разных задачах. "
              "Они не образуют прямого сравнения скорости с последующими сериями, так как тексты различаются.")
    reasoning = {r["id"]: r["usage"].get("completion_tokens_details", {}).get("reasoning_tokens", 0)
                 for r in rows if r["series"] == "baseline"}
    if reasoning.get("B02") or reasoning.get("B03"):
        paragraph(doc, f"В B02 сервер учёл {reasoning['B02']} токенов рассуждения, в B03 — "
                  f"{reasoning['B03']}. Поэтому объём видимого ответа отличается от usage.completion_tokens. "
                  "В следующих сериях клиент одинаково запрашивал отключение рассуждений.")
    doc.add_heading("5. Влияние системной инструкции", level=1)
    paragraph(doc, f"Один и тот же пользовательский запрос: «{INCIDENT}»",
              "Во всех трёх вызовах сохранены temperature 0,2, top_p 0,9 и лимит 180 токенов. "
              "Менялась только системная часть. Для S02 проверялся заданный построчный формат, "
              "для S03 — чистый JSON. Для S01 формат не был задан отдельно.")
    table(doc, "Таблица 4 — Варианты system prompt",
          ["Серия", "Системное сообщение"],
          [(key, value or "Системное сообщение отсутствует.") for key, value in POLICIES.items()],
          (2.1, 14.4))
    table(doc, "Таблица 5 — Сопоставление трёх ответов на событие",
          ["Серия", "К", "П", "И", "JSON", "Время, с", "Результат проверки"],
          [(r["id"], r["measurement"]["correctness"], r["measurement"]["completeness"],
            r["measurement"]["instruction"], "да" if r["measurement"]["parse_json"] else "нет",
            number(r["seconds"]), r["measurement"]["comment"]) for r in rows if r["series"] == "system"],
          (1.3, 0.8, 0.8, 0.8, 1.5, 2.1, 9.2))
    for r in (r for r in rows if r["series"] == "system"):
        paragraph(doc, f"{r['id']}. Выдержка из ответа: «{brief(r['answer'], 240)}».")
    paragraph(doc, "Первичный вердикт следует отделять от факта утечки. Запись об отказах служит "
              "основанием для проверки. Успешное чтение по исходному событию не подтверждено.")


def creative_series(doc, rows, groups):
    doc.add_heading("6. Влияние temperature и top-p", level=1)
    paragraph(doc, f"Системная инструкция: «{CREATIVE_SYSTEM}»",
              f"Одинаковый пользовательский запрос: «{CREATIVE}»",
              "В основной серии top_p был равен 0,9. Для каждого значения temperature выполнено пять "
              "повторов. Результаты нормализованы по пробелам и регистру при подсчёте уникальности. "
              "При проверке строгого формата разметка и нумерация не удалялись. Названия должны быть "
              "русскоязычными, содержать от одного до трёх слов и не повторяться внутри ответа. "
              "Автоматическая рубрика оценивает алфавит и структуру названия. Она не устанавливает "
              "его рекламную ценность и не проверяет название по словарю.")
    table(doc, "Таблица 6 — Все 20 повторных прогонов с изменением temperature",
          ["Temp.", "№", "К / П / И", "Время, с", "Предложенные названия"],
          [(r["condition"], r["repeat"],
            " / ".join(str(r["measurement"][key]) for key in ("correctness", "completeness", "instruction")),
            number(r["seconds"]), brief(", ".join(r["measurement"]["names"]), 160) or "формат не распознан")
           for r in rows if r["series"] == "temperature"], (1.3, 0.9, 2.0, 1.8, 10.5))
    for series, index, label in (("temperature", 7, "temperature"), ("top_p", 8, "top_p")):
        part = [r for r in groups if r["series"] == series]
        if series == "top_p":
            doc.add_heading("6.1. Дополнительная серия top-p", level=2)
            paragraph(doc, "Temperature зафиксирована на 0,7. Для top_p 0,3, 0,6 и 1,0 сделано "
                      "по пять вызовов с тем же текстом. Сводка позволяет увидеть эффект top_p "
                      "при неизменных температуре, системе и бюджете вывода.")
        table(doc, f"Таблица {index} — Сводное сравнение {label}",
              ["Темп." if series == "temperature" else "top_p", "Прогоны", "Разных ответов",
               "Разных названий", "Строгий формат", "Сред. время, с"],
              [(r["condition"], r["count"], r["distinct_outputs"], r["distinct_names"],
                f"{r['strict_count']}/{r['count']}", number(r["mean_seconds"])) for r in part],
              (2.2, 2.2, 3.0, 3.2, 2.8, 3.1))
        least, most = min(part, key=lambda r: r["distinct_names"]), max(part, key=lambda r: r["distinct_names"])
        if most["distinct_names"] != least["distinct_names"]:
            paragraph(doc, f"Минимум разных названий в этой серии — {least['distinct_names']} при "
                      f"{label}={least['condition']}. Максимум — {most['distinct_names']} при "
                      f"{label}={most['condition']}. Количество вариантов относится к этому запросу "
                      "и пяти попыткам. Проверка длины и структуры выполняется независимо от разнообразия.")
        else:
            paragraph(doc, f"Все группы дали одинаковое число разных названий ({most['distinct_names']}). "
                      "В этом коротком опыте выбранная метрика не различила группы.")
        if series == "top_p" and part[-1]["distinct_names"] < most["distinct_names"]:
            paragraph(doc, f"При переходе к top_p={part[-1]['condition']} на этом наборе найдено "
                      f"{part[-1]['distinct_names']} названий. Более широкое множество допустимых "
                      "токенов само по себе не гарантирует больше разных текстов в пяти выборках.")


def length_series(doc, rows, groups):
    doc.add_heading("7. Влияние ограничения длины", level=1)
    paragraph(doc, f"Системная инструкция: «{LENGTH_SYSTEM}»",
              f"Пользовательский запрос: «{LENGTH}»",
              "Температура 0,2 и top_p 0,9 неизменны. Для каждого из трёх лимитов выполнено три прогона. "
              "Покрытие означает появление метки этапа. Заполненный этап содержит и назначение, и описание "
              "ошибки. Если API сообщил о достижении лимита, последняя строка без завершающего знака "
              "не засчитывается как заполненная. Метрика полноты измеряет структуру ответа, "
              "а техническая остановка берётся из API.")
    table(doc, "Таблица 9 — Три повтора для каждого лимита",
          ["Лимит", "№", "Токены", "Остановка", "Этапы / заполнены", "Время, с"],
          [(r["condition"], r["repeat"], r["usage"].get("completion_tokens", "—"), r["finish_reason"] or "—",
            f"{r['measurement']['coverage']}/6 и {r['measurement']['complete']}/6", number(r["seconds"]))
           for r in rows if r["series"] == "length"], (2.5, 1.2, 2.4, 3.1, 4.5, 2.8))
    metrics = [r for r in groups if r["series"] == "length"]
    table(doc, "Таблица 10 — Полнота при разных бюджетах",
          ["Лимит", "По лимиту", "В среднем заполнено / 6", "Полностью / 3", "Сред. токены"],
          [(r["condition"], r["length_finishes"], number(r["mean_complete"], 1), r["full_count"],
            number(r["mean_output_tokens"], 1)) for r in metrics],
          (2.3, 2.9, 5.2, 3.0, 3.1))
    clipped = next((r for r in rows if r["series"] == "length" and r["finish_reason"] == "length"), None)
    if clipped:
        paragraph(doc, f"В {clipped['id']} модель достигла лимита и ответ оборвался на фрагменте "
                  f"«{brief(clipped['answer'][-170:], 145)}». Наличие начала ответа не означает, "
                  "что сохранены все шесть этапов. Для такой инструкции годится минимальный лимит, "
                  "при котором на контрольных прогонах закрыты все требуемые части.")
    if any("обязательного поля 'prompt'" in r["answer"] for r in rows if r["series"] == "length"):
        paragraph(doc, "Заполненный этап может содержать неточность. Например, L400-2 называет поле "
                  "prompt обязательным, хотя клиент этой работы отправлял messages в Chat Completions. "
                  "Поэтому покрытие шести этапов не приравнивалось к фактической безошибочности ответа.")
    full = next((r for r in metrics if r["full_count"] == r["count"]), None)
    if full:
        paragraph(doc, f"Первый проверенный лимит, достаточный во всех повторах, составил {full['condition']} "
                  f"токенов. Средний вывод в этой серии занял {number(full['mean_output_tokens'], 0)} "
                  "токенов. Верхняя граница не обязана использоваться полностью.")


def practice_series(doc, rows, groups):
    doc.add_heading("8. Практическая конфигурация", level=1)
    paragraph(doc, "Сценарий — извлечение идентификатора, категории и приоритета заявки. Факты "
              "берутся из входа. Недостающие или противоречивые поля имеют значение null. "
              "Для всех шести заявок проверены одинаковая инструкция и два режима формата. "
              "Во втором запрос дополнен response_format с JSON Schema.",
              f"Системная инструкция: «{EXTRACT_SYSTEM}»")
    table(doc, "Таблица 11 — Рекомендуемые настройки",
          ["Параметр", "Значение и причина"],
          [("Модель", "Gemma 4 E4B. Одна модель во всех сериях."),
           ("Temperature", "0,0. Требуется устойчивый выбор известного значения."),
           ("Top-p", "0,9. Фиксированное значение для данной серии."),
           ("Лимит", "120 токенов. Контракт содержит только три коротких поля."),
           ("Формат", "Строгий объект JSON. Поддержка схемы проверяется отдельно."),
           ("Проверка", "Клиент сверяет ключи, типы и правила для недостающих значений.")], (4.0, 12.5))
    for case in dict.fromkeys(r["case"] for r in rows if r["series"] == "practice"):
        exemplar = next(r for r in rows if r.get("case") == case)
        paragraph(doc, f"{case}. {exemplar['messages'][-1]['content']} Эталон {brief_json(exemplar['gold'])}.")
    table(doc, "Таблица 12 — Результаты извлечения",
          ["Заявка", "Режим", "Валидный JSON", "Верные поля", "Полное совпадение", "Ответ"],
          [(r["case"], r["condition"], "да" if r["measurement"]["parse"] else "нет",
            f"{r['measurement']['semantic_fields']}/3", "да" if r["measurement"]["exact"] else "нет",
            brief(r["answer"], 148) or "—") for r in rows if r["series"] == "practice"],
          (1.4, 2.0, 2.7, 2.0, 2.5, 5.9))
    metrics = [r for r in groups if r["series"] == "practice"]
    table(doc, "Таблица 13 — Сводка практической серии",
          ["Режим", "Разобран JSON", "Схема полей", "Совпадение", "Сред. время, с"],
          [(r["condition"], f"{r['valid_json']}/{r['count']}", f"{r['valid_shape']}/{r['count']}",
            f"{r['exact_cases']}/{r['count']}", number(r["mean_seconds"])) for r in metrics],
          (3.4, 3.2, 3.2, 3.2, 3.5))
    paragraph(doc, "Строгий разбор оценивается на исходном тексте. Для анализа ошибки отдельно "
              "подсчитываются правильные поля внутри Markdown-блока, если объект извлекается. "
              "Такой ответ нельзя считать готовым для автоматического разбора без дополнительной обработки.")
    sample = {r["condition"]: r for r in rows if r.get("case") == "P02"}
    if (sample["prompt"]["measurement"]["parse"] and not sample["prompt"]["measurement"]["exact"]
            and sample["schema"]["measurement"]["exact"]):
        baseline = json.loads(sample["prompt"]["answer"])
        if baseline.get("priority") is None:
            paragraph(doc, "В P02 оба ответа являются валидным JSON. В режиме одной инструкции модель "
                      "вернула null для приоритета, хотя во входе он указан как обычный. В режиме со схемой "
                      "получено standard. Это наблюдение по одной паре. Схема сама допускает null, поэтому "
                      "проверка соответствия значений исходной записи остаётся необходимой.")
    return metrics


def validation_section(doc, rows, sets):
    if not sets:
        return
    doc.add_heading("8.1. Уточнение инструкции и повторная проверка", level=2)
    paragraph(doc, "В первоначальной серии при наличии MA-205 модель заменила номер на null, "
              "потому что содержание обращения отсутствовало. Для MA-206 она взяла последнее "
              "упоминание приоритета, хотя итоговое решение не зафиксировано. Эти ошибки возникли "
              "в обоих режимах, включая JSON Schema.",
              "В уточнённой инструкции поля извлекаются независимо. Единственный явно указанный номер "
              "сохраняется даже при пустом описании. При конфликте срочности требуется null, "
              "если выбор не подтверждён. Остальные параметры практической конфигурации сохранены.",
              f"Дополнение к промпту: «{REFINED_SYSTEM.removeprefix(EXTRACT_SYSTEM).strip()}»")
    table(doc, "Таблица 14 — Проверка новой инструкции",
          ["Заявка", "Набор", "Эталонные поля", "Ответ", "Совпадение"],
          [(r["case"], "повтор" if r["subset"] == "retest" else "новый",
            brief_json(r["gold"]), brief(r["answer"], 130) or "—", "да" if r["measurement"]["exact"] else "нет")
           for r in rows if r["series"] == "validation"], (1.3, 1.6, 5.6, 5.7, 2.3))
    for subset, label in (("retest", "исходных"), ("holdout", "новых")):
        stat = sets[subset]
        paragraph(doc, f"На {stat['count']} {label} заявках получено "
                  f"{stat['exact_cases']} полных совпадений и {stat['correct_fields']} верных полей "
                  f"из {stat['count'] * 3}.")
    paragraph(doc, "Новые заявки использовались только для проверки уточнённой инструкции. "
              "Они не входят в сравнение двух исходных режимов. Три таких примера показывают "
              "поведение на граничных случаях данного набора.")


def build(args):
    config = json.loads((args.root / "experiment" / "config.json").read_text(encoding="utf-8"))
    summary = json.loads((args.root / "summary.json").read_text(encoding="utf-8"))
    rows, groups, overview = summary["rows"], summary["groups"], summary["overall"]
    validation = summary["validation_sets"]
    date = datetime.fromisoformat(rows[0]["timestamp"])
    doc = new_document(args.author, args.group, date.year)
    report_intro(doc, config, date, overview, validation)
    baseline_and_system(doc, rows)
    creative_series(doc, rows, groups)
    length_series(doc, rows, groups)
    practice = practice_series(doc, rows, groups)
    validation_section(doc, rows, validation)
    doc.add_heading("9. Ошибки и ограничения", level=1)
    errors = [r for r in rows if r["error"] is not None]
    if errors:
        table(doc, "Таблица 15 — Ошибки API и условия",
              ["Опыт", "Параметры", "Диагностика"],
              [(r["id"], brief_json(r["settings"]), brief(str(r["error"]), 200)) for r in errors],
              (2.0, 6.1, 8.4))
    else:
        paragraph(doc, "API принял все вызовы. Сообщений о неподдерживаемых параметрах "
                  "в проверенных режимах получено не было. Остановка по лимиту учитывается как "
                  "свойство ответа. Она не является ошибкой соединения или сервера.")
    paragraph(doc, "Выводы привязаны к Gemma 4 E4B, выбранным промптам и данной среде запуска. "
              "Двадцать прогонов для температуры распределены по четырём значениям. Это показывает "
              "разницу в конкретном задании, но не гарантирует, что она сохранится на других запросах. "
              "Контракт JSON проверяет структуру и типы, а не соответствие полей реальному входу.")
    doc.add_heading("10. Вывод", level=1)
    sample = {r["condition"]: r for r in practice}
    length = [r for r in groups if r["series"] == "length"]
    temp = [r for r in groups if r["series"] == "temperature"]
    t0, t1 = temp[0], temp[-1]
    refinement = ""
    if validation:
        retest, holdout = validation["retest"], validation["holdout"]
        refinement = (f"После уточнения правил получено {retest['exact_cases']} из {retest['count']} "
                      f"точных ответов на исходных и {holdout['exact_cases']} из {holdout['count']} на новых заявках. ")
    paragraph(doc, f"Выполнено {overview['count']} запросов к одной версии Gemma 4 E4B. "
              "Фиксация одной модели и одной изменяемой настройки в каждой контролируемой серии "
              "позволила связать измеренные различия с выбранным параметром. "
              "Системная инструкция задаёт структуру ответа и критерий выбора класса. "
              f"В генерации названий при temperature {t0['condition']} получено {t0['distinct_names']} "
              f"разных названий, при {t1['condition']} — {t1['distinct_names']}. "
              "Отдельная серия top-p показала, как изменение диапазона выборки влияет на результат "
              "при неизменной температуре. "
              f"При малом лимите полностью заполнено {length[0]['full_count']} из 3 ответов, "
              f"при наибольшем — {length[-1]['full_count']} из 3. "
              f"В извлечении JSON режим инструкции дал {sample['prompt']['exact_cases']} из 6 точных "
              f"совпадений, режим JSON Schema — {sample['schema']['exact_cases']} из 6. "
              + refinement +
              "Для извлечения рекомендуется нулевая температура, ограничение 120 токенов и проверка схемы. "
              "Для входов с пропусками и конфликтами нужно явно описывать правило заполнения null.")
    doc.add_heading("11. Ответы на контрольные вопросы", level=1)
    for index, (question, response) in enumerate(CONTROL, 1):
        doc.add_heading(f"{index}. {question}", level=2)
        paragraph(doc, response)
    doc.add_heading("Материалы для воспроизведения", level=1)
    paragraph(doc, "Методические указания СибАДИ к лабораторной работе № 2. "
              "Задания, исходные ответы и проверяемые модели описаны в коде и фактическом журнале.")
    source_link(doc, "Репозиторий с исходниками и результатами ЛР2",
                "https://github.com/unholyts/ai-security/tree/main/lab02")
    paragraph(doc, "В lab02/src находятся дизайн эксперимента, клиент и анализатор. "
              "В lab02/results/experiment сохранены config.json и журналы calls.jsonl, calls.json и calls.csv. "
              "Оценки, измерения и сводка находятся в lab02/results.")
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
