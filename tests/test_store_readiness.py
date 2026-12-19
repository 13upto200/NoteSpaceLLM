"""Store Readiness Tests for NoteSpaceLLM.

Asserts that all Windows Store release materials exist, are valid JSON/Markdown,
and pass preflight auditing with 0 findings.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from scripts import check_store_readiness as readiness
from scripts.build_msix import stage_package
from scripts.check_store_readiness import audit_store_readiness

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def test_store_readiness_audit_passes():
    errors = audit_store_readiness()
    assert errors == [], f"Store readiness preflight failed: {errors}"


def test_store_package_json_valid():
    pkg_file = PROJECT_ROOT / "store_package.json"
    assert pkg_file.exists(), "store_package.json missing"
    data = json.loads(pkg_file.read_text(encoding="utf-8"))
    assert data["app_name"] == "NoteSpaceLLM"
    assert data["publisher"].startswith("CN=52596601-BAB4-4F3F-B182-E8F3F273B202")
    assert data["publisher_display"] == "Geiger"
    assert data["executable"] == "NoteSpaceLLM.exe"
    assert "runFullTrust" in data["capabilities"]
    assert len(data["languages"]) >= 2


def test_store_settings_json_valid():
    settings_file = PROJECT_ROOT / "releases" / "windowsstore" / "store_settings.json"
    assert settings_file.exists(), "store_settings.json missing"
    data = json.loads(settings_file.read_text(encoding="utf-8"))
    assert data["store_release_enabled"] is True
    assert data["target_platform"] == "Windows.Desktop"


def test_package_family_name_matches_windows():
    # Known value of Microsoft's own packages, so the calculation itself is checked.
    microsoft = "CN=Microsoft Corporation, O=Microsoft Corporation, L=Redmond, S=Washington, C=US"
    assert readiness.package_family_name("Microsoft.App", microsoft) == "Microsoft.App_8wekyb3d8bbwe"


@pytest.fixture
def store_copy(tmp_path, monkeypatch):
    for name in ("store_package.json", "STORE_LISTING.md", "PRIVACY_POLICY.md", "SUPPORT.md",
                 "THIRD_PARTY_LICENSES.txt", "WINDOWS_STORE_PREP.md", "LICENSE", "NOTICE"):
        shutil.copy2(PROJECT_ROOT / name, tmp_path / name)
    for name in ("store_package", "releases"):
        shutil.copytree(PROJECT_ROOT / name, tmp_path / name)
    monkeypatch.setattr(readiness, "PROJECT_ROOT", tmp_path)
    assert audit_store_readiness() == []
    return tmp_path


def _replace(path, old, new):
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


@pytest.mark.parametrize(("name", "old", "new", "message"), [
    ("store_package.json", '"publisher_display": "Geiger"', '"publisher_display": "Other"', "publisher_display"),
    ("store_package.json", '"version": "1.1.0.0"', '"version": "1.2.0.0"', "Version"),
    ("store_package.json", "icons/StoreLogo.png", "icons/none.png", "logo does not exist"),
    ("store_package.json", '"PDF summary"', '"Windows PDF"', "trademark"),
    ("releases/windowsstore/store_settings.json", "_9jp3kxz2tnb3w", "_52596601bab44f3f", "package_family_name"),
    ("STORE_LISTING.md", "## Русский", "## RU", "Русский"),
    ("store_package/NoteSpaceLLM/AppxManifest.xml", "Square71x71Logo.png", "Square44x44Logo.png", "71x71"),
    ("store_package/NoteSpaceLLM/AppxManifest.xml", "</Package>", "", "invalid"),
])
def test_audit_reports_each_mismatch(store_copy, name, old, new, message):
    _replace(store_copy / name, old, new)
    assert any(message in error for error in audit_store_readiness())


def test_audit_requires_screenshots_in_store_size(store_copy):
    shots = sorted((store_copy / "releases" / "windowsstore" / "screenshots").glob("*.png"))
    shutil.copy2(store_copy / "store_package" / "NoteSpaceLLM" / "icons" / "StoreLogo.png", shots[0])
    for extra in shots[3:]:
        extra.unlink()
    errors = audit_store_readiness()
    assert any("at least 4 screenshots" in error for error in errors)
    assert any(shots[0].name in error for error in errors)


def test_package_folder_is_complete_and_replaces_old_files(store_copy, tmp_path):
    app_dir = tmp_path / "dist" / "NoteSpaceLLM"
    (app_dir / "_internal").mkdir(parents=True)
    (app_dir / "NoteSpaceLLM.exe").write_bytes(b"program")
    (app_dir / "_internal" / "library.dll").write_bytes(b"library")
    reserved = app_dir / "_internal" / "docx" / "templates" / "default-docx-template"
    reserved.mkdir(parents=True)
    (reserved / "[Content_Types].xml").write_bytes(b"reserved name")
    target = tmp_path / "build" / "msix"
    target.mkdir(parents=True)
    (target / "old.txt").write_text("old", encoding="utf-8")
    stage_package(app_dir, target, root=store_copy)
    names = {path.relative_to(target).as_posix() for path in target.rglob("*") if path.is_file()}
    assert {"AppxManifest.xml", "NoteSpaceLLM.exe", "_internal/library.dll", "LICENSE", "NOTICE",
            "icons/StoreLogo.png"} <= names
    assert not [name for name in names if "[Content_Types]" in name]
    assert "old.txt" not in names


def test_store_listing_bilingual():
    listing_file = PROJECT_ROOT / "STORE_LISTING.md"
    assert listing_file.exists()
    content = listing_file.read_text(encoding="utf-8")
    assert "Deutsch" in content
    assert "English" in content
    assert "NoteSpaceLLM" in content


def test_support_md_present():
    support_file = PROJECT_ROOT / "SUPPORT.md"
    assert support_file.exists()
    content = support_file.read_text(encoding="utf-8")
    assert "GitHub Issue Tracker" in content


def test_third_party_licenses_present():
    licenses_file = PROJECT_ROOT / "THIRD_PARTY_LICENSES.txt"
    assert licenses_file.exists()
    content = licenses_file.read_text(encoding="utf-8")
    assert "PySide6" in content
    assert "pypdfium2" in content
    assert "pypdf" in content
