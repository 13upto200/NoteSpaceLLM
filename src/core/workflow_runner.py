"""
Workflow Runner - Eigene Workflows ausführen und protokollieren
===============================================================

Führt die Schritte eines Workflows nacheinander aus. Jeder Lauf bekommt im Projekt
einen eigenen Ordner mit ``run.json`` (Eingabe, verwendete Workflow-Fassung, Dokumente,
Schritte, Ergebnisse, Werkzeuge) und allen erzeugten Dateien. Ohne Qt; die Oberfläche
ruft den Runner in einem Hintergrund-Thread auf.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import shutil
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence

from ._io import atomic_write_text
from .tables import (
    TABLE_FILE_SUFFIXES,
    AmbiguousTextError,
    Table,
    find_table,
    read_table_file,
)
from .workflow import LLM_STEP_TYPES, Workflow, WorkflowStep

logger = logging.getLogger(__name__)

MAX_DOCUMENT_CHARS = 80_000
MAX_PREVIOUS_CHARS = 20_000
RUNS_DIRECTORY = "workflow_runs"
RUN_FILE = "run.json"

_RUN_ID = re.compile(r"\d{8}_\d{6}_[0-9a-f]{8}")
_PLACEHOLDER = re.compile(r"\{(eingabe|dokumente|vorher)\}")

STATUS_LABELS = {
    "running": "läuft oder wurde unterbrochen",
    "completed": "fertig",
    "error": "Fehler",
    "cancelled": "abgebrochen",
    "pending": "nicht ausgeführt",
}

DEFAULT_INSTRUCTIONS = {
    "analyze": "Beantworte die Eingabe anhand der Dokumente. Nenne zu jeder Aussage das "
               "Dokument. Sage ausdrücklich, was die Dokumente nicht hergeben.",
    "synthesize": "Führe die bisherigen Ergebnisse zu einer Antwort auf die Eingabe zusammen. "
                  "Benenne Widersprüche.",
    "format": "Formuliere die bisherigen Ergebnisse als gut gegliederten Text in Markdown. "
              "Füge keine neuen Inhalte hinzu.",
}
MODE_INSTRUCTIONS = {
    "cross_reference": "Beschreibe Zusammenhänge und Widersprüche zwischen den Dokumenten. "
                       "Nenne jeweils die Dokumente.",
    "structure": "Beschreibe Aufbau und Gliederung jedes Dokuments.",
    "comparison": "Vergleiche die Dokumente in einer Markdown-Tabelle, ein Merkmal pro Zeile.",
}


class StepError(RuntimeError):
    """Ein Schritt kann nicht ausgeführt werden; der Text ist für Menschen gedacht."""


class RunCancelled(Exception):
    """Der Lauf wurde angehalten."""


class RunDeleted(Exception):
    """Der Ordner des Laufs wurde gelöscht, während er noch lief."""


@dataclass
class DocumentInput:
    """Ein ausgewähltes Dokument mit seinem gelesenen Text."""
    name: str
    path: Path
    text: str = ""
    content_hash: str = ""


@dataclass
class Artifact:
    """Eine Datei im Laufordner."""
    file: str
    kind: str  # image | data | report
    tool: str


@dataclass
class StepRecord:
    """Was ein Schritt getan hat."""
    id: str
    name: str
    step_type: str
    status: str = "pending"
    started_at: str = ""
    finished_at: str = ""
    result: str = ""
    error: str = ""
    prompt: str = ""
    source: str = ""  # Datei und Prüfsumme der gezeichneten Daten
    notes: List[str] = field(default_factory=list)
    artifacts: List[Artifact] = field(default_factory=list)


@dataclass
class RunRecord:
    """Ein vollständiger Lauf, wie er in run.json steht."""
    id: str
    workflow: dict
    input: str
    started_at: str
    status: str = "running"
    finished_at: str = ""
    llm: Dict[str, str] = field(default_factory=dict)
    documents: List[dict] = field(default_factory=list)
    details: str = ""  # vorhandene Detailanalysen des Projekts
    steps: List[StepRecord] = field(default_factory=list)

    @property
    def workflow_name(self) -> str:
        return str(self.workflow.get("name", ""))

    @property
    def artifacts(self) -> List[Artifact]:
        return [a for step in self.steps for a in step.artifacts]

    @property
    def error(self) -> str:
        return next((f"{s.name}: {s.error}" for s in self.steps if s.error), "")

    def to_markdown(self) -> str:
        """Ergebnis aller Schritte als Markdown; Bilder als Verweis auf Dateien im Laufordner."""
        return _markdown(self.workflow_name, self.steps)

    @classmethod
    def from_dict(cls, data: dict) -> "RunRecord":
        steps = []
        for item in data.get("steps", []):
            item = dict(item)
            item["artifacts"] = [Artifact(**a) for a in item.get("artifacts", [])]
            steps.append(StepRecord(**item))
        return cls(**{**data, "steps": steps})


def _markdown(title: str, steps: Sequence[StepRecord]) -> str:
    parts = [f"# {title}"]
    for step in steps:
        if step.step_type in ("extract", "export") or step.status != "completed":
            continue
        body = [f"## {step.name}"]
        alt = re.sub(r"[\[\]*`]", "", step.name)
        body += [f"![{alt}]({a.file})" for a in step.artifacts if a.kind == "image"]
        if step.result:
            body.append(step.result)
        data = [f"`{a.file}` ({a.tool})" for a in step.artifacts if a.kind == "data"]
        if data:
            body.append("Werte und bearbeitbares Diagramm: " + ", ".join(data))
        body += [f"- Hinweis: {note}" for note in step.notes]
        parts.append("\n\n".join(body))
    return "\n\n".join(parts) + "\n"


class RunStore:
    """Laufordner eines Projekts."""

    def __init__(self, project_directory: Path):
        self.directory = Path(project_directory) / RUNS_DIRECTORY

    def run_directory(self, run_id: str) -> Path:
        if not _RUN_ID.fullmatch(run_id):
            raise ValueError("Ungültige Laufkennung.")
        return self.directory / run_id

    def create(self, workflow: Workflow, input_text: str) -> RunRecord:
        run_id = f"{datetime.now():%Y%m%d_%H%M%S}_{uuid.uuid4().hex[:8]}"
        record = RunRecord(
            id=run_id, workflow=workflow.definition(), input=input_text, started_at=_now(),
            steps=[StepRecord(s.id, s.name, s.step_type) for s in workflow.ordered_steps],
        )
        self.run_directory(run_id).mkdir(parents=True)
        self.save(record)
        return record

    def save(self, record: RunRecord) -> None:
        if not self.run_directory(record.id).is_dir():
            raise RunDeleted  # im laufenden Lauf gelöscht; nicht wieder anlegen
        atomic_write_text(self.run_directory(record.id) / RUN_FILE,
                          json.dumps(asdict(record), indent=2, ensure_ascii=False))

    def load(self, run_id: str) -> RunRecord:
        path = self.run_directory(run_id) / RUN_FILE
        return RunRecord.from_dict(json.loads(path.read_text(encoding="utf-8")))

    def list(self) -> List[RunRecord]:
        """Alle lesbaren Läufe, neueste zuerst."""
        records = []
        if not self.directory.is_dir():
            return records
        for path in sorted(self.directory.iterdir(), reverse=True):
            if not path.is_dir() or not _RUN_ID.fullmatch(path.name):
                continue
            try:
                record = self.load(path.name)
            except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
                logger.warning("Workflow run skipped (%s).", type(exc).__name__)
                continue
            if record.id == path.name:
                records.append(record)
        return records

    def artifact_path(self, record: RunRecord, artifact: Artifact) -> Optional[Path]:
        """Pfad einer Datei des Laufs; None, wenn sie fehlt oder außerhalb läge."""
        path = self.run_directory(record.id) / Path(artifact.file).name
        return path if path.is_file() else None

    def delete(self, run_id: str) -> None:
        shutil.rmtree(self.run_directory(run_id))


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def parse_json_object(text: str) -> Optional[dict]:
    """Das erste JSON-Objekt in einer LLM-Antwort (auch hinter Denkblock oder Code-Zaun)."""
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL)
    decoder = json.JSONDecoder()
    for match in re.finditer(r"\{", text):
        try:
            value, _ = decoder.raw_decode(text, match.start())
        except ValueError:
            continue
        if isinstance(value, dict):
            return value
    return None


class WorkflowRunner:
    """Führt einen Workflow aus und schreibt nach jedem Schritt das Protokoll."""

    def __init__(self, store: RunStore, llm_client=None, image_engine=None,
                 llm_info: Optional[Dict[str, str]] = None,
                 is_cancelled: Callable[[], bool] = lambda: False,
                 on_step: Callable[[str, str], None] = lambda step_id, status: None,
                 on_text: Callable[[str], None] = lambda chunk: None):
        self.store = store
        self.llm = llm_client
        self.image_engine = image_engine
        self.llm_info = dict(llm_info or {})
        self.is_cancelled = is_cancelled
        self.on_step = on_step
        self.on_text = on_text

    def run(self, workflow: Workflow, input_text: str,
            documents: Sequence[DocumentInput] = (), details: str = "") -> RunRecord:
        """Führt alle Schritte aus. Fehler stehen im Protokoll, nicht in einer Ausnahme.

        ``details`` sind vorhandene Detailanalysen; Analyseschritte beziehen sie ein.
        Wird der Lauf währenddessen gelöscht, endet er mit RunDeleted.
        """
        workflow = Workflow.from_dict(workflow.definition())
        workflow.validate()
        record = self.store.create(workflow, input_text)
        record.llm = self.llm_info
        record.documents = [
            {"name": d.name, "content_hash": d.content_hash, "text_length": len(d.text)}
            for d in documents
        ]
        self._details = details.strip()
        self._directory = self.store.run_directory(record.id)
        self._documents = list(documents)
        self._documents_read = False
        for step, entry in zip(workflow.ordered_steps, record.steps):
            entry.status, entry.started_at = "running", _now()
            self.store.save(record)
            self.on_step(step.id, "running")
            try:
                self._check_cancelled()
                self._run_step(workflow, step, entry, record)
                entry.status = "completed"
            except RunDeleted:
                raise
            except RunCancelled:
                entry.status = record.status = "cancelled"
            except Exception as exc:  # noqa: BLE001 - jeder Fehler gehört ins Protokoll
                entry.status = record.status = "error"
                entry.error = self._describe(exc)
            entry.finished_at = _now()
            self.on_step(step.id, entry.status)
            if entry.status != "completed":
                break
            self.store.save(record)
        else:
            record.status = "completed"
        record.finished_at = _now()
        self.store.save(record)
        return record

    @staticmethod
    def _describe(exc: Exception) -> str:
        from ..llm.image_engine import ImageEngineError
        from ..reports.charts import ChartError
        from .tables import TableError

        if isinstance(exc, (StepError, ImageEngineError, ChartError, TableError)):
            return str(exc)
        logger.error("Workflow step failed (%s).", type(exc).__name__)
        return f"Der Schritt ist fehlgeschlagen ({type(exc).__name__})."

    def _check_cancelled(self) -> None:
        if not self._directory.is_dir():
            raise RunDeleted
        if self.is_cancelled():
            raise RunCancelled

    def _run_step(self, workflow: Workflow, step: WorkflowStep, entry: StepRecord,
                  record: RunRecord) -> None:
        if step.step_type == "extract":
            self._extract(entry)
        elif step.step_type in LLM_STEP_TYPES:
            self._text(step, entry, record)
        elif step.step_type == "chart":
            self._chart(step, entry, record)
        elif step.step_type == "image":
            self._image(step, entry, record)
        elif step.step_type == "export":
            self._export(workflow, entry, record)

    # --- Text ---------------------------------------------------------------

    def _extract(self, entry: StepRecord) -> None:
        readable = [d for d in self._documents if d.text.strip()]
        if not readable:
            raise StepError("Es ist kein Dokument mit lesbarem Text ausgewählt.")
        empty = [d.name for d in self._documents if not d.text.strip()]
        if empty:
            entry.notes.append("Ohne lesbaren Text: " + ", ".join(empty))
        self._documents_read = True
        entry.result = "\n".join(f"- {d.name} ({len(d.text)} Zeichen)" for d in readable)

    def _document_text(self, entry: StepRecord) -> str:
        text = "\n\n".join(f"=== {d.name} ===\n{d.text}" for d in self._documents
                           if d.text.strip())
        return self._shorten(text, MAX_DOCUMENT_CHARS, "Die Dokumente", entry)

    def _previous_text(self, record: RunRecord, entry: StepRecord) -> str:
        done = [s for s in record.steps
                if s.status == "completed" and s.step_type not in ("extract", "export")]
        text = "\n\n".join(f"### {s.name}\n{s.result}" for s in done if s.result)
        return self._shorten(text, MAX_PREVIOUS_CHARS, "Die bisherigen Ergebnisse", entry)

    @staticmethod
    def _shorten(text: str, limit: int, subject: str, entry: StepRecord) -> str:
        if len(text) <= limit:
            return text
        entry.notes.append(f"{subject} sind länger als {limit} Zeichen; "
                           "der Rest ging nicht an das Sprachmodell.")
        return text[:limit]

    def _instruction(self, step: WorkflowStep) -> str:
        own = str(step.config.get("instruction", "")).strip()
        if own:
            return own
        mode = MODE_INSTRUCTIONS.get(str(step.config.get("mode", "")))
        return mode or DEFAULT_INSTRUCTIONS.get(step.step_type, "")

    def _text(self, step: WorkflowStep, entry: StepRecord, record: RunRecord) -> None:
        instruction = self._instruction(step)
        previous = self._previous_text(record, entry)
        used = set(_PLACEHOLDER.findall(instruction))
        wants_documents = "dokumente" in used or (
            self._documents_read and (step.step_type == "analyze" or not previous)
        )
        sections = {
            "eingabe": record.input or "(keine)",
            "dokumente": self._document_text(entry) if wants_documents else "",
            "vorher": previous,
        }
        if "dokumente" in used and not sections["dokumente"]:
            raise StepError("Es ist kein Dokument mit lesbarem Text ausgewählt.")
        # In einem Durchgang ersetzen, damit Platzhalter in Dokumenten Text bleiben
        prompt = _PLACEHOLDER.sub(lambda m: sections[m[1]], instruction)
        titles = {"eingabe": "EINGABE", "dokumente": "DOKUMENTE", "vorher": "BISHERIGE ERGEBNISSE"}
        for key, title in titles.items():
            if key not in used and sections[key]:
                prompt += f"\n\n{title}:\n{sections[key]}"
        # Jeder Analyseschritt bekommt sie, sonst der erste Textschritt
        if self._details and (step.step_type == "analyze" or not record.details):
            record.details = self._details
            details = self._shorten(record.details, MAX_PREVIOUS_CHARS, "Die Detailanalysen", entry)
            prompt += f"\n\nDETAILANALYSEN:\n{details}"
        entry.prompt = instruction
        result = self._ask(prompt, stream=True)
        if not result.strip():
            raise StepError("Das Sprachmodell hat keinen Text geliefert.")
        entry.result = result.strip()

    def _ask(self, prompt: str, stream: bool = False) -> str:
        if self.llm is None:
            raise StepError("Es ist kein Sprachmodell eingerichtet (Menü LLM).")
        parts: List[str] = []
        try:
            for chunk in self.llm.stream_chat(prompt, ""):
                self._check_cancelled()
                parts.append(chunk)
                if stream:
                    self.on_text(chunk)
        except (RunCancelled, RunDeleted):
            raise
        except ConnectionError:
            raise StepError("Das Sprachmodell ist nicht erreichbar.") from None
        except Exception as exc:  # noqa: BLE001 - Fehlertexte können Adressen oder Schlüssel enthalten
            logger.error("LLM request failed (%s).", type(exc).__name__)
            raise StepError(f"Die Anfrage an das Sprachmodell ist fehlgeschlagen "
                            f"({type(exc).__name__}).") from None
        self._check_cancelled()
        return "".join(parts)

    # --- Diagramme ----------------------------------------------------------

    @staticmethod
    def _read_file(path: Path, sheet: str, decimal: str, entry: StepRecord) -> Table:
        table = read_table_file(path, sheet, decimal)
        entry.source = f"{path.name}, SHA-256 {hashlib.sha256(path.read_bytes()).hexdigest()}"
        return table

    def _table(self, step: WorkflowStep, entry: StepRecord,
               record: RunRecord) -> Optional[Table]:
        decimal = str(step.config.get("decimal", "auto"))
        sheet = str(step.config.get("sheet", ""))
        source = str(step.config.get("source", "")).strip()
        files = [d for d in self._documents if d.path.suffix.lower() in TABLE_FILE_SUFFIXES]
        if source:
            match = next((d for d in self._documents if d.name == source), None)
            if match is None:
                raise StepError(f"Das Dokument „{source}“ ist nicht ausgewählt.")
            return self._read_file(match.path, sheet, decimal, entry)
        try:
            table = find_table(record.input, "Eingabe", decimal)
        except AmbiguousTextError:
            if not files:
                raise
            table = None  # ein Wunsch wie „für 2020, 2021“, gemeint ist die gewählte Datei
        if table is not None:
            if files:
                raise StepError(
                    "Sowohl die Eingabe als auch die ausgewählten Dokumente enthalten eine "
                    "Tabelle. Bitte im Schritt das Dokument festlegen oder das Dokument abwählen.")
            return table
        if len(files) > 1:
            raise StepError("Mehrere Tabellen sind ausgewählt: "
                            + ", ".join(d.name for d in files)
                            + ". Bitte eine auswählen oder im Schritt festlegen.")
        return self._read_file(files[0].path, sheet, decimal, entry) if files else None

    def _chart(self, step: WorkflowStep, entry: StepRecord, record: RunRecord) -> None:
        from ..reports.charts import CHART_KINDS, ChartSpec, create_chart, looks_like_function

        config = step.config
        kind = str(config.get("chart_kind", "auto"))
        if kind not in CHART_KINDS:
            raise StepError(f"Die Diagrammart „{kind}“ ist unbekannt.")
        spec = ChartSpec(
            kind=kind, title=str(config.get("title", "")), x=str(config.get("x", "")),
            y=[str(v) for v in config.get("y", [])], expression=str(config.get("expression", "")),
            x_min=float(config.get("x_min", -10)), x_max=float(config.get("x_max", 10)),
        )
        instruction = str(config.get("instruction", "")).strip()
        table = None
        if kind == "auto" and not spec.expression and looks_like_function(record.input):
            spec.kind = "function"
        if spec.kind == "function":
            if not spec.expression and looks_like_function(record.input):
                spec.expression = record.input.strip()
            elif not spec.expression:
                self._plan_function(spec, instruction, entry, record)
        else:
            table = self._table(step, entry, record)
            if table is None:
                if kind != "auto":
                    raise StepError(self._no_table_message())
                self._plan_function(spec, instruction, entry, record, optional=True)
            else:
                request = instruction or self._request_text(record.input, table)
                if request and not (spec.x and spec.y):
                    self._plan_table_chart(spec, request, table, entry)
        self._check_cancelled()
        result = create_chart(spec, self.store.run_directory(record.id),
                              f"diagramm-{self._slug(step.id)}", table)
        entry.notes += result.notes
        entry.artifacts = [Artifact(f.path.name, f.kind, f.tool) for f in result.files]
        tools = ", ".join(dict.fromkeys(f.tool for f in result.files))
        entry.result = f"{result.description}. Gezeichnet mit: {tools}."

    @staticmethod
    def _no_table_message() -> str:
        return ("Es wurde keine Tabelle gefunden. Möglich sind eine CSV-, TSV- oder XLSX-Datei "
                "unter den ausgewählten Dokumenten oder eine Tabelle in der Eingabe.")

    @staticmethod
    def _request_text(input_text: str, table: Table) -> str:
        """Der Wunsch des Nutzers, ohne die Tabellenzeilen selbst."""
        lines = [line for line in input_text.splitlines()
                 if line.strip() and line not in table.text_lines]
        return "\n".join(lines).strip()[:2000]

    @staticmethod
    def _slug(step_id: str) -> str:
        return re.sub(r"[^0-9A-Za-z]", "", step_id)[:12] or "1"

    def _plan_table_chart(self, spec, request: str, table: Table, entry: StepRecord) -> None:
        """Das LLM wählt Art, Spalten und Titel. Die Zahlen bleiben die der Tabelle."""
        from ..reports.charts import NOT_DRAWN

        columns = "\n".join(f"- {name} ({table.kind(i)})" for i, name in enumerate(table.columns))
        prompt = (
            "Wähle ein Diagramm zu diesem Wunsch. Antworte nur mit einem JSON-Objekt mit den "
            'Schlüsseln "kind" (bar, line oder scatter), "x" (ein Spaltenname), "y" (Liste von '
            'Spaltennamen) und "title" (kurz, deutsch). Verwende nur die genannten Spalten.\n\n'
            f"WUNSCH:\n{request}\n\nSPALTEN:\n{columns}"
        )
        entry.prompt = prompt
        try:
            plan = parse_json_object(self._ask(prompt))
        except StepError as exc:
            entry.notes.append(f"{exc} Die Darstellung wurde automatisch gewählt.")
            return
        plan = plan or {}
        y = plan.get("y")
        y = [y] if isinstance(y, str) else y
        known = {name.strip().casefold(): name for name in table.columns}
        names = [known.get(str(v).strip().casefold()) for v in y] if isinstance(y, list) else []
        x = known.get(str(plan.get("x", "")).strip().casefold())
        numeric = {n for i, n in enumerate(table.columns) if table.kind(i) == "number"}
        if not x or not names or None in names or not set(names) <= numeric or x in names:
            entry.notes.append("Der Vorschlag des Sprachmodells passt nicht zur Tabelle. "
                               "Die Darstellung wurde automatisch gewählt.")
            return
        if not spec.x and not spec.y:
            spec.x, spec.y = x, list(dict.fromkeys(names))
            left_out = [name for name in table.partly_numeric() if name != x]
            if left_out:
                entry.notes.append(NOT_DRAWN + ", ".join(left_out))
        if spec.kind == "auto" and plan.get("kind") in ("bar", "line", "scatter"):
            if plan["kind"] != "scatter" or x in numeric:
                spec.kind = plan["kind"]
        if not spec.title and isinstance(plan.get("title"), str):
            spec.title = plan["title"].strip()[:140]
        entry.notes.append("Spalten, Art und Titel hat das Sprachmodell vorgeschlagen; "
                           "die Zahlen stammen aus der Tabelle.")

    def _plan_function(self, spec, instruction: str, entry: StepRecord, record: RunRecord,
                       optional: bool = False) -> None:
        """Das LLM übersetzt den Wunsch in eine Formel; gerechnet wird hier."""
        request = "\n".join(t for t in (instruction, record.input) if t.strip())
        if not request:
            raise StepError("Es fehlt eine Formel oder eine Beschreibung der Funktion.")
        prompt = (
            "Übersetze den Wunsch in Funktionen von x. Antworte nur mit einem JSON-Objekt mit "
            'den Schlüsseln "expressions" (Liste von Formeln wie "2*x^2 - 3" oder "sin(x)/x"), '
            '"x_min", "x_max" (Zahlen) und "title" (kurz, deutsch). Erlaubt sind + - * / ^, pi, '
            "e, sin, cos, tan, exp, ln, log10, sqrt und abs. Geht es nicht um eine Funktion von "
            'x, antworte mit {"expressions": []}.\n\n'
            f"WUNSCH:\n{request[:2000]}"
        )
        entry.prompt = prompt
        plan = parse_json_object(self._ask(prompt)) or {}
        expressions = plan.get("expressions")
        expressions = [str(e) for e in expressions if str(e).strip()] if isinstance(
            expressions, list) else []
        if not expressions:
            raise StepError(self._no_table_message() if optional else
                            "Aus dem Wunsch ließ sich keine Formel ableiten. "
                            "Bitte die Formel selbst angeben, zum Beispiel y = x^2 - 3.")
        spec.kind, spec.expression = "function", "; ".join(expressions)
        try:
            low, high = float(plan["x_min"]), float(plan["x_max"])
            if low < high:
                spec.x_min, spec.x_max = low, high
        except (KeyError, TypeError, ValueError):
            pass
        if not spec.title and isinstance(plan.get("title"), str):
            spec.title = plan["title"].strip()[:140]
        entry.notes.append(f"Die Formel hat das Sprachmodell aus dem Wunsch abgeleitet: "
                           f"{spec.expression}")

    # --- Bilder -------------------------------------------------------------

    def _image(self, step: WorkflowStep, entry: StepRecord, record: RunRecord) -> None:
        if self.image_engine is None or not self.image_engine.is_configured:
            raise StepError("Es ist keine Bild-Engine eingerichtet. "
                            "Einrichten unter „Grafik → Bild-Engine einrichten…“.")
        self.image_engine.check()  # vor der Planung, damit niemand umsonst wartet
        instruction = str(step.config.get("instruction", "")).strip()
        previous = self._previous_text(record, entry)[:4000]
        if not (record.input.strip() or instruction):
            raise StepError("Es fehlt eine Beschreibung des Bildes.")
        prompt = (
            "Formuliere aus dem Wunsch einen Prompt für ein Bildmodell: auf Englisch, ein "
            "Absatz, höchstens 120 Wörter, mit Motiv, Umgebung, Licht, Stil und Bildausschnitt. "
            'Antworte nur mit einem JSON-Objekt mit dem Schlüssel "prompt".\n\n'
            f"WUNSCH:\n{record.input[:4000]}"
        )
        if instruction:
            prompt += f"\n\nVORGABEN:\n{instruction}"
        if previous:
            prompt += f"\n\nBISHERIGE ERGEBNISSE:\n{previous}"
        plan = parse_json_object(self._ask(prompt)) or {}
        image_prompt = plan.get("prompt")
        if not isinstance(image_prompt, str) or not image_prompt.strip():
            raise StepError("Das Sprachmodell hat keinen Bild-Prompt geliefert. "
                            "Ein anderes Modell oder ein kürzerer Wunsch kann helfen.")
        entry.prompt = image_prompt.strip()
        self._check_cancelled()
        image = self.image_engine.generate(entry.prompt, str(step.config.get("size", "")))
        name = f"bild-{self._slug(step.id)}{image.extension}"
        (self.store.run_directory(record.id) / name).write_bytes(image.data)
        model = f", Modell {self.image_engine.model}" if self.image_engine.model else ""
        tool = f"Bild-Engine {self.image_engine.name}{model}"
        entry.artifacts = [Artifact(name, "image", tool)]
        entry.result = f"Mit KI erzeugtes Bild. {tool}.\n\nPrompt: {entry.prompt}"

    # --- Export -------------------------------------------------------------

    def _export(self, workflow: Workflow, entry: StepRecord, record: RunRecord) -> None:
        from ..reports.exporter import ReportExporter

        directory = self.store.run_directory(record.id)
        exporter = ReportExporter(directory, asset_dir=directory)
        results = exporter.export(record.to_markdown(), "ergebnis", workflow.output_formats,
                                  title=workflow.name)
        failed = [r for r in results if not r.success]
        entry.notes += [f"{r.format}: {r.error}" for r in failed]
        if len(failed) == len(results):
            raise StepError("Der Export ist fehlgeschlagen. "
                            + "; ".join(f"{r.format}: {r.error}" for r in failed))
        entry.artifacts = [Artifact(r.filepath.name, "report", "NoteSpaceLLM") for r in results
                           if r.success]
        entry.result = "Gespeichert: " + ", ".join(a.file for a in entry.artifacts)
