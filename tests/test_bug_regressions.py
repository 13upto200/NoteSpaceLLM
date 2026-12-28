"""Der Pandoc-Aufruf hat ein Zeitlimit, auch aus dem Hauptfenster."""
import subprocess
from types import SimpleNamespace

import pytest


def test_pandoc_from_the_main_window_has_a_timeout(tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    from src.gui.main_window import MainWindow

    def fake_run(command, **kwargs):
        raise subprocess.TimeoutExpired(command, kwargs["timeout"])

    monkeypatch.setattr(subprocess, "run", fake_run)
    with pytest.raises(RuntimeError, match="Zeitlimit"):
        MainWindow._export_pdf(SimpleNamespace(_report_asset_dir=None), "Text", tmp_path / "a.pdf")
