"""Снимок результатов задания 1 и его векторный поиск для контрольного опыта КР2."""

import json
from pathlib import Path
from xml.etree import ElementTree

import numpy as np
import pandas as pd
from openai import OpenAI
from rdflib import OWL, RDF, RDFS, Graph, Namespace
from rdflib.term import Identifier

PTE = Namespace("http://example.org/pytorch-ecosystem#")
EMBED_MODEL = "openai/text-embedding-3-small"
TOP_K = 8
Chunk = tuple[str, str, str]
Release = tuple[str, str]


def read_results(path: Path) -> pd.DataFrame:
    """Читает сохранённые результаты без запуска ячеек с ключом и API."""
    notebook = json.loads(path.read_text(encoding="utf-8"))
    for cell in notebook["cells"]:
        for output in cell.get("outputs", []):
            html = "".join(output.get("data", {}).get("text/html", []))
            if "<th>Ответ модели</th>" in html and "<th>Оценка</th>" in html:
                table = ElementTree.fromstring(
                    html[html.index("<table") : html.index("</table>") + 8]
                )
                columns = [h.text for h in table.findall("thead/tr/th")[1:]]
                rows = [
                    [td.text.replace("\\n", "\n") for td in tr.findall("td")]
                    for tr in table.findall("tbody/tr")
                ]
                frame = (
                    pd.DataFrame(rows, columns=columns)
                    .astype({"№": int})
                    .set_index("№")
                )
                frame["Тип"] = frame["Тип вопроса"].str.split(" — ").str[0]
                return frame
    raise ValueError("В задании 1 нет сохранённой таблицы ответов")


def releases(graph: Graph, library: Identifier) -> list[Release]:
    """Возвращает пары из даты и номера релиза в порядке задания 1."""
    return sorted(
        (
            str(graph.value(v, PTE.releaseDate) or "")[:10],
            str(graph.value(v, PTE.versionIdentifier) or ""),
        )
        for v in graph.objects(library, PTE.hasVersion)
    )


def sample_releases(versions: list[Release]) -> list[Release]:
    """Оставляет в карточке не более десяти версий."""
    return versions if len(versions) <= 10 else versions[:4] + versions[-6:]


def _local_name(uri: object) -> str:
    text = str(uri)
    return text.split("#")[-1] if "#" in text else text.rstrip("/").split("/")[-1]


def _get_ru_label(ont: Graph, cls_uri: Identifier) -> str:
    for lbl in ont.objects(cls_uri, RDFS.label):
        if getattr(lbl, "language", None) == "ru":
            return str(lbl)
    return _local_name(cls_uri)


def _cards(graph: Graph, ont: Graph) -> list[Chunk]:
    """Воспроизводит текст карточек из задания 1 для контрольного прогона."""
    cards = []
    subjects = sorted(
        graph.subjects(PTE.libraryName, None),
        key=lambda u: str(graph.value(u, PTE.libraryName)).lower(),
    )
    for lib_uri in subjects:
        name = str(graph.value(lib_uri, PTE.libraryName))
        cls_uri = graph.value(lib_uri, RDF.type)
        cls_ru = _get_ru_label(ont, cls_uri) if cls_uri else ""
        cls_en = _local_name(cls_uri) if cls_uri else ""
        same_as = graph.value(lib_uri, OWL.sameAs)
        qid = _local_name(same_as) if same_as else ""
        comment = graph.value(lib_uri, RDFS.comment)

        deps = [
            str(graph.value(d, PTE.libraryName) or _local_name(d))
            for d in graph.objects(lib_uri, PTE.dependsOnSoftware)
        ]
        rev_deps = [
            str(graph.value(s, PTE.libraryName) or _local_name(s))
            for s in graph.subjects(PTE.dependsOnSoftware, lib_uri)
        ]
        lics = [
            str(graph.value(l, PTE.licenseName) or _local_name(l))
            for l in graph.objects(lib_uri, PTE.hasLicense)
        ]
        repos = [
            str(graph.value(r, PTE.repositoryURL) or _local_name(r))
            for r in graph.objects(lib_uri, PTE.hasRepository)
        ]
        v_count = graph.value(lib_uri, PTE.versionCount)

        versions = releases(graph, lib_uri)

        lines = [
            f"Сущность графа: {name}",
            f"Идентификатор в графе: {_local_name(lib_uri)}, Wikidata: {qid}",
            f"Класс: {cls_ru}, системное имя класса: {cls_en}",
        ]
        if comment:
            lines.append(f"Описание из графа: {comment}")
        if deps:
            lines.append(
                f"Зависит от программного обеспечения: {', '.join(sorted(set(deps)))}"
            )
        if rev_deps:
            lines.append(f"Число зависимых библиотек в графе: {len(rev_deps)}")
        if lics:
            lines.append(f"Лицензия: {', '.join(sorted(set(lics)))}")
        if repos:
            lines.append(f"Репозиторий: {', '.join(sorted(set(repos)))}")
        if v_count is not None:
            lines.append(f"Количество зарегистрированных версий: {int(v_count)}")
        if versions:
            dates = [item[0] for item in versions if item[0]]
            if dates:
                lines.append(f"Период релизов: с {min(dates)} по {max(dates)}")
            sample_v = sample_releases(versions)
            v_strs = [f"{vid} от {dt}" if dt else vid for dt, vid in sample_v]
            label = "Версии" if len(versions) <= 10 else "Примеры версий и дат релиза"
            lines.append(f"{label}: {'; '.join(v_strs)}")

        text = "\n".join(lines)
        cards.append(("Граф знаний", name, text))
    return cards


def _split_text(text: str, chunk_size: int = 1000, overlap: int = 200) -> list[str]:
    """Делит README в точности по правилам задания 1."""
    text = text.strip()
    if len(text) <= chunk_size:
        return [text] if text else []
    chunks = []
    start = 0
    total_len = len(text)
    while start < total_len:
        end = min(start + chunk_size, total_len)
        if end < total_len:
            split_pos = -1
            for sep in ("\n\n", "\n", ". ", " "):
                pos = text.rfind(sep, start + chunk_size // 2, end)
                if pos != -1:
                    split_pos = pos + len(sep)
                    break
            if split_pos != -1 and split_pos > start:
                end = split_pos
        piece = text[start:end].strip()
        if piece:
            chunks.append(piece)
        if end >= total_len:
            break
        start = max(end - overlap, start + 1)
    return chunks


def build_index(
    kg: Graph, ont: Graph, docs: list[dict], extra_id: str, extended: str
) -> list[Chunk]:
    """Собирает тот же общий индекс с расширением ровно одного документа."""
    chunks = _cards(kg, ont)
    for doc in docs:
        text = extended if doc["id"] == extra_id else doc["text"]
        prefix = f"Библиотека: {doc['name']}, Wikidata: {doc['id']}\nФрагмент README:\n"
        chunks.extend(
            ("Текстовый корпус", doc["name"], prefix + p) for p in _split_text(text)
        )
    return chunks


def _embed(client: OpenAI, texts: list[str]) -> np.ndarray:
    """Нормирует векторы для поиска по косинусному сходству."""
    vectors = []
    for start in range(0, len(texts), 100):
        result = client.embeddings.create(
            model=EMBED_MODEL, input=texts[start : start + 100]
        )
        vectors.extend(item.embedding for item in result.data)
    matrix = np.array(vectors, dtype=np.float32)
    return matrix / np.clip(np.linalg.norm(matrix, axis=1, keepdims=True), 1e-12, None)


def top_indices(client: OpenAI, question: str, chunks: list[Chunk]) -> list[int]:
    """Ранжирует единый индекс по косинусному сходству с вопросом."""
    matrix = _embed(client, [chunk[2] for chunk in chunks])
    scores = _embed(client, [question]) @ matrix.T
    return np.argsort(-scores[0])[:TOP_K].tolist()


def context(selected: list[Chunk]) -> str:
    """Повторяет порядок и формат передачи фрагментов модели из задания 1."""
    return "\n\n---\n\n".join(
        f"[{rank}] Источник: {source} | {name}\n{text}"
        for rank, (source, name, text) in enumerate(selected, 1)
    )
