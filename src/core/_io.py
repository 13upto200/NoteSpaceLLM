#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Shared low-level IO helpers for the core package."""

from __future__ import annotations

import os
from pathlib import Path


def atomic_write_text(path: Path, text: str, encoding: str = "utf-8") -> None:
    """Schreibt Text atomar (tmp-Datei + os.replace).

    Bricht das Schreiben ab (Absturz, gesperrte Datei), bleibt der vorherige Stand
    der Zieldatei vollständig erhalten.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding=encoding)
    os.replace(tmp, path)
