"""
Image Engine - Bilder über eine selbst eingerichtete Bild-Engine
================================================================

Spricht die OpenAI-kompatible Schnittstelle ``/v1/images/generations``, die lokale
Open-Source-Server wie stable-diffusion.cpp (``sd-server``) anbieten. Es gibt keine
voreingestellte Adresse: Ohne Einrichtung verlässt kein Prompt die App.
"""

from __future__ import annotations

import base64
import binascii
import json
import re
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Optional

from .ollama_client import describe_connection_error, endpoint_name, split_endpoint

# Voreinstellung von sd-server aus stable-diffusion.cpp; nur ein Vorschlag im Dialog
SUGGESTED_URL = "http://127.0.0.1:8368"
DEFAULT_SIZE = "1024x1024"
MAX_RESPONSE_BYTES = 96 * 1024 * 1024
MAX_PROMPT_CHARS = 4000

_LOOPBACK = frozenset({"localhost", "127.0.0.1", "::1"})
_ENGINE_SETTINGS = re.compile(r"sd_cpp_extra_args", re.IGNORECASE)
_SIZE = re.compile(r"(\d{2,4})x(\d{2,4})")


class ImageEngineError(RuntimeError):
    """Die Bild-Engine fehlt, antwortet nicht oder liefert kein Bild."""


@dataclass
class GeneratedImage:
    """Ein erzeugtes Bild mit seiner Dateiendung."""
    data: bytes
    extension: str


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Weiterleitungen könnten den Prompt an einen anderen Rechner schicken."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _extension(data: bytes) -> Optional[str]:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    return None


def valid_size(size: str) -> bool:
    """BREITExHÖHE, beide Seiten von 64 bis 4096 Pixel und durch 8 teilbar."""
    match = _SIZE.fullmatch(size)
    return bool(match) and all(64 <= int(v) <= 4096 and int(v) % 8 == 0 for v in match.groups())


class ImageEngine:
    """Client für eine OpenAI-kompatible Bild-Engine."""

    CHECK_TIMEOUT = 5
    GENERATE_TIMEOUT = 1800  # ohne GPU dauert ein Bild viele Minuten

    def __init__(self, base_url: str = "", model: str = "", size: str = DEFAULT_SIZE):
        base = base_url.strip().rstrip("/")
        self.base_url = base[:-3].rstrip("/") if base.endswith("/v1") else base
        self.model = model.strip()
        self.size = size.strip() or DEFAULT_SIZE
        self._opener = urllib.request.build_opener(_NoRedirect)

    @property
    def is_configured(self) -> bool:
        return bool(self.base_url)

    @property
    def is_local(self) -> bool:
        endpoint = split_endpoint(self.base_url)
        return bool(endpoint) and endpoint[0] in _LOOPBACK

    @property
    def name(self) -> str:
        """Rechner und Port, ohne Zugangsdaten."""
        return endpoint_name(self.base_url) if self.base_url else ""

    def _require_address(self) -> None:
        if not self.base_url:
            raise ImageEngineError(
                "Es ist keine Bild-Engine eingerichtet. "
                "Einrichten unter „Grafik → Bild-Engine einrichten…“."
            )
        if not self.base_url.startswith(("http://", "https://")) or (
            split_endpoint(self.base_url) is None
        ):
            raise ImageEngineError(
                "Die Adresse der Bild-Engine ist ungültig. Erwartet wird z. B. " + SUGGESTED_URL
            )

    def check(self) -> str:
        """Prüft die Erreichbarkeit und beschreibt sie; sonst ImageEngineError."""
        self._require_address()
        place = "auf diesem Rechner" if self.is_local else "auf einem anderen Rechner"
        try:
            with self._opener.open(f"{self.base_url}/v1/models",
                                   timeout=self.CHECK_TIMEOUT) as response:
                data = json.loads(response.read(1024 * 1024).decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return f"{self.name} antwortet ({place}), nennt aber keine Modelle."
            raise self._unreachable(exc) from None
        except ValueError:
            raise ImageEngineError(
                f"{self.name} antwortet, aber nicht wie eine Bild-Engine."
            ) from None
        except Exception as exc:  # noqa: BLE001 - nur ein bereinigter Grund wird gezeigt
            raise self._unreachable(exc) from None
        entries = data.get("data") if isinstance(data, dict) else None
        entries = entries if isinstance(entries, list) else []
        models = [str(m.get("id")) for m in entries if isinstance(m, dict) and m.get("id")]
        listed = f" Modelle: {', '.join(models[:5])}." if models else ""
        return f"{self.name} ist erreichbar ({place}).{listed}"

    def _unreachable(self, exc: Exception) -> ImageEngineError:
        if isinstance(exc, urllib.error.HTTPError):
            reason = f"der Server antwortet mit HTTP {exc.code}"
        elif isinstance(getattr(exc, "reason", exc), ConnectionRefusedError):
            reason = ("Verbindung abgelehnt; das Programm läuft dort nicht oder nimmt nur "
                      "lokale Verbindungen an")
        else:
            reason = describe_connection_error(exc)
        return ImageEngineError(f"Die Bild-Engine {self.name} ist nicht nutzbar: {reason}.")

    def generate(self, prompt: str, size: str = "") -> GeneratedImage:
        """Erzeugt ein Bild."""
        self._require_address()
        # stable-diffusion.cpp liest aus dem Prompt eingebettete Engine-Einstellungen.
        # Der Prompt stammt aus einem LLM, das fremde Dokumente gelesen hat.
        while _ENGINE_SETTINGS.search(prompt):
            prompt = _ENGINE_SETTINGS.sub("", prompt)
        prompt = prompt.strip()
        if not prompt:
            raise ImageEngineError("Der Bild-Prompt ist leer.")
        size = size or self.size
        if not valid_size(size):
            raise ImageEngineError(
                f"Die Bildgröße „{size}“ ist ungültig (Beispiel: {DEFAULT_SIZE}, durch 8 teilbar)."
            )
        body = {
            "prompt": prompt[:MAX_PROMPT_CHARS],
            "n": 1,
            "size": size,
            "response_format": "b64_json",
            "output_format": "png",
        }
        if self.model:
            body["model"] = self.model
        request = urllib.request.Request(
            f"{self.base_url}/v1/images/generations",
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        try:
            with self._opener.open(request, timeout=self.GENERATE_TIMEOUT) as response:
                raw = response.read(MAX_RESPONSE_BYTES + 1)
        except urllib.error.HTTPError as exc:
            if exc.code in (404, 405, 501):
                raise ImageEngineError(
                    f"{self.name} antwortet, bietet aber keine Bilderzeugung an (HTTP {exc.code})."
                ) from None
            raise self._unreachable(exc) from None
        except Exception as exc:  # noqa: BLE001 - nur ein bereinigter Grund wird gezeigt
            raise self._unreachable(exc) from None
        if len(raw) > MAX_RESPONSE_BYTES:
            raise ImageEngineError("Die Antwort der Bild-Engine ist zu groß.")
        try:
            encoded = json.loads(raw.decode("utf-8"))["data"][0]["b64_json"]
            data = base64.b64decode(encoded, validate=True)
        except (ValueError, KeyError, IndexError, TypeError, binascii.Error):
            raise ImageEngineError(
                f"{self.name} hat geantwortet, aber kein Bild geliefert."
            ) from None
        extension = _extension(data)
        if extension is None:
            raise ImageEngineError(
                f"{self.name} hat Daten geliefert, die kein PNG-, JPEG- oder WebP-Bild sind."
            )
        return GeneratedImage(data, extension)


def image_engine_from_config() -> ImageEngine:
    """Bild-Engine mit den gespeicherten Einstellungen der App."""
    from ..core.app_config import get_app_config

    config = get_app_config()
    return ImageEngine(config.image_engine_url, config.image_engine_model,
                       config.image_engine_size)
