#!/usr/bin/env python3
"""Write the licence texts of every package in the build environment into one file.

The standalone EXE ships the dependencies of our dependencies as well, and most
licences require their text to travel with the program.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Iterable
from importlib import metadata
from pathlib import Path

_LICENSE_FILE = re.compile(r"^(licen[cs]e|copying|notice|copyright)", re.IGNORECASE)


def _is_license(entry: metadata.PackagePath) -> bool:
    if entry.suffix in {".py", ".pyc"}:
        return False
    in_license_folder = ".dist-info" in entry.parts[0] and "licenses" in entry.parts[1:-1]
    return in_license_folder or bool(_LICENSE_FILE.match(entry.name))


def _license_name(distribution: metadata.Distribution) -> str:
    info = distribution.metadata
    name = info.get("License-Expression") or (info.get("License") or "").strip().split("\n")[0]
    classifiers = [c.split(" :: ")[-1] for c in info.get_all("Classifier") or [] if c.startswith("License ::")]
    return name or ", ".join(classifiers) or "not declared"


def collect(distributions: Iterable[metadata.Distribution]) -> tuple[str, int, list[str]]:
    """Return the combined text, the number of packages and those without a licence file."""
    sections, without_text = [], []
    by_name = {d.metadata["Name"].lower(): d for d in distributions}
    for _, distribution in sorted(by_name.items()):
        info = distribution.metadata
        texts = []
        for entry in distribution.files or []:
            path = Path(distribution.locate_file(entry))
            if _is_license(entry) and path.is_file():
                texts.append(path.read_text(encoding="utf-8", errors="replace").strip())
        title = f"{info['Name']} {info['Version']}"
        if not texts:
            without_text.append(title)
            homepage = info.get("Home-page") or next(iter(info.get_all("Project-URL") or []), "")
            texts = [f"The package contains no licence file. {homepage}".strip()]
        sections.append("\n\n".join(["=" * 78, f"{title}\nLicence: {_license_name(distribution)}",
                                     *dict.fromkeys(texts)]))
    return "\n\n".join(sections) + "\n", len(sections), without_text


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: collect_licenses.py <output file>")
        return 2
    text, count, without_text = collect(metadata.distributions())
    target = Path(sys.argv[1])
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    print(f"{target}: {count} packages, {len(without_text)} without a licence file: "
          f"{', '.join(without_text) or '-'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
