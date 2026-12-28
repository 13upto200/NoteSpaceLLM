"""Oberfläche für eigene Workflows, Läufe und Grafiken."""

import time
from unittest.mock import patch

import pytest

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication, QDialog

from src.core.workflow import Workflow, WorkflowLibrary, WorkflowStep
from src.core.workflow_runner import RunStore, WorkflowRunner
from src.gui.graphics_dialogs import GraphicRequestDialog, ImageEngineDialog
from src.gui.workflow_editor import WorkflowEditorDialog
from src.gui.workflow_panel import WorkflowPanel
from src.gui.workflow_runs import WorkflowRunsDialog, describe_run


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


class FakeLLM:
    is_available = True

    def stream_chat(self, prompt, context=""):
        yield "Antwort auf: "
        yield prompt[-20:]


def _custom(kind="analyze"):
    workflow = Workflow.create_custom("Eigener")
    workflow.steps = [WorkflowStep("1", "Schritt", "", kind, order=1)]
    return workflow


def test_editor_keeps_all_changes(app):
    dialog = WorkflowEditorDialog(_custom())
    dialog.workflow_name_edit.setText("Auswertung")
    dialog.instruction_edit.setPlainText("Fasse {dokumente} zusammen")
    dialog._add_step()
    dialog.name_edit.setText("Diagramm")
    dialog.type_combo.setCurrentIndex(dialog.type_combo.findData("chart"))
    dialog.chart_combo.setCurrentIndex(dialog.chart_combo.findData("line"))
    dialog._move_step(-1)
    dialog.accept()
    assert dialog.result() == QDialog.DialogCode.Accepted
    steps = dialog.workflow.ordered_steps
    assert dialog.workflow.name == "Auswertung"
    assert [(s.name, s.step_type) for s in steps] == [("Diagramm", "chart"), ("Schritt", "analyze")]
    assert steps[0].config["chart_kind"] == "line"
    assert steps[1].config["instruction"] == "Fasse {dokumente} zusammen"
    assert len({s.id for s in steps}) == 2


def test_editor_stays_open_for_an_invalid_workflow(app):
    dialog = WorkflowEditorDialog(_custom())
    dialog._remove_step()
    with patch("src.gui.workflow_editor.QMessageBox.warning") as warning:
        dialog.accept()
    assert warning.called and dialog.result() != QDialog.DialogCode.Accepted


def test_panel_saves_edits_and_offers_them_again(app, tmp_path):
    panel = WorkflowPanel(library=WorkflowLibrary(tmp_path))

    def edit(dialog):
        dialog.workflow_name_edit.setText("Meine Fassung")
        dialog.accept()
        return dialog.result()

    with patch.object(WorkflowEditorDialog, "exec", edit):
        panel._on_edit_workflow()
    current = panel.get_current_workflow()
    assert current.is_custom and current.name == "Meine Fassung"
    assert panel.start_btn.text() == "Workflow starten"

    again = WorkflowPanel(library=WorkflowLibrary(tmp_path))
    assert again.select_workflow(current.id)
    assert again.get_current_workflow().definition() == current.definition()
    again.remove_workflow(current.id)
    assert not again.select_workflow(current.id)
    assert not WorkflowLibrary(tmp_path).load_all()[0]
    assert again.start_btn.text() == "Bericht erstellen"


def test_runs_dialog_shows_and_returns_a_run(app, tmp_path):
    store = RunStore(tmp_path)
    assert "noch keine" in WorkflowRunsDialog(store).details.toPlainText()
    record = WorkflowRunner(store, FakeLLM()).run(_custom(), "Meine Frage")
    dialog = WorkflowRunsDialog(store, select_run=record.id)
    text = dialog.details.toPlainText()
    assert "Meine Frage" in text and "Antwort auf" in text and text == describe_run(record)
    received = []
    dialog.rerun_requested.connect(received.append)
    dialog._on_rerun()
    assert received[0].id == record.id


def test_graphic_dialog_builds_a_one_step_workflow(app):
    dialog = GraphicRequestDialog("chart", ["zahlen.csv"])
    dialog.source_combo.setCurrentIndex(1)
    workflow = dialog.workflow()
    workflow.validate()
    assert workflow.steps[0].config["source"] == "zahlen.csv"


def test_engine_dialog_checks_in_the_background(app):
    started = []
    dialog = ImageEngineDialog("", "", "1024x1024", lambda w: started.append(w) or w)
    dialog._check()
    started[0].run()
    app.processEvents()
    assert "keine Bild-Engine eingerichtet" in dialog.status_label.text()
    assert dialog.check_btn.isEnabled()
    dialog.size_combo.setCurrentText("7x7")
    with patch("src.gui.graphics_dialogs.QMessageBox.warning") as warning:
        dialog.accept()
    assert warning.called and dialog.result() != QDialog.DialogCode.Accepted


def test_main_window_runs_saves_and_repeats_a_custom_workflow(app, tmp_path):
    from src.gui.main_window import MainWindow

    with patch.object(MainWindow, "_init_rag_engine", lambda self: None):
        window = MainWindow()
    window._activate_project(window._project_manager.create_project("Test"))
    window._create_default_project()  # der verspätete Start darf das Projekt nicht verdrängen
    assert window._current_project.name == "Test"
    window._llm_client = FakeLLM()
    workflow = _custom()
    assert window.workflow_panel.save_workflow(workflow)
    assert window._current_project.workflow_id == workflow.id

    def run(question):
        window.workflow_panel.set_main_question(question)
        window._start_workflow()
        end = time.monotonic() + 20
        while len(window._run_store().list()) < run.count or window._report_worker is not None:
            app.processEvents()
            assert time.monotonic() < end, "Der Lauf wurde nicht fertig."
            time.sleep(0.01)
        run.count += 1

    run.count = 1
    run("Erste Frage")
    assert "Antwort auf" in window.output_panel.get_content()
    first = window._run_store().list()[0]
    assert first.status == "completed" and first.input == "Erste Frage"

    window.workflow_panel.select_workflow("standard")
    window._load_run_for_repeat(first)
    assert window.workflow_panel.get_current_workflow().id == workflow.id
    assert window.workflow_panel.get_main_question() == "Erste Frage"
    run("Zweite Frage")
    assert {r.input for r in window._run_store().list()} == {"Erste Frage", "Zweite Frage"}

    # Eine getippte Eingabe lässt sich nach dem Laden zurückholen
    window.workflow_panel.set_main_question("Getippt")
    window._load_run_for_repeat(first)
    window.workflow_panel.question_edit.undo()
    assert window.workflow_panel.get_main_question() == "Getippt"

    # Nach einer Änderung steht die Fassung des Laufs weiter zur Wahl
    changed = Workflow.from_dict(workflow.definition())
    changed.steps[0].name = "Geändert"
    window.workflow_panel.save_workflow(changed)
    with patch.object(MainWindow, "_keep_current_version", return_value=False):
        window._load_run_for_repeat(first)
    loaded = window.workflow_panel.get_current_workflow()
    assert loaded.id != workflow.id and loaded.steps[0].name == "Schritt"
    with patch.object(MainWindow, "_keep_current_version", return_value=True):
        window._load_run_for_repeat(first)
    assert window.workflow_panel.get_current_workflow().steps[0].name == "Geändert"

    # Text eines Laufs erscheint nicht in einem anderen Projekt
    window.output_panel.clear_content()
    window._on_workflow_text(object(), "fremd")
    assert "fremd" not in window.output_panel.get_content()
    window.close()
