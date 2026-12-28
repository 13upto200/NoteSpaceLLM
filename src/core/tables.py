"""
Tables - Tabellen aus Text, CSV- und Excel-Dateien lesen
========================================================

Liefert Zahlen genau so, wie sie in der Quelle stehen. Lässt sich eine Angabe nicht
eindeutig lesen (z. B. „1.234“ ohne weiteren Hinweis), entscheidet nicht der Zufall:
Entweder gibt es einen Hinweis im Ergebnis oder eine Fehlermeldung.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import List, Optional, Sequence, Union

Cell = Union[int, float, date, datetime, str, None]

MAX_ROWS = 20_000
TABLE_FILE_SUFFIXES = frozenset({".csv", ".tsv", ".xlsx"})

_MISSING = frozenset({"", "-", "–", "—", "n/a", "na", "k. a.", "k.a.", "null", "nan"})
_NUMBER = re.compile(
    r"(?P<sign>[+\-−]?)(?P<digits>\d(?:[\d.,'’\u00a0\u202f ]*\d)?)\s*(?P<unit>%|€|\$|£|EUR|USD)?"
)
# Leerzeichen und Apostroph gelten nur als Tausendertrennung: 12 345,6 ja, 12 34 nein
_SPACED = re.compile(r"\d{1,3}(?P<mark>[ '’\u00a0\u202f])\d{3}(?:(?P=mark)\d{3})*(?:[.,]\d+)?")
_MONTH = re.compile(r"(?:0?[1-9]|1[0-2])[./](?:19|20)\d\d")
_DATE_FORMATS = ("%Y-%m-%d", "%d.%m.%Y", "%d.%m.%y", "%Y-%m")


class TableError(ValueError):
    """Eine Tabelle fehlt oder ist nicht eindeutig lesbar."""


class AmbiguousTextError(TableError):
    """Freier Text, dessen Kommas Trennzeichen oder Dezimalzeichen sein können."""


@dataclass
class Table:
    """Eine Tabelle mit Kopfzeile und typisierten Werten."""
    columns: List[str]
    rows: List[List[Cell]]
    source: str = ""
    notes: List[str] = field(default_factory=list)
    units: List[str] = field(default_factory=list)
    text_lines: List[str] = field(default_factory=list)  # Zeilen der Eingabe, aus denen sie stammt

    def column(self, index: int) -> List[Cell]:
        return [row[index] for row in self.rows]

    def kind(self, index: int) -> str:
        """number, date, text oder empty."""
        values = [v for v in self.column(index) if v is not None]
        if not values:
            return "empty"
        if all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in values):
            return "number"
        if all(isinstance(v, (date, datetime)) for v in values):
            return "date"
        return "text"

    def numeric_share(self, index: int) -> float:
        """Anteil der Zahlen in einer Textspalte (z. B. als Text gespeichert), sonst 0."""
        if self.kind(index) != "text":
            return 0.0
        values = [v for v in self.column(index) if v is not None]
        return sum(bool(_match_number(v)) if isinstance(v, str) else isinstance(v, (int, float))
                   for v in values) / len(values)

    def partly_numeric(self) -> List[str]:
        return [name for i, name in enumerate(self.columns) if self.numeric_share(i)]

    def find(self, name: str) -> int:
        """Spaltennummer zu einem Namen (ohne Groß-/Kleinschreibung)."""
        wanted = name.strip().casefold()
        for i, column in enumerate(self.columns):
            if column.strip().casefold() == wanted:
                return i
        raise TableError(
            f"Die Spalte „{name}“ gibt es nicht. Vorhanden: {', '.join(self.columns)}"
        )

    def to_csv(self) -> str:
        """Werte zur Kontrolle, mit Semikolon und Dezimalpunkt."""
        out = io.StringIO()
        writer = csv.writer(out, delimiter=";", lineterminator="\n")
        writer.writerow(self.columns)
        for row in self.rows:
            writer.writerow(["" if v is None else v for v in row])
        return out.getvalue()


# --- Zahlen -----------------------------------------------------------------

def _match_number(text: str) -> Optional[re.Match]:
    match = _NUMBER.fullmatch(text.strip())
    if match and re.search(r"[ '’\u00a0\u202f]", match["digits"]) and not (
        _SPACED.fullmatch(match["digits"])
    ):
        return None
    return match


def _decimal_hint(digits: str) -> Optional[str]:
    """'.' oder ',', wenn die Schreibweise eindeutig ist; '?' bei Mehrdeutigkeit."""
    dots, commas = digits.count("."), digits.count(",")
    if not dots and not commas:
        return None
    if dots and commas:
        return "." if digits.rfind(".") > digits.rfind(",") else ","
    mark, other = (".", ",") if dots else (",", ".")
    if digits.count(mark) > 1:
        return other  # 1.234.567 -> Tausenderpunkte
    head, tail = digits.split(mark)
    if len(tail) != 3 or head in ("", "0") or len(head) > 3:
        return mark
    return "?"


def _parse_number(match: re.Match, decimal: str) -> Optional[Union[int, float]]:
    digits = re.sub(r"['’\u00a0\u202f ]", "", match["digits"])
    group = "," if decimal == "." else "."
    whole, sep, fraction = digits.partition(decimal)
    if decimal in fraction or group in fraction:
        return None
    if group in whole and not re.fullmatch(rf"\d{{1,3}}(?:{re.escape(group)}\d{{3}})+", whole):
        return None
    text = whole.replace(group, "") + ("." + fraction if sep else "")
    value = float(text) if sep else int(text)
    return -value if match["sign"] in ("-", "−") else value


def _parse_date(text: str) -> Optional[date]:
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def _build(columns: Sequence[str], raw: List[List[str]], source: str, delimiter: str,
           decimal: str) -> Table:
    """Macht aus Textzellen eine typisierte Tabelle."""
    notes: List[str] = []
    names = _unique_names(columns)
    _check_header(names, raw, notes)
    if decimal not in (".", ","):
        decimal = _detect_decimal(raw, delimiter, notes)
    typed: List[List[Cell]] = [[None] * len(names) for _ in raw]
    units = [""] * len(names)
    for col, name in enumerate(names):
        cells = [row[col].strip() for row in raw]
        present = [(i, c) for i, c in enumerate(cells) if c.casefold() not in _MISSING]
        if not present:
            continue
        dates = [_parse_date(c) for _, c in present]
        if all(d is not None for d in dates):
            for (i, _), value in zip(present, dates):
                typed[i][col] = value
            continue
        matches = [_match_number(c) for _, c in present]
        numbers = [m and _parse_number(m, decimal) for m in matches]
        good = sum(n is not None for n in numbers)
        if good == len(present):
            found = {m["unit"] or "" for m in matches}
            if len(found) > 1:
                raise TableError(
                    f"Die Spalte „{name}“ mischt Einheiten: "
                    f"{', '.join(sorted(u or 'ohne Einheit' for u in found))}"
                )
            units[col] = found.pop()
            spaced = next((m["digits"] for m in matches if " " in m["digits"]), "")
            if spaced:
                notes.append(f"Leerzeichen in „{spaced}“ ist als Tausendertrennung gelesen.")
            for (i, _), value in zip(present, numbers):
                typed[i][col] = value
            continue
        # 2020, 2021, Prognose: Jahre in der ersten Spalte sind Beschriftungen.
        years = col == 0 and all(
            n is None or re.fullmatch(r"(19|20)\d\d", c.strip()) for (_, c), n in zip(present, numbers)
        )
        if good * 2 > len(present) and not years:
            line, bad = next(
                (i, c) for (i, c), n in zip(present, numbers) if n is None
            )
            raise TableError(
                f"Spalte „{name}“, Datenzeile {line + 1}: „{bad[:40]}“ ist keine lesbare Zahl."
            )
        if good and years:
            notes.append(f"Die Spalte „{name}“ ist als Beschriftung gelesen, nicht als Zahlen.")
        for i, value in present:
            typed[i][col] = value
    return Table(names, typed, source, notes, units)


def _check_header(header: Sequence[str], raw: Sequence[Sequence], notes: List[str]) -> None:
    """Ohne Kopfzeile ginge die erste Datenzeile als Überschrift verloren."""
    dated = [bool(_parse_date(h.strip()) or _MONTH.fullmatch(h.strip())) for h in header]
    numbers = [(i, m["digits"]) for i, m in enumerate(map(_match_number, header))
               if m and not dated[i]]
    values = {i for i, d in enumerate(dated) if d} | {i for i, _ in numbers}
    if not values or not any(
        isinstance(row[i], (int, float)) or (isinstance(row[i], str) and _match_number(row[i]))
        for row in raw for i in values
    ):
        return
    whole = [int(d) if d.isdigit() else None for _, d in numbers]
    known = None not in whole
    years = known and all(1900 <= n <= 2100 for n in whole)
    counted = known and len(whole) > 1 and all(b - a == 1 for a, b in zip(whole, whole[1:]))
    rising = known and len(whole) > 2 and all(a < b for a, b in zip(whole, whole[1:]))
    if len(values) == len(header) or not (years or counted or rising):
        raise TableError(
            f"Die erste Zeile ({' | '.join(header)[:60]}) enthält Zahlen statt Überschriften. "
            "Bitte eine Kopfzeile mit Spaltennamen ergänzen."
        )
    if numbers and not years:
        notes.append(f"Die erste Zeile ist als Überschrift gelesen: {' | '.join(header)[:80]}")


def _detect_decimal(raw: List[List[str]], delimiter: str, notes: List[str]) -> str:
    hints = set()
    example = ""
    for row in raw:
        for cell in row:
            text = cell.strip()
            if _parse_date(text):
                continue
            match = _match_number(text)
            hint = _decimal_hint(match["digits"]) if match else None
            if hint == "?":
                example = example or text
            elif hint:
                hints.add(hint)
    if len(hints) > 1:
        raise TableError(
            "Die Tabelle mischt Dezimalkomma und Dezimalpunkt. "
            "Bitte das Dezimalzeichen ausdrücklich wählen."
        )
    if hints:
        return hints.pop()
    if not example:
        return ","
    if delimiter not in (";", ","):
        raise TableError(
            f"„{example}“ kann eine Dezimalzahl oder eine Zahl mit Tausendertrennung sein. "
            "Bitte das Dezimalzeichen ausdrücklich wählen."
        )
    decimal = "," if delimiter == ";" else "."
    notes.append(
        f"„{example}“ ist mehrdeutig und wurde mit Dezimal"
        f"{'komma' if decimal == ',' else 'punkt'} gelesen, passend zum Trennzeichen „{delimiter}“."
    )
    return decimal


def _unique_names(columns: Sequence[str]) -> List[str]:
    names: List[str] = []
    for i, column in enumerate(columns):
        base = str(column).strip() or f"Spalte {i + 1}"
        name, n = base, 2
        while name in names:
            name, n = f"{base} ({n})", n + 1
        names.append(name)
    return names


# --- Text -------------------------------------------------------------------

def _markdown_blocks(lines: List[str]) -> Optional[List[List[str]]]:
    def cells(line: str) -> List[str]:
        parts = re.split(r"(?<!\\)\|", line.strip().strip("|"))
        return [p.strip().replace("\\|", "|") for p in parts]

    for i in range(len(lines) - 1):
        if "|" not in lines[i]:
            continue
        rule = cells(lines[i + 1])
        if "|" in lines[i + 1] and all(re.fullmatch(r":?-{1,}:?", c) for c in rule):
            block = [cells(lines[i])]
            for line in lines[i + 2:]:
                if "|" not in line:
                    break
                block.append(cells(line))
            return block
    return None


def _longest_block(lines: List[str], delimiter: str) -> List[List[str]]:
    best: List[List[str]] = []
    current: List[List[str]] = []
    for line in [*lines, ""]:
        fields = next(csv.reader([line], delimiter=delimiter), []) if line.strip() else []
        if len(fields) >= 2 and (not current or len(fields) == len(current[0])):
            current.append(fields)
            continue
        if len(current) > len(best):
            best = current
        current = [fields] if len(fields) >= 2 else []
    return best


def _looks_like_data(block: List[List[str]]) -> bool:
    return len(block) >= 2 and all(
        any(_match_number(c) for c in row) for row in block[1:]
    )


def _check_commas(block: List[List[str]], text: str, notes: List[str]) -> None:
    """„Januar 12,5“ kann zwei Spalten oder eine Dezimalzahl sein; dann wird nicht geraten."""
    unclear = []  # (Zeile, Beschriftung ohne die Zahl am Ende, diese Zahl)
    in_header, spaced = False, True
    split = ""
    for number, row in enumerate(block):
        for left, right in zip(row, row[1:]):
            ending = re.search(r"(\s?)(\d+)\s*$", left)
            if not (ending and re.match(r"\s*\d", right)):
                continue
            split = split or " | ".join(c.strip() for c in row)
            if _match_number(left) or _parse_date(left.strip()) or f'"{left}",' in text:
                continue
            in_header = in_header or number == 0
            spaced = spaced and right[0].isspace()
            unclear.append((row, left[:ending.start()], ending[1], int(ending[2])))
    # Eine Kopfzeile wie „Woche,Umsatz“ legt das Komma als Trennzeichen fest. Trotzdem muss die
    # Zahl davor erkennbar zur Beschriftung gehören: Q1, KW 1 und KW 2, Jan 2024.
    declared = not in_header and (spaced or all(c and c == c.strip() for c in block[0]))
    labels = declared and (
        all(not space for _, _, space, _ in unclear)
        or all(1900 <= value <= 2100 for _, _, _, value in unclear)
        or (len(unclear) > 1 and len({name for _, name, _, _ in unclear}) == 1)
    )
    if unclear and not labels:
        raise AmbiguousTextError(
            f"In „{','.join(unclear[0][0])[:60]}“ kann das Komma zwei Spalten trennen oder zu "
            "einer Zahl gehören. Bitte die Spalten mit Semikolon oder Tabulator trennen und "
            "eine Kopfzeile angeben, zum Beispiel „Monat;Umsatz“."
        )
    if split:
        notes.append(f"Das Komma ist als Spaltentrenner gelesen: {split[:80]}")


def find_table(text: str, source: str = "Eingabe", decimal: str = "auto") -> Optional[Table]:
    """Sucht eine Tabelle in freiem Text; None, wenn keine zu erkennen ist."""
    lines = text.splitlines()
    block, delimiter = _markdown_blocks(lines), "|"
    if block is not None:
        width = len(block[0])
        for i, row in enumerate(block[1:], start=1):
            if len(row) != width:
                raise TableError(
                    f"Datenzeile {i} hat {len(row)} statt {width} Spalten."
                )
    else:
        for delimiter in ("\t", ";", ","):
            candidate = _longest_block(lines, delimiter)
            if _looks_like_data(candidate):
                block = candidate
                break
    if block is None or len(block) < 2:
        return None
    if len(block) - 1 > MAX_ROWS:
        raise TableError(f"Die Tabelle hat mehr als {MAX_ROWS} Zeilen.")
    notes: List[str] = []
    try:
        if delimiter == ",":
            _check_commas(block, text, notes)
        table = _build(block[0], block[1:], source, delimiter, decimal)
    except TableError:
        # Ein Satz mit Kommas ist keine misslungene Tabelle
        if delimiter == "," and any(len(c.split()) > 4 for row in block for c in row):
            return None
        raise
    table.notes = notes + table.notes
    table.text_lines = [line for line in lines if delimiter in line]
    return table


# --- Dateien ----------------------------------------------------------------

def _read_delimited(path: Path, decimal: str) -> Table:
    from .text_extractor import decode_text_bytes

    text = decode_text_bytes(path.read_bytes())
    best: Optional[tuple] = None
    for delimiter in ("\t", ";", ","):
        rows = [r for r in csv.reader(io.StringIO(text), delimiter=delimiter)
                if any(c.strip() for c in r)]
        if len(rows) < 2 or len(rows[0]) < 2:
            continue
        bad = next((i for i, r in enumerate(rows) if len(r) != len(rows[0])), None)
        if bad is None:
            best = (rows, delimiter)
            break
        if best is None:
            best = (rows, delimiter, bad)
    if best is None:
        raise TableError(f"{path.name} enthält keine Tabelle mit mindestens zwei Spalten.")
    if len(best) == 3:
        rows, _, bad = best
        raise TableError(
            f"{path.name}, Tabellenzeile {bad + 1}: {len(rows[bad])} statt {len(rows[0])} Spalten."
        )
    rows, delimiter = best
    if len(rows) - 1 > MAX_ROWS:
        raise TableError(f"{path.name} hat mehr als {MAX_ROWS} Zeilen.")
    return _build(rows[0], rows[1:], path.name, delimiter, decimal)


def _read_xlsx(path: Path, sheet: str) -> Table:
    try:
        from openpyxl import load_workbook
    except ImportError:
        raise TableError("Zum Lesen von Excel-Dateien fehlt das Paket openpyxl.") from None

    raw = path.read_bytes()  # über den Speicher, damit die Datei nicht offen bleibt
    try:
        values = load_workbook(io.BytesIO(raw), data_only=True)
        formulas = load_workbook(io.BytesIO(raw), data_only=False)
    except Exception as exc:  # noqa: BLE001 - openpyxl wirft je nach Schaden anderes
        raise TableError(
            f"{path.name} lässt sich nicht als Excel-Datei lesen ({type(exc).__name__})."
        ) from None
    names = [ws.title for ws in values.worksheets]
    if sheet:
        if sheet not in names:
            raise TableError(f"Das Blatt „{sheet}“ gibt es nicht. Vorhanden: {', '.join(names)}")
        candidates = [sheet]
    else:
        candidates = names
    for title in candidates:
        table = _sheet_table(values[title], formulas[title], path.name)
        if table is not None:
            if not sheet and len(names) > 1:
                table.notes.append(f"Gelesen wurde das Blatt „{title}“ von {len(names)} Blättern.")
            return table
    raise TableError(f"{path.name} enthält keine Tabelle mit mindestens zwei Spalten.")


def _sheet_table(ws, ws_formulas, filename: str) -> Optional[Table]:
    if ws.max_row > MAX_ROWS + 1000:
        raise TableError(f"{filename} hat mehr als {MAX_ROWS} Zeilen.")
    grid = [list(row) for row in ws.iter_rows(values_only=True)]

    def filled(row) -> List[int]:
        return [i for i, v in enumerate(row) if v is not None and str(v).strip()]

    start = next((i for i, row in enumerate(grid) if len(filled(row)) >= 2), None)
    if start is None:
        return None
    used = filled(grid[start])
    left, right = used[0], used[-1]
    rows: List[List[Cell]] = []
    end = start + 1
    while end < len(grid) and filled(grid[end][left:right + 1]):
        cells: List[Cell] = []
        for col in range(left, right + 1):
            value = grid[end][col]
            if value is None:
                formula = ws_formulas.cell(row=end + 1, column=col + 1).value
                if isinstance(formula, str) and formula.startswith("="):
                    raise TableError(
                        f"{filename}, Zelle {ws.cell(row=end + 1, column=col + 1).coordinate}: "
                        "Die Formel hat keinen gespeicherten Wert. Bitte die Datei einmal in "
                        "Excel oder LibreOffice öffnen und speichern."
                    )
            if isinstance(value, str):
                value = None if value.strip().casefold() in _MISSING else value.strip()
            elif isinstance(value, datetime) and value.time() == datetime.min.time():
                value = value.date()
            elif value is not None and (
                isinstance(value, bool) or not isinstance(value, (int, float, date, datetime))
            ):
                value = str(value)
            cells.append(value)
        rows.append(cells)
        end += 1
    if not rows:
        return None
    header = ["" if v is None else str(v) for v in grid[start][left:right + 1]]
    notes: List[str] = []
    _check_header(header, rows, notes)
    table = Table(_unique_names(header), rows, f"{filename} ({ws.title})", notes,
                  units=[""] * (right - left + 1))
    if any(filled(row) for row in grid[end:]):
        table.notes.append(
            f"Nach der Leerzeile {end + 1} stehen weitere Daten; sie gehören nicht zum Diagramm."
        )
    return table


def read_table_file(path: Path, sheet: str = "", decimal: str = "auto") -> Table:
    """Liest die Tabelle einer CSV-, TSV- oder XLSX-Datei."""
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix not in TABLE_FILE_SUFFIXES:
        raise TableError(
            f"{path.name}: Diagramme brauchen eine CSV-, TSV- oder XLSX-Datei."
        )
    if not path.is_file():
        raise TableError(f"Die Datei {path.name} wurde nicht gefunden.")
    try:
        return _read_xlsx(path, sheet) if suffix == ".xlsx" else _read_delimited(path, decimal)
    except OSError as exc:
        raise TableError(f"{path.name} ist nicht lesbar ({type(exc).__name__}).") from None
    except csv.Error as exc:
        raise TableError(f"{path.name} ist keine gültige CSV-Datei ({exc}).") from None
