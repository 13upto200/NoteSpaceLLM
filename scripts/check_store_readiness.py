#!/usr/bin/env python3
"""Preflight Store Readiness Auditor for NoteSpaceLLM.

Verifies that all required Windows Store assets, metadata JSON, listings,
support documents, third-party licenses, and packaging settings exist and are valid.
"""

from __future__ import annotations

import hashlib
import json
import struct
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
MANIFEST = Path("store_package") / "NoteSpaceLLM" / "AppxManifest.xml"
LISTING_LANGUAGES = {
    "de-DE": "## Deutsch", "en-US": "## English", "es-ES": "## Español",
    "zh-CN": "## 简体中文", "ja-JP": "## 日本語", "ru-RU": "## Русский",
}
TRADEMARKS = ("windows", "microsoft", "google", "apple", "adobe", "openai", "anthropic", "claude", "ollama")
_NS = {
    "m": "http://schemas.microsoft.com/appx/manifest/foundation/windows10",
    "uap": "http://schemas.microsoft.com/appx/manifest/uap/windows10",
}


def package_family_name(identity_name: str, publisher: str) -> str:
    """Derive the package family name the way Windows does."""
    digest = hashlib.sha256(publisher.encode("utf-16-le")).digest()[:8]
    bits = "".join(f"{byte:08b}" for byte in digest) + "0"
    alphabet = "0123456789abcdefghjkmnpqrstvwxyz"
    suffix = "".join(alphabet[int(bits[i:i + 5], 2)] for i in range(0, 65, 5))
    return f"{identity_name}_{suffix}"


def _png_size(path: Path) -> tuple[int, int] | None:
    header = path.read_bytes()[:24]
    if len(header) < 24 or header[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    return struct.unpack(">II", header[16:24])


def _audit_listing_metadata(package: dict) -> list[str]:
    """Short description and search terms, one set per listing language."""
    errors = []
    for language in LISTING_LANGUAGES:
        code = language[:2]
        if language not in package.get("languages", []):
            errors.append(f"store_package.json languages misses {language}")
        description = package.get(f"description_{code}", "")
        if not 0 < len(description) <= 100:
            errors.append(f"description_{code} must have 1 to 100 characters")
        keywords = package.get(f"keywords_{code}", [])
        if len(set(keywords)) != 7 or any(not 0 < len(word) <= 30 for word in keywords):
            errors.append(f"keywords_{code} must be 7 different terms of up to 30 characters")
        if any(mark in word.lower() for word in keywords for mark in TRADEMARKS):
            errors.append(f"keywords_{code} contains a trademark")
    return errors


def _audit_manifest(root: Path, package: dict) -> list[str]:
    """The manifest must say the same as store_package.json and have all tiles."""
    path = root / MANIFEST
    if not path.is_file():
        return [f"{MANIFEST.as_posix()} is missing"]
    try:
        manifest = ET.parse(path).getroot()
    except ET.ParseError as exc:
        return [f"AppxManifest.xml is invalid: {exc}"]

    errors = []
    identity = manifest.find("m:Identity", _NS)
    application = manifest.find("m:Applications/m:Application", _NS)
    visual = manifest.find(".//uap:VisualElements", _NS)
    tile = manifest.find(".//uap:DefaultTile", _NS)
    if identity is None or application is None or visual is None or tile is None:
        return ["AppxManifest.xml misses Identity, Application, VisualElements or DefaultTile"]

    for name, actual, key in (
        ("Identity Name", identity.get("Name"), "identity_name"),
        ("Publisher", identity.get("Publisher"), "publisher"),
        ("Version", identity.get("Version"), "version"),
        ("Executable", application.get("Executable"), "executable"),
        ("DisplayName", manifest.findtext("m:Properties/m:DisplayName", namespaces=_NS), "app_name"),
        ("PublisherDisplayName",
         manifest.findtext("m:Properties/m:PublisherDisplayName", namespaces=_NS), "publisher_display"),
    ):
        if actual != package.get(key):
            errors.append(f"AppxManifest.xml {name} {actual!r} differs from store_package.json {key}")

    images = {
        (50, 50): manifest.findtext("m:Properties/m:Logo", namespaces=_NS),
        (44, 44): visual.get("Square44x44Logo"),
        (71, 71): tile.get("Square71x71Logo"),
        (150, 150): visual.get("Square150x150Logo"),
        (310, 150): tile.get("Wide310x150Logo"),
        (310, 310): tile.get("Square310x310Logo"),
    }
    for size, name in images.items():
        image = path.parent / (name or "").replace("\\", "/")
        if not image.is_file():
            errors.append(f"AppxManifest.xml image {size[0]}x{size[1]} is missing: {name}")
        elif _png_size(image) != size:
            errors.append(f"{image.name} must be a PNG of {size[0]}x{size[1]} pixels")
    return errors


def _audit_screenshots(root: Path) -> list[str]:
    shots = sorted((root / "releases" / "windowsstore" / "screenshots").glob("*.png"))
    errors = [] if len(shots) >= 4 else [f"at least 4 screenshots needed, found {len(shots)}"]
    for shot in shots:
        if _png_size(shot) not in ((1920, 1080), (1366, 768)):
            errors.append(f"{shot.name} must be a PNG of 1920x1080 or 1366x768 pixels")
    return errors


def audit_store_readiness() -> list[str]:
    errors: list[str] = []
    pkg_data: dict = {}

    # 1. store_package.json
    pkg_file = PROJECT_ROOT / "store_package.json"
    if not pkg_file.exists():
        errors.append("store_package.json is missing")
    else:
        try:
            pkg_data = json.loads(pkg_file.read_text(encoding="utf-8"))
            if pkg_data.get("app_name") != "NoteSpaceLLM":
                errors.append("store_package.json app_name must be 'NoteSpaceLLM'")
            if not pkg_data.get("publisher", "").startswith("CN=52596601-BAB4-4F3F-B182-E8F3F273B202"):
                errors.append("store_package.json publisher CN invalid")
            # The Store rejects a package whose publisher differs from the account name.
            if pkg_data.get("publisher_display") != "Geiger":
                errors.append("store_package.json publisher_display must be 'Geiger'")
            if pkg_data.get("executable") != "NoteSpaceLLM.exe":
                errors.append("store_package.json executable must be 'NoteSpaceLLM.exe'")
            if "runFullTrust" not in pkg_data.get("capabilities", ""):
                errors.append("store_package.json missing runFullTrust capability")
            if not (PROJECT_ROOT / pkg_data.get("logo", "missing")).is_file():
                errors.append(f"store_package.json logo does not exist: {pkg_data.get('logo')}")
            errors.extend(_audit_listing_metadata(pkg_data))
            errors.extend(_audit_manifest(PROJECT_ROOT, pkg_data))
        except Exception as e:
            errors.append(f"store_package.json invalid JSON: {e}")

    # 2. releases/windowsstore/store_settings.json
    settings_file = PROJECT_ROOT / "releases" / "windowsstore" / "store_settings.json"
    if not settings_file.exists():
        errors.append("releases/windowsstore/store_settings.json is missing")
    else:
        try:
            s_data = json.loads(settings_file.read_text(encoding="utf-8"))
            if not s_data.get("store_release_enabled"):
                errors.append("store_settings.json store_release_enabled is False")
            family = package_family_name(pkg_data.get("identity_name", ""), pkg_data.get("publisher", ""))
            if s_data.get("package_family_name") != family:
                errors.append(f"store_settings.json package_family_name must be '{family}'")
        except Exception as e:
            errors.append(f"store_settings.json invalid JSON: {e}")

    # 3. STORE_LISTING.md
    listing_file = PROJECT_ROOT / "STORE_LISTING.md"
    if not listing_file.exists():
        errors.append("STORE_LISTING.md is missing")
    else:
        content = listing_file.read_text(encoding="utf-8")
        for heading in LISTING_LANGUAGES.values():
            if f"\n{heading}\n" not in content:
                errors.append(f"STORE_LISTING.md misses the section '{heading}'")

    # 4. PRIVACY_POLICY.md
    privacy_file = PROJECT_ROOT / "PRIVACY_POLICY.md"
    if not privacy_file.exists():
        errors.append("PRIVACY_POLICY.md is missing")
    else:
        content = privacy_file.read_text(encoding="utf-8").lower()
        if "lokal" not in content and "local" not in content:
            errors.append("PRIVACY_POLICY.md must mention local data processing")

    # 5. SUPPORT.md
    support_file = PROJECT_ROOT / "SUPPORT.md"
    if not support_file.exists():
        errors.append("SUPPORT.md is missing")

    # 6. THIRD_PARTY_LICENSES.txt
    licenses_file = PROJECT_ROOT / "THIRD_PARTY_LICENSES.txt"
    if not licenses_file.exists():
        errors.append("THIRD_PARTY_LICENSES.txt is missing")

    # 7. WINDOWS_STORE_PREP.md
    prep_file = PROJECT_ROOT / "WINDOWS_STORE_PREP.md"
    if not prep_file.exists():
        errors.append("WINDOWS_STORE_PREP.md is missing")

    # 8. Screenshots
    errors.extend(_audit_screenshots(PROJECT_ROOT))

    return errors


def main() -> int:
    print("Running NoteSpaceLLM Windows Store Readiness Audit...")
    errors = audit_store_readiness()
    if errors:
        print(f"STORE READINESS: FAILED ({len(errors)} errors found)")
        for err in errors:
            print(f"  - {err}")
        return 1

    print("STORE READINESS: OK (files and metadata only; this is not a WACK certification)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
