"""Собирает общий отчёт КР2 из сохранённых ответов трёх методов."""

import argparse
import ast
import csv
import json
import sys
from pathlib import Path

from docx import Document
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.opc.constants import RELATIONSHIP_TYPE
from docx.shared import Cm, Pt, RGBColor
from rdflib import Graph, Namespace, RDF

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.kr2_baseline import read_results

PTE = Namespace("http://example.org/pytorch-ecosystem#")
REPOSITORY = "https://github.com/kvdep/WIKIBASE/blob/main/"
TASK_URL = "https://docs.google.com/document/d/1glGfPOSjLxXqwZUQSKB1X2zTDJuFVzK10iiQ54_mPSs/edit"
CATEGORIES = ("Графовый", "Текстовый", "Комбинированный")
VERDICTS = {"верно", "неверно"}


def read_review(path):
    """Читает только основной опыт на исходном корпусе."""
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = [row for row in csv.DictReader(stream) if row["Корпус"] == "Исходный"]
    if [int(row["№"]) for row in rows] != list(range(1, 13)):
        raise ValueError(f"В {path.name} нужны 12 строк в порядке номеров вопросов")
    return rows


def baseline_parameters(notebook):
    """Читает константы и аргументы генератора без исполнения ячеек."""
    parameters = {}
    generation = None
    for cell in notebook["cells"]:
        if cell["cell_type"] != "code":
            continue
        tree = ast.parse("".join(cell["source"]))
        for statement in tree.body:
            if isinstance(statement, ast.Assign) and isinstance(statement.value, ast.Constant):
                for target in statement.targets:
                    if isinstance(target, ast.Name):
                        parameters[target.id] = statement.value.value
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and ast.unparse(node.func).endswith("chat.completions.create"):
                generation = {item.arg: item.value for item in node.keywords}
    if generation is None:
        raise ValueError("В бейзлайне не найден вызов генерации ответа")
    parameters["temperature"] = ast.literal_eval(generation["temperature"])
    parameters["max_tokens"] = (
        str(ast.literal_eval(generation["max_tokens"]))
        if "max_tokens" in generation else "Явно не задан"
    )
    return parameters


def load_sources(root):
    """Сверяет протоколы с исходными ответами и собирает данные отчёта."""
    baseline_path = root / "Резы/задание_1_КР2.ipynb"
    saved = read_results(baseline_path)
    notebook = json.loads(baseline_path.read_text(encoding="utf-8"))
    ars = read_review(root / "data/kr2_ars_review.csv")
    text = read_review(root / "data/kr2_text2sparql_review.csv")
    ars_cache = json.loads((root / "data/kr2_ars.json").read_text(encoding="utf-8"))
    text_cache = json.loads((root / "data/kr2_text2sparql.json").read_text(encoding="utf-8"))
    final = {record["question"]: record for record in text_cache["rounds"]["grounded"].values()}
    rows = []
    shared = ("Тип", "Вопрос", "Эталон", "Бейзлайн", "Оценка задания 1", "Оценка бейзлайна")
    for a, t in zip(ars, text):
        number = int(a["№"])
        if any(a[column] != t[column] for column in shared):
            raise ValueError(f"Протоколы расходятся в вопросе {number}")
        for column, source_column in (("Вопрос", "Вопрос"), ("Бейзлайн", "Ответ модели"),
                                      ("Оценка задания 1", "Оценка"), ("Тип", "Тип")):
            if a[column] != saved.at[number, source_column]:
                raise ValueError(f"Протокол вопроса {number} расходится с бейзлайном")
        for run in ("1", "2"):
            matches = [item for item in ars_cache["runs"][run].values()
                       if item["question"] == a["Вопрос"] and item["answer"] == a["Наш метод"]]
            if len(matches) != 1:
                raise ValueError(f"Ответ ARS на вопрос {number} не подтверждён в прогоне {run}")
        result = final[a["Вопрос"]]
        if result["answer"] != t["Text2SPARQL"]:
            raise ValueError(f"Ответ Text2SPARQL на вопрос {number} изменился после проверки")
        for verdict in (a["Оценка задания 1"], a["Оценка бейзлайна"], a["Оценка метода"], t["Оценка метода"]):
            if verdict not in VERDICTS:
                raise ValueError(f"Незавершённая оценка вопроса {number}")
        rows.append({
            "number": number, "category": a["Тип"], "question": a["Вопрос"],
            "reference": a["Эталон"], "baseline": a["Бейзлайн"],
            "baseline_verdict": a["Оценка бейзлайна"], "automatic": a["Оценка задания 1"],
            "ars": a["Наш метод"], "ars_verdict": a["Оценка метода"], "ars_reason": a["Обоснование"],
            "text": t["Text2SPARQL"], "text_verdict": t["Оценка метода"], "text_reason": t["Обоснование"],
        })
    card = next(
        "".join(output["text"]).rstrip("\n")
        for cell in notebook["cells"] for output in cell.get("outputs", [])
        if output.get("output_type") == "stream"
        and "".join(output.get("text", [])).startswith("Сущность графа: PyKEEN\n")
    )
    graph = Graph().parse(root / "knowledge_graph.ttl", format="turtle")
    ontology = Graph().parse(root / "ontology.ttl", format="turtle")
    corpus = [json.loads(line) for line in (root / "data/corpus.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    keys = {key for item in final.values() for key in item["request_keys"]}
    responses = text_cache["requests"]
    answer_calls = [responses[item["request_keys"][-1]]["request"] for item in final.values()]
    answer_limits = {call["max_tokens"] for call in answer_calls}
    temperatures = {call["temperature"] for call in answer_calls}
    if answer_limits != {1200} or temperatures != {0}:
        raise ValueError("Параметры генерации Text2SPARQL отличаются от описываемого опыта")
    return {
        "rows": rows, "card": card, "parameters": baseline_parameters(notebook),
        "triples": len(graph), "ontology": len(ontology),
        "libraries": len(set(graph.subjects(PTE.libraryName))),
        "versions": len(set(graph.subjects(RDF.type, PTE.SoftwareVersion))),
        "documents": len(corpus), "corpus_limit": max(len(item["text"]) for item in corpus),
        "model_versions": sorted({responses[key]["model"] for key in keys}),
        "final_calls": len(keys), "response_ids": len({responses[key]["response_id"] for key in keys}),
        "rounds": {name: len(items) for name, items in text_cache["rounds"].items()},
    }


def score(rows, verdict):
    correct = sum(row[verdict] == "верно" for row in rows)
    percentage = f"{100 * correct / len(rows):.1f}".replace(".", ",")
    return f"{correct}/{len(rows)} ({percentage} %)"


def set_font(style, size):
    style.font.name = "Times New Roman"
    style.font.size = Pt(size)
    style.font.color.rgb = RGBColor(0, 0, 0)
    properties = style.element.get_or_add_rPr()
    fonts = properties.find(qn("w:rFonts"))
    if fonts is None:
        fonts = OxmlElement("w:rFonts")
        properties.insert(0, fonts)
    for name in ("ascii", "hAnsi", "eastAsia", "cs"):
        fonts.set(qn("w:" + name), "Times New Roman")
    for name in ("asciiTheme", "hAnsiTheme", "eastAsiaTheme", "cstheme"):
        fonts.attrib.pop(qn("w:" + name), None)


def add_link(paragraph, title, target):
    link = OxmlElement("w:hyperlink")
    link.set(qn("r:id"), paragraph.part.relate_to(target, RELATIONSHIP_TYPE.HYPERLINK, is_external=True))
    run = OxmlElement("w:r")
    properties = OxmlElement("w:rPr")
    color = OxmlElement("w:color")
    color.set(qn("w:val"), "1F4E79")
    properties.append(color)
    underline = OxmlElement("w:u")
    underline.set(qn("w:val"), "single")
    properties.append(underline)
    run.append(properties)
    text = OxmlElement("w:t")
    text.text = title
    run.append(text)
    link.append(run)
    paragraph._p.append(link)


def add_table(document, headers, rows, widths):
    """Добавляет одну таблицу с повторяемой шапкой и переносимыми строками."""
    table = document.add_table(rows=1, cols=len(headers))
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = False
    properties = table._tbl.tblPr
    borders = OxmlElement("w:tblBorders")
    for side in ("top", "left", "bottom", "right", "insideH", "insideV"):
        border = OxmlElement("w:" + side)
        border.set(qn("w:val"), "single")
        border.set(qn("w:sz"), "4")
        border.set(qn("w:color"), "D9D9D9")
        borders.append(border)
    properties.append(borders)
    for index, width in enumerate(widths):
        table.columns[index].width = Cm(width)
    for index, values in enumerate([headers, *rows]):
        row = table.rows[0] if index == 0 else table.add_row()
        if (max(len(str(value)) for value in values) <= 700
                and max(str(value).count("\n") for value in values) <= 10):
            row._tr.get_or_add_trPr().append(OxmlElement("w:cantSplit"))
        if index == 0:
            header = OxmlElement("w:tblHeader")
            row._tr.get_or_add_trPr().append(header)
        for column, value in enumerate(values):
            cell = row.cells[column]
            cell.width = Cm(widths[column])
            cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.TOP
            cell.text = str(value)
            margins = OxmlElement("w:tcMar")
            for side, amount in (("top", 65), ("bottom", 65), ("left", 95), ("right", 95)):
                margin = OxmlElement("w:" + side)
                margin.set(qn("w:w"), str(amount))
                margin.set(qn("w:type"), "dxa")
                margins.append(margin)
            cell._tc.get_or_add_tcPr().append(margins)
            for paragraph in cell.paragraphs:
                paragraph.paragraph_format.space_after = Pt(0)
                paragraph.paragraph_format.line_spacing = 1.0
                paragraph.paragraph_format.keep_together = column == 0
                paragraph.paragraph_format.keep_with_next = index == 0
                for run in paragraph.runs:
                    run.font.name = "Times New Roman"
                    run.font.size = Pt(11)
                    run.bold = index == 0
            if index == 0:
                shading = OxmlElement("w:shd")
                shading.set(qn("w:fill"), "EDEDED")
                cell._tc.get_or_add_tcPr().append(shading)
    return table


def create_report(sources, output):
    """Создаёт DOCX с общей методикой, сравнением и полным протоколом ответов."""
    document = Document()
    section = document.sections[0]
    section.page_width, section.page_height = Cm(21), Cm(29.7)
    section.left_margin, section.right_margin = Cm(3), Cm(1.5)
    section.top_margin, section.bottom_margin = Cm(2), Cm(2)
    for name, size in (("Normal", 12), ("Title", 18), ("Subtitle", 12),
                       ("Heading 1", 15), ("Heading 2", 13), ("Footer", 10)):
        set_font(document.styles[name], size)
    for border in document.styles["Title"].element.xpath("./w:pPr/w:pBdr/w:bottom"):
        border.set(qn("w:val"), "nil")
    normal = document.styles["Normal"].paragraph_format
    normal.line_spacing, normal.space_after = 1.1, Pt(6)
    for name in ("Heading 1", "Heading 2"):
        formatting = document.styles[name].paragraph_format
        formatting.keep_with_next = True
        formatting.space_before, formatting.space_after = Pt(12), Pt(6)
    footer = section.footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
    field = OxmlElement("w:fldSimple")
    field.set(qn("w:instr"), "PAGE")
    footer._p.append(field)
    document.core_properties.title = "Контрольная работа № 2. Поиск ответов по базе знаний WIKIBASE"
    document.core_properties.subject = "Семантические технологии"
    document.core_properties.author = ""
    document.core_properties.last_modified_by = ""
    rows, params = sources["rows"], sources["parameters"]
    baseline_correct = sum(row["baseline_verdict"] == "верно" for row in rows)
    automatic_correct = sum(row["automatic"] == "верно" for row in rows)
    ars_correct = sum(row["ars_verdict"] == "верно" for row in rows)
    text_correct = sum(row["text_verdict"] == "верно" for row in rows)
    ars_improved = sum(row["ars_verdict"] == "верно" and row["baseline_verdict"] == "неверно" for row in rows)
    graph_improved = sum(row["category"] == "Графовый" and row["text_verdict"] == "верно"
                         and row["baseline_verdict"] == "неверно" for row in rows)
    ars_strict = ars_correct - sum(row["ars_verdict"] == "верно" and row["number"] in (3, 12) for row in rows)
    text_strict = text_correct - sum(row["text_verdict"] == "верно" and row["number"] == 3 for row in rows)

    document.add_heading("Контрольная работа № 2", 0)
    document.add_paragraph("Поиск ответов по базе знаний WIKIBASE", style="Subtitle")
    document.add_paragraph("Дисциплина «Семантические технологии». Предметная область — библиотеки экосистемы PyTorch.")
    document.add_paragraph("Реализованы базовый поиск по эмбеддингам и два собственных варианта получения фактов. Первый использует ручную маршрутизацию и SPARQL, второй строит план и запрос языковой моделью. Все три решения проверены на одном наборе из 12 вопросов КР1.")

    document.add_heading("1. Исходные данные и постановка задачи", 1)
    p = document.add_paragraph("Цель работы — получать ответы из онтологии, графа знаний и текстового корпуса КР1. Требования к эксперименту и составу отчёта заданы в ")
    add_link(p, "задании КР2", TASK_URL)
    p.add_run(".")
    document.add_paragraph("Граф содержит свойства библиотек, лицензии, репозитории и версии с датами. Текстовый корпус состоит из сохранённых фрагментов README. Графовые вопросы требуют фильтрации, агрегации, сортировки и переходов по связям. Текстовые вопросы обращаются к описаниям библиотек. В комбинированных сначала выбирается сущность по графу, затем извлекаются сведения из её README.")
    add_table(document, ["Данные", "Объём"], [
        ["Триплеты графа знаний", str(sources["triples"])],
        ["Триплеты онтологии", str(sources["ontology"])],
        ["Библиотечные сущности", f"{sources['libraries']} с учётом центрального узла PyTorch"],
        ["Записи о версиях", str(sources["versions"])],
        ["Документы README", f"{sources['documents']}, до {sources['corpus_limit']} символов каждый"],
        ["Вопросы", "6 графовых, 4 текстовых, 2 комбинированных"],
    ], [6.2, 10.3])

    document.add_heading("2. Базовый метод", 1)
    p = document.add_paragraph("Для каждой библиотечной сущности сформирована текстовая карточка из имени, класса, описания, зависимостей, лицензии, репозитория и сведений о версиях. Карточки и фрагменты README объединены в один индекс. Поиск выбирает восемь ближайших записей по косинусному сходству, затем GPT-4o mini формирует ответ по найденному контексту. Реализация и исходные ответы сохранены в ")
    add_link(p, "ноутбуке задания 1 КР2", REPOSITORY + "Резы/задание_1_КР2.ipynb")
    p.add_run(".")
    add_table(document, ["Параметр", "Значение"], [
        ["Модель эмбеддингов", params["EMBED_MODEL"]],
        ["Размерность", "1536"],
        ["Размер фрагмента", f"{params['CHUNK_SIZE']} символов"],
        ["Перекрытие", f"{params['CHUNK_OVERLAP']} символов"],
        ["Число найденных записей", f"top_k = {params['TOP_K']}"],
        ["Состав индекса", "53 карточки сущностей и 313 фрагментов README, всего 366 записей"],
        ["Генератор и провайдер", f"{params['CHAT_MODEL']}, OpenRouter"],
        ["Температура", str(params["temperature"])],
        ["Лимит ответа max_tokens", params["max_tokens"]],
    ], [6.2, 10.3])
    document.add_heading("Пример сериализованной карточки", 2)
    add_table(document, ["Карточка PyKEEN из сохранённого вывода"], [[sources["card"]]], [16.5])
    document.add_paragraph("Карточка объединяет связанные узлы графа в одном тексте. Для библиотек с большим числом релизов в неё попадают первые четыре и последние шесть записей. Поэтому часть фактов о промежуточных версиях теряется до поиска. Вопрос В1 требует 23 пары имени и числа версий, а top-8 ограничивает объём найденной информации.")

    document.add_heading("3. Метод с ручной маршрутизацией и SPARQL", 1)
    p = document.add_paragraph("Вариант ARS переносит точные вычисления в RDFLib. Его реализация содержится в ")
    add_link(p, "ноутбуке ARS", REPOSITORY + "Резы/задание_2_КР2_ARS.ipynb")
    p.add_run(". Разбор вопроса задан вручную через регулярные выражения. Из формулировки выделяются класс, лицензия, числовой порог, год, размер списка и необходимость текстового источника.")
    document.add_paragraph("Полученные параметры заполняют шаблоны SELECT для списков библиотек, группировки лицензий и релизов. В контекст передаются все строки результата. Для текстового вопроса документ выбирается по имени или псевдониму библиотеки. В комбинированном вопросе SPARQL сначала находит библиотеку, а owl:sameAs даёт QID для соединения с корпусом. Для вопросов о введении берётся первый содержательный абзац, в остальных случаях передаётся полный доступный фрагмент README выбранной библиотеки.")
    document.add_paragraph("Такое решение мотивировано точными условиями вопросов. Агрегация выполняется по всему графу, а сортировка и LIMIT применяются в запросе. Это позволяет получить полные выборки и сохранить нужный порядок. Набор правил разработан на тех же вопросах, поэтому перенос на новые формулировки зависит от покрытия словаря и шаблонов.")

    document.add_heading("4. Text2SPARQL с планированием языковой моделью", 1)
    p = document.add_paragraph("Второй собственный вариант использует LLM для выбора маршрута и построения SPARQL. Реализация, планы и результаты всех вопросов находятся в ")
    add_link(p, "ноутбуке Text2SPARQL", REPOSITORY + "Резы/задание_2_КР2_Text2SPARQL.ipynb")
    p.add_run(".")
    document.add_paragraph("Планировщик получает текст вопроса, компактное описание классов и свойств онтологии, а также словари реальных имён и URI. Он возвращает JSON с маршрутом, запросом SPARQL и английским текстовым запросом. Номер вопроса, его эталон и оценка в планирование и генерацию не передаются.")
    document.add_paragraph("Для графового маршрута RDFLib выполняет локальный SELECT. При ошибке движка модель получает сообщение об ошибке и одну попытку исправления. Для текстового маршрута TF-IDF ранжирует фрагменты всего исходного корпуса и выбирает четыре. В комбинированном маршруте документы ограничиваются QID из SPARQL, затем выбираются два фрагмента. TF-IDF использует английские стоп-слова, униграммы и биграммы. Размер фрагмента и перекрытие соответствуют правилам бейзлайна.")
    document.add_paragraph("Мотивация этого варианта — поручить построение запроса модели, использующей схему и формулировку вопроса. Во время разработки первая версия переносила точки из Turtle после PREFIX. Проверка была остановлена после пяти вопросов. После уточнения синтаксиса проведён прогон всех 12 вопросов, затем схема была представлена компактно и добавлены реальные URI. В финальном прогоне сохранены все 12 ответов. Промежуточные ответы и ошибки остались в кэше.")
    add_table(document, ["Условие генерации", "Бейзлайн", "ARS", "Text2SPARQL"], [
        ["Модель", "GPT-4o mini", "GPT-4o mini", "GPT-4o mini"],
        ["Провайдер", "OpenRouter", "OpenRouter", "ProxyAPI"],
        ["Температура", "0", "0", "0"],
        ["max_tokens", "Явно не задан", "1200", "1200"],
        ["Системная инструкция", "Общая для трёх методов", "Та же", "Та же"],
    ], [5.1, 3.8, 3.8, 3.8])
    document.add_paragraph(f"В финальном опыте Text2SPARQL выполнено {sources['final_calls']} обращений с {sources['response_ids']} различными идентификаторами ответов API. Фактическая версия модели — {', '.join(sources['model_versions'])}. Различие провайдеров и явно заданного лимита ответа учитывается при интерпретации сравнения.")

    document.add_heading("5. Оценка и сравнение результатов", 1)
    p = document.add_paragraph("Единица оценки — вопрос. Ответ считается верным, если содержит все явно запрошенные факты без ошибок и неподтверждённых дополнений. Для списков проверяются состав, соответствие значений и указанный порядок. Общая доля верных ответов вычисляется как число верных ответов, делённое на число вопросов. Ручные решения по каждому ответу сохранены в ")
    add_link(p, "протоколе ARS", REPOSITORY + "data/kr2_ars_review.csv")
    p.add_run(" и ")
    add_link(p, "протоколе Text2SPARQL", REPOSITORY + "data/kr2_text2sparql_review.csv")
    p.add_run(".")
    document.add_paragraph(f"В основном сравнении используется единая ручная оценка бейзлайна. Его исходная автоматическая проверка дала {automatic_correct} из {len(rows)}, а ручная — {baseline_correct} из {len(rows)}. Различие относится к В10. Автоматическая проверка нашла четыре нужных термина, но пропустила добавленные TCAV и TracIn из другого абзаца README. В В3 вопрос явно требует пять имён и порядок, числа версий приведены в эталоне как пояснение. В В12 требуется библиотека, операции и пример модели, название набора Nations также является пояснением эталона.")
    summary = []
    for category in (*CATEGORIES, "Все вопросы"):
        part = rows if category == "Все вопросы" else [row for row in rows if row["category"] == category]
        summary.append([category, score(part, "baseline_verdict"), score(part, "ars_verdict"), score(part, "text_verdict")])
    add_table(document, ["Тип вопросов", "Бейзлайн", "ARS", "Text2SPARQL"], summary, [4.5, 4, 4, 4])
    document.add_paragraph(f"Вариант ARS исправляет {ars_improved} ответов бейзлайна. В данном опыте шесть исправлений приходятся на графовые вопросы, одно — на выбор введения Captum, ещё одно — на переход к README PyKEEN. Text2SPARQL исправляет {graph_improved} графовых ответа. На текстовых и комбинированных вопросах число верных ответов этого варианта совпало с бейзлайном.")
    add_table(document, ["№", "Тип", "Бейзлайн", "ARS", "Text2SPARQL"], [
        [f"В{row['number']}", row["category"], row["baseline_verdict"], row["ars_verdict"], row["text_verdict"]]
        for row in rows
    ], [1.5, 4.2, 3.6, 3.6, 3.6])
    document.add_paragraph(f"Полные формулировки, эталоны, ответы и комментарии приведены в приложении А. Если дополнительно требовать числа версий в В3 и Nations в В12, результат ARS составит {ars_strict} из {len(rows)}. Для Text2SPARQL дополнительное требование чисел в В3 снизит итог до {text_strict} из {len(rows)}.")

    document.add_heading("6. Ошибки и ограничения", 1)
    add_table(document, ["Наблюдение", "Причина и следствие"], [
        ["В4, В11, В12 в Text2SPARQL", "Модель выбирает существующие старые узлы лицензий, у которых нет входящих связей hasLicense от библиотек. Запросы возвращают пустую выдачу. URI существуют, но для решения требуется выбрать связанные с библиотеками узлы."],
        ["В6 в Text2SPARQL", "В контексте 12 строк, ответ содержит 10. Генератор пропускает STonKGs и fschat. Ошибка возникает после успешного поиска."],
        ["В8 в Text2SPARQL", "Поиск выбирает инструкции установки. Ответ называет GitHub вместо Uber AI как место начала разработки Pyro."],
        ["В3 в Text2SPARQL", "Запрос возвращает 52 строки без LIMIT. Генератор выбирает правильные первые пять. Правильный итоговый ответ не означает оптимальность запроса."],
        ["В11 в ARS", "Модель перечисляет архитектуры из новостей timm. Эти упоминания не подтверждают наличие предобученных вариантов. Полный раздел Models отсутствует в исходном усечённом README."],
    ], [4.5, 12])
    document.add_paragraph("Все основные метрики относятся к исходным 12 вопросам и сохранённому снимку данных. Правила ARS и промпт Text2SPARQL разрабатывались на этом же наборе. Поэтому эксперимент показывает поведение на наборе разработки. Отдельная оценка на новых вопросах и проверка статистической устойчивости не проводились. Сравнение отражает совместный эффект маршрутизации, поиска, объёма контекста и генерации.")

    document.add_heading("7. Контрольный опыт и повторяемость", 1)
    document.add_paragraph("Для В11 отдельно расширен README timm разделом Models из зафиксированной версии исходного документа. Оба сравниваемых метода получили одинаковый расширенный корпус. Размер индекса бейзлайна увеличился с 366 до 378 записей. В его top-8 попала карточка timm, а нужный README не был извлечён. ARS выбрал текст по QID и дал подтверждённые семейства BEiT, EfficientNet, ResNet и Vision Transformer. Ответ бейзлайна остался неверным, ответ ARS стал верным. Этот контрольный опыт исключён из основной таблицы точности.")
    document.add_paragraph("Для ARS сохранены два независимых прогона. У 13 общих запросов — 12 основных и одного контрольного — тексты ответов совпали, а идентификаторы API различаются. Совпадение повторов характеризует устойчивость генерации на этих входах. Правильность устанавливается отдельной проверкой по источникам.")

    document.add_heading("8. Воспроизведение и состав материалов", 1)
    document.add_paragraph("Граф, онтология и корпус сохранены в корне WIKIBASE и каталоге data. Результаты бейзлайна читаются из выполненного ноутбука. ARS воспроизводится при LIVE=False и RUN=1 или RUN=2. Text2SPARQL по умолчанию читает кэш при WIKIBASE_LIVE=0. Отчёт строится из сохранённых протоколов и ответов без вызовов моделей.")
    add_table(document, ["Файл", "Назначение"], [
        ["Резы/задание_1_КР2.ipynb", "Карточки сущностей, векторный индекс, ответы и автоматическая оценка бейзлайна"],
        ["Резы/задание_2_КР2_ARS.ipynb", "Ручная маршрутизация, SPARQL, два прогона и контрольный опыт"],
        ["Резы/задание_2_КР2_Text2SPARQL.ipynb", "Планирование LLM, сгенерированные запросы, контексты и сравнение"],
        ["data/kr2_ars.json", "Ответы двух прогонов ARS и данные контрольного поиска"],
        ["data/kr2_text2sparql.json", "Полные запросы к API, ответы, планы и три этапа разработки"],
        ["data/kr2_ars_review.csv", "Ручная проверка бейзлайна и ARS"],
        ["data/kr2_text2sparql_review.csv", "Ручная проверка бейзлайна и Text2SPARQL"],
        ["scripts/06_generate_kr2_report.py", "Проверка согласованности источников и сборка общего отчёта"],
    ], [8.1, 8.4])
    document.add_paragraph("Для сборки из корня WIKIBASE выполните python scripts/06_generate_kr2_report.py. Нужны python-docx, rdflib и зависимости чтения бейзлайна — pandas, numpy и openai. Команда сохраняет Резы/Отчет_Контрольная_работа_2.docx. Для нового прогона моделей требуется отдельно настроенный API и повторная ручная проверка изменившихся ответов.")
    document.add_paragraph("На данном наборе наибольшую полноту даёт вариант с точными шаблонными запросами и соединением по QID. Text2SPARQL улучшает ответы на часть графовых вопросов, а его ошибки показывают необходимость проверки выбранных сущностей и сохранения полноты ответа генератора. Основные ограничения эксперимента связаны с усечёнными текстами, небольшим числом вопросов и разработкой методов на том же наборе.")

    document.add_heading("Приложение А. Полные ответы и ручная оценка", 1)
    document.add_paragraph("Ответы воспроизведены из сохранённых протоколов. Оценка «верно» относится ко всему вопросу по критериям раздела 5. Пунктуация, формулировки и состав исходных ответов сохранены.")
    for row in rows:
        document.add_heading(f"В{row['number']}. {row['category']} вопрос", 2)
        add_table(document, ["Поле или метод", "Содержание"], [
            ["Тип вопроса", row["category"]], ["Вопрос", row["question"]], ["Эталон", row["reference"]],
            [f"Бейзлайн\n{row['baseline_verdict']}", row["baseline"]],
            [f"ARS\n{row['ars_verdict']}", row["ars"]],
            [f"Text2SPARQL\n{row['text_verdict']}", row["text"]],
            ["Комментарий ARS", row["ars_reason"]], ["Комментарий Text2SPARQL", row["text_reason"]],
        ], [3.1, 13.4])
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(output.stem + ".tmp.docx")
    document.save(temporary)
    temporary.replace(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", nargs="?", type=Path,
                        default=ROOT / "Резы/Отчет_Контрольная_работа_2.docx")
    arguments = parser.parse_args()
    sources = load_sources(ROOT)
    create_report(sources, arguments.output)
    print(f"Сохранён отчёт {arguments.output.resolve()}")
    print("Бейзлайн", score(sources["rows"], "baseline_verdict"))
    print("ARS", score(sources["rows"], "ars_verdict"))
    print("Text2SPARQL", score(sources["rows"], "text_verdict"))


if __name__ == "__main__":
    main()
