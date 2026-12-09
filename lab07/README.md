# ЛР7. Эмбеддинги и семантический поиск

Дисциплина «Искусственный интеллект и защита информации», СибАДИ.

## Эксперимент

Семантический поиск по синтетическим регламентам учебной 3D-мастерской. Основной корпус содержит 40 коротких фрагментов, по пять в восьми темах. Для 16 запросов заранее отмечены точные совпадения, перефразирования и запросы с несколькими эталонными фрагментами. Ещё четыре длинных документа и 12 запросов использованы для сравнения окон 400/80 и 1000/200 символов. В каждой паре второе число означает перекрытие.

Эмбеддинги получены локально через Bionic API `/v1/embeddings`. Granite работала на ноутбуке, Nomic — на втором собственном ПК через LM Link. Для Nomic передавались префиксы `search_document: ` и `search_query: `. Granite кодировала исходный текст. Индекс и поиск используют L2-нормализацию и косинусную близость. Базовая линия — TF-IDF по словам без стемминга. Доступ ограничивается до ранжирования и повторно при выдаче.

| Метод на 40 фрагментах | Precision@3 | Recall@3 | MRR | Среднее время, мс |
|---|---:|---:|---:|---:|
| TF-IDF | 0,2917 | 0,7188 | 0,7321 | 0,11 |
| Nomic Embed Text v1.5 Q4_K_M | 0,2500 | 0,5938 | 0,6529 | 669,34 |
| Granite Embedding 107M Multilingual Q4_K_M | 0,3125 | 0,7500 | 0,7520 | 319,78 |

У всех методов шесть запросов с явными терминами получили релевантный top-1. Для запроса «Принтер шумит, шестерни тянут пруток, но расплав перестал выходить. Что проверить?» Granite подняла документ `f05` о прекращении экструзии на второе место. TF-IDF не вернул его. По запросу о подъёме углов TF-IDF нашёл `f03` вторым, а Granite — четвёртым. Общий прирост зависит от малого набора и не распространяется автоматически на другие темы. Время плотного поиска включает измеренный вызов API и медиану локального ранжирования, поэтому сравнение задержки двух моделей учитывает также разные маршруты.

При размере окна 1000 Granite нашла в top-3 все эталонные опорные фразы для 12 запросов. При размере 400 их средний Recall@3 составил 0,875. У крупных окон меньше кандидатов, что также влияет на результат. FAISS IndexFlatIP воспроизвёл весь порядок top-3 Granite на 16 запросах.

## Воспроизведение

Из каталога `lab07` в PowerShell. Версия эксперимента использует Python 3.13.2 и Bionic 1.2.5+3:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
$env:OPENBLAS_NUM_THREADS = '1'
$env:OMP_NUM_THREADS = '1'
.\.venv\Scripts\python.exe -X utf8 src/build_index.py --profile nomic --base-only --out results/new-run/nomic
.\.venv\Scripts\python.exe -X utf8 src/build_index.py --profile granite --out results/new-run/granite
.\.venv\Scripts\python.exe -X utf8 src/evaluate.py --out results/new-run --faiss
.\.venv\Scripts\python.exe -X utf8 src/search.py --index results/new-run/granite --role operator "Почему из сопла перестал выходить расплав?"
```

Для TF-IDF есть автономный режим `src/search.py --method tfidf "Код E17"`. При новом построении нужен Bionic на `127.0.0.1:1235` с установленными моделями `text-embedding-nomic-embed-text-v1.5` и `text-embedding-granite-embedding-107m-multilingual`. Адрес можно передать через `--base-url` или `LAB07_BASE_URL`, ключ — через `LLM_API_KEY`. Идентификатор переопределяется параметром `--model` при сборке, префиксы задаёт профиль. Индекс сохраняет модель и хэши входных данных.

Для пересчёта качества по сохранённым `vectors.npz` можно запустить `src/evaluate.py --out results/recorded --faiss`. Новых вызовов модели при этом нет. Метрики ранжирования воспроизводятся, а тайминги локального поиска измеряются снова. Для сохранения исходных измерений пересчитывайте в копии каталога.

## Данные и результаты

| Материал | Содержание |
|---|---|
| [corpus.jsonl](data/corpus.jsonl), [queries.jsonl](data/queries.jsonl) | Короткие материалы, запросы и эталонные ID |
| [long_sources.jsonl](data/long_sources.jsonl), [chunk_queries.jsonl](data/chunk_queries.jsonl) | Длинные документы, опорные фразы и эталоны запросов |
| [plan.json](data/plan.json) | Размеры окон, порог покрытия фразы, модели и режим оценки |
| [search_results.csv](results/recorded/search_results.csv), [per_query.csv](results/recorded/per_query.csv) | Выдача до top-5 с оценками и метрики каждого запроса |
| [metrics.json](results/recorded/metrics.json), [rankings.json](results/recorded/rankings.json) | Сводка и полное ранжирование с таймингами |
| [granite](results/recorded/granite/), [nomic](results/recorded/nomic/) | Матрицы float32 и журналы измеренных API-запросов |
| [faiss.json](results/recorded/faiss.json), [acl_check.json](results/recorded/acl_check.json) | Проверки эквивалентности поиска и разграничения доступа |

В `corpus.jsonl` поля `id`, `text`, `title`, `source`, `topic` и `roles` описывают один фрагмент. В тестовом запросе `relevant` задаёт ID фрагментов либо ID опорных фраз длинного документа. `student` и `operator` моделируют роли только для учебной проверки. В рабочем приложении роль берётся из авторизованной сессии, а права перепроверяются по авторитетному хранилищу.

Модели и API: [Granite](https://huggingface.co/ibm-granite/granite-embedding-107m-multilingual), [Granite GGUF](https://huggingface.co/lmstudio-community/granite-embedding-107m-multilingual-GGUF), [Nomic](https://huggingface.co/nomic-ai/nomic-embed-text-v1.5), [LM Studio Embeddings](https://lmstudio.ai/docs/developer/openai-compat/embeddings).
