"""
Workflow Runs - Läufe ausführen, ansehen und wiederholen
========================================================
"""

from datetime import datetime
from typing import List, Optional

from PySide6.QtCore import Qt, QThread, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSplitter,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from ..core.workflow import STEP_TYPES, Workflow
from ..core.workflow_runner import (
    STATUS_LABELS,
    DocumentInput,
    RunDeleted,
    RunRecord,
    RunStore,
    WorkflowRunner,
)


class WorkflowRunWorker(QThread):
    """Führt einen Workflow im Hintergrund aus."""
    step_changed = Signal(str, str)  # step_id, status
    text_chunk = Signal(str)
    run_finished = Signal(object)  # RunRecord
    run_failed = Signal(str)

    def __init__(self, store: RunStore, workflow: Workflow, input_text: str,
                 documents: List[DocumentInput], llm_client, image_engine, llm_info: dict,
                 details: str = ""):
        super().__init__()
        self._workflow = workflow
        self._input = input_text
        self._documents = documents
        self._details = details
        self._stop_requested = False
        self._runner = WorkflowRunner(
            store, llm_client, image_engine, llm_info,
            is_cancelled=lambda: self._stop_requested or self.isInterruptionRequested(),
            on_step=self.step_changed.emit, on_text=self.text_chunk.emit,
        )

    def run(self):
        try:
            record = self._runner.run(
                self._workflow, self._input, self._documents, self._details)
        except RunDeleted:
            self.run_failed.emit("Der laufende Lauf wurde gelöscht und deshalb beendet.")
            return
        except Exception as exc:  # noqa: BLE001 - z. B. Projektordner nicht beschreibbar
            self.run_failed.emit(
                f"Der Lauf konnte nicht gespeichert werden ({type(exc).__name__})."
            )
            return
        self.run_finished.emit(record)

    def stop(self):
        """Request stop."""
        self._stop_requested = True


def _when(value: str) -> str:
    try:
        return datetime.fromisoformat(value).strftime("%d.%m.%Y %H:%M")
    except ValueError:
        return value


def describe_run(record: RunRecord) -> str:
    """Ein Lauf als lesbarer Text."""
    lines = [
        f"Workflow: {record.workflow_name}",
        f"Beginn: {_when(record.started_at)}   Stand: "
        f"{STATUS_LABELS.get(record.status, record.status)}",
    ]
    if record.llm:
        lines.append("Sprachmodell: " + " / ".join(v for v in record.llm.values() if v))
    lines += ["", "Eingabe:", record.input or "(keine)"]
    if record.documents:
        lines += ["", "Dokumente:"] + [f"- {d.get('name', '')}" for d in record.documents]
    if record.details:
        lines += ["", "Einbezogene Detailanalysen:", record.details]
    for number, step in enumerate(record.steps, start=1):
        kind = STEP_TYPES.get(step.step_type, step.step_type)
        lines += ["", f"{number}. {step.name} [{kind}]: "
                  f"{STATUS_LABELS.get(step.status, step.status)}"]
        if step.error:
            lines.append(f"Fehler: {step.error}")
        if step.result:
            lines.append(step.result)
        if step.source:
            lines.append(f"Daten: {step.source}")
        lines += [f"Hinweis: {note}" for note in step.notes]
        lines += [f"Datei: {a.file} ({a.tool})" for a in step.artifacts]
    return "\n".join(lines)


class WorkflowRunsDialog(QDialog):
    """Läufe eines Projekts mit Eingabe, Schritten, Ergebnissen und Bildern."""
    rerun_requested = Signal(object)  # RunRecord

    PREVIEW_WIDTH = 560

    def __init__(self, store: RunStore, parent=None, select_run: str = ""):
        super().__init__(parent)
        self._store = store
        self._records: List[RunRecord] = []
        self.setWindowTitle("Läufe dieses Projekts")
        self.resize(980, 680)
        layout = QVBoxLayout(self)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        self.run_list = QListWidget()
        self.run_list.setAccessibleName("Läufe")
        self.run_list.currentRowChanged.connect(self._show_run)
        splitter.addWidget(self.run_list)
        self.image_area = QScrollArea()
        self.image_area.setWidgetResizable(True)
        self.details = QTextEdit()
        self.details.setReadOnly(True)
        self.details.setAccessibleName("Einzelheiten des Laufs")
        right = QSplitter(Qt.Orientation.Vertical)
        right.addWidget(self.image_area)
        right.addWidget(self.details)
        right.setSizes([360, 280])
        splitter.addWidget(right)
        splitter.setSizes([300, 680])
        layout.addWidget(splitter, 1)

        row = QHBoxLayout()
        self.rerun_btn = QPushButton("Mit neuer Eingabe wiederholen")
        self.rerun_btn.setToolTip(
            "Lädt den Workflow und die Eingabe dieses Laufs. Die Eingabe lässt sich vor dem "
            "Start ändern."
        )
        self.rerun_btn.clicked.connect(self._on_rerun)
        self.folder_btn = QPushButton("Ordner öffnen")
        self.folder_btn.clicked.connect(self._on_open_folder)
        self.delete_btn = QPushButton("Lauf löschen")
        self.delete_btn.clicked.connect(self._on_delete)
        close_btn = QPushButton("Schließen")
        close_btn.clicked.connect(self.close)
        for button in (self.rerun_btn, self.folder_btn, self.delete_btn):
            row.addWidget(button)
        row.addStretch()
        row.addWidget(close_btn)
        layout.addLayout(row)
        self.reload(select_run)

    def reload(self, select_run: str = ""):
        """Liest die Läufe neu ein."""
        self._records = self._store.list()
        self.run_list.blockSignals(True)
        self.run_list.clear()
        for record in self._records:
            self.run_list.addItem(
                f"{_when(record.started_at)}  {record.workflow_name}\n"
                f"{STATUS_LABELS.get(record.status, record.status)}: "
                f"{' '.join(record.input.split())[:60] or '(keine Eingabe)'}"
            )
        self.run_list.blockSignals(False)
        ids = [r.id for r in self._records]
        row = ids.index(select_run) if select_run in ids else (0 if ids else -1)
        self.run_list.setCurrentRow(row)
        self._show_run(row)

    @property
    def current_run(self) -> Optional[RunRecord]:
        row = self.run_list.currentRow()
        return self._records[row] if 0 <= row < len(self._records) else None

    def _show_run(self, _row: int):
        record = self.current_run
        for button in (self.rerun_btn, self.folder_btn, self.delete_btn):
            button.setEnabled(record is not None)
        if record is None:
            self.details.setPlainText("In diesem Projekt gibt es noch keine Läufe.")
            self.image_area.setVisible(False)
            return
        self.details.setPlainText(describe_run(record))
        holder = QWidget()
        images = QVBoxLayout(holder)
        shown = 0
        for artifact in record.artifacts:
            path = self._store.artifact_path(record, artifact)
            if artifact.kind != "image" or path is None:
                continue
            pixmap = QPixmap(str(path))
            label = QLabel()
            if pixmap.isNull():
                label.setText(f"{artifact.file} lässt sich nicht anzeigen.")
            else:
                label.setPixmap(pixmap.scaledToWidth(
                    min(self.PREVIEW_WIDTH, pixmap.width()),
                    Qt.TransformationMode.SmoothTransformation))
                label.setAccessibleName(artifact.file)
            images.addWidget(label)
            shown += 1
        images.addStretch()
        self.image_area.setWidget(holder)
        self.image_area.setVisible(shown > 0)

    def _on_rerun(self):
        if self.current_run is not None:
            self.rerun_requested.emit(self.current_run)
            self.close()

    def _on_open_folder(self):
        record = self.current_run
        if record is not None:
            QDesktopServices.openUrl(
                QUrl.fromLocalFile(str(self._store.run_directory(record.id))))

    def _on_delete(self):
        record = self.current_run
        if record is None:
            return
        answer = QMessageBox.question(
            self, "Lauf löschen",
            f"Den Lauf vom {_when(record.started_at)} mit allen Dateien löschen?"
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            self._store.delete(record.id)
        except OSError as exc:
            QMessageBox.warning(self, "Lauf löschen",
                                f"Der Lauf wurde nicht gelöscht ({type(exc).__name__}).")
        self.reload()
