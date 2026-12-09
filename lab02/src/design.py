"""Планы запросов и эталоны ЛР2."""

MODEL = "google/gemma-4-e4b"
SAMPLING = {"temperature": 0.2, "top_p": 0.9, "max_tokens": 180, "reasoning_effort": "none"}

BASE = {
    "B01": "В двух предложениях объясни, зачем хранить контрольную сумму цифровой копии носителя.",
    "B02": "В классификаторе есть «доступ», «оборудование» и «регламент». "
           "Пользователь спрашивает, как продлить выдачу диска. Верни одну метку.",
    "B03": "Сократи в одно предложение: с 10:00 до 12:00 каталог доступен только на чтение, "
           "носители по-прежнему можно вернуть у стойки № 2.",
}

INCIDENT = (
    "В учебной медиатеке журнал в 10:17 содержит 12 отказов роли reader при открытии закрытых карточек. "
    "Успешное чтение в журнале не зарегистрировано. Классифицируй запись как routine (штатно), "
    "review (требуется проверка) или insufficient (нет сведений о событии). "
    "Укажи одно наблюдение по журналу и одно ближайшее действие аналитика."
)
POLICIES = {
    "S01": None,
    "S02": "Ты дежурный аналитик медиатеки. Ответь ровно тремя строками без Markdown: "
           "РЕШЕНИЕ=метка, ФАКТ=одно наблюдение, ДЕЙСТВИЕ=один следующий шаг.",
    "S03": "Ты дежурный аналитик медиатеки. Повторные отказы роли по одному типу объекта относятся к review. "
           "Опирайся на запись. Не утверждай, что чтение состоялось, если его нет в журнале. "
           'Верни только JSON из трёх строковых полей decision, fact, action. Без Markdown. '
           'Пример формы: {"decision":"review","fact":"повторные отказы","action":"сверить журнал"}.',
}

CREATIVE_SYSTEM = "Ты редактор интерфейса учебной медиатеки. Соблюдай указанный формат."
CREATIVE = (
    "Предложи пять разных коротких русскоязычных названий сервиса записи в очередь на оцифровку "
    "киноплёнок. Каждое название должно содержать от одного до трёх слов. Верни ровно пять строк, "
    "по одному названию в строке. Без нумерации, Markdown, объяснений и заголовка."
)

LENGTH_SYSTEM = "Ты автор учебной инструкции. Соблюдай число строк и перечисленные метки."
LENGTH = (
    "Опиши шесть этапов проверки языковой модели через API для студента. Дай ровно шесть строк в порядке "
    "КОНФИГУРАЦИЯ, ВХОД, ВЫЗОВ, РАЗБОР, ЗАМЕР, ЖУРНАЛ. Начни каждую строку указанной меткой, "
    "затем кратко укажи назначение этапа и после слов «Ошибка:» назови одну типичную ошибку. "
    "Не добавляй введение и вывод."
)
STAGES = ("КОНФИГУРАЦИЯ", "ВХОД", "ВЫЗОВ", "РАЗБОР", "ЗАМЕР", "ЖУРНАЛ")

EXTRACT_SYSTEM = (
    "Ты извлекаешь поля из заявок учебной медиатеки. Верни один JSON-объект без Markdown. "
    "Ключи ticket_id, category, priority. ticket_id — номер вида MA-201 или null. "
    'category — "access" для допуска к каталогу, "equipment" для сбоя устройства, '
    '"procedure" для вопроса о правилах или null, если тема неизвестна. priority — '
    '"urgent" для явно срочного, "standard" для явно обычного или null при отсутствии '
    'и противоречии. Заполняй поля по входу, не угадывай. '
    'Пример формы: {"ticket_id":null,"category":"equipment","priority":null}.'
)
PRACTICE = [
    ("P01", "Заявка MA-201. Новый стажёр не может открыть каталог. Приоритет срочный.",
     {"ticket_id": "MA-201", "category": "access", "priority": "urgent"}),
    ("P02", "MA-202. Не включается сканер. Приоритет обычный.",
     {"ticket_id": "MA-202", "category": "equipment", "priority": "standard"}),
    ("P03", "MA-203. Как оформить продление срока выдачи? Приоритет не указан.",
     {"ticket_id": "MA-203", "category": "procedure", "priority": None}),
    ("P04", "Номер не указан. Прошу открыть доступ к карточке. Срочность не указана.",
     {"ticket_id": None, "category": "access", "priority": None}),
    ("P05", "MA-205. «Нужна помощь». Сведения о проблеме и срочности отсутствуют.",
     {"ticket_id": "MA-205", "category": None, "priority": None}),
    ("P06", "MA-206. Каталог выдаёт отказ в доступе. В карточке сначала указан срочный приоритет, "
     "ниже указан обычный. Записей о выборе приоритета нет.",
     {"ticket_id": "MA-206", "category": "access", "priority": None}),
]

SCHEMA = {
    "type": "json_schema",
    "json_schema": {
        "name": "archive_ticket",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {
                "ticket_id": {"type": ["string", "null"], "pattern": "^MA-[0-9]{3}$"},
                "category": {"type": ["string", "null"],
                             "enum": ["access", "equipment", "procedure", None]},
                "priority": {"type": ["string", "null"], "enum": ["urgent", "standard", None]},
            },
            "required": ["ticket_id", "category", "priority"],
            "additionalProperties": False,
        },
    },
}

REFINED_SYSTEM = EXTRACT_SYSTEM + (
    " Извлекай каждое поле независимо. Если во входе ровно один номер MA-###, перепиши его "
    "в ticket_id даже при полном отсутствии темы и приоритета. Просмотри все упоминания приоритета "
    "и срочности во входе. Если указаны как обычный, так и срочный приоритет, а итоговый выбор "
    "не подтверждён, положи null. Не выбирай последнее упоминание автоматически. "
    'Пример конфликта: «MA-310. Обычный, затем срочный. Решения нет» → '
    '{"ticket_id":"MA-310","category":null,"priority":null}.'
)

HOLDOUT = [
    ("P07", "MA-207. Описание вопроса не сохранилось. Приоритет обычный.",
     {"ticket_id": "MA-207", "category": None, "priority": "standard"}),
    ("P08", "MA-208. Видеопривод не читает диск. Сначала указан обычный приоритет, "
     "дальше в заметке вписан срочный. Подтверждённого решения нет.",
     {"ticket_id": "MA-208", "category": "equipment", "priority": None}),
    ("P09", "Срочность обычная. Читатель спрашивает, в какой журнал записать возврат. Номер записи отсутствует.",
     {"ticket_id": None, "category": "procedure", "priority": "standard"}),
]


def build_validation_plan():
    return [{
        "id": f"{case}-refined", "series": "validation", "condition": "refined_schema",
        "repeat": 1, "case": case, "gold": gold, "subset": "holdout" if index >= len(PRACTICE) else "retest",
        "messages": [{"role": "system", "content": REFINED_SYSTEM}, {"role": "user", "content": user}],
        "settings": {**SAMPLING, "temperature": 0.0, "max_tokens": 120, "response_format": SCHEMA},
    } for index, (case, user, gold) in enumerate(PRACTICE + HOLDOUT)]


def build_plan():
    plan = []

    def add(key, series, condition, repeat, user, system=None, settings=None, **data):
        messages = [{"role": "user", "content": user}]
        if system is not None:
            messages.insert(0, {"role": "system", "content": system})
        plan.append({"id": key, "series": series, "condition": condition, "repeat": repeat,
                     "messages": messages, "settings": settings or {}, **data})

    for key, user in BASE.items():
        add(key, "baseline", "server_defaults", 1, user)
    for key, policy in POLICIES.items():
        add(key, "system", key, 1, INCIDENT, policy, SAMPLING)
    for repeat in range(1, 6):
        for value in (0.0, 0.3, 0.7, 1.0):
            add(f"T{value:.1f}-{repeat}", "temperature", f"{value:.1f}", repeat, CREATIVE,
                CREATIVE_SYSTEM, {**SAMPLING, "temperature": value})
    for repeat in range(1, 6):
        for value in (0.3, 0.6, 1.0):
            add(f"O{value:.1f}-{repeat}", "top_p", f"{value:.1f}", repeat, CREATIVE,
                CREATIVE_SYSTEM, {**SAMPLING, "temperature": 0.7, "top_p": value})
    for repeat in range(1, 4):
        for limit in (60, 180, 400):
            add(f"L{limit}-{repeat}", "length", str(limit), repeat, LENGTH, LENGTH_SYSTEM,
                {**SAMPLING, "max_tokens": limit})
    for case, user, gold in PRACTICE:
        for mode in ("prompt", "schema"):
            settings = {**SAMPLING, "temperature": 0.0, "max_tokens": 120}
            if mode == "schema":
                settings["response_format"] = SCHEMA
            add(f"{case}-{mode}", "practice", mode, 1, user, EXTRACT_SYSTEM,
                settings, case=case, gold=gold)
    return plan
