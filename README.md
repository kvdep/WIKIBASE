# Семантические технологии — база знаний о библиотеках PyTorch

В КР1 собраны граф знаний и тексты README для 52 библиотек экосистемы PyTorch.
В КР2 на 12 вопросах из КР1 сравниваются поиск по эмбеддингам и гибридный
поиск по графу и текстам.

## Навигация по заданиям

| Работа | Задание | Что посмотреть | Материалы |
| --- | --- | --- | --- |
| КР1 | 1 | Выбор предметной области и библиотек | [Ноутбук](Резы/задание_1.ipynb), [Сравнение доменов](Сравнение_доменов_Wikidata.xlsx) |
| КР1 | 2 | 12 вопросов и эталонные ответы | [Ноутбук](Резы/задание_2.ipynb), [Отчёт](Резы/Отчёт_задание_2.docx) |
| КР1 | 3–4 | Онтология и построение графа | [Ноутбук](Резы/задания_3-4.ipynb), [Онтология](ontology.ttl), [Граф](knowledge_graph.ttl) |
| КР1 | 5–6 | Корпус, проверка SHACL и вывод OWL 2 RL | [Ноутбук](Резы/задания_5-6.ipynb), [Результаты проверок](data/tasks_5_6/) |
| КР2 | 1 | Бейзлайн с поиском по эмбеддингам | [Ноутбук](Резы/задание_1_КР2.ipynb) |
| КР2 | 2 | SPARQL и выбор README по идентификатору Wikidata | [Ноутбук](Резы/задание_2_КР2_ARS.ipynb), [Описание метода](Резы/method_ARS.md), [Сравнение ответов](data/kr2_ars_review.csv) |

- [Условия КР1](Контрольная%20работа%201.docx)
- [Итоговый отчёт КР1](Резы/Отчет_Контрольная_работа_1.docx)
- [Условия КР2](Контрольная%20работа%202.docx)

## КР2. Как посмотреть и воспроизвести результаты

Для просмотра без запуска откройте [таблицу ответов](data/kr2_ars_review.csv).
В ней есть эталоны, ответы обоих методов и обоснования оценок. Первые
12 строк относятся к исходному корпусу. Последняя строка — отдельная
проверка вопроса № 11 с дополненным README библиотеки timm.

Чтобы воспроизвести сравнение, установите зависимости в окружении Python 3.12.

```bash
python -m pip install rdflib pandas numpy openai python-dotenv ipykernel
```

Откройте [ноутбук задания 2 КР2](Резы/задание_2_КР2_ARS.ipynb) в Jupyter
из корня проекта или каталога `Резы/` и выполните все ячейки.
При `LIVE = False` ответы читаются из [кэша](data/kr2_ars.json) без сети и ключа.
Доступны прогоны `RUN = 1` и `RUN = 2`. Запускать задание 1 заново не нужно.

Для новой платной генерации задайте `OPENROUTER_API_KEY` в корневом `.env`,
установите `LIVE = True` и выберите новый номер `RUN`.

## КР1. База знаний и сборка

Исходные данные — [список библиотек](data/task1_entities.json),
[метаданные Wikidata](data/libraries_metadata.json) и [корпус README](data/corpus.jsonl).
[Скрипты сборки](scripts/) используют сохранённый снимок.

### 1. Предметная область

* **Класс в Wikidata**: `wd:Q29642950` (Python-библиотека).
* **Связь с PyTorch**: `wdt:P1547 wd:Q47509047` (зависит от PyTorch).
* **Фильтр открытого кода**: наличие репозитория `wdt:P1324 ?repo`.
* **Объем выборки**: ровно **52 библиотеки** (удовлетворяет требованию $30 \le N \le 60$).
* В выборку входят `torchvision`, `torchaudio`, `torchtext`, `PyTorch Lightning`, `accelerate`, `kornia`, `timm`, `pyro-ppl`, `captum`, `gpytorch`, `botorch`, `flair`, `allennlp` и другие библиотеки.
* Даты публикации версий получены из квалификатора Wikidata `pq:P577`.

---

### 2. Онтология (`ontology.ttl`)

* **Пространство имен**: `http://example.org/pytorch-ecosystem#` (префикс `pte:`).
* **Классы (10)**:
  * `pte:SoftwareLibrary`
    * `pte:MachineLearningLibrary`
      * `pte:ComputerVisionLibrary`
      * `pte:NaturalLanguageProcessingLibrary`
      * `pte:AudioProcessingLibrary`
      * `pte:ProbabilisticAndGraphLibrary`
      * `pte:OptimizationAndTrainingLibrary`
  * `pte:SoftwareLicense`
  * `pte:SoftwareVersion`
  * `pte:Repository`
* **Свойства**:
  * **Object Properties**: `dependsOnSoftware`, `hasLicense`, `hasPrimaryLicense` (Functional), `hasRepository`, `hasSourceCodeRepository` (Functional), `hasVersion`.
  * **Datatype Properties**: `libraryName`, `versionIdentifier`, `releaseDate` (xsd:dateTime), `versionType`, `repositoryURL` (xsd:anyURI), `licenseName`, `versionCount` (xsd:integer).
* **Эквивалентность Wikidata**:
  * `pte:SoftwareLibrary owl:equivalentClass wd:Q188860`
  * `pte:MachineLearningLibrary owl:equivalentClass wd:Q21169670`
  * `pte:SoftwareLicense owl:equivalentClass wd:Q207621`
  * `pte:SoftwareVersion owl:equivalentClass wd:Q341`
  * `pte:hasRepository owl:equivalentProperty wdt:P1324`
  * `pte:hasLicense owl:equivalentProperty wdt:P275`
  * `pte:dependsOnSoftware owl:equivalentProperty wdt:P1547`

---

### 3. Граф знаний (`knowledge_graph.ttl`)

* В графе 9 302 триплета и 1 834 уникальных субъекта.
* Все 52 библиотеки выборки, PyTorch и четыре лицензии связаны с соответствующими сущностями Wikidata через `owl:sameAs`.
* В графе 1 719 записей о релизах с датами публикации и 53 узла репозиториев с 52 уникальными URL.

---

### 4. Проверка (PySHACL) и вывод (OWL 2 RL)

См. [ограничения SHACL](shapes.shacl.ttl), [отчёт валидации](data/shacl_validation_report.txt)
и [сводку логического вывода](data/owlrl_reasoning_summary.txt).

* **Валидация SHACL (`shapes.shacl.ttl`)** завершилась с результатом `Conforms: True` и 0 нарушений. Проверены кардинальность (`sh:minCount` и `sh:maxCount`), класс значения (`sh:class`), тип данных (`sh:datatype`), нижняя граница (`sh:minInclusive`) и шаблон URL (`sh:pattern`).
* **Вывод OWL 2 RL (`owlrl`)** расширил объединённый граф онтологии и данных с 9 457 до 22 381 триплета, добавив 12 924 триплета.

---

### 5. Запуск скриптов

Установите зависимости для скриптов КР1.

```bash
python -m pip install rdflib pyshacl owlrl python-docx openpyxl requests
```

Чтобы воспроизвести сохранённый снимок, выполните команды из корня репозитория.

```bash
python scripts/02_build_ontology_and_graph.py
python scripts/03_validate_shacl_and_infer_owlrl.py
python scripts/04_test_sparql_questions.py
python scripts/05_generate_docx_report.py
```

Скрипты используют сохранённые данные из `data/` и отдельный отчёт по заданию 2. Скрипт `04` выполняет шесть графовых запросов из ноутбука, а скрипт `05` записывает `Отчет_Контрольная_работа_1.docx` в корень репозитория.

Для обновления исходных данных из Wikidata и GitHub отдельно запустите `python scripts/01_fetch_data_and_corpus.py`. Эта команда перезаписывает `data/libraries_metadata.json` и `data/corpus.jsonl`, поэтому результаты могут измениться.

## КР2. Text2SPARQL с планом от языковой модели

В [отдельном ноутбуке](Резы/задание_2_КР2_Text2SPARQL.ipynb) модель выбирает
маршрут поиска и составляет SPARQL по вопросу и компактной схеме онтологии
для графовых и комбинированных вопросов. RDFLib выполняет запрос.
Для текстовых вопросов TF-IDF выбирает до четырёх фрагментов из всего корпуса,
для комбинированных — до двух фрагментов из документов по найденным QID.
GPT-4o mini формирует ответ по извлечённому контексту.
Проверяются те же 12 вопросов, что в бейзлайне. Промпт дорабатывался
на этом наборе, а исходные ответы всех этапов сохранены в кэше.

По умолчанию `WIKIBASE_LIVE=0` воспроизводит сохранённый
[кэш](data/kr2_text2sparql.json). Для новых обращений к API установите
`WIKIBASE_LIVE=1` перед запуском ядра и задайте `OPENROUTER_API_KEY`
либо `OPENAI_API_KEY` вместе с `OPENAI_BASE_URL`.

В [таблице проверки](data/kr2_text2sparql_review.csv) находятся ответы
и ручные оценки обоих методов. Настройки, зависимости и порядок запуска
описаны в [wiki ноутбука](Резы/wiki_задание_2_КР2_Text2SPARQL.md).

## Общий отчёт по КР2

Отчёт доступен в [DOCX](Резы/Отчет_Контрольная_работа_2.docx) и [PDF](Резы/Отчет_Контрольная_работа_2.pdf). Он содержит описание бейзлайна, ARS
и Text2SPARQL, единое сравнение и полные ответы на 12 вопросов. Генератор
использует сохранённые результаты ноутбуков и протоколы ручной проверки.

```bash
python scripts/06_generate_kr2_report.py
```

Сборка создаёт DOCX и PDF без API. Для обновления содержания, переносов таблиц и экспорта PDF нужны Windows и Microsoft Word. Визуальный образец, нормативные источники, устройство генератора и зависимости описаны
в [wiki](scripts/wiki_06_generate_kr2_report.md).
