#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Workflow Panel - Visual workflow editor and report type selection
================================================================

Features:
- Report type selection
- Visual workflow display with steps
- Step status indicators
- Own workflows: create, edit, save, delete and run again
"""

from typing import List, Optional

from ..core.workflow import (
    DEFAULT_WORKFLOWS, Workflow, WorkflowError, WorkflowLibrary, WorkflowStep
)

try:
    from PySide6.QtWidgets import (
        QWidget, QVBoxLayout, QHBoxLayout, QLabel, QComboBox,
        QPushButton, QFrame, QScrollArea, QGroupBox, QTextEdit,
        QDialog, QFormLayout, QMessageBox
    )
    from PySide6.QtCore import Qt, Signal
    from PySide6.QtGui import QTextCursor
    PYSIDE_AVAILABLE = True
except ImportError:
    PYSIDE_AVAILABLE = False
    class QWidget: pass
    class Signal:
        def __init__(self, *args): pass


class WorkflowStepWidget(QFrame if PYSIDE_AVAILABLE else object):
    """Widget representing a single workflow step."""

    if PYSIDE_AVAILABLE:
        clicked = Signal(str)  # step_id

    def __init__(self, step: WorkflowStep, parent=None):
        if not PYSIDE_AVAILABLE:
            return
        super().__init__(parent)
        self.step = step
        self._setup_ui()

    def _setup_ui(self):
        self.setFrameStyle(QFrame.Shape.Box | QFrame.Shadow.Raised)
        self.setLineWidth(2)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)

        # Step number and name
        header = QHBoxLayout()

        self.number_label = QLabel(f"{self.step.order}")
        self.number_label.setStyleSheet("""
            background-color: #3498db;
            color: white;
            border-radius: 12px;
            padding: 4px 8px;
            font-weight: bold;
        """)
        self.number_label.setFixedSize(24, 24)
        self.number_label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.name_label = QLabel(self.step.name)
        self.name_label.setStyleSheet("font-weight: bold; font-size: 12px;")

        header.addWidget(self.number_label)
        header.addWidget(self.name_label)
        header.addStretch()

        layout.addLayout(header)

        # Description
        self.desc_label = QLabel(self.step.description)
        self.desc_label.setWordWrap(True)
        self.desc_label.setStyleSheet("color: #666; font-size: 10px;")
        layout.addWidget(self.desc_label)

        # Status indicator
        self.status_label = QLabel(self._status_text())
        self.status_label.setStyleSheet(self._status_style())
        layout.addWidget(self.status_label)

        self.setMinimumWidth(200)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def _status_text(self) -> str:
        status_map = {
            "pending": "Ausstehend",
            "running": "Läuft...",
            "completed": "Fertig",
            "error": "Fehler",
            "cancelled": "Abgebrochen"
        }
        return status_map.get(self.step.status, self.step.status)

    def _status_style(self) -> str:
        colors = {
            "pending": "#95a5a6",
            "running": "#f39c12",
            "completed": "#27ae60",
            "error": "#e74c3c"
        }
        color = colors.get(self.step.status, "#95a5a6")
        return f"color: {color}; font-size: 10px; font-style: italic;"

    def update_status(self, status: str):
        """Update the step status."""
        self.step.status = status
        self.status_label.setText(self._status_text())
        self.status_label.setStyleSheet(self._status_style())

        # Update border color based on status
        border_colors = {
            "pending": "#bdc3c7",
            "running": "#f39c12",
            "completed": "#27ae60",
            "error": "#e74c3c"
        }
        color = border_colors.get(status, "#bdc3c7")
        self.setStyleSheet(f"WorkflowStepWidget {{ border: 2px solid {color}; border-radius: 5px; }}")

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.step.id)
        super().mousePressEvent(event)


class WorkflowPanel(QWidget if PYSIDE_AVAILABLE else object):
    """
    Panel for workflow selection and visualization.

    Signals:
        workflow_changed: Emitted when workflow selection changes
        step_clicked: Emitted when a workflow step is clicked
    """

    if PYSIDE_AVAILABLE:
        workflow_changed = Signal(str)  # workflow_id
        step_clicked = Signal(str)  # step_id
        start_requested = Signal()
        runs_requested = Signal()

    def __init__(self, parent=None, library: Optional[WorkflowLibrary] = None):
        if not PYSIDE_AVAILABLE:
            raise ImportError("PySide6 is required. Install with: pip install PySide6")

        super().__init__(parent)
        self._library = library
        self._workflows = dict(DEFAULT_WORKFLOWS)
        self._current_workflow: Optional[Workflow] = None
        self._step_widgets: List[WorkflowStepWidget] = []

        self._setup_ui()
        self._load_workflow("standard")
        if library is not None:
            for workflow in library.load_all()[0]:
                self.add_workflow(workflow)

    def _setup_ui(self):
        """Set up the user interface."""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(5, 5, 5, 5)

        # Report type and workflow selection
        selection_group = QGroupBox("Berichtstyp und Workflow")
        selection_layout = QFormLayout(selection_group)

        self.report_type_combo = QComboBox()
        self.report_type_combo.addItems([
            "Analyse",
            "Zusammenfassung",
            "Forschungsbericht",
            "Vergleich"
        ])
        self.report_type_combo.setToolTip(
            "Wählt die Berichtsart und den passenden Standard-Workflow für das Projekt."
        )
        self.report_type_combo.setAccessibleName("Berichtstyp")
        self.report_type_combo.setAccessibleDescription(
            "Legt fest, ob Analyse, Zusammenfassung, Forschungsbericht oder Vergleich erstellt wird."
        )
        self.report_type_combo.currentTextChanged.connect(self._on_report_type_changed)

        self.workflow_combo = QComboBox()
        for wf in self._workflows.values():
            self.workflow_combo.addItem(wf.name, wf.id)
        self.workflow_combo.setToolTip(
            "Wählt den konkreten Ablauf mit seinen einzelnen Workflow-Schritten."
        )
        self.workflow_combo.setAccessibleName("Workflow")
        self.workflow_combo.setAccessibleDescription(
            "Zeigt den aktuell gewählten Arbeitsablauf und erlaubt den Wechsel auf andere Vorlagen."
        )
        self.workflow_combo.currentIndexChanged.connect(self._on_workflow_changed)

        selection_layout.addRow("Berichtstyp:", self.report_type_combo)
        selection_layout.addRow("Workflow:", self.workflow_combo)

        layout.addWidget(selection_group)

        # Workflow visualization
        workflow_group = QGroupBox("Workflow-Schritte")
        workflow_layout = QVBoxLayout(workflow_group)

        # Scroll area for steps
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        self.steps_container = QWidget()
        self.steps_layout = QVBoxLayout(self.steps_container)
        self.steps_layout.setAlignment(Qt.AlignmentFlag.AlignTop)

        scroll.setWidget(self.steps_container)
        workflow_layout.addWidget(scroll)

        layout.addWidget(workflow_group, stretch=1)

        # Main question input
        question_group = QGroupBox("Hauptfragestellung")
        question_layout = QVBoxLayout(question_group)

        self.question_edit = QTextEdit()
        self.question_edit.setPlaceholderText(
            "Definiere die zentrale Fragestellung für den Bericht...\n\n"
            "Beispiel: 'Welche Faktoren beeinflussten die Entwicklung im Jahr 2025?'"
        )
        self.question_edit.setMaximumHeight(100)
        self.question_edit.setToolTip(
            "Formuliere hier die Hauptfrage für den Bericht.\n"
            "Sie steuert die spätere Analyse und den finalen LLM-Bericht."
        )
        self.question_edit.setAccessibleName("Hauptfragestellung")
        self.question_edit.setAccessibleDescription(
            "Eingabefeld für die zentrale Frage, die im Bericht beantwortet werden soll."
        )
        question_layout.addWidget(self.question_edit)

        layout.addWidget(question_group)

        # Action buttons
        manage = QHBoxLayout()
        self.new_workflow_btn = QPushButton("Neu…")
        self.new_workflow_btn.setToolTip("Legt einen eigenen Workflow an.")
        self.new_workflow_btn.setAccessibleName("Neuer Workflow")
        self.new_workflow_btn.clicked.connect(self._on_new_workflow)
        self.delete_workflow_btn = QPushButton("Löschen")
        self.delete_workflow_btn.setToolTip(
            "Löscht den gewählten eigenen Workflow. Frühere Läufe bleiben im Projekt erhalten."
        )
        self.delete_workflow_btn.setAccessibleName("Workflow löschen")
        self.delete_workflow_btn.clicked.connect(self._on_delete_workflow)
        self.runs_btn = QPushButton("Läufe…")
        self.runs_btn.setToolTip(
            "Zeigt frühere Läufe dieses Projekts mit Eingabe, Schritten und Ergebnissen."
        )
        self.runs_btn.setAccessibleName("Frühere Läufe")
        self.runs_btn.clicked.connect(lambda: self.runs_requested.emit())

        actions = QHBoxLayout()

        self.edit_workflow_btn = QPushButton("Workflow bearbeiten")
        self.edit_workflow_btn.setToolTip(
            "Öffnet den ausgewählten Workflow zum Anpassen von Schritten und Ausgabeformaten.\n"
            "Mitgelieferte Vorlagen bleiben erhalten; bearbeitet wird eine eigene Kopie."
        )
        self.edit_workflow_btn.setAccessibleName("Workflow bearbeiten")
        self.edit_workflow_btn.setAccessibleDescription(
            "Öffnet einen Dialog, um den aktuellen Workflow zu prüfen und anzupassen."
        )
        self.edit_workflow_btn.clicked.connect(self._on_edit_workflow)

        self.start_btn = QPushButton("Bericht erstellen")
        self.start_btn.setToolTip(
            "Startet die Berichtserstellung mit dem aktuellen Workflow und der Hauptfragestellung."
        )
        self.start_btn.setAccessibleName("Bericht erstellen")
        self.start_btn.setAccessibleDescription(
            "Startet die Analyse und erstellt den Bericht mit den aktuell ausgewählten Dokumenten."
        )
        self.start_btn.setStyleSheet("""
            QPushButton {
                background-color: #27ae60;
                color: white;
                font-weight: bold;
                padding: 10px 20px;
                border-radius: 5px;
            }
            QPushButton:hover {
                background-color: #2ecc71;
            }
        """)
        self.start_btn.clicked.connect(lambda: self.start_requested.emit())

        manage.addWidget(self.new_workflow_btn)
        manage.addWidget(self.edit_workflow_btn)
        manage.addWidget(self.delete_workflow_btn)
        manage.addStretch()
        actions.addWidget(self.runs_btn)
        actions.addStretch()
        actions.addWidget(self.start_btn)

        layout.addLayout(manage)
        layout.addLayout(actions)

    def _load_workflow(self, workflow_id: str):
        """Load and display a workflow."""
        if workflow_id not in self._workflows:
            return

        self._current_workflow = self._workflows[workflow_id]

        # Clear existing steps
        for widget in self._step_widgets:
            self.steps_layout.removeWidget(widget)
            widget.hide()
            widget.deleteLater()
        self._step_widgets.clear()

        # Add step widgets
        for step in sorted(self._current_workflow.steps, key=lambda s: s.order):
            widget = WorkflowStepWidget(step, self.steps_container)
            widget.clicked.connect(self._on_step_clicked)
            self._step_widgets.append(widget)
            self.steps_layout.addWidget(widget)

        custom = self._current_workflow.is_custom
        self.delete_workflow_btn.setEnabled(custom and self._library is not None)
        self.start_btn.setText("Workflow starten" if custom else "Bericht erstellen")

    def _on_report_type_changed(self, text: str):
        """Handle report type change."""
        type_map = {
            "Analyse": "standard",
            "Zusammenfassung": "quick",
            "Forschungsbericht": "research",
            "Vergleich": "comparison"
        }

        workflow_id = type_map.get(text, "standard")
        idx = self.workflow_combo.findData(workflow_id)
        if idx >= 0:
            self.workflow_combo.setCurrentIndex(idx)

    def _on_workflow_changed(self, index: int):
        """Handle workflow selection change."""
        workflow_id = self.workflow_combo.currentData()
        if workflow_id:
            self._load_workflow(workflow_id)
            self.workflow_changed.emit(workflow_id)

    def _on_step_clicked(self, step_id: str):
        """Handle step click."""
        self.step_clicked.emit(step_id)

    def _edit(self, workflow: Workflow) -> bool:
        """Öffnet den Editor und speichert den Workflow; False bei Abbruch."""
        from .workflow_editor import WorkflowEditorDialog

        dialog = WorkflowEditorDialog(workflow, self)
        while dialog.exec() == QDialog.DialogCode.Accepted:
            if self.save_workflow(dialog.workflow):
                return True
        return False

    def save_workflow(self, workflow: Workflow) -> bool:
        """Speichert einen eigenen Workflow und wählt ihn aus."""
        if self._library is not None:
            try:
                self._library.save(workflow)
            except (OSError, WorkflowError) as exc:
                QMessageBox.warning(self, "Workflow speichern",
                                    f"Der Workflow wurde nicht gespeichert: {exc}")
                return False
        self.add_workflow(workflow)
        self.select_workflow(workflow.id)
        return True

    def _on_new_workflow(self):
        """Create a workflow of one's own."""
        self._edit(Workflow.create_custom("Mein Workflow"))

    def _on_edit_workflow(self):
        """Open workflow editor dialog."""
        workflow = self._current_workflow
        if not workflow:
            return
        if workflow.is_custom:
            workflow = Workflow.from_dict(workflow.definition())
        else:
            workflow = workflow.copy_as_custom()
        self._edit(workflow)

    def _on_delete_workflow(self):
        """Delete the selected workflow after confirmation."""
        workflow = self._current_workflow
        if not workflow or not workflow.is_custom:
            return
        answer = QMessageBox.question(
            self, "Workflow löschen",
            f"„{workflow.name}“ löschen? Frühere Läufe bleiben im Projekt erhalten."
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.remove_workflow(workflow.id)

    def remove_workflow(self, workflow_id: str):
        """Entfernt einen eigenen Workflow aus Bibliothek und Auswahl."""
        if self._library is not None:
            try:
                self._library.delete(workflow_id)
            except (OSError, WorkflowError) as exc:
                QMessageBox.warning(self, "Workflow löschen",
                                    f"Der Workflow wurde nicht gelöscht: {exc}")
                return
        self._workflows.pop(workflow_id, None)
        index = self.workflow_combo.findData(workflow_id)
        if index >= 0:
            self.workflow_combo.removeItem(index)

    def select_workflow(self, workflow_id: str) -> bool:
        """Wählt einen Workflow aus; False, wenn es ihn nicht gibt."""
        index = self.workflow_combo.findData(workflow_id)
        if index < 0:
            return False
        if index == self.workflow_combo.currentIndex():
            self._load_workflow(workflow_id)
        else:
            self.workflow_combo.setCurrentIndex(index)
        return True

    def get_main_question(self) -> str:
        """Get the main question text."""
        return self.question_edit.toPlainText().strip()

    def set_main_question(self, question: str):
        """Set the main question text."""
        self.question_edit.setPlainText(question)

    def load_question(self, question: str):
        """Ersetzt die Fragestellung so, dass Strg+Z die bisherige zurückholt."""
        cursor = self.question_edit.textCursor()
        cursor.select(QTextCursor.SelectionType.Document)
        cursor.insertText(question)

    def get_current_workflow(self) -> Optional[Workflow]:
        """Get the currently selected workflow."""
        return self._current_workflow

    def update_step_status(self, step_id: str, status: str):
        """Update the status of a workflow step."""
        for widget in self._step_widgets:
            if widget.step.id == step_id:
                widget.update_status(status)
                break

    def reset_step_statuses(self):
        """Reset all step statuses to pending."""
        for widget in self._step_widgets:
            widget.update_status("pending")

    def add_workflow(self, workflow: Workflow):
        """Add a custom workflow or replace the version already listed."""
        self._workflows[workflow.id] = workflow
        index = self.workflow_combo.findData(workflow.id)
        if index < 0:
            self.workflow_combo.addItem(workflow.name, workflow.id)
        else:
            self.workflow_combo.setItemText(index, workflow.name)
