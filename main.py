#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
NoteSpaceLLM - Private NotebookLM Clone for Report Generation
=============================================================

A local-first document analysis and report generation tool.

Usage:
    python main.py              # Start GUI
    python main.py --cli        # CLI mode (future)
    python main.py --help       # Show help
"""

import sys
from pathlib import Path

# Add src to path
sys.path.insert(0, str(Path(__file__).parent / "src"))


def check_components():
    """Load every bundled component once and return what does not work.

    Meant for ``--check``: a standalone build can lack modules that are only
    loaded by name, or native parts that fail at first use, not at import.
    """
    import importlib

    problems = []
    for name in ("PySide6.QtWidgets", "docx", "openpyxl", "extract_msg", "pypdfium2",
                 "pypdf", "matplotlib.backends.backend_agg", "src.gui.main_window",
                 "src.gui.workflow_editor", "src.gui.workflow_runs", "src.gui.graphics_dialogs",
                 "src.rag.engine"):
        try:
            importlib.import_module(name)
        except Exception as exc:  # noqa: BLE001 - every reason counts as "does not work"
            problems.append(f"{name}: {type(exc).__name__}: {exc}")

    try:
        import chromadb
        from chromadb.config import Settings

        client = chromadb.EphemeralClient(Settings(anonymized_telemetry=False))
        collection = client.create_collection("check", embedding_function=None)
        collection.add(ids=["a"], embeddings=[[1.0, 0.0]], documents=["text"])
        if collection.query(query_embeddings=[[1.0, 0.0]], n_results=1)["ids"] != [["a"]]:
            problems.append("chromadb: stored entry was not found")
    except Exception as exc:  # noqa: BLE001
        problems.append(f"chromadb: {type(exc).__name__}: {exc}")

    if sys.platform == "win32":
        try:
            from keyring.backends.Windows import WinVaultKeyring

            WinVaultKeyring().get_password("NoteSpaceLLM-check", "check")
        except Exception as exc:  # noqa: BLE001
            problems.append(f"keyring: {type(exc).__name__}: {exc}")
    return problems


def check_dependencies():
    """Check if required dependencies are available."""
    missing = []

    try:
        from PySide6.QtWidgets import QApplication
    except ImportError:
        missing.append("PySide6 (pip install PySide6)")

    # Optional but recommended
    optional_missing = []

    try:
        from docx import Document
    except ImportError:
        optional_missing.append("python-docx (for DOCX export)")

    try:
        import pypdfium2
    except ImportError:
        optional_missing.append("pypdfium2 (for PDF reading)")

    try:
        import openpyxl
    except ImportError:
        optional_missing.append("openpyxl (for Excel support)")

    if missing:
        print("FEHLER: Fehlende Abhängigkeiten:")
        for dep in missing:
            print(f"  - {dep}")
        print("\nInstalliere mit: pip install -r requirements.txt")
        return False

    if optional_missing:
        print("HINWEIS: Optionale Abhängigkeiten nicht installiert:")
        for dep in optional_missing:
            print(f"  - {dep}")
        print()

    return True


def main():
    """Main entry point."""
    # Parse arguments
    if "--help" in sys.argv or "-h" in sys.argv:
        print(__doc__)
        print("\nOptionen:")
        print("  --help, -h     Diese Hilfe anzeigen")
        print("  --version      Version anzeigen")
        print("  --check        Abhängigkeiten prüfen")
        return

    if "--version" in sys.argv:
        from src import __version__
        print(f"NoteSpaceLLM v{__version__}")
        return

    if "--check" in sys.argv:
        # The windowed build has no console, so the exit code carries the result.
        available = check_dependencies()
        problems = check_components()
        for problem in problems:
            print(f"FEHLER: {problem}")
        print("OK" if available and not problems else "Nicht vollständig")
        sys.exit(0 if available and not problems else 1)

    # Check dependencies
    if not check_dependencies():
        sys.exit(1)

    # Start GUI
    from PySide6.QtWidgets import QApplication
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QIcon
    from src.gui.main_window import MainWindow

    # High DPI support
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )

    app = QApplication(sys.argv)
    app.setApplicationName("NoteSpaceLLM")
    app.setApplicationVersion("1.0.0")
    app.setOrganizationName("BACH")

    # Set style
    app.setStyle("Fusion")

    icon_path = Path(__file__).parent / "NoteSpaceLLM.ico"
    if icon_path.exists():
        app.setWindowIcon(QIcon(str(icon_path)))

    # Create and show main window
    window = MainWindow()
    if icon_path.exists():
        window.setWindowIcon(QIcon(str(icon_path)))
    window.show()

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
