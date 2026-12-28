"""
Workflow - Definitionen eigener und mitgelieferter Abläufe
==========================================================

Enthält die Datenklassen, die mitgelieferten Vorlagen und die Bibliothek, in der
eigene Workflows als einzelne JSON-Dateien liegen. Ohne Qt, damit Ablaufsteuerung
und Tests die Definitionen ohne Oberfläche nutzen können.
"""

from __future__ import annotations

import copy
import json
import logging
import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

from ._io import atomic_write_text

logger = logging.getLogger(__name__)

# Schrittart -> Bezeichnung in der Oberfläche
STEP_TYPES: Dict[str, str] = {
    "extract": "Dokumente lesen",
    "analyze": "Analysieren (LLM)",
    "synthesize": "Zusammenführen (LLM)",
    "format": "Ausformulieren (LLM)",
    "chart": "Diagramm oder Funktionsgraph",
    "image": "Bild erzeugen",
    "export": "Ergebnis exportieren",
}

LLM_STEP_TYPES = frozenset({"analyze", "synthesize", "format"})

EXPORT_FORMATS = ("md", "txt", "html", "docx", "pdf")

_WORKFLOW_ID = re.compile(r"[0-9a-f]{32}")


class WorkflowError(ValueError):
    """Ein Workflow ist unvollständig oder kann nicht gespeichert werden."""


@dataclass
class WorkflowStep:
    """A single step in the workflow."""
    id: str
    name: str
    description: str
    step_type: str  # siehe STEP_TYPES
    config: dict = field(default_factory=dict)
    status: str = "pending"  # pending, running, completed, error
    result: str = ""
    order: int = 0

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "step_type": self.step_type,
            "config": self.config,
            "status": self.status,
            "result": self.result,
            "order": self.order
        }

    def definition(self) -> dict:
        """Nur die Definition, ohne den Zustand des letzten Laufs."""
        data = self.to_dict()
        del data["status"], data["result"]
        return copy.deepcopy(data)

    @classmethod
    def from_dict(cls, data: dict) -> "WorkflowStep":
        config = data.get("config", {})
        return cls(
            id=str(data["id"]),
            name=str(data["name"]),
            description=str(data.get("description", "")),
            step_type=str(data.get("step_type", "analyze")),
            config=copy.deepcopy(config) if isinstance(config, dict) else {},
            order=int(data.get("order", 0))
        )


@dataclass
class Workflow:
    """A complete workflow definition."""
    id: str
    name: str
    description: str
    report_type: str
    steps: List[WorkflowStep] = field(default_factory=list)
    output_formats: List[str] = field(default_factory=lambda: ["md"])

    @property
    def is_custom(self) -> bool:
        """Eigene Workflows führt der WorkflowRunner Schritt für Schritt aus."""
        return self.id not in DEFAULT_WORKFLOWS

    @property
    def ordered_steps(self) -> List[WorkflowStep]:
        return sorted(self.steps, key=lambda s: s.order)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "report_type": self.report_type,
            "steps": [s.to_dict() for s in self.steps],
            "output_formats": self.output_formats
        }

    def definition(self) -> dict:
        """Speicherbare Definition ohne Laufzustand."""
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "report_type": self.report_type,
            "steps": [s.definition() for s in self.ordered_steps],
            "output_formats": list(self.output_formats),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Workflow":
        steps = [WorkflowStep.from_dict(s) for s in data.get("steps", [])]
        return cls(
            id=str(data["id"]),
            name=str(data["name"]),
            description=str(data.get("description", "")),
            report_type=str(data.get("report_type", "analysis")),
            steps=steps,
            output_formats=list(data.get("output_formats", ["md"]))
        )

    def copy_as_custom(self, name: str = "") -> "Workflow":
        """Unabhängige, bearbeitbare Kopie mit neuer Kennung."""
        data = self.definition()
        data["id"] = uuid.uuid4().hex
        data["name"] = name or f"{self.name} (Kopie)"
        return Workflow.from_dict(data)

    @classmethod
    def create_custom(cls, name: str, description: str = "") -> "Workflow":
        """Neuer eigener Workflow mit einem sinnvollen Grundgerüst."""
        return cls(
            id=uuid.uuid4().hex,
            name=name,
            description=description,
            report_type="analysis",
            steps=[
                WorkflowStep("1", "Dokumente lesen", "Text der ausgewählten Dokumente", "extract",
                             order=1),
                WorkflowStep("2", "Auswerten", "Eingabe anhand der Dokumente beantworten",
                             "analyze", order=2),
                WorkflowStep("3", "Ergebnis speichern", "Ergebnis als Datei ablegen", "export",
                             order=3),
            ],
            output_formats=["md"],
        )

    def validate(self) -> None:
        """Löst WorkflowError aus, wenn der Workflow so nicht ausführbar ist."""
        if not self.name.strip():
            raise WorkflowError("Der Workflow braucht einen Namen.")
        if not self.steps:
            raise WorkflowError("Der Workflow braucht mindestens einen Schritt.")
        ids = [s.id for s in self.steps]
        if len(set(ids)) != len(ids):
            raise WorkflowError("Zwei Schritte haben dieselbe Kennung.")
        for step in self.steps:
            if not step.name.strip():
                raise WorkflowError("Jeder Schritt braucht einen Namen.")
            if step.step_type not in STEP_TYPES:
                raise WorkflowError(
                    f"Schritt „{step.name}“ hat die unbekannte Art „{step.step_type}“."
                )
        unknown = [f for f in self.output_formats if f not in EXPORT_FORMATS]
        if unknown:
            raise WorkflowError(f"Unbekanntes Ausgabeformat: {', '.join(unknown)}")
        if any(s.step_type == "export" for s in self.steps) and not self.output_formats:
            raise WorkflowError("Für den Export-Schritt fehlt ein Ausgabeformat.")


# Predefined workflows
DEFAULT_WORKFLOWS = {
    "standard": Workflow(
        id="standard",
        name="Standard-Analyse",
        description="Umfassende Dokumentenanalyse mit strukturiertem Bericht",
        report_type="analysis",
        steps=[
            WorkflowStep("1", "Textextraktion", "Extrahiere Text aus allen Dokumenten", "extract", order=1),
            WorkflowStep("2", "Einzelanalysen", "Führe Detailrecherchen durch", "analyze", order=2),
            WorkflowStep("3", "Synthese", "Kombiniere Erkenntnisse", "synthesize", order=3),
            WorkflowStep("4", "Berichterstellung", "Erstelle strukturierten Bericht", "format", order=4),
            WorkflowStep("5", "Ausgabe", "Exportiere in Zielformate", "export", order=5)
        ],
        output_formats=["md", "pdf"]
    ),
    "quick": Workflow(
        id="quick",
        name="Schnell-Zusammenfassung",
        description="Kurze Zusammenfassung ohne Detailanalysen",
        report_type="summary",
        steps=[
            WorkflowStep("1", "Textextraktion", "Extrahiere Text", "extract", order=1),
            WorkflowStep("2", "Zusammenfassung", "Erstelle Zusammenfassung", "synthesize", order=2),
            WorkflowStep("3", "Ausgabe", "Exportiere", "export", order=3)
        ],
        output_formats=["md"]
    ),
    "research": Workflow(
        id="research",
        name="Forschungsbericht",
        description="Ausführliche Analyse mit Quellenverweisen",
        report_type="research",
        steps=[
            WorkflowStep("1", "Textextraktion", "Extrahiere alle Dokumente", "extract", order=1),
            WorkflowStep("2", "Einzelanalysen", "Analysiere jedes Dokument", "analyze", order=2),
            WorkflowStep("3", "Querverweise", "Identifiziere Zusammenhänge", "analyze",
                        config={"mode": "cross_reference"}, order=3),
            WorkflowStep("4", "Literaturverzeichnis", "Erstelle Quellenverzeichnis", "format",
                        config={"include_citations": True}, order=4),
            WorkflowStep("5", "Synthese", "Kombiniere zu Forschungsbericht", "synthesize", order=5),
            WorkflowStep("6", "Ausgabe", "Exportiere mit Zitaten", "export", order=6)
        ],
        output_formats=["md", "pdf", "docx"]
    ),
    "comparison": Workflow(
        id="comparison",
        name="Dokumentenvergleich",
        description="Vergleiche mehrere Dokumente systematisch",
        report_type="comparison",
        steps=[
            WorkflowStep("1", "Textextraktion", "Extrahiere alle Dokumente", "extract", order=1),
            WorkflowStep("2", "Strukturanalyse", "Analysiere Dokumentstruktur", "analyze",
                        config={"mode": "structure"}, order=2),
            WorkflowStep("3", "Vergleich", "Erstelle Vergleichsmatrix", "analyze",
                        config={"mode": "comparison"}, order=3),
            WorkflowStep("4", "Synthese", "Fasse Unterschiede zusammen", "synthesize", order=4),
            WorkflowStep("5", "Ausgabe", "Exportiere Vergleichsbericht", "export", order=5)
        ],
        output_formats=["md", "pdf"]
    )
}


class WorkflowLibrary:
    """Eigene Workflows, je einer pro JSON-Datei.

    Die Bibliothek gilt für alle Projekte. Welche Fassung ein Lauf benutzt hat, steht
    zusätzlich im Laufprotokoll des Projekts (siehe workflow_runner).
    """

    def __init__(self, directory: Path):
        self.directory = Path(directory)

    def _path(self, workflow_id: str) -> Path:
        if not _WORKFLOW_ID.fullmatch(workflow_id):
            raise WorkflowError("Mitgelieferte Workflows werden nicht überschrieben.")
        return self.directory / f"{workflow_id}.json"

    def save(self, workflow: Workflow) -> Path:
        """Prüft und speichert einen eigenen Workflow."""
        workflow.validate()
        path = self._path(workflow.id)
        atomic_write_text(path, json.dumps(workflow.definition(), indent=2, ensure_ascii=False))
        return path

    def load_all(self) -> tuple[List[Workflow], List[str]]:
        """Alle lesbaren Workflows (nach Name) und die Namen unlesbarer Dateien."""
        workflows: List[Workflow] = []
        unreadable: List[str] = []
        if not self.directory.is_dir():
            return workflows, unreadable
        for path in sorted(self.directory.glob("*.json")):
            try:
                workflow = Workflow.from_dict(json.loads(path.read_text(encoding="utf-8")))
                if workflow.id != path.stem or not _WORKFLOW_ID.fullmatch(workflow.id):
                    raise WorkflowError("Kennung und Dateiname passen nicht zusammen.")
                workflow.validate()
            except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
                logger.warning("Workflow file skipped (%s).", type(exc).__name__)
                unreadable.append(path.name)
                continue
            workflows.append(workflow)
        workflows.sort(key=lambda w: w.name.casefold())
        return workflows, unreadable

    def get(self, workflow_id: str) -> Optional[Workflow]:
        return next((w for w in self.load_all()[0] if w.id == workflow_id), None)

    def delete(self, workflow_id: str) -> bool:
        path = self._path(workflow_id)
        if not path.exists():
            return False
        path.unlink()
        return True
