#!/usr/bin/env python3
"""Pack dist/NoteSpaceLLM/, manifest and tiles into an unsigned MSIX for the Microsoft Store.

The Store signs the package itself. Run "build_exe.bat --folder" first;
makeappx.exe comes with the Windows SDK and can also be given with --makeappx.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts.check_store_readiness import MANIFEST, audit_store_readiness  # noqa: E402


def find_makeappx() -> Path | None:
    found = shutil.which("makeappx")
    if found:
        return Path(found)
    kits = Path(r"C:\Program Files (x86)\Windows Kits\10\bin")
    candidates = sorted(kits.glob("10.*/x64/makeappx.exe"))
    return candidates[-1] if candidates else None


def stage_package(app_dir: Path, target: Path, root: Path = PROJECT_ROOT) -> None:
    """Create the package folder: the built program, manifest, tiles and licences."""
    if target.exists():
        shutil.rmtree(target)
    # python-docx ships this unpacked template without using it. It contains a file named
    # [Content_Types].xml, a name that is reserved inside an MSIX.
    shutil.copytree(app_dir, target, ignore=shutil.ignore_patterns("default-docx-template"))
    shutil.copytree((root / MANIFEST).parent, target, dirs_exist_ok=True)
    for name in ("LICENSE", "NOTICE", "THIRD_PARTY_LICENSES.txt"):
        shutil.copy2(root / name, target / name)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--makeappx", type=Path, help="path to makeappx.exe")
    args = parser.parse_args(argv)

    errors = audit_store_readiness()
    if errors:
        print("Store files are not ready:", *errors, sep="\n  - ")
        return 1
    package = json.loads((PROJECT_ROOT / "store_package.json").read_text(encoding="utf-8"))
    settings = json.loads(
        (PROJECT_ROOT / "releases" / "windowsstore" / "store_settings.json").read_text(encoding="utf-8"))
    app_dir = PROJECT_ROOT / "dist" / "NoteSpaceLLM"
    if not (app_dir / package["executable"]).is_file():
        print(f"{app_dir} has no {package['executable']}. Run \"build_exe.bat --folder\" first.")
        return 1
    makeappx = args.makeappx or find_makeappx()
    if makeappx is None or not makeappx.is_file():
        print("makeappx.exe was not found. Install the Windows SDK or use --makeappx.")
        return 1

    staging = PROJECT_ROOT / "build" / "msix"
    output = PROJECT_ROOT / "dist" / settings["msix_package_name"]
    stage_package(app_dir, staging)
    result = subprocess.run([str(makeappx), "pack", "/o", "/d", str(staging), "/p", str(output)], check=False)
    if result.returncode:
        return result.returncode
    print(f"OK: {output} (unsigned; the Store signs it)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
