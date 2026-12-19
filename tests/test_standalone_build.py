"""The standalone EXE: its self-check and the licence texts it has to carry."""

import sys
from importlib import metadata

import pytest

import main
from scripts.collect_licenses import collect


def _run_check(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["main.py", "--check"])
    with pytest.raises(SystemExit) as stopped:
        main.main()
    return stopped.value.code


def test_check_reports_success_with_exit_code(monkeypatch, capsys):
    monkeypatch.setattr(main, "check_dependencies", lambda: True)
    monkeypatch.setattr(main, "check_components", lambda: [])
    assert _run_check(monkeypatch) == 0
    assert "OK" in capsys.readouterr().out


def test_check_fails_when_a_component_does_not_load(monkeypatch, capsys):
    monkeypatch.setattr(main, "check_dependencies", lambda: True)
    monkeypatch.setitem(sys.modules, "openpyxl", None)  # import raises ImportError
    assert _run_check(monkeypatch) == 1
    assert "FEHLER: openpyxl" in capsys.readouterr().out


def test_check_fails_when_the_vector_store_does_not_work(monkeypatch):
    chromadb = pytest.importorskip("chromadb")

    def broken(*_args, **_kwargs):
        raise RuntimeError("native part missing")

    monkeypatch.setattr(chromadb, "EphemeralClient", broken)
    assert [p for p in main.check_components() if p.startswith("chromadb")] == [
        "chromadb: RuntimeError: native part missing"]


def _package(tmp_path, name, files):
    info = tmp_path / f"{name}-1.0.dist-info"
    info.mkdir()
    (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {name}\nVersion: 1.0\nLicense: MIT\n",
                                   encoding="utf-8")
    for path, text in files.items():
        (info / path).parent.mkdir(parents=True, exist_ok=True)
        (info / path).write_text(text, encoding="utf-8")
    (info / "RECORD").write_text("".join(f"{info.name}/{path},,\n" for path in files), encoding="utf-8")
    return metadata.Distribution.at(info)


def test_licence_texts_are_collected_and_gaps_are_named(tmp_path):
    packages = [
        _package(tmp_path, "zeta", {"LICENSE.txt": "Text of zeta"}),
        _package(tmp_path, "alpha", {"licenses/LICENSES/BSD-3-Clause.txt": "Text of alpha"}),
        _package(tmp_path, "gap", {"license_helper.py": "print('code')"}),
    ]
    text, count, without_text = collect(packages)
    assert count == 3 and without_text == ["gap 1.0"]
    assert text.index("Text of alpha") < text.index("contains no licence file") < text.index("Text of zeta")
    assert "print('code')" not in text
