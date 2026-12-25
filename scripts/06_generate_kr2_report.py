"""Собирает общий отчёт КР2 из сохранённых ответов трёх методов."""

import argparse
import ast
import csv
import json
import subprocess
import sys
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

from lxml import etree

import matplotlib
matplotlib.use("Agg")
from matplotlib import pyplot as plt
from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT, WD_TAB_LEADER
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.opc.constants import RELATIONSHIP_TYPE
from docx.shared import Cm, Pt, RGBColor
from rdflib import Graph, Namespace, RDF, OWL

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.kr2_baseline import read_results, _cards, _split_text, releases, sample_releases

PTE = Namespace("http://example.org/pytorch-ecosystem#")
REPOSITORY = "https://github.com/kvdep/WIKIBASE/blob/f4d1d13/"
TASK_URL = "https://docs.google.com/document/d/1glGfPOSjLxXqwZUQSKB1X2zTDJuFVzK10iiQ54_mPSs/edit"
CATEGORIES = ("Графовый", "Текстовый", "Комбинированный")
VERDICTS = {"верно", "неверно"}
ACCESS_DATE = "25.12.2026"
TULA_GUIDE = "https://tula.fa.ru/upload/constructor/95c/whh7iuez9h2tphmnna65029rqlcymetr/Tula_09.03.02_Met._rek._kontr._rabota_1.pdf"
LIBRARY_GUIDE = "https://library.fa.ru/adv_list.asp"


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
    cards = _cards(graph, ontology)
    lengths = [len(item[2]) for item in cards]
    all_releases = set()
    card_releases = set()
    for library, name in graph.subject_objects(PTE.libraryName):
        versions = releases(graph, library)
        all_releases.update((str(name), version, date) for date, version in versions if date.startswith("2023-"))
        card_releases.update((str(name), version, date) for date, version in sample_releases(versions) if date.startswith("2023-"))
    first_releases = sorted(all_releases, key=lambda item: (item[2], item[0].lower(), item[0], item[1]))[:10]
    licenses = []
    for license_uri in sorted(set(graph.subjects(RDF.type, PTE.SoftwareLicense)), key=str):
        licenses.append([
            graph.namespace_manager.qname(license_uri),
            str(graph.value(license_uri, PTE.licenseName) or ""),
            len(set(graph.subjects(PTE.hasLicense, license_uri))),
            ", ".join(str(item).rsplit("/", 1)[-1] for item in graph.objects(license_uri, OWL.sameAs)) or "—",
        ])
    rounds = []
    for name, records in text_cache["rounds"].items():
        values = list(records.values())
        rounds.append([
            name, len(values), sum(bool(item["error"]) for item in values),
            sum(bool(item["query"].strip()) and not item["error"] and not item["rows"] for item in values),
            sum(max(0, len(item["request_keys"]) - 2) for item in values),
        ])
    usage = {field: sum(responses[key]["usage"].get(field, 0) for key in keys)
             for field in ("prompt_tokens", "completion_tokens", "total_tokens")}
    first_run, second_run = ars_cache["runs"]["1"], ars_cache["runs"]["2"]
    common_keys = set(first_run) & set(second_run)
    return {
        "rows": rows, "card": card, "parameters": baseline_parameters(notebook),
        "triples": len(graph), "ontology": len(ontology),
        "libraries": len(set(graph.subjects(PTE.libraryName))),
        "versions": len(set(graph.subjects(RDF.type, PTE.SoftwareVersion))),
        "documents": len(corpus), "corpus_limit": max(len(item["text"]) for item in corpus),
        "model_versions": sorted({responses[key]["model"] for key in keys}),
        "final_calls": len(keys), "response_ids": len({responses[key]["response_id"] for key in keys}),
        "rounds": {name: len(items) for name, items in text_cache["rounds"].items()},
        "card_count": len(cards), "chunk_count": sum(len(_split_text(item["text"])) for item in corpus),
        "card_min": min(lengths), "card_max": max(lengths), "card_mean": sum(lengths) / len(lengths),
        "releases_2023": len(all_releases), "card_releases_2023": len(card_releases),
        "reference_releases_in_cards": len(set(first_releases) & card_releases),
        "licenses": licenses, "development": rounds, "usage": usage,
        "successful_selects": sum(bool(item["query"].strip()) and not item["error"] for item in final.values()),
        "text_routes": sum(item["plan"]["route"] == "text" for item in final.values()),
        "ars_shared": len(common_keys),
        "ars_equal": sum(first_run[key]["answer"] == second_run[key]["answer"] for key in common_keys),
        "ars_distinct": sum(first_run[key]["response_id"] != second_run[key]["response_id"] for key in common_keys),
    }


def score(rows, verdict):
    correct = sum(row[verdict] == "верно" for row in rows)
    percentage = f"{100 * correct / len(rows):.1f}".replace(".", ",")
    return f"{correct}/{len(rows)} ({percentage} %)"


def set_font(style, size):
    style.font.name = "Times New Roman"
    style.font.size = Pt(size)
    style.font.italic = False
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
    for spacing in properties.findall(qn("w:spacing")):
        properties.remove(spacing)


def add_link(paragraph, title, target):
    link = OxmlElement("w:hyperlink")
    link.set(qn("r:id"), paragraph.part.relate_to(target, RELATIONSHIP_TYPE.HYPERLINK, is_external=True))
    run = OxmlElement("w:r")
    properties = OxmlElement("w:rPr")
    color = OxmlElement("w:color")
    color.set(qn("w:val"), "000000")
    properties.append(color)
    underline = OxmlElement("w:u")
    underline.set(qn("w:val"), "none")
    properties.append(underline)
    run.append(properties)
    text = OxmlElement("w:t")
    text.text = title
    run.append(text)
    link.append(run)
    paragraph._p.append(link)


def add_table(document, caption, headers, rows, widths):
    """Добавляет подписанную таблицу с повторяемой шапкой и неделимыми строками."""
    paragraph = document.add_paragraph(caption, style="Caption")
    paragraph.paragraph_format.keep_with_next = True
    table = document.add_table(rows=1, cols=len(headers))
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = False
    properties = table._tbl.tblPr
    title = OxmlElement("w:tblCaption")
    title.set(qn("w:val"), caption)
    properties.append(title)
    borders = OxmlElement("w:tblBorders")
    for side in ("top", "left", "bottom", "right", "insideH", "insideV"):
        border = OxmlElement("w:" + side)
        border.set(qn("w:val"), "single")
        border.set(qn("w:sz"), "4")
        border.set(qn("w:color"), "000000")
        borders.append(border)
    properties.append(borders)
    for index, width in enumerate(widths):
        table.columns[index].width = Cm(width)
    for index, values in enumerate([headers, *rows]):
        row = table.rows[0] if index == 0 else table.add_row()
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
            for side, amount in (("top", 45), ("bottom", 45), ("left", 95), ("right", 95)):
                margin = OxmlElement("w:" + side)
                margin.set(qn("w:w"), str(amount))
                margin.set(qn("w:type"), "dxa")
                margins.append(margin)
            cell._tc.get_or_add_tcPr().append(margins)
            for paragraph in cell.paragraphs:
                paragraph.paragraph_format.space_after = Pt(0)
                paragraph.paragraph_format.space_before = Pt(0)
                paragraph.paragraph_format.first_line_indent = Cm(0)
                paragraph.paragraph_format.line_spacing = 1.0
                paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER if index == 0 else WD_ALIGN_PARAGRAPH.LEFT
                paragraph.paragraph_format.keep_together = False
                paragraph.paragraph_format.keep_with_next = index == 0
                for run in paragraph.runs:
                    run.font.name = "Times New Roman"
                    run.font.size = Pt(11)
                    run.font.color.rgb = RGBColor(0, 0, 0)
                    run.bold = index == 0
            if index == 0:
                shading = OxmlElement("w:shd")
                shading.set(qn("w:fill"), "FFFFFF")
                cell._tc.get_or_add_tcPr().append(shading)
    return table


def add_section(document, title, *, centered=False):
    paragraph = document.add_heading(title, 1)
    if centered:
        paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
        paragraph.paragraph_format.first_line_indent = Cm(0)
    return paragraph


def add_contents(document):
    """Создаёт нативное поле содержания и закладку для обновления в Word."""
    title = document.add_paragraph("СОДЕРЖАНИЕ", style="Title")
    title.paragraph_format.page_break_before = True
    paragraph = document.add_paragraph()
    paragraph.paragraph_format.first_line_indent = Cm(0)
    start = OxmlElement("w:bookmarkStart")
    start.set(qn("w:id"), "0")
    start.set(qn("w:name"), "Kr2Toc")
    paragraph._p.append(start)
    for tag in ("begin", "separate", "end"):
        run = OxmlElement("w:r")
        field = OxmlElement("w:fldChar")
        field.set(qn("w:fldCharType"), tag)
        run.append(field)
        paragraph._p.append(run)
        if tag == "begin":
            instruction_run = OxmlElement("w:r")
            instruction = OxmlElement("w:instrText")
            instruction.set(qn("xml:space"), "preserve")
            instruction.text = ' TOC \\o "1-1" \\h \\z \\u '
            instruction_run.append(instruction)
            paragraph._p.append(instruction_run)
    end = OxmlElement("w:bookmarkEnd")
    end.set(qn("w:id"), "0")
    paragraph._p.append(end)


def add_accuracy_figure(document, rows):
    """Строит диаграмму по тем же ручным оценкам, что и таблица сравнения."""
    plt.rcParams.update({"font.family": "Times New Roman", "font.size": 11})
    labels = ("Графовые", "Текстовые", "Комбинированные", "Все вопросы")
    groups = [[row for row in rows if row["category"] == category] for category in CATEGORIES] + [rows]
    figure, axis = plt.subplots(figsize=(6.5, 3.7))
    for index, (method, key, color, hatch) in enumerate((
        ("Бейзлайн", "baseline_verdict", "white", "///"),
        ("ARS", "ars_verdict", "0.45", ""),
        ("Text2SPARQL", "text_verdict", "0.8", "xx"),
    )):
        values = [100 * sum(row[key] == "верно" for row in group) / len(group) for group in groups]
        positions = [position + (index - 1) * 0.24 for position in range(len(groups))]
        bars = axis.bar(positions, values, width=0.24, color=color, edgecolor="black", hatch=hatch, label=method)
        axis.bar_label(bars, labels=[f"{value:.1f}".replace(".", ",") for value in values], padding=3, fontsize=11)
    axis.set_xticks(range(len(labels)), labels)
    axis.tick_params(axis="x", labelsize=11)
    axis.set_ylabel("Верных ответов, %")
    axis.set_ylim(0, 116)
    axis.set_yticks((0, 25, 50, 75, 100))
    axis.legend(loc="upper center", bbox_to_anchor=(0.5, 1.13), ncol=3, frameon=False)
    axis.spines[["top", "right"]].set_visible(False)
    figure.tight_layout()
    image = BytesIO()
    figure.savefig(image, format="png", dpi=220)
    plt.close(figure)
    image.seek(0)
    paragraph = document.add_paragraph()
    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    paragraph.paragraph_format.first_line_indent = Cm(0)
    paragraph.paragraph_format.keep_with_next = True
    paragraph.add_run().add_picture(image, width=Cm(16.5))
    caption = document.add_paragraph("Рисунок 1 — Доля верных ответов по типам вопросов", style="Caption")
    caption.alignment = WD_ALIGN_PARAGRAPH.CENTER
    caption.paragraph_format.keep_with_next = False


def add_bibliography(document):
    """Добавляет электронные источники с датой обращения и нативными URL."""
    add_section(document, "СПИСОК ИСПОЛЬЗОВАННЫХ ИСТОЧНИКОВ", centered=True)
    sources = [
        ("Контрольная работа 2. Разработка метода поиска ответов по базе знаний", TASK_URL),
        ("WIKIBASE. Репозиторий проекта. Снимок f4d1d13", "https://github.com/kvdep/WIKIBASE/tree/f4d1d13"),
        ("WIKIBASE. Базовый метод. Выполненный ноутбук задания 1 КР2", REPOSITORY + "Резы/задание_1_КР2.ipynb"),
        ("WIKIBASE. Метод с ручной маршрутизацией ARS. Выполненный ноутбук", REPOSITORY + "Резы/задание_2_КР2_ARS.ipynb"),
        ("WIKIBASE. Text2SPARQL. Выполненный ноутбук", REPOSITORY + "Резы/задание_2_КР2_Text2SPARQL.ipynb"),
        ("WIKIBASE. Протокол ручной оценки ARS", REPOSITORY + "data/kr2_ars_review.csv"),
        ("WIKIBASE. Протокол ручной оценки Text2SPARQL", REPOSITORY + "data/kr2_text2sparql_review.csv"),
        ("WIKIBASE. Сохранённые прогоны ARS", REPOSITORY + "data/kr2_ars.json"),
        ("WIKIBASE. Запросы, ответы и этапы разработки Text2SPARQL", REPOSITORY + "data/kr2_text2sparql.json"),
        ("Тульский филиал Финансового университета. Методические рекомендации по выполнению контрольной работы для направления 09.03.02. 2024", TULA_GUIDE),
        ("Библиотечно-информационный комплекс Финансового университета. Рекомендации по оформлению библиографических списков", LIBRARY_GUIDE),
        ("PyTorch Image Models. README. Раздел Models. Версия 43b549bfe9d680bc94284cfd0b611152d18e97d7", "https://github.com/huggingface/pytorch-image-models/blob/43b549bfe9d680bc94284cfd0b611152d18e97d7/README.md#L239-L376"),
    ]
    for number, (title, target) in enumerate(sources, 1):
        paragraph = document.add_paragraph(f"{number}. {title}. — Текст : электронный. — URL: ", style="Bibliography")
        paragraph.alignment = WD_ALIGN_PARAGRAPH.LEFT
        add_link(paragraph, target, target)
        paragraph.add_run(f" (дата обращения: {ACCESS_DATE}).")


def create_report(sources, output):
    """Создаёт оформленный отчёт с нативным содержанием и полным протоколом."""
    document = Document()
    for setting in document.settings.element.xpath('./w:compat/w:compatSetting[@w:name="compatibilityMode"]'):
        setting.set(qn("w:val"), "15")
    section = document.sections[0]
    section.page_width, section.page_height = Cm(21), Cm(29.7)
    section.left_margin, section.right_margin = Cm(3), Cm(1.5)
    section.top_margin, section.bottom_margin = Cm(2), Cm(2)
    section.different_first_page_header_footer = True
    for name in ("TOC 1", "TOC 2", "Bibliography"):
        if name not in document.styles:
            document.styles.add_style(name, WD_STYLE_TYPE.PARAGRAPH)
    for name in ("Normal", "Title", "Subtitle", "Heading 1", "Heading 2", "Footer", "Caption", "TOC 1", "TOC 2"):
        style = document.styles[name]
        set_font(style, 14)
        formatting = style.paragraph_format
        formatting.line_spacing = 1.5
        formatting.space_before = Pt(0)
        formatting.space_after = Pt(0)
    normal = document.styles["Normal"].paragraph_format
    normal.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    normal.first_line_indent = Cm(1.25)
    for name in ("Title", "Subtitle", "Caption", "Footer", "TOC 1", "TOC 2"):
        document.styles[name].paragraph_format.first_line_indent = Cm(0)
    for name in ("Title", "Subtitle"):
        document.styles[name].paragraph_format.alignment = WD_ALIGN_PARAGRAPH.CENTER
    for name in ("TOC 1", "TOC 2"):
        document.styles[name].paragraph_format.tab_stops.add_tab_stop(
            Cm(16.5), WD_TAB_ALIGNMENT.RIGHT, WD_TAB_LEADER.DOTS,
        )
    for border in document.styles["Title"].element.xpath("./w:pPr/w:pBdr/w:bottom"):
        border.set(qn("w:val"), "nil")
    for name in ("Heading 1", "Heading 2"):
        style = document.styles[name]
        style.font.bold = True
        style.paragraph_format.first_line_indent = Cm(1.25)
        style.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.LEFT
        style.paragraph_format.keep_with_next = True
    document.styles["Heading 1"].paragraph_format.page_break_before = True
    document.styles["Heading 1"].paragraph_format.space_after = Pt(14)
    document.styles["Title"].font.bold = True
    document.styles["Title"].paragraph_format.space_after = Pt(14)
    document.styles["Title"].paragraph_format.keep_with_next = True
    set_font(document.styles["Footer"], 12)
    document.styles["Footer"].paragraph_format.line_spacing = 1.0
    bibliography = document.styles["Bibliography"]
    set_font(bibliography, 12)
    bibliography.paragraph_format.first_line_indent = Cm(0)
    bibliography.paragraph_format.line_spacing = Pt(15)
    bibliography.paragraph_format.space_after = Pt(3)
    set_font(document.styles["Caption"], 12)
    document.styles["Caption"].font.bold = False
    document.styles["Caption"].font.italic = False
    document.styles["Caption"].paragraph_format.alignment = WD_ALIGN_PARAGRAPH.LEFT
    document.styles["Caption"].paragraph_format.line_spacing = 1.0
    document.styles["Caption"].paragraph_format.space_before = Pt(6)
    document.styles["Caption"].paragraph_format.space_after = Pt(4)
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

    university = document.add_paragraph(style="Subtitle")
    university.add_run("Федеральное государственное образовательное бюджетное учреждение\nвысшего образования\n")
    university.add_run("«Финансовый университет при Правительстве Российской Федерации»").bold = True
    title = document.add_paragraph("ОТЧЕТ О КОНТРОЛЬНОЙ РАБОТЕ № 2", style="Title")
    title.runs[0].font.size = Pt(16)
    title.paragraph_format.space_before = Pt(140)
    discipline = document.add_paragraph("по дисциплине «Семантические технологии»", style="Subtitle")
    discipline.paragraph_format.space_after = Pt(30)
    topic = document.add_paragraph("Разработка и оценка методов поиска ответов\nпо базе знаний WIKIBASE", style="Subtitle")
    topic.runs[0].bold = True
    city = section.first_page_footer.paragraphs[0]
    city.alignment = WD_ALIGN_PARAGRAPH.CENTER
    city.add_run("Москва 2026").font.size = Pt(14)

    abstract = document.add_paragraph("РЕФЕРАТ", style="Title")
    abstract.paragraph_format.page_break_before = True
    report_counts = document.add_paragraph()
    report_counts.paragraph_format.first_line_indent = Cm(0)
    page_count = OxmlElement("w:fldSimple")
    page_count.set(qn("w:instr"), "NUMPAGES")
    report_counts._p.append(page_count)
    keywords = document.add_paragraph("БАЗА ЗНАНИЙ, RDF, SPARQL, RAG, МАРШРУТИЗАЦИЯ, TEXT2SPARQL, ИЗВЛЕЧЕНИЕ ФАКТОВ, ОЦЕНКА ОТВЕТОВ")
    keywords.paragraph_format.first_line_indent = Cm(0)
    keywords.paragraph_format.space_before = Pt(14)
    keywords.paragraph_format.space_after = Pt(14)
    document.add_paragraph("В работе сравниваются три способа получения ответов по базе знаний WIKIBASE. Объект исследования — поиск по графу библиотек PyTorch и сохранённым документам README. Цель работы состоит в проверке того, как выбор источников и способ извлечения фактов влияют на полноту ответа языковой модели.")
    document.add_paragraph("Базовый метод ищет текстовые карточки и фрагменты README по эмбеддингам. Метод ARS использует ручную маршрутизацию и шаблоны SPARQL. В Text2SPARQL языковая модель выбирает маршрут и строит запрос по онтологии, а текстовый поиск выполняется с помощью TF-IDF. Модель формирования ответов — GPT-4o mini. Все методы проверены на общих 12 вопросах, включающих графовые, текстовые и комбинированные запросы.")
    document.add_paragraph(f"По единой ручной оценке бейзлайн дал {score(rows, 'baseline_verdict')}, ARS — {score(rows, 'ars_verdict')}, Text2SPARQL — {score(rows, 'text_verdict')}. Полные ответы, эталоны и обоснования сохранены в приложении. Для ARS отдельно рассмотрены повторный прогон и контрольный опыт с расширенным README timm.")
    document.add_paragraph("Результат ограничен исходными вопросами и сохранённым снимком данных. Правила и промпты разрабатывались на этом же наборе. Отчёт и его показатели воспроизводятся из ноутбуков, протоколов ручной оценки и кэшей без повторных обращений к моделям.")
    add_contents(document)

    add_section(document, "ПЕРЕЧЕНЬ СОКРАЩЕНИЙ И ОБОЗНАЧЕНИЙ", centered=True)
    for definition in (
        "RDF — модель представления данных в виде триплетов «субъект — предикат — объект».",
        "SPARQL — язык запросов к RDF-графам.",
        "RAG — формирование ответа языковой моделью по предварительно найденным сведениям.",
        "LLM — большая языковая модель.",
        "ARS — обозначение метода с ручной маршрутизацией и шаблонами SPARQL.",
        "Text2SPARQL — построение запроса SPARQL по вопросу на естественном языке.",
        "TF-IDF — взвешивание слов по частоте в документе и распространённости в корпусе.",
        "URI — идентификатор ресурса, используемый для узлов и свойств графа.",
        "QID — идентификатор сущности Wikidata для связи графа с текстовым корпусом.",
        "README — документ с описанием программной библиотеки.",
        "top-k — число записей, отбираемых поиском для формирования контекста.",
    ):
        definition_paragraph = document.add_paragraph(definition)
        definition_paragraph.paragraph_format.first_line_indent = Cm(0)
        definition_paragraph.paragraph_format.space_after = Pt(6)

    add_section(document, "ВВЕДЕНИЕ", centered=True)
    document.add_paragraph("Цель работы — разработать и сравнить методы получения ответов из базы знаний, созданной в контрольной работе № 1. Предметная область включает библиотеки экосистемы PyTorch, их лицензии, репозитории и выпуски версий [1, 2].")
    document.add_paragraph("Для достижения цели сформирован общий индекс текстовых описаний сущностей и фрагментов README, реализованы базовый поиск по эмбеддингам и два собственных метода. Первый использует ручную маршрутизацию и шаблоны SPARQL, второй строит план и запрос языковой моделью. Все решения проверены на одном наборе из 12 вопросов КР1.")
    document.add_paragraph("В работе исследуется, как способ извлечения фактов влияет на полноту ответов при сохранении одной модели формирования текста. Оценка включает проверку каждого ответа по эталону, расчёт доли верных ответов по типам вопросов и разбор причин ошибок. Полный протокол приведён в приложении А.")

    add_section(document, "1 Исходные данные и постановка задачи")
    document.add_paragraph("База знаний состоит из онтологии, графа и сохранённых фрагментов README. Граф содержит свойства библиотек, лицензии, репозитории и версии с датами. Объёмы исходных данных приведены в таблице 1. В основном эксперименте используется один и тот же снимок данных для всех методов [2].")
    add_table(document, "Таблица 1 — Исходные данные эксперимента", ["Данные", "Объём"], [
        ["Триплеты графа знаний", str(sources["triples"])],
        ["Триплеты онтологии", str(sources["ontology"])],
        ["Библиотечные сущности", f"{sources['libraries']} с учётом центрального узла PyTorch"],
        ["Записи о версиях", str(sources["versions"])],
        ["Документы README", f"{sources['documents']}, до {sources['corpus_limit']} символов каждый"],
        ["Вопросы", "6 графовых, 4 текстовых, 2 комбинированных"],
    ], [6.2, 10.3])
    document.add_paragraph("Графовые вопросы требуют фильтрации, агрегации, сортировки и переходов по связям. Текстовые вопросы обращаются к описаниям возможностей и происхождения библиотек. В комбинированных сначала выбирается сущность по условиям графа, затем извлекаются сведения из её README.")
    document.add_paragraph("Для каждой библиотеки граф хранит отдельный URI. Совпадающий адрес репозитория у двух записей не объединяет их в одну сущность. Даты релизов представлены типизированными литералами. Эти особенности учитываются при проверке полноты списков, числа библиотек и порядка выпусков.")

    add_section(document, "2 Базовый метод")
    document.add_paragraph("Для каждой библиотечной сущности сформирована текстовая карточка из имени, класса, описания, зависимостей, лицензии, репозитория и сведений о версиях. Карточки и фрагменты README объединены в один индекс. Для вопроса выбираются ближайшие записи по косинусному сходству, затем GPT-4o mini формирует ответ по найденному контексту [3]. Параметры приведены в таблице 2.")
    average = f"{sources['card_mean']:.1f}".replace(".", ",")
    index_size = sources["card_count"] + sources["chunk_count"]
    add_table(document, "Таблица 2 — Параметры базового метода", ["Параметр", "Значение"], [
        ["Модель эмбеддингов", params["EMBED_MODEL"]],
        ["Размерность", "1536"],
        ["Размер фрагмента", f"{params['CHUNK_SIZE']} символов"],
        ["Перекрытие", f"{params['CHUNK_OVERLAP']} символов"],
        ["Количество найденных записей", f"top_k = {params['TOP_K']}"],
        ["Состав индекса", f"{sources['card_count']} карточки сущностей и {sources['chunk_count']} фрагментов README, всего {index_size} записей"],
        ["Длина карточек", f"От {sources['card_min']} до {sources['card_max']} символов, средняя {average}"],
        ["Генератор и провайдер", f"{params['CHAT_MODEL']}, OpenRouter"],
        ["Температура", str(params["temperature"])],
        ["Лимит ответа max_tokens", params["max_tokens"]],
    ], [6.2, 10.3])
    document.add_paragraph("Пример сериализованной карточки PyKEEN взят из сохранённого вывода базового ноутбука и приведён в таблице 3 [3].")
    add_table(document, "Таблица 3 — Сериализованная карточка PyKEEN", ["Карточка сущности"], [[sources["card"]]], [16.5])
    document.add_paragraph("Карточка объединяет связанные узлы графа в одном тексте. Для библиотек с большим числом релизов в неё попадают первые четыре и последние шесть записей. Часть фактов о промежуточных версиях теряется до поиска. Вопрос В1 требует 23 пары имени и числа версий, а top-8 ограничивает объём найденной информации.")
    document.add_paragraph(f"Число уникальных сочетаний библиотеки, версии и даты за 2023 год в исходном графе составляет {sources['releases_2023']}. В карточках после отбора примеров остаются {sources['card_releases_2023']} записи. Покрытие первых десяти релизов из В5 составляет {sources['reference_releases_in_cards']} из 10. Ограничение возникает на этапе сериализации, поэтому одно увеличение числа найденных фрагментов не восстанавливает потерянные сведения.")

    add_section(document, "3 Метод с ручной маршрутизацией и SPARQL")
    document.add_paragraph("Вариант ARS переносит точные вычисления в RDFLib. Разбор вопроса задан вручную через регулярные выражения. Из формулировки выделяются класс, лицензия, числовой порог, год, размер списка и необходимость текстового источника [4]. Признак g обозначает наличие графовых ограничений, признак t — обращение к README. Выбор маршрута показан в таблице 4.")
    add_table(document, "Таблица 4 — Маршрутизация ARS по признакам вопроса", ["g", "t", "Маршрут", "Извлекаемые сведения"], [
        ["1", "0", "Графовый", "Все строки результата SPARQL"],
        ["0", "1", "Текстовый", "README по имени библиотеки или псевдониму"],
        ["1", "1", "Комбинированный", "Сущность из SPARQL и её README по QID"],
        ["0", "0", "Не распознан", "Ошибка до вызова генератора"],
    ], [1, 1, 4.4, 10.1])
    document.add_paragraph("Полученные параметры заполняют шаблоны SELECT для списков библиотек, группировки лицензий и релизов. В контекст передаются все строки результата. Для текстового вопроса документ выбирается по имени или псевдониму библиотеки. В комбинированном вопросе SPARQL сначала находит библиотеку, а owl:sameAs даёт QID для соединения с корпусом. Для вопросов о введении берётся первый содержательный абзац, в остальных случаях передаётся полный доступный фрагмент README выбранной библиотеки.")
    document.add_paragraph("Такое решение мотивировано точными условиями вопросов. Агрегация выполняется по всему графу, а сортировка и LIMIT применяются в запросе. Это позволяет получить полные выборки и сохранить нужный порядок. Правила разработаны на тех же вопросах, поэтому перенос на новые формулировки зависит от покрытия словаря и шаблонов.")

    add_section(document, "4 Text2SPARQL с планированием языковой моделью")
    document.add_paragraph("Второй собственный вариант использует LLM для выбора маршрута и построения SPARQL. Планировщик получает текст вопроса, компактное описание классов и свойств онтологии, а также словари реальных имён и URI. Он возвращает JSON с маршрутом, запросом SPARQL и английским текстовым запросом. Номер вопроса, его эталон и оценка в планирование и генерацию не передаются [5].")
    document.add_paragraph("Для графового маршрута RDFLib выполняет локальный SELECT. При ошибке движка модель получает сообщение об ошибке и одну попытку исправления. Для текстового маршрута TF-IDF ранжирует фрагменты всего исходного корпуса и выбирает четыре. В комбинированном маршруте документы ограничиваются QID из SPARQL, затем выбираются два фрагмента. TF-IDF использует английские стоп-слова, униграммы и биграммы. Размер фрагмента и перекрытие соответствуют правилам бейзлайна.")
    document.add_paragraph("Мотивация этого варианта — поручить построение запроса модели, использующей схему и формулировку вопроса. Модель формирования ответа и температура сохранены. Условия генерации сопоставлены в таблице 5. Системная инструкция одинакова у трёх методов, явное ограничение длины ответа и провайдер различаются.")
    add_table(document, "Таблица 5 — Условия формирования ответов", ["Условие", "Бейзлайн", "ARS", "Text2SPARQL"], [
        ["Модель", "GPT-4o mini", "GPT-4o mini", "GPT-4o mini"],
        ["Провайдер", "OpenRouter", "OpenRouter", "ProxyAPI"],
        ["Температура", "0", "0", "0"],
        ["max_tokens", "Явно не задан", "1200", "1200"],
        ["Системная инструкция", "Общая", "Та же", "Та же"],
    ], [4.5, 4, 4, 4])
    document.add_paragraph("Первая версия промпта переносила точки из Turtle после PREFIX. Её проверка была остановлена после пяти вопросов. Затем уточнён синтаксис и проведён прогон всех 12 вопросов. В окончательном варианте схема представлена компактно и дополнена реальными URI. Этапы сохранены в кэше [9], их диагностика приведена в таблице 6.")
    add_table(document, "Таблица 6 — Диагностика этапов разработки Text2SPARQL", ["Этап", "Вопросов", "Ошибок после исправления", "Пустых успешных SELECT", "Повторных запросов"], sources["development"], [2.4, 2.4, 4, 4.2, 3.5])
    document.add_paragraph(f"В финальном прогоне успешно выполнены {sources['successful_selects']} запросов SELECT. Ещё {sources['text_routes']} вопроса направлены только в TF-IDF. В таблице ошибок указано число вопросов, для которых ошибка движка сохранилась после единственной попытки исправления. Успешный SELECT с нулём строк означает допустимый синтаксис и пустую выдачу.")
    usage = sources["usage"]
    document.add_paragraph(f"Для итогового прогона сохранены {sources['final_calls']} обращения с {sources['response_ids']} различными идентификаторами ответов API. Использовано {usage['prompt_tokens']} входных и {usage['completion_tokens']} выходных токенов, всего {usage['total_tokens']}. Фактическая версия модели — {', '.join(sources['model_versions'])}. Объём относится только к уникальным запросам финального прогона. Предыдущие этапы в него не включены [9].")

    add_section(document, "5 Оценка и сравнение результатов")
    document.add_paragraph("Единица оценки — вопрос. Ответ считается верным, если содержит все явно запрошенные факты без ошибок и неподтверждённых дополнений. Для списков проверяются состав, соответствие значений и указанный порядок. Доля верных ответов вычисляется как отношение числа верных ответов к числу вопросов. Ручные решения по каждому ответу сохранены в двух протоколах [6, 7].")
    document.add_paragraph(f"В основном сравнении используется единая ручная оценка бейзлайна. Его исходная автоматическая проверка дала {automatic_correct} из {len(rows)}, а ручная — {baseline_correct} из {len(rows)}. Различие относится к В10. Автоматическая проверка нашла четыре нужных термина, но пропустила добавленные TCAV и TracIn из другого абзаца README. В В3 вопрос явно требует пять имён и порядок, числа версий приведены в эталоне как пояснение. В В12 требуется библиотека, операции и пример модели, название набора Nations также является пояснением эталона.")
    summary = []
    for category in (*CATEGORIES, "Все вопросы"):
        part = rows if category == "Все вопросы" else [row for row in rows if row["category"] == category]
        summary.append([category, score(part, "baseline_verdict"), score(part, "ars_verdict"), score(part, "text_verdict")])
    document.add_paragraph(f"Полные формулировки, эталоны, ответы и комментарии приведены в приложении А. Если дополнительно требовать числа версий в В3 и Nations в В12, результат ARS составит {ars_strict} из {len(rows)}. Для Text2SPARQL дополнительное требование чисел в В3 снизит итог до {text_strict} из {len(rows)}.")
    document.add_paragraph("Общие результаты приведены в таблице 7 и на рисунке 1. Для всех методов используются одинаковые вопросы и критерии ручной оценки.")
    add_table(document, "Таблица 7 — Правильность ответов по типам вопросов", ["Тип вопросов", "Бейзлайн", "ARS", "Text2SPARQL"], summary, [4.5, 4, 4, 4])
    add_accuracy_figure(document, rows)
    document.add_paragraph(f"Вариант ARS исправляет {ars_improved} ответов бейзлайна. В данном опыте шесть исправлений приходятся на графовые вопросы, одно — на выбор введения Captum, ещё одно — на переход к README PyKEEN. Text2SPARQL исправляет {graph_improved} графовых ответа. На текстовых и комбинированных вопросах число верных ответов этого варианта совпало с бейзлайном. Вердикты по каждому вопросу сопоставлены в таблице 8.")
    add_table(document, "Таблица 8 — Вердикты по всем вопросам", ["№", "Тип", "Бейзлайн", "ARS", "Text2SPARQL"], [
        [f"В{row['number']}", row["category"], row["baseline_verdict"], row["ars_verdict"], row["text_verdict"]] for row in rows
    ], [1.7, 4.1, 3.5, 3.4, 3.8])

    add_section(document, "6 Ошибки и ограничения")
    orphan_count = sum(item[2] == 0 for item in sources["licenses"])
    document.add_paragraph(f"В графе обнаружено {len(sources['licenses'])} узлов лицензий. У {orphan_count} из них отсутствуют входящие связи hasLicense от библиотек. Полный перечень приведён в таблице 9. Для отбора библиотек по лицензии требуется выбирать узел, с которым действительно связаны библиотечные сущности.")
    add_table(document, "Таблица 9 — Связи узлов лицензий с библиотеками", ["Узел лицензии", "Название", "Связей", "owl:sameAs"], sources["licenses"], [5.8, 6, 2, 2.7])
    document.add_paragraph("Text2SPARQL выбирает в части вопросов существующие старые узлы лицензий без нужных входящих связей. Это приводит к пустой выдаче. Другие ошибки возникают при извлечении README и формировании ответа. Их разбор приведён в таблице 10 [7].")
    add_table(document, "Таблица 10 — Причины ошибок и ограничения методов", ["Наблюдение", "Причина и следствие"], [
        ["В4, В11, В12 в Text2SPARQL", "Выбраны существующие старые узлы лицензий без входящих hasLicense. Запросы возвращают пустую выдачу."],
        ["В6 в Text2SPARQL", "В контексте 12 строк, ответ содержит 10. Генератор пропускает STonKGs и fschat. Ошибка возникает после успешного поиска."],
        ["В8 в Text2SPARQL", "Поиск выбирает инструкции установки. Ответ называет GitHub вместо Uber AI как место начала разработки Pyro."],
        ["В3 в Text2SPARQL", "Запрос возвращает 52 строки без LIMIT. Генератор выбирает правильные первые пять. Правильный итоговый ответ не гарантирует оптимальности запроса."],
        ["В11 в ARS", "Модель перечисляет архитектуры из новостей timm. Эти упоминания не подтверждают наличие предобученных вариантов. Полный раздел Models отсутствует в исходном усечённом README."],
    ], [4.5, 12])

    add_section(document, "7 Контрольный опыт и повторяемость")
    document.add_paragraph("Для В11 отдельно расширен README timm разделом Models из зафиксированной версии исходного документа [12]. Оба сравниваемых метода получили одинаковый расширенный корпус. Размер индекса бейзлайна увеличился с 366 до 378 записей. В его top-8 попала карточка timm, а нужный README не был извлечён. ARS выбрал текст по QID и дал подтверждённые семейства BEiT, EfficientNet, ResNet и Vision Transformer. Ответ бейзлайна остался неверным, ответ ARS стал верным. Этот контрольный опыт исключён из основной таблицы точности [4, 6, 8].")
    document.add_paragraph(f"Для ARS сохранены два независимых прогона. У {sources['ars_shared']} общих запросов — 12 основных и одного контрольного — совпали {sources['ars_equal']} текстов ответов, различаются {sources['ars_distinct']} идентификаторов API. Совпадение повторов характеризует устойчивость генерации на этих входах. Правильность устанавливается отдельной проверкой по источникам [8].")
    document.add_paragraph("Все основные метрики относятся к исходным 12 вопросам и сохранённому снимку данных. Правила ARS и промпт Text2SPARQL разрабатывались на этом же наборе. Отдельная оценка на новых вопросах и проверка статистической устойчивости не проводились. Сравнение отражает совместный эффект маршрутизации, поиска, объёма контекста и генерации. Изменение корпуса или правил требует нового прогона и ручной проверки.")

    add_section(document, "8 Воспроизведение и состав материалов")
    document.add_paragraph("Граф, онтология и корпус сохранены в корне WIKIBASE и каталоге data. Результаты бейзлайна читаются из выполненного ноутбука. ARS воспроизводится при LIVE=False и RUN=1 или RUN=2. Text2SPARQL по умолчанию читает кэш при WIKIBASE_LIVE=0. Отчёт строится из сохранённых протоколов и ответов без вызовов моделей. Состав материалов приведён в таблице 11.")
    add_table(document, "Таблица 11 — Материалы для воспроизведения работы", ["Файл", "Назначение"], [
        ["Резы/задание_1_КР2.ipynb", "Карточки сущностей, векторный индекс, ответы и автоматическая оценка бейзлайна"],
        ["Резы/задание_2_КР2_ARS.ipynb", "Ручная маршрутизация, SPARQL, два прогона и контрольный опыт"],
        ["Резы/задание_2_КР2_Text2SPARQL.ipynb", "Планирование LLM, сгенерированные запросы, контексты и сравнение"],
        ["data/kr2_ars.json", "Ответы двух прогонов ARS и данные контрольного поиска"],
        ["data/kr2_text2sparql.json", "Полные запросы к API, ответы, планы и этапы разработки"],
        ["data/kr2_ars_review.csv", "Ручная проверка бейзлайна и ARS"],
        ["data/kr2_text2sparql_review.csv", "Ручная проверка бейзлайна и Text2SPARQL"],
        ["scripts/06_generate_kr2_report.py", "Сверка источников и сборка DOCX"],
        ["scripts/07_finalize_kr2_report.ps1", "Обновление содержания и продолжений таблиц в Word"],
    ], [8.1, 8.4])
    document.add_paragraph("Для сборки из корня WIKIBASE выполните python scripts/06_generate_kr2_report.py. Нужны python-docx, rdflib, matplotlib и зависимости чтения бейзлайна — pandas, numpy и openai. Финальная обработка выполняется в Microsoft Word через PowerShell. Команда сохраняет Резы/Отчет_Контрольная_работа_2.docx. Для нового прогона моделей требуется отдельно настроенный API и повторная ручная проверка изменившихся ответов.")
    document.add_paragraph("Оформление следует рекомендациям Тульского филиала Финансового университета и библиотеки ФУ [10, 11]. Содержание эксперимента соответствует заданию КР2 по семантическим технологиям [1].")

    add_section(document, "ЗАКЛЮЧЕНИЕ", centered=True)
    document.add_paragraph(f"Выполнена реализация и проверка трёх методов ответа на вопросы по базе знаний WIKIBASE. По единым ручным критериям бейзлайн дал {score(rows, 'baseline_verdict')}, ARS — {score(rows, 'ars_verdict')}, Text2SPARQL — {score(rows, 'text_verdict')}. На данном наборе наибольшую полноту обеспечили точные шаблонные запросы с переходом к тексту по QID.")
    document.add_paragraph("Text2SPARQL улучшил часть графовых ответов. Его ошибки показывают важность проверки выбранных сущностей и полноты итогового ответа. Наличие допустимого запроса не гарантирует получения нужных фактов. Ограничения усечённого корпуса и разработка на тех же вопросах учитываются при интерпретации результатов.")
    add_bibliography(document)

    add_section(document, "ПРИЛОЖЕНИЕ А\nПолные ответы и ручная оценка", centered=True)
    document.add_paragraph("Ответы воспроизведены из сохранённых протоколов. Оценка «верно» относится ко всему вопросу по критериям раздела 5. Пунктуация, формулировки и состав исходных ответов сохранены. Таблицы А.1–А.12 соответствуют вопросам В1–В12 [6, 7].")
    for row in rows:
        document.add_paragraph(f"Полный протокол вопроса В{row['number']} представлен в таблице А.{row['number']}.")
        add_table(document, f"Таблица А.{row['number']} — Ответы на вопрос В{row['number']}", ["Поле или метод", "Содержание"], [
            ["Тип вопроса", row["category"]], ["Вопрос", row["question"]], ["Эталон", row["reference"]],
            [f"Бейзлайн\n{row['baseline_verdict']}", row["baseline"]],
            [f"ARS\n{row['ars_verdict']}", row["ars"]],
            [f"Text2SPARQL\n{row['text_verdict']}", row["text"]],
            ["Комментарий ARS", row["ars_reason"]], ["Комментарий Text2SPARQL", row["text_reason"]],
        ], [3.1, 13.4])
    report_counts.add_run(f" с., 1 рис., {len(document.tables)} табл., 12 источников.")
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(output.stem + ".tmp.docx")
    document.save(temporary)
    temporary.replace(output)


def clear_author_metadata(path):
    """Очищает авторские поля после Word без пересохранения document.xml."""
    temporary = path.with_name(path.stem + ".metadata.tmp.docx")
    with ZipFile(path) as source, ZipFile(temporary, "w") as target:
        core = etree.fromstring(source.read("docProps/core.xml"))
        namespaces = {
            "dc": "http://purl.org/dc/elements/1.1/",
            "cp": "http://schemas.openxmlformats.org/package/2006/metadata/core-properties",
        }
        for field in ("dc:creator", "cp:lastModifiedBy"):
            node = core.find(field, namespaces)
            if node is not None:
                node.text = ""
        content = etree.tostring(core, encoding="UTF-8", xml_declaration=True, standalone=True)
        for member in source.infolist():
            target.writestr(member, content if member.filename == "docProps/core.xml" else source.read(member.filename))
    temporary.replace(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", nargs="?", type=Path,
                        default=ROOT / "Резы/Отчет_Контрольная_работа_2.docx")
    arguments = parser.parse_args()
    sources = load_sources(ROOT)
    create_report(sources, arguments.output)
    subprocess.run([
        "powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
        str(ROOT / "scripts/07_finalize_kr2_report.ps1"), "-Path", str(arguments.output.resolve()),
    ], check=True)
    clear_author_metadata(arguments.output)
    print(f"Сохранён отчёт {arguments.output.resolve()}")
    print("Бейзлайн", score(sources["rows"], "baseline_verdict"))
    print("ARS", score(sources["rows"], "ars_verdict"))
    print("Text2SPARQL", score(sources["rows"], "text_verdict"))


if __name__ == "__main__":
    main()
