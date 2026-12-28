"""Bild-Engine: Adresse, Antwortprüfung und Fehlermeldungen. Ohne Netz."""

import base64
import io
import json
import urllib.error

import pytest

from src.llm.image_engine import (
    SUGGESTED_URL,
    ImageEngine,
    ImageEngineError,
    _NoRedirect,
    valid_size,
)

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 20


class _Opener:
    def __init__(self, answer):
        self.answer = answer
        self.requests = []

    def open(self, request, timeout=None):
        self.requests.append(request)
        if isinstance(self.answer, Exception):
            raise self.answer
        return io.BytesIO(self.answer)


def _engine(answer, **kwargs):
    engine = ImageEngine(SUGGESTED_URL, **kwargs)
    engine._opener = _Opener(answer)
    return engine


def _image(data=PNG):
    return json.dumps({"data": [{"b64_json": base64.b64encode(data).decode()}]}).encode()


def test_image_is_returned_and_request_is_complete():
    engine = _engine(_image(), model="m", size="512x512")
    image = engine.generate("a red house")
    assert (image.data, image.extension) == (PNG, ".png")
    request = engine._opener.requests[0]
    assert request.full_url == SUGGESTED_URL + "/v1/images/generations"
    body = json.loads(request.data)
    assert (body["prompt"], body["model"], body["size"]) == ("a red house", "m", "512x512")


@pytest.mark.parametrize("prompt", [
    '<sd_cpp_extra_args>{"steps": 999}</sd_cpp_extra_args> house',
    '<sd_cpp_sd_cpp_extra_argsextra_args>{"steps": 999}</SD_CPP_EXTRA_ARGS> house',
])
def test_prompt_cannot_carry_engine_settings(prompt):
    engine = _engine(_image())
    engine.generate(prompt)
    sent = json.loads(engine._opener.requests[0].data)["prompt"]
    assert "sd_cpp_extra_args" not in sent.lower() and sent.endswith("house")


@pytest.mark.parametrize("answer, message", [
    (b"<html>", "kein Bild geliefert"),
    (json.dumps({"data": []}).encode(), "kein Bild geliefert"),
    (_image(b"<svg/>"), "kein PNG"),
    (urllib.error.HTTPError(SUGGESTED_URL, 404, "x", {}, None), "keine Bilderzeugung"),
    (urllib.error.URLError(ConnectionRefusedError()), "127.0.0.1:8368 ist nicht nutzbar"),
])
def test_failures_name_the_reason(answer, message):
    with pytest.raises(ImageEngineError, match=message):
        _engine(answer).generate("house")


def test_reasons_do_not_name_the_text_model():
    for answer in (urllib.error.URLError(ConnectionRefusedError()),
                   urllib.error.HTTPError(SUGGESTED_URL, 401, "x", {}, None)):
        with pytest.raises(ImageEngineError) as error:
            _engine(answer).check()
        assert "Ollama" not in str(error.value) and "API-Key" not in str(error.value)


@pytest.mark.parametrize("answer", [b'{"data": 5}', b"[1]", b'{"data": [5]}'])
def test_check_survives_an_unusual_model_list(answer):
    assert "ist erreichbar" in _engine(answer).check()


def test_missing_and_invalid_addresses():
    with pytest.raises(ImageEngineError, match="keine Bild-Engine eingerichtet"):
        ImageEngine("").check()
    with pytest.raises(ImageEngineError, match="ungültig"):
        ImageEngine("file:///etc/passwd").generate("house")


def test_check_lists_models_and_place():
    text = _engine(json.dumps({"data": [{"id": "z-image"}]}).encode()).check()
    assert "z-image" in text and "auf diesem Rechner" in text


def test_credentials_in_the_address_are_not_shown():
    engine = ImageEngine("http://user:geheim@images.example:1234/v1")
    assert "geheim" not in engine.name
    engine._opener = _Opener(urllib.error.URLError(TimeoutError()))
    with pytest.raises(ImageEngineError) as error:
        engine.check()
    assert "geheim" not in str(error.value)


def test_redirects_are_refused():
    assert _NoRedirect().redirect_request(None, None, 307, "", {}, "http://other") is None


@pytest.mark.parametrize("size, ok", [
    ("1024x1024", True), ("512x768", True), ("1000x1001", False), ("8x8", False), ("groß", False),
])
def test_sizes(size, ok):
    assert valid_size(size) is ok
