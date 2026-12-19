"""Modelle laden: verständliche Fehler, kein Verlust der Einstellungen, keine veraltete Antwort."""

import socket
import time
import urllib.error
from unittest.mock import patch

import pytest

from src.llm.ollama_client import describe_connection_error, endpoint_name

pytest.importorskip("PySide6")

from PySide6.QtWidgets import (  # noqa: E402
    QApplication, QComboBox, QDialog, QLabel, QLineEdit, QMessageBox, QPushButton,
)


@pytest.mark.parametrize("exc, expected", [
    (urllib.error.URLError(socket.gaierror(11001, "getaddrinfo failed")), "Rechnername"),
    (urllib.error.URLError(ConnectionRefusedError(10061, "refused")), "Verbindung abgelehnt"),
    (TimeoutError("timed out"), "keine Antwort"),
    (urllib.error.HTTPError("http://u:geheim@h/api/tags", 401, "geheim", {}, None), "API-Key"),
    (urllib.error.HTTPError("http://h/api/tags", 502, "geheim", {}, None), "HTTP 502"),
    (ValueError("http://u:geheim@h"), "ValueError"),
])
def test_the_reason_is_named_without_secrets(exc, expected):
    text = describe_connection_error(exc)
    assert expected in text and "geheim" not in text


@pytest.mark.parametrize("url, expected", [
    ("http://rechner:11434", "rechner:11434"),
    ("https://user:geheim@provider.example/api", "provider.example"),
    ("kein url", "ungültiger Adresse"),
    ("http://host:abc", "ungültiger Adresse"),
    ("http://nutzer:12/34geheim@host", "ungültiger Adresse"),
    ("http://geheim/x@host", "ungültiger Adresse"),
    ("http://geheim#x@host:11434", "ungültiger Adresse"),
    ("http://geheim?x@host", "ungültiger Adresse"),
    ("http://nutzer:12%2F34geheim@host:11434", "host:11434"),
])
def test_the_endpoint_is_named_without_credentials(url, expected):
    assert endpoint_name(url) == expected


def test_an_ambiguous_address_is_never_contacted(monkeypatch):
    from src.llm import ollama_client

    contacts = []  # pull_model fängt jede Ausnahme ab, deshalb zählen statt auslösen

    def contacted(*_args, **_kwargs):
        contacts.append(1)
        raise AssertionError("Adresse wurde kontaktiert")

    monkeypatch.setattr(ollama_client.urllib.request, "urlopen", contacted)
    client = ollama_client.OllamaClient("modell", "http://geheim/x@host")
    client._check_availability()
    assert client._is_available is False
    assert "unkodierte Sonderzeichen" in client.last_error and "geheim" not in client.last_error
    assert client.pull_model("modell") is False
    assert contacts == []


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


def wait_for(app, condition, timeout_s=5):
    deadline = time.monotonic() + timeout_s
    while not condition() and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    assert condition()


@pytest.fixture
def window(app):
    from src.gui.main_window import MainWindow

    with patch.object(MainWindow, "_init_rag_engine", lambda self: None):
        win = MainWindow()
        yield win
        win.close()
        wait_for(app, lambda: not win._workers)


@pytest.fixture
def servers(monkeypatch):
    """Antworten je Adresse: Liste der Modelle oder eine Ausnahme; optional verzögert."""
    from src.llm.ollama_client import OllamaClient

    table = {}

    def check(client):
        delay, answer = table[client.base_url]
        time.sleep(delay)
        client._is_available = not isinstance(answer, Exception)
        client.last_error = "" if client._is_available else describe_connection_error(answer)

    monkeypatch.setattr(OllamaClient, "_check_availability", check)
    monkeypatch.setattr(OllamaClient, "get_models", lambda client: table[client.base_url][1])
    return table


REFUSED = urllib.error.URLError(ConnectionRefusedError(10061, "refused"))


def test_the_menu_action_shows_why_it_failed(app, window, servers, monkeypatch):
    window._current_project = None
    from src.core.app_config import get_app_config
    get_app_config().ollama_base_url = "http://alter-name:11434"
    servers["http://alter-name:11434"] = (0, REFUSED)
    shown = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: shown.append(args[2]))

    window._refresh_models()
    wait_for(app, lambda: shown)

    assert "alter-name:11434" in shown[0] and "Verbindung abgelehnt" in shown[0]


def test_a_reachable_server_without_models_gets_a_fitting_hint(app, window, servers, monkeypatch):
    window._current_project = None
    from src.core.app_config import get_app_config
    get_app_config().ollama_base_url = "http://leer:11434"
    servers["http://leer:11434"] = (0, [])
    shown = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: shown.append(args[2]))

    window._refresh_models()
    wait_for(app, lambda: shown)

    assert "keine Modelle" in shown[0] and "ollama pull" in shown[0]
    assert "Adresse" not in shown[0]


def run_dialog(monkeypatch, window, script):
    """Den Einstellungsdialog ohne Anzeige öffnen und ``script(dialog)`` statt des Nutzers ausführen."""
    def fake_exec(dialog):
        return QDialog.DialogCode.Accepted if script(dialog) else QDialog.DialogCode.Rejected

    monkeypatch.setattr(QDialog, "exec", fake_exec)
    window._llm_settings()


def widgets(dialog):
    url = next(e for e in dialog.findChildren(QLineEdit) if "11434" in e.placeholderText())
    load = next(b for b in dialog.findChildren(QPushButton) if b.text() == "Modelle laden")
    combos = dialog.findChildren(QComboBox)
    provider = next(c for c in combos if c.findText("claude-code") >= 0)
    models = load.parent().findChild(QComboBox)
    profiles = next(c for c in combos if c.findText("(Aktuelle Einstellungen)") >= 0)
    return url, load, provider, models, profiles


def test_a_failed_load_keeps_the_model_so_the_address_can_be_corrected(app, window, servers, monkeypatch):
    from src.core.app_config import get_app_config
    cfg = get_app_config()
    cfg.ollama_base_url, cfg.llm_model = "http://alter-name:11434", "qwen3:1.7b"
    servers["http://alter-name:11434"] = (0, REFUSED)
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args[2]))

    def user(dialog):
        url, _load, _provider, models, _profiles = widgets(dialog)
        wait_for(app, lambda: any("abgelehnt" in label.text() for label in dialog.findChildren(QLabel)))
        assert models.currentText() == "qwen3:1.7b"
        url.setText("http://neuer-name:11434")
        return True

    run_dialog(monkeypatch, window, user)

    assert warnings == []
    assert (cfg.ollama_base_url, cfg.llm_model) == ("http://neuer-name:11434", "qwen3:1.7b")


def test_ok_while_loading_keeps_model_and_corrected_address(app, window, servers, monkeypatch):
    from src.core.app_config import get_app_config
    cfg = get_app_config()
    cfg.ollama_base_url, cfg.llm_model = "http://langsam:11434", "qwen3:1.7b"
    servers["http://langsam:11434"] = (0.6, ["anderes"])
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args[2]))

    def user(dialog):
        widgets(dialog)[0].setText("http://neuer-name:11434")
        return True  # sofort OK, die Antwort steht noch aus

    run_dialog(monkeypatch, window, user)
    wait_for(app, lambda: not window._workers)

    assert warnings == []
    assert (cfg.ollama_base_url, cfg.llm_model) == ("http://neuer-name:11434", "qwen3:1.7b")


def test_only_the_latest_request_fills_the_list(app, window, servers, monkeypatch):
    from src.core.app_config import get_app_config
    get_app_config().ollama_base_url = "http://langsam:11434"
    servers["http://langsam:11434"] = (0.6, ["veraltet"])
    servers["http://schnell:11434"] = (0, ["aktuell"])

    def user(dialog):
        url, load, _provider, models, _profiles = widgets(dialog)
        url.setText("http://schnell:11434")
        load.click()
        wait_for(app, lambda: not window._workers)
        assert [models.itemText(i) for i in range(models.count())] == ["aktuell"]
        return False

    run_dialog(monkeypatch, window, user)


def test_choosing_a_profile_selects_the_model_of_that_profile(app, window, servers, monkeypatch):
    from src.core.app_config import get_app_config
    cfg = get_app_config()
    cfg.ollama_base_url, cfg.llm_model = "http://rechner:11434", "modell-b"
    cfg.save_profile("Zweitrechner")
    cfg.set_active_profile("")
    cfg.llm_provider, cfg.llm_model = "ollama", "modell-a"
    servers["http://rechner:11434"] = (0, ["modell-a", "modell-b"])

    def user(dialog):
        _url, _load, _provider, models, profiles = widgets(dialog)
        wait_for(app, lambda: models.currentText() == "modell-a")
        profiles.setCurrentText("Zweitrechner")
        wait_for(app, lambda: not window._workers)
        assert models.currentText() == "modell-b"
        return False

    run_dialog(monkeypatch, window, user)
