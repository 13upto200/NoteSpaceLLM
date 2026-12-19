"""Guard the license notes against dependency drift."""

import json
import re
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10
    import tomli as tomllib

ROOT = Path(__file__).resolve().parent.parent


def _name(requirement):
    return re.split(r"[<>=!~\[; ]", requirement, maxsplit=1)[0].lower()


def _requirements_txt():
    lines = (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines()
    return {_name(line.strip()) for line in lines if line.strip() and not line.startswith("#")}


def test_requirements_and_pyproject_declare_the_same_packages():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert _requirements_txt() == {_name(d) for d in project["dependencies"]}


def test_license_notes_have_an_entry_for_every_runtime_dependency():
    text = (ROOT / "THIRD_PARTY_LICENSES.txt").read_text(encoding="utf-8")
    runtime = text.split("2. Selected Optional Integrations", 1)[0]
    entries = {m.lower() for m in re.findall(r"^1\.\d+ (\S+)", runtime, flags=re.MULTILINE)}
    assert _requirements_txt() <= entries


def test_web_companion_has_no_runtime_dependencies():
    package = json.loads((ROOT / "web_companion" / "package.json").read_text(encoding="utf-8"))
    assert not package.get("dependencies")
    assert not package.get("devDependencies")
