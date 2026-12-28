"""
Workflow Editor - Eigene Workflows zusammenstellen
==================================================

Der Dialog arbeitet auf einer Kopie. Erst „Speichern“ übernimmt die Änderungen, und
nur, wenn der Workflow ausführbar ist.
"""

from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..core.workflow import (
    EXPORT_FORMATS,
    LLM_STEP_TYPES,
    STEP_TYPES,
    Workflow,
    WorkflowError,
    WorkflowStep,
)
from ..core.workflow_runner import DEFAULT_INSTRUCTIONS
from ..reports.charts import CHART_KINDS

_HINTS = {
    "extract": "Liest den Text der ausgewählten Dokumente. Danach können LLM-Schritte sie nutzen.",
    "chart": "Zeichnet eine Tabelle (Eingabe, CSV, TSV, XLSX) oder eine Formel wie y = x^2 - 3. "
             "Die Zahlen kommen immer aus der Quelle, nie vom Sprachmodell.",
    "image": "Das Sprachmodell formuliert aus der Eingabe einen Bild-Prompt; die eingerichtete "
             "Bild-Engine erzeugt daraus das Bild.",
    "export": "Speichert alle bisherigen Ergebnisse in den gewählten Ausgabeformaten.",
}
_LLM_HINT = ("Platzhalter: {eingabe}, {dokumente}, {vorher}. Ohne Platzhalter werden die Teile "
             "an die Anweisung angehängt.")


class WorkflowEditorDialog(QDialog):
    """Dialog for editing workflow steps."""

    def __init__(self, workflow: Workflow, parent=None):
        super().__init__(parent)
        self.workflow = Workflow.from_dict(workflow.definition())
        self.workflow.steps = self.workflow.ordered_steps
        self._current: Optional[WorkflowStep] = None
        self._setup_ui()
        self._refresh_list(0)

    def _setup_ui(self):
        self.setWindowTitle(f"Workflow bearbeiten: {self.workflow.name}")
        self.resize(760, 560)
        layout = QVBoxLayout(self)

        head = QFormLayout()
        self.workflow_name_edit = QLineEdit(self.workflow.name)
        self.workflow_name_edit.setAccessibleName("Name des Workflows")
        self.workflow_desc_edit = QLineEdit(self.workflow.description)
        self.workflow_desc_edit.setAccessibleName("Beschreibung des Workflows")
        head.addRow("Name:", self.workflow_name_edit)
        head.addRow("Beschreibung:", self.workflow_desc_edit)
        layout.addLayout(head)

        body = QHBoxLayout()
        left = QVBoxLayout()
        self.step_list = QListWidget()
        self.step_list.setAccessibleName("Schritte")
        self.step_list.currentRowChanged.connect(self._on_step_selected)
        left.addWidget(self.step_list)
        buttons = QHBoxLayout()
        self.add_btn = QPushButton("+")
        self.add_btn.setToolTip("Schritt hinzufügen")
        self.add_btn.setAccessibleName("Schritt hinzufügen")
        self.add_btn.clicked.connect(self._add_step)
        self.remove_btn = QPushButton("−")
        self.remove_btn.setToolTip("Schritt entfernen")
        self.remove_btn.setAccessibleName("Schritt entfernen")
        self.remove_btn.clicked.connect(self._remove_step)
        self.up_btn = QPushButton("↑")
        self.up_btn.setToolTip("Schritt nach oben")
        self.up_btn.setAccessibleName("Schritt nach oben")
        self.up_btn.clicked.connect(lambda: self._move_step(-1))
        self.down_btn = QPushButton("↓")
        self.down_btn.setToolTip("Schritt nach unten")
        self.down_btn.setAccessibleName("Schritt nach unten")
        self.down_btn.clicked.connect(lambda: self._move_step(1))
        for button in (self.add_btn, self.remove_btn, self.up_btn, self.down_btn):
            button.setAutoDefault(False)
            buttons.addWidget(button)
        left.addLayout(buttons)
        body.addLayout(left, 2)

        self.step_box = QGroupBox("Schritt")
        self.step_form = QFormLayout(self.step_box)
        self.name_edit = QLineEdit()
        self.name_edit.setAccessibleName("Name des Schritts")
        self.name_edit.textEdited.connect(self._on_name_edited)
        self.desc_edit = QLineEdit()
        self.desc_edit.setAccessibleName("Beschreibung des Schritts")
        self.type_combo = QComboBox()
        self.type_combo.setAccessibleName("Art des Schritts")
        for key, label in STEP_TYPES.items():
            self.type_combo.addItem(label, key)
        self.type_combo.currentIndexChanged.connect(self._on_type_changed)
        self.instruction_edit = QPlainTextEdit()
        self.instruction_edit.setAccessibleName("Anweisung")
        self.chart_combo = QComboBox()
        self.chart_combo.setAccessibleName("Diagrammart")
        for key, label in CHART_KINDS.items():
            self.chart_combo.addItem(label, key)
        self.hint_label = QLabel()
        self.hint_label.setWordWrap(True)
        self.step_form.addRow("Name:", self.name_edit)
        self.step_form.addRow("Beschreibung:", self.desc_edit)
        self.step_form.addRow("Art:", self.type_combo)
        self.step_form.addRow("Diagramm:", self.chart_combo)
        self.step_form.addRow("Anweisung:", self.instruction_edit)
        self.step_form.addRow("", self.hint_label)
        body.addWidget(self.step_box, 3)
        layout.addLayout(body, 1)

        self.format_checks = {}
        formats = QWidget()
        format_row = QHBoxLayout(formats)
        format_row.setContentsMargins(0, 0, 0, 0)
        format_row.addWidget(QLabel("Ausgabeformate:"))
        for fmt in EXPORT_FORMATS:
            check = QCheckBox(fmt.upper())
            check.setChecked(fmt in self.workflow.output_formats)
            self.format_checks[fmt] = check
            format_row.addWidget(check)
        format_row.addStretch()
        layout.addWidget(formats)

        box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        box.button(QDialogButtonBox.StandardButton.Save).setText("Speichern")
        box.button(QDialogButtonBox.StandardButton.Cancel).setText("Abbrechen")
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        layout.addWidget(box)

    # --- Schrittliste -------------------------------------------------------

    def _refresh_list(self, row: int):
        self.step_list.blockSignals(True)
        self.step_list.clear()
        for number, step in enumerate(self.workflow.steps, start=1):
            step.order = number
            self.step_list.addItem(f"{number}. {step.name}")
        self.step_list.blockSignals(False)
        self._current = None
        if self.workflow.steps:
            self.step_list.setCurrentRow(max(0, min(row, len(self.workflow.steps) - 1)))
        self._on_step_selected(self.step_list.currentRow())

    def _on_step_selected(self, row: int):
        self._store_step()
        valid = 0 <= row < len(self.workflow.steps)
        self._current = self.workflow.steps[row] if valid else None
        self.step_box.setEnabled(valid)
        self.remove_btn.setEnabled(valid)
        self.up_btn.setEnabled(valid and row > 0)
        self.down_btn.setEnabled(valid and row < len(self.workflow.steps) - 1)
        if not valid:
            return
        step = self._current
        self.name_edit.setText(step.name)
        self.desc_edit.setText(step.description)
        self.instruction_edit.setPlainText(str(step.config.get("instruction", "")))
        chart = self.chart_combo.findData(str(step.config.get("chart_kind", "auto")))
        self.chart_combo.setCurrentIndex(max(0, chart))
        self.type_combo.setCurrentIndex(self.type_combo.findData(step.step_type))
        self._on_type_changed()

    def _on_type_changed(self, _index: int = 0):
        kind = self.type_combo.currentData()
        self.step_form.setRowVisible(self.chart_combo, kind == "chart")
        self.step_form.setRowVisible(self.instruction_edit, kind not in ("extract", "export"))
        self.instruction_edit.setPlaceholderText(
            DEFAULT_INSTRUCTIONS.get(kind, "Optional, z. B. Stil, Spalten oder Titel")
        )
        self.hint_label.setText(_LLM_HINT if kind in LLM_STEP_TYPES else _HINTS.get(kind, ""))

    def _on_name_edited(self, text: str):
        item = self.step_list.currentItem()
        if item:
            item.setText(f"{self.step_list.currentRow() + 1}. {text}")

    def _store_step(self):
        """Übernimmt die Felder in den gerade gezeigten Schritt."""
        step = self._current
        if step is None:
            return
        step.name = self.name_edit.text().strip()
        step.description = self.desc_edit.text().strip()
        step.step_type = self.type_combo.currentData() or step.step_type
        instruction = self.instruction_edit.toPlainText().strip()
        if instruction and step.step_type not in ("extract", "export"):
            step.config["instruction"] = instruction
        else:
            step.config.pop("instruction", None)
        if step.step_type == "chart":
            step.config["chart_kind"] = self.chart_combo.currentData()
        else:
            step.config.pop("chart_kind", None)

    def _add_step(self):
        self._store_step()
        used = {s.id for s in self.workflow.steps}
        number = next(n for n in range(1, len(used) + 2) if str(n) not in used)
        row = self.step_list.currentRow() + 1
        self.workflow.steps.insert(row, WorkflowStep(str(number), "Neuer Schritt", "", "analyze"))
        self._refresh_list(row)
        self.name_edit.setFocus(Qt.FocusReason.OtherFocusReason)
        self.name_edit.selectAll()

    def _remove_step(self):
        row = self.step_list.currentRow()
        if row >= 0:
            self._current = None
            del self.workflow.steps[row]
            self._refresh_list(row)

    def _move_step(self, offset: int):
        row, target = self.step_list.currentRow(), self.step_list.currentRow() + offset
        if row < 0 or not 0 <= target < len(self.workflow.steps):
            return
        self._store_step()
        steps = self.workflow.steps
        steps[row], steps[target] = steps[target], steps[row]
        self._refresh_list(target)

    def accept(self):
        """Prüft den Workflow; bei einem Fehler bleibt der Dialog offen."""
        self._store_step()
        self.workflow.name = self.workflow_name_edit.text().strip()
        self.workflow.description = self.workflow_desc_edit.text().strip()
        self.workflow.output_formats = [f for f, c in self.format_checks.items() if c.isChecked()]
        try:
            self.workflow.validate()
        except WorkflowError as exc:
            QMessageBox.warning(self, "Workflow speichern", str(exc))
            return
        super().accept()
