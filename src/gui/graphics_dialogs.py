"""
Graphics Dialogs - Bild, Diagramm und Funktionsgraph direkt aus dem Notebook
============================================================================
"""

from typing import List

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
)

from ..core.workflow import Workflow, WorkflowStep
from ..llm.image_engine import SUGGESTED_URL, ImageEngine, ImageEngineError, valid_size
from ..reports.charts import CHART_KINDS

IMAGE_SIZES = ("512x512", "768x768", "1024x1024", "1280x720", "720x1280")


def _button_box(dialog: QDialog, accept_text: str) -> QDialogButtonBox:
    box = QDialogButtonBox(
        QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
    )
    box.button(QDialogButtonBox.StandardButton.Ok).setText(accept_text)
    box.button(QDialogButtonBox.StandardButton.Cancel).setText("Abbrechen")
    box.accepted.connect(dialog.accept)
    box.rejected.connect(dialog.reject)
    return box


class GraphicRequestDialog(QDialog):
    """Fragt den Wunsch für ein einzelnes Bild oder Diagramm ab."""

    def __init__(self, kind: str, table_names: List[str], parent=None):
        super().__init__(parent)
        self.kind = kind  # chart | image
        self.resize(560, 380)
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.input_edit = QPlainTextEdit()
        if kind == "image":
            self.setWindowTitle("Bild erzeugen")
            self.input_edit.setAccessibleName("Bildbeschreibung")
            self.input_edit.setPlaceholderText("Was soll auf dem Bild zu sehen sein?")
            hint = ("Das Sprachmodell formuliert den Bild-Prompt, die eingerichtete Bild-Engine "
                    "erzeugt das Bild.")
        else:
            self.setWindowTitle("Diagramm oder Funktionsgraph")
            self.input_edit.setAccessibleName("Tabelle, Formel oder Wunsch")
            self.input_edit.setPlaceholderText(
                "Tabelle einfügen, eine Formel wie y = x^2 - 3 eingeben oder beschreiben, was "
                "aus der gewählten Datei gezeigt werden soll."
            )
            hint = ("Die Zahlen kommen aus der Tabelle oder werden aus der Formel berechnet. "
                    "Bild und Excel-Datei liegen danach beim Lauf.")
        layout.addWidget(self.input_edit, 1)

        self.source_combo = QComboBox()
        self.source_combo.addItem("Eingabe oder einzige ausgewählte Tabelle", "")
        for name in table_names:
            self.source_combo.addItem(name, name)
        self.chart_combo = QComboBox()
        for key, label in CHART_KINDS.items():
            self.chart_combo.addItem(label, key)
        self.decimal_combo = QComboBox()
        self.decimal_combo.addItem("Automatisch", "auto")
        self.decimal_combo.addItem("Komma (1.234,5)", ",")
        self.decimal_combo.addItem("Punkt (1,234.5)", ".")
        if kind == "chart":
            form.addRow("Daten:", self.source_combo)
            form.addRow("Art:", self.chart_combo)
            form.addRow("Dezimalzeichen:", self.decimal_combo)
        layout.addLayout(form)
        label = QLabel(hint)
        label.setWordWrap(True)
        layout.addWidget(label)
        layout.addWidget(_button_box(self, "Erzeugen"))

    @property
    def input_text(self) -> str:
        return self.input_edit.toPlainText().strip()

    def workflow(self) -> Workflow:
        """Der Wunsch als Workflow mit einem Schritt; so entsteht dasselbe Protokoll."""
        if self.kind == "image":
            name, step_type, config = "Bild", "image", {}
        else:
            name, step_type = "Diagramm", "chart"
            config = {"chart_kind": self.chart_combo.currentData(),
                      "source": self.source_combo.currentData(),
                      "decimal": self.decimal_combo.currentData()}
        workflow = Workflow.create_custom(name)
        workflow.steps = [WorkflowStep("1", name, "", step_type, config=config, order=1)]
        return workflow

    def accept(self):
        if not self.input_text and not self.source_combo.currentData():
            QMessageBox.information(self, self.windowTitle(), "Bitte zuerst etwas eingeben.")
            return
        super().accept()


class _CheckWorker(QThread):
    """Prüft die Bild-Engine, ohne die Oberfläche anzuhalten."""
    checked = Signal(bool, str)

    def __init__(self, engine: ImageEngine):
        super().__init__()
        self._engine = engine

    def run(self):
        try:
            self.checked.emit(True, self._engine.check())
        except ImageEngineError as exc:
            self.checked.emit(False, str(exc))


class ImageEngineDialog(QDialog):
    """Adresse, Modell und Bildgröße der Bild-Engine."""

    def __init__(self, url: str, model: str, size: str, start_worker, parent=None):
        super().__init__(parent)
        self._start_worker = start_worker
        self.setWindowTitle("Bild-Engine einrichten")
        self.resize(560, 300)
        layout = QVBoxLayout(self)
        intro = QLabel(
            "Die App bringt keine Bild-Engine mit. Sie nutzt einen Server mit der Schnittstelle "
            "/v1/images/generations, zum Beispiel sd-server aus stable-diffusion.cpp "
            f"(Voreinstellung dort: {SUGGESTED_URL}). Modelle haben eigene Lizenzen. Der "
            "Bild-Prompt geht an die hier eingetragene Adresse."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)
        form = QFormLayout()
        self.url_edit = QLineEdit(url)
        self.url_edit.setPlaceholderText(SUGGESTED_URL)
        self.url_edit.setAccessibleName("Adresse der Bild-Engine")
        self.model_edit = QLineEdit(model)
        self.model_edit.setPlaceholderText("leer lassen, wenn der Server nur ein Modell hat")
        self.model_edit.setAccessibleName("Bildmodell")
        self.size_combo = QComboBox()
        self.size_combo.setEditable(True)
        self.size_combo.addItems(IMAGE_SIZES)
        self.size_combo.setCurrentText(size)
        self.size_combo.setAccessibleName("Bildgröße")
        form.addRow("Adresse:", self.url_edit)
        form.addRow("Modell:", self.model_edit)
        form.addRow("Bildgröße:", self.size_combo)
        layout.addLayout(form)
        row = QHBoxLayout()
        self.check_btn = QPushButton("Verbindung prüfen")
        self.check_btn.setAutoDefault(False)
        self.check_btn.clicked.connect(self._check)
        row.addWidget(self.check_btn)
        row.addStretch()
        layout.addLayout(row)
        self.status_label = QLabel()
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)
        layout.addStretch()
        layout.addWidget(_button_box(self, "Speichern"))

    def engine(self) -> ImageEngine:
        return ImageEngine(self.url_edit.text(), self.model_edit.text(),
                           self.size_combo.currentText())

    def _check(self):
        self.check_btn.setEnabled(False)
        self.status_label.setText("Prüfe…")
        worker = _CheckWorker(self.engine())
        worker.checked.connect(self._on_checked)
        if self._start_worker(worker) is None:
            self.check_btn.setEnabled(True)

    def _on_checked(self, _ok: bool, message: str):
        self.status_label.setText(message)
        self.check_btn.setEnabled(True)

    def accept(self):
        if not valid_size(self.size_combo.currentText().strip()):
            QMessageBox.warning(self, self.windowTitle(),
                                "Die Bildgröße braucht die Form BREITExHÖHE, beide Werte durch 8 "
                                "teilbar, zum Beispiel 1024x1024.")
            return
        super().accept()
