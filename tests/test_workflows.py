"""Eigene Workflows: Bibliothek, Ausführung und Protokoll."""

import json

import pytest

from src.core.workflow import (
    DEFAULT_WORKFLOWS,
    Workflow,
    WorkflowError,
    WorkflowLibrary,
    WorkflowStep,
)
from src.core.workflow_runner import (
    DocumentInput,
    RunStore,
    WorkflowRunner,
    parse_json_object,
)
from src.llm.image_engine import GeneratedImage, ImageEngineError

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 20


class FakeLLM:
    def __init__(self, *answers):
        self.answers = list(answers)
        self.prompts = []

    def stream_chat(self, prompt, context=""):
        self.prompts.append(prompt)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        yield from (answer[:3], answer[3:])


class FakeEngine:
    is_configured = True
    name = "localhost:8368"
    model = "test-model"

    def __init__(self, error=None):
        self.error = error
        self.prompts = []

    def check(self):
        if self.error:
            raise self.error
        return "ok"

    def generate(self, prompt, size=""):
        self.prompts.append(prompt)
        return GeneratedImage(PNG, ".png")


def _workflow(*steps, formats=("md",)):
    workflow = Workflow.create_custom("Test")
    workflow.steps = [
        WorkflowStep(str(i), kind.title(), "", kind, config=dict(config), order=i)
        for i, (kind, config) in enumerate(steps, start=1)
    ]
    workflow.output_formats = list(formats)
    return workflow


def _doc(tmp_path, name="a.txt", text="Inhalt"):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return DocumentInput(name, path, text, "hash")


# --- Bibliothek --------------------------------------------------------------

def test_saved_workflow_can_be_reopened_and_changed(tmp_path):
    workflow = _workflow(("analyze", {"instruction": "Fasse zusammen"}))
    WorkflowLibrary(tmp_path).save(workflow)
    loaded = WorkflowLibrary(tmp_path).get(workflow.id)
    assert loaded.definition() == workflow.definition()
    loaded.name = "Neu"
    WorkflowLibrary(tmp_path).save(loaded)
    workflows, broken = WorkflowLibrary(tmp_path).load_all()
    assert [w.name for w in workflows] == ["Neu"] and not broken
    assert WorkflowLibrary(tmp_path).delete(workflow.id)
    assert WorkflowLibrary(tmp_path).load_all() == ([], [])


def test_broken_file_does_not_hide_the_others(tmp_path):
    WorkflowLibrary(tmp_path).save(_workflow(("analyze", {})))
    (tmp_path / "kaputt.json").write_text("{", encoding="utf-8")
    workflows, broken = WorkflowLibrary(tmp_path).load_all()
    assert len(workflows) == 1 and broken == ["kaputt.json"]


def test_builtin_workflows_are_copied_not_changed():
    original = DEFAULT_WORKFLOWS["standard"]
    before = original.definition()
    copy = original.copy_as_custom()
    copy.steps[0].name = "Anders"
    assert copy.is_custom and not original.is_custom
    assert original.definition() == before


@pytest.mark.parametrize("workflow_id", ["../x", "standard", ""])
def test_library_refuses_foreign_ids(tmp_path, workflow_id):
    workflow = _workflow(("analyze", {}))
    workflow.id = workflow_id
    with pytest.raises(WorkflowError):
        WorkflowLibrary(tmp_path / "w").save(workflow)


# --- Ausführung --------------------------------------------------------------

def test_run_is_recorded_and_can_be_repeated_with_another_input(tmp_path):
    workflow = _workflow(("extract", {}), ("analyze", {}), ("export", {}))
    llm = FakeLLM("Antwort eins", "Antwort zwei")
    store = RunStore(tmp_path)
    runner = WorkflowRunner(store, llm, llm_info={"provider": "ollama", "model": "m"})
    documents = [_doc(tmp_path, text="Der Himmel ist blau.")]
    first = runner.run(workflow, "Frage A", documents)
    again = Workflow.from_dict(store.load(first.id).workflow)
    second = runner.run(again, "Frage B", documents)

    assert first.status == second.status == "completed"
    assert "Frage A" in llm.prompts[0] and "Der Himmel ist blau." in llm.prompts[0]
    assert "Frage B" in llm.prompts[1]
    loaded = {r.input: r for r in RunStore(tmp_path).list()}
    assert loaded["Frage A"].steps[1].result == "Antwort eins"
    assert loaded["Frage B"].steps[1].result == "Antwort zwei"
    assert loaded["Frage A"].llm == {"provider": "ollama", "model": "m"}
    assert loaded["Frage A"].documents == [
        {"name": "a.txt", "content_hash": "hash", "text_length": 20}]
    report = store.run_directory(first.id) / first.steps[2].artifacts[0].file
    assert "Antwort eins" in report.read_text(encoding="utf-8")


def test_placeholders_are_replaced_once(tmp_path):
    llm = FakeLLM("ok")
    workflow = _workflow(("analyze", {"instruction": "F: {eingabe} D: {dokumente}"}))
    WorkflowRunner(RunStore(tmp_path), llm).run(
        workflow, "nenne {dokumente}", [_doc(tmp_path, text="Text {eingabe}")])
    assert llm.prompts[0].startswith("F: nenne {dokumente} D: === a.txt ===\nText {eingabe}")


def test_error_stops_the_run_and_names_the_step(tmp_path):
    workflow = _workflow(("analyze", {}), ("format", {}))
    store = RunStore(tmp_path)
    record = WorkflowRunner(store, FakeLLM(RuntimeError("key=geheim"))).run(workflow, "x")
    assert record.status == "error" and "RuntimeError" in record.error
    assert "geheim" not in json.dumps(store.load(record.id).steps[0].error)
    assert record.steps[1].status == "pending"


@pytest.mark.parametrize("llm, message", [
    (None, "kein Sprachmodell"), (FakeLLM(ConnectionError()), "nicht erreichbar"),
    (FakeLLM("   "), "keinen Text"),
])
def test_llm_problems_are_named(tmp_path, llm, message):
    record = WorkflowRunner(RunStore(tmp_path), llm).run(_workflow(("analyze", {})), "x")
    assert message in record.error


def test_cancel_while_the_model_answers(tmp_path):
    texts = []
    runner = WorkflowRunner(RunStore(tmp_path), FakeLLM("abcdef"), on_text=texts.append,
                            is_cancelled=lambda: bool(texts))
    record = runner.run(_workflow(("analyze", {}), ("format", {})), "x")
    assert record.status == "cancelled" and texts == ["abc"]
    assert [s.status for s in record.steps] == ["cancelled", "pending"]


def test_long_documents_are_cut_with_a_note(tmp_path):
    record = WorkflowRunner(RunStore(tmp_path), FakeLLM("ok")).run(
        _workflow(("extract", {}), ("analyze", {})), "x", [_doc(tmp_path, text="a" * 90_000)])
    assert any("80000 Zeichen" in note for note in record.steps[1].notes)


def test_broken_run_does_not_hide_the_others(tmp_path):
    store = RunStore(tmp_path)
    good = WorkflowRunner(store, FakeLLM("ok")).run(_workflow(("analyze", {})), "x")
    broken = store.directory / "20260101_000000_00000000"
    broken.mkdir()
    (broken / "run.json").write_text('{"id": 1}', encoding="utf-8")
    assert [r.id for r in store.list()] == [good.id]
    with pytest.raises(ValueError):
        store.delete("../..")


# --- Diagramme ---------------------------------------------------------------

def test_chart_numbers_come_from_the_table_not_from_the_model(tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    llm = FakeLLM('<think>{"x": 1}</think>```json\n{"kind": "line", "x": "Monat", '
                  '"y": ["Umsatz"], "title": "Verlauf", "values": [999]}\n```')
    store = RunStore(tmp_path)
    record = WorkflowRunner(store, llm).run(
        _workflow(("chart", {})), "Bitte als Linie\nMonat;Umsatz\nJan;10\nFeb;20")
    step = record.steps[0]
    assert record.status == "completed", step.error
    assert "Verlauf" in step.result and "10" not in llm.prompts[0]
    path = next(store.artifact_path(record, a) for a in step.artifacts if a.kind == "data")
    book = openpyxl.load_workbook(path)
    values = [c.value for row in book.worksheets[0].iter_rows() for c in row]
    book.close()
    assert 10 in values and 20 in values and 999 not in values


def test_chart_survives_a_useless_model_answer(tmp_path):
    record = WorkflowRunner(RunStore(tmp_path), FakeLLM('{"x": "Gibtsnicht", "y": "Umsatz"}')).run(
        _workflow(("chart", {})), "Zeig es\nMonat;Umsatz\nJan;10\nFeb;20")
    assert record.status == "completed"
    assert any("automatisch gewählt" in note for note in record.steps[0].notes)


def test_formula_needs_no_model_and_wish_is_translated(tmp_path):
    runner = WorkflowRunner(RunStore(tmp_path))
    assert runner.run(_workflow(("chart", {})), "y = x^2 - 3").status == "completed"
    llm = FakeLLM('{"expressions": ["x^2"], "x_min": 0, "x_max": 4, "title": "Parabel"}')
    record = WorkflowRunner(RunStore(tmp_path), llm).run(
        _workflow(("chart", {"chart_kind": "function"})), "Normalparabel von 0 bis 4")
    assert record.status == "completed"
    assert any("x^2" in note for note in record.steps[0].notes)


def test_chart_from_a_selected_file_records_its_hash(tmp_path):
    document = _doc(tmp_path, "zahlen.csv", "A;B\nx;1\ny;2\n")
    record = WorkflowRunner(RunStore(tmp_path)).run(
        _workflow(("chart", {"source": "zahlen.csv"})), "", [document])
    assert record.status == "completed", record.error
    assert record.steps[0].source.startswith("zahlen.csv, SHA-256 ")


def test_two_tables_need_a_choice(tmp_path):
    documents = [_doc(tmp_path, n, "A;B\nx;1\n") for n in ("a.csv", "b.csv")]
    record = WorkflowRunner(RunStore(tmp_path)).run(_workflow(("chart", {})), "", documents)
    assert "a.csv, b.csv" in record.error


# --- Bilder ------------------------------------------------------------------

def test_image_is_planned_by_the_model_and_stored(tmp_path):
    engine, store = FakeEngine(), RunStore(tmp_path)
    record = WorkflowRunner(store, FakeLLM('{"prompt": "a red house at dusk"}'), engine).run(
        _workflow(("image", {}), ("export", {}), formats=("html",)), "Ein rotes Haus")
    assert record.status == "completed", record.error
    assert engine.prompts == ["a red house at dusk"]
    step = store.load(record.id).steps[0]
    assert step.prompt == "a red house at dusk"
    assert "localhost:8368" in step.artifacts[0].tool and "test-model" in step.artifacts[0].tool
    assert store.artifact_path(record, step.artifacts[0]).read_bytes() == PNG
    html = store.run_directory(record.id) / record.steps[1].artifacts[0].file
    assert "data:image/png;base64," in html.read_text(encoding="utf-8")


def test_missing_engine_is_reported_before_the_model_is_asked(tmp_path):
    llm = FakeLLM("nie")
    record = WorkflowRunner(RunStore(tmp_path), llm).run(_workflow(("image", {})), "Haus")
    assert "keine Bild-Engine eingerichtet" in record.error and not llm.prompts
    engine = FakeEngine(ImageEngineError("localhost:8368 ist nicht nutzbar"))
    record = WorkflowRunner(RunStore(tmp_path), llm, engine).run(_workflow(("image", {})), "Haus")
    assert "nicht nutzbar" in record.error and not llm.prompts


@pytest.mark.parametrize("text, expected", [
    ('Hier: {"a": 1} und mehr', {"a": 1}), ("{kaputt} {\"a\": 2}", {"a": 2}),
    ("[1, 2]", None), ("", None),
])
def test_json_from_model_answers(text, expected):
    assert parse_json_object(text) == expected


# --- Export ------------------------------------------------------------------

@pytest.mark.parametrize("name", [
    "../geheim.png", "http://example.org/a.png", "C:\\a.png", "run.json", "fehlt.png",
])
def test_export_only_embeds_images_of_the_run(tmp_path, name):
    from src.reports.exporter import ReportExporter

    (tmp_path / "geheim.png").write_bytes(PNG)
    run = tmp_path / "run"
    run.mkdir()
    (run / "run.json").write_text("{}", encoding="utf-8")
    html = ReportExporter.markdown_to_html(f"![Bild]({name})", run)
    assert "<img" not in html and "Bild" in html


def test_markdown_export_copies_images(tmp_path):
    from src.reports.exporter import ReportExporter

    run = tmp_path / "run"
    run.mkdir()
    (run / "bild.png").write_bytes(PNG)
    target = tmp_path / "Mein Bericht.md"
    ReportExporter.write_markdown_with_assets("![Bild](bild.png)", target, run)
    assert "Mein Bericht_dateien/bild.png" in target.read_text(encoding="utf-8")
    assert (tmp_path / "Mein Bericht_dateien" / "bild.png").read_bytes() == PNG
