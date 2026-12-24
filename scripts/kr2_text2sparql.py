"""Text2SPARQL и поиск README для собственного метода КР2."""

import hashlib
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

from dotenv import dotenv_values
from openai import OpenAI
from rdflib import Graph, Namespace, OWL, RDF, RDFS
from rdflib.plugins.sparql.parser import parseQuery
from sklearn.feature_extraction.text import TfidfVectorizer

from scripts import kr2_baseline as baseline

PTE = Namespace("http://example.org/pytorch-ecosystem#")
SYSTEM = (
    "Ты помощник для ответов на вопросы по базе знаний о библиотеках экосистемы PyTorch. "
    "Отвечай строго на основе переданных фрагментов контекста. "
    "Не выдумывай факты и не дополняй списки из собственной памяти. "
    "Если в переданных фрагментах недостаточно данных для полного ответа, так и укажи, "
    "перечислив только то, что подтверждается фрагментами. "
    "Отвечай на русском языке, кратко и точно, без круглых скобок в ответе."
)
PLANNER = """Составь план поиска по локальному RDF-графу и корпусу README.
Верни JSON с полями route, sparql, text_query. route: graph, text или combined.
graph — свойства, числа, даты, лицензии и URL из RDF. text — сведения README.
combined — сначала выбор библиотеки по условиям RDF, затем сведения из README.
sparql — один SELECT SPARQL 1.1 для RDFLib с нужными PREFIX. Запрос вычисляется
по исходному графу без логического вывода. Используй объявленные свойства,
классы и реальные URI. Сопоставляй имена с учётом регистра и псевдонимов.
Схема ниже дана в Turtle, но ответ требует SPARQL. Объявление префикса в SPARQL
пишется PREFIX pte: <http://example.org/pytorch-ecosystem#> БЕЗ точки после >.
Пиши каждое объявление PREFIX на отдельной строке. Не копируй @prefix из Turtle.
Начало корректного запроса выглядит так:
PREFIX pte: <http://example.org/pytorch-ecosystem#>
SELECT ?name WHERE { ?library pte:libraryName ?name . }
У библиотек явно указан конкретный подкласс, прямого rdf:type SoftwareLibrary
в данных нет. Для общей выборки используй наличие pte:libraryName.
versionCount уже содержит число версий библиотеки как xsd:integer, его можно
фильтровать и сортировать напрямую. SUM по этому свойству не нужен.
Для text sparql должен быть пустой строкой: графовый запрос не требуется.
Упоминание имени библиотеки само по себе не делает вопрос комбинированным.
Для combined сначала примени условия графа и верни ?name и ?qid.
QID получается только связью ?library owl:sameAs ?qid. Не заменяй её номером версии.
Копируй URI лицензий из словаря точно, не конструируй новые имена ресурсов.
text_query — короткий запрос на английском к README, пустая строка для graph.
Для text обязательно включи в text_query имя библиотеки и искомые сведения.
Если нужен именно вводный абзац, включи слово introduction в text_query.
Выбирай все требуемые поля. Не добавляй LIMIT, если вопрос не ограничивает список.
Считай разные библиотеки, включая PyTorch, если вопрос не исключает его.
Для рейтинга сортируй числовой показатель по убыванию, при равенстве — имя
без учёта регистра, затем исходное имя. У релизов нужны DISTINCT, дата, имя,
идентификатор версии и соответствующий вопросу порядок. releaseDate — xsd:dateTime.
Разные URI библиотек считаются разными даже при одинаковом URL репозитория.
Для класса используй rdf:type/rdfs:subClassOf*. SERVICE и FROM запрещены.
Не используй запятые между выражениями ORDER BY. Например ORDER BY DESC(?count) LCASE(STR(?name)).
Не отвечай на вопрос, верни только план поиска.
"""


def digest(value):
    text = json.dumps(value, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def configuration(root):
    """Читает параметры API, сохраняя секреты только в памяти."""
    settings = {}
    for folder in reversed((root, *root.parents)):
        path = folder / ".env"
        if path.is_file():
            settings.update({k: v for k, v in dotenv_values(path).items() if v})
    settings.update(os.environ)
    if settings.get("OPENROUTER_API_KEY"):
        return "https://openrouter.ai/api/v1", "openai/gpt-4o-mini", settings["OPENROUTER_API_KEY"]
    return (
        settings.get("OPENAI_BASE_URL", "https://api.openai.com/v1"),
        "gpt-4o-mini",
        settings.get("OPENAI_API_KEY"),
    )


class Experiment:
    """Запускает поиск и генерацию или воспроизводит сохранённые вызовы."""

    def __init__(self, root, live=False):
        self.root = Path(root)
        self.live = live
        self.graph = Graph().parse(self.root / "knowledge_graph.ttl", format="turtle")
        self.baseline = baseline.read_results(self.root / "Резы/задание_1_КР2.ipynb")
        self.documents = {
            doc["id"]: doc
            for line in (self.root / "data/corpus.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip()
            for doc in [json.loads(line)]
        }
        self.path = self.root / "data/kr2_text2sparql.json"
        self.cache = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}
        if live:
            endpoint, model, key = configuration(self.root)
            if not key:
                raise RuntimeError("Для LIVE нужен ключ API в окружении или .env")
            self.client = OpenAI(base_url=endpoint, api_key=key, timeout=90, max_retries=2)
            self.cache.setdefault("settings", {"endpoint": endpoint, "model": model})
            if self.cache["settings"] != {"endpoint": endpoint, "model": model}:
                raise ValueError("Провайдер и модель отличаются от сохранённого эксперимента")
        else:
            self.client = None
            if not self.cache:
                raise RuntimeError("Нет сохранённого прогона. Установите WIKIBASE_LIVE=1")
        self.cache.setdefault("requests", {})
        self.cache.setdefault("results", {})
        self.schema = self.make_schema()

    def make_schema(self):
        """Строит компактную схему и словарь реальных URI без эталонных ответов."""
        ontology = Graph().parse(self.root / "ontology.ttl", format="turtle")
        prefixes = [
            "PREFIX pte: <http://example.org/pytorch-ecosystem#>",
            "PREFIX owl: <http://www.w3.org/2002/07/owl#>",
            "PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>",
            "PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>",
            "PREFIX xsd: <http://www.w3.org/2001/XMLSchema#>",
        ]
        terms = set(ontology.subjects(RDF.type, OWL.Class))
        terms.update(ontology.subjects(RDF.type, OWL.ObjectProperty))
        terms.update(ontology.subjects(RDF.type, OWL.DatatypeProperty))
        descriptions = []
        for term in sorted(terms, key=str):
            labels = list(ontology.objects(term, RDFS.label))
            domain = [ontology.namespace_manager.qname(x) for x in ontology.objects(term, RDFS.domain)]
            ranges = [ontology.namespace_manager.qname(x) for x in ontology.objects(term, RDFS.range)]
            parents = [ontology.namespace_manager.qname(x) for x in ontology.objects(term, RDFS.subClassOf)]
            descriptions.append({"term": ontology.namespace_manager.qname(term),
                                 "labels": [str(x) for x in labels],
                                 "domain": domain, "range": ranges, "subClassOf": parents})
        licenses = sorted(
            (str(s), str(name)) for s, name in self.graph.subject_objects(PTE.licenseName)
        )
        libraries = sorted((str(s), str(name)) for s, name in self.graph.subject_objects(PTE.libraryName))
        return ("\n".join(prefixes)
                + "\nКлассы и свойства\n" + json.dumps(descriptions, ensure_ascii=False)
                + "\nЛицензии полные URI и имя\n" + json.dumps(licenses, ensure_ascii=False)
                + "\nБиблиотеки полные URI и имя\n" + json.dumps(libraries, ensure_ascii=False)
                + "\nСвязь owl:sameAs ведёт от библиотеки к http://www.wikidata.org/entity/Q... .")

    def call(self, messages, *, planning=False):
        """Кэширует полный запрос и фактический ответ API с идентификатором."""
        request = {
            "model": self.cache["settings"]["model"], "temperature": 0,
            "max_tokens": 1200, "messages": messages,
        }
        if planning:
            request["response_format"] = {"type": "json_object"}
        fingerprint = digest({"endpoint": self.cache["settings"]["endpoint"], **request})
        if fingerprint not in self.cache["requests"]:
            if self.client is None:
                raise RuntimeError("В кэше нет полного запроса. Для нового вызова включите LIVE")
            response = self.client.chat.completions.create(**request)
            choice = response.choices[0]
            if choice.finish_reason != "stop" or not choice.message.content:
                raise RuntimeError("Модель вернула незавершённый ответ")
            self.cache["requests"][fingerprint] = {
                "request": request, "response_id": response.id,
                "model": response.model, "created": response.created,
                "recorded_at": datetime.now(timezone.utc).isoformat(),
                "content": choice.message.content,
                "usage": response.usage.model_dump() if response.usage else {},
                "finish_reason": choice.finish_reason,
            }
            self.save()
        return self.cache["requests"][fingerprint]["content"], fingerprint

    def save(self):
        temporary = self.path.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(self.cache, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temporary.replace(self.path)

    def execute_query(self, query):
        """Выполняет только SELECT над локальным графом."""
        parsed = parseQuery(query)
        if parsed[1].name != "SelectQuery" or "datasetClause" in parsed[1]:
            raise ValueError("Разрешён SELECT без FROM")
        if re.search(r"\bSERVICE\b", query, flags=re.IGNORECASE):
            raise ValueError("Внешний SERVICE запрещён")
        result = self.graph.query(query)
        columns = [str(v) for v in result.vars]
        rows = [[str(value) if value is not None else "" for value in row] for row in result]
        return columns, rows

    def retrieve_text(self, qids, query):
        """Ранжирует исходные README-фрагменты внутри найденных библиотек."""
        candidates = []
        for qid in qids or sorted(self.documents):
            document = self.documents.get(qid)
            if document is None:
                continue
            chunks = baseline._split_text(document["text"])
            candidates.extend({"qid": qid, "name": document["name"], "text": chunk}
                              for chunk in chunks)
        if not candidates:
            return []
        vectorizer = TfidfVectorizer(stop_words="english", ngram_range=(1, 2))
        texts = [f"{p['name']} {p['text']}" for p in candidates]
        vectors = vectorizer.fit_transform([*texts, query])
        scores = (vectors[:-1] @ vectors[-1].T).toarray().ravel()
        limit = 2 if qids else 4
        passages = []
        for index in sorted(range(len(candidates)), key=lambda i: (-scores[i], i))[:limit]:
            passages.append({**candidates[index], "score": float(scores[index])})
        return passages

    def run(self, question):
        """Принимает только вопрос, строит запрос и формирует ответ по источникам."""
        messages = [
            {"role": "system", "content": PLANNER + "\nСхема и словари\n" + self.schema},
            {"role": "user", "content": question},
        ]
        raw, plan_key = self.call(messages, planning=True)
        plan = json.loads(raw)
        if plan.get("route") not in ("graph", "text", "combined"):
            raise ValueError("Неизвестный маршрут поиска")
        query = plan["sparql"]
        request_keys = [plan_key]
        error = ""
        columns, rows = [], []
        try:
            if plan["route"] != "text":
                columns, rows = self.execute_query(query)
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            messages += [
                {"role": "assistant", "content": raw},
                {"role": "user", "content": "Исправь план после ошибки RDFLib: " + error},
            ]
            raw, repair_key = self.call(messages, planning=True)
            request_keys.append(repair_key)
            plan = json.loads(raw)
            query = plan["sparql"]
            try:
                columns, rows = self.execute_query(query)
                error = ""
            except Exception as exc:
                error = f"{type(exc).__name__}: {exc}"
        qids = sorted({value.rsplit("/", 1)[-1] for row in rows for value in row
                       if re.fullmatch(r"https?://www.wikidata.org/entity/Q\d+", value)})
        passages = []
        if plan["route"] == "text" or (plan["route"] == "combined" and qids):
            passages = self.retrieve_text(qids, plan.get("text_query", ""))
        table = " | ".join(columns) + "\n" + "\n".join(" | ".join(row) for row in rows)
        texts = "\n\n".join(f"{p['name']} {p['qid']}\nФрагмент README:\n{p['text']}" for p in passages)
        context = "Результат SPARQL\n" + table + "\n\n" + texts
        if error:
            context += "\nОшибка запроса, факты графа не получены. " + error
        answer, answer_key = self.call([
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": f"Вопрос: {question}\n\nНайденные фрагменты:\n{context}"},
        ])
        request_keys.append(answer_key)
        record = {
            "question": question, "plan": plan, "query": query,
            "columns": columns, "rows": rows, "qids": qids,
            "passages": passages, "context": context, "answer": answer.strip(),
            "error": error, "request_keys": request_keys,
        }
        if self.live:
            self.cache["results"][digest(question)] = record
            self.cache.setdefault("rounds", {}).setdefault("grounded", {})[digest(question)] = record
            self.save()
        return record
