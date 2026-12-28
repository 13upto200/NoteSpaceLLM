"""
Charts - Diagramme und Funktionsgraphen mit nachprüfbaren Werten
================================================================

Jedes Diagramm entsteht aus einer gelesenen Tabelle oder einer Formel, nie aus Zahlen,
die ein Sprachmodell nennt. Neben dem Bild (PNG, über Matplotlib) liegt immer eine
Excel-Datei mit denselben Werten und einem bearbeitbaren Diagramm für Excel oder
LibreOffice. Fehlt Matplotlib, entsteht nur die Excel-Datei.
"""

from __future__ import annotations

import ast
import importlib
import logging
import math
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from ..core.tables import Table, TableError

logger = logging.getLogger(__name__)

CHART_KINDS: Dict[str, str] = {
    "auto": "Automatisch",
    "bar": "Balken",
    "line": "Linie",
    "scatter": "Punkte",
    "function": "Funktionsgraph",
}

MAX_SERIES = 8
MAX_SCATTER_SERIES = 3
MAX_BARS = 60
FUNCTION_POINTS = 1001

# Feste Reihenfolge; benachbarte Farben sind auch bei Farbfehlsichtigkeit unterscheidbar
SERIES_COLORS = ("#257de0", "#f47230", "#00b894", "#f2a600",
                 "#ee7fac", "#008a17", "#6a4ce2", "#ec4647")
_TEXT, _MUTED, _GRID = "#191919", "#666666", "#e4e4e4"

TOOL_PNG = "Python (Matplotlib)"
TOOL_XLSX = "Excel-/LibreOffice-Datei (openpyxl)"


class ChartError(ValueError):
    """Aus den Angaben lässt sich kein sinnvolles Diagramm zeichnen."""


@dataclass
class ChartSpec:
    """Was gezeichnet werden soll. Leere Felder werden aus der Tabelle bestimmt."""
    kind: str = "auto"
    title: str = ""
    x: str = ""
    y: List[str] = field(default_factory=list)
    expression: str = ""
    x_min: float = -10.0
    x_max: float = 10.0


@dataclass
class ChartFile:
    """Eine erzeugte Datei und das Werkzeug, mit dem sie entstand."""
    path: Path
    kind: str  # image | data
    tool: str


@dataclass
class ChartResult:
    files: List[ChartFile]
    description: str
    notes: List[str] = field(default_factory=list)


@dataclass
class _Plot:
    """Vollständig bestimmte Zeichnung."""
    kind: str
    title: str
    x_label: str
    x_kind: str
    x: list
    names: List[str]
    units: List[str]
    series: List[list]
    source: str
    y_limits: Optional[Tuple[float, float]] = None
    drawn: Optional[List[list]] = None  # Kurven mit Lücken an Polstellen


# --- Formeln ----------------------------------------------------------------

_FUNCTIONS: Dict[str, Callable[[float], float]] = {
    "sin": math.sin, "cos": math.cos, "tan": math.tan,
    "asin": math.asin, "acos": math.acos, "atan": math.atan,
    "arcsin": math.asin, "arccos": math.acos, "arctan": math.atan,
    "sinh": math.sinh, "cosh": math.cosh, "tanh": math.tanh,
    "exp": math.exp, "ln": math.log, "log": math.log10, "lg": math.log10,
    "log10": math.log10, "log2": math.log2, "sqrt": math.sqrt, "abs": abs,
}
_CONSTANTS = {"pi": math.pi, "e": math.e}
_TOKEN = re.compile(
    r"\s*(?:(?P<num>(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)|(?P<name>[A-Za-z_]\w*)"
    r"|(?P<op>\*\*|[-+*/()]))"
)
_FUNCTION_PREFIX = re.compile(r"^\s*(?:y|[a-zA-Z]\w{0,9}\s*\(\s*x\s*\))\s*=\s*")


NOT_DRAWN = "Nicht gezeichnet, weil dort auch Text statt Zahlen steht: "


class AmbiguousNumberError(ChartError):
    """Eine Zahl in einer Formel lässt sich auf zwei Arten lesen."""


def _tokens(expression: str) -> List[Tuple[str, str]]:
    text = expression.replace("−", "-").replace("·", "*").replace("×", "*").replace("÷", "/")
    text = text.replace("²", "^2").replace("³", "^3").replace("π", " pi ").replace("^", "**")
    for number in re.findall(r"\d[\d.,]*", text):
        marks = re.findall(r"[.,]", number)
        if len(marks) > 1 or re.fullmatch(r"[1-9]\d{0,2}[.,]000", number):
            raise AmbiguousNumberError(
                f"Die Zahl „{number}“ ist mehrdeutig. "
                "Bitte ohne Tausendertrennung schreiben, zum Beispiel 1000,5.")
    text = re.sub(r"(?<=\d),(?=\d)", ".", text)
    tokens: List[Tuple[str, str]] = []
    pos = 0
    text = text.rstrip()
    while pos < len(text):
        match = _TOKEN.match(text, pos)
        if match is None:
            raise ChartError(
                f"Die Formel enthält ein unbekanntes Zeichen: „{text[pos:].strip()[:1]}“")
        tokens.append((match.lastgroup, match[match.lastgroup]))
        pos = match.end()
    return tokens


def compile_function(expression: str) -> Callable[[float], float]:
    """Übersetzt eine Formel in x; erlaubt sind nur Rechenzeichen und bekannte Funktionen."""
    source = _FUNCTION_PREFIX.sub("", expression, count=1)
    if not source.strip():
        raise ChartError("Die Formel ist leer.")
    if len(source) > 300:
        raise ChartError("Die Formel ist zu lang.")
    parts: List[str] = []
    previous: Optional[Tuple[str, str]] = None
    for kind, value in _tokens(source):
        if previous is not None:
            is_call = previous[0] == "name" and previous[1] in _FUNCTIONS and value == "("
            ends_value = previous[0] in ("num", "name") or previous[1] == ")"
            starts_value = kind in ("num", "name") or value == "("
            if ends_value and starts_value and not is_call:
                parts.append("*")
        # Als Fließkommazahl, damit 9**9**9 überläuft statt endlos zu rechnen
        parts.append(repr(float(value)) if kind == "num" else value)
        previous = (kind, value)
    try:
        tree = ast.parse(" ".join(parts), mode="eval").body
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        raise ChartError(f"Die Formel „{expression.strip()[:80]}“ ist nicht lesbar.") from None

    def build(node: ast.AST) -> Callable[[float], float]:
        if isinstance(node, ast.Constant) and isinstance(node.value, float):
            constant = node.value
            return lambda x: constant
        if isinstance(node, ast.Name):
            if node.id == "x":
                return lambda x: x
            if node.id in _CONSTANTS:
                named = _CONSTANTS[node.id]
                return lambda x: named
            raise ChartError(
                f"„{node.id}“ ist unbekannt. Erlaubt sind x, pi, e und "
                f"{', '.join(sorted(_FUNCTIONS))}."
            )
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            inner = build(node.operand)
            return inner if isinstance(node.op, ast.UAdd) else lambda x: -inner(x)
        if isinstance(node, ast.BinOp):
            left, right = build(node.left), build(node.right)
            if isinstance(node.op, ast.Add):
                return lambda x: left(x) + right(x)
            if isinstance(node.op, ast.Sub):
                return lambda x: left(x) - right(x)
            if isinstance(node.op, ast.Mult):
                return lambda x: left(x) * right(x)
            if isinstance(node.op, ast.Div):
                return lambda x: left(x) / right(x)
            if isinstance(node.op, ast.Pow):
                return lambda x: math.pow(left(x), right(x))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and (
            node.func.id in _FUNCTIONS and len(node.args) == 1 and not node.keywords
        ):
            function, argument = _FUNCTIONS[node.func.id], build(node.args[0])
            return lambda x: function(argument(x))
        raise ChartError(f"Die Formel „{expression.strip()[:80]}“ ist nicht lesbar.")

    try:
        compiled = build(tree)
    except RecursionError:
        raise ChartError("Die Formel ist zu tief verschachtelt.") from None

    def evaluate(x: float) -> float:
        try:
            value = compiled(x)
        except (ArithmeticError, ValueError):
            return math.nan  # außerhalb des Definitionsbereichs
        return value if math.isfinite(value) else math.nan

    return evaluate


def looks_like_function(text: str) -> bool:
    """True, wenn der ganze Text eine oder mehrere Formeln in x ist.

    Eine Formel mit mehrdeutiger Zahl löst ``AmbiguousNumberError`` aus, damit niemand sie
    stillschweigend anders liest.
    """
    parts = [p for p in re.split(r"[;\n]", text) if p.strip()]
    if not parts or len(parts) > MAX_SERIES:
        return False
    for part in parts:
        try:
            function_part = _FUNCTION_PREFIX.sub("", part, count=1)
            compile_function(part)
            if ("name", "x") not in _tokens(function_part) and function_part == part:
                return False
        except AmbiguousNumberError:
            if looks_like_function(re.sub(r"\d[\d.,]*", "1", text)):
                raise
            return False
        except ChartError:
            return False
    return True


def _function_plot(spec: ChartSpec, notes: List[str]) -> _Plot:
    expressions = [p.strip() for p in re.split(r"[;\n]", spec.expression) if p.strip()]
    if not expressions:
        raise ChartError("Es fehlt eine Formel, zum Beispiel y = x^2 - 3.")
    if len(expressions) > MAX_SERIES:
        raise ChartError(f"Höchstens {MAX_SERIES} Funktionen passen in ein Diagramm.")
    if not (math.isfinite(spec.x_min) and math.isfinite(spec.x_max) and spec.x_min < spec.x_max):
        raise ChartError("Der x-Bereich ist ungültig: Der Anfang muss kleiner als das Ende sein.")
    span = spec.x_max - spec.x_min
    # 12 geltende Stellen, damit 0 auch als 0 getroffen wird
    xs = [float(f"{spec.x_min + span * i / (FUNCTION_POINTS - 1):.12g}")
          for i in range(FUNCTION_POINTS)]
    xs = [0.0 if abs(x) < span * 1e-12 else x for x in xs]
    series: List[list] = []
    for expression in expressions:
        function = compile_function(expression)
        values = [function(x) for x in xs]
        gaps = sum(math.isnan(v) for v in values)
        if gaps == len(values):
            raise ChartError(
                f"„{expression}“ hat im Bereich {_number(spec.x_min)} bis {_number(spec.x_max)} "
                "keine Werte."
            )
        if gaps:
            notes.append(
                f"„{expression}“ ist nicht im ganzen Bereich definiert; dort ist eine Lücke.")
        unclear = re.search(r"(?<![\d.,])[1-9]\d{0,2}[.,]\d{3}(?![\d.,])", expression)
        if unclear:
            notes.append(f"„{unclear[0]}“ in der Formel ist als Dezimalzahl gelesen.")
        if re.search(r"\blog\s*\(", expression):
            notes.append("log ist der Zehnerlogarithmus; der natürliche heißt ln.")
        series.append([None if math.isnan(v) else v for v in values])
    _check_magnitude(series)
    limits, drawn = _clip_poles(series, notes)
    names = [e if "=" in e else f"y = {e}" for e in expressions]
    return _Plot("function", spec.title or "; ".join(names), "x", "number", xs, names,
                 [""] * len(names), series, "Formel", limits, drawn)


def _check_magnitude(series: List[list]) -> None:
    if any(v is not None and abs(v) > 1e100 for s in series for v in s):
        raise ChartError("Die Werte sind zu groß zum Zeichnen. Bitte den Bereich verkleinern.")


def _clip_poles(series: List[list], notes: List[str]):
    """Begrenzt die y-Achse bei Polstellen und trennt dort die Kurve."""
    values = sorted(v for s in series for v in s if v is not None)
    low, high = values[len(values) // 20], values[-1 - len(values) // 20]
    height = (high - low) or max(abs(high), 1.0)
    if values[-1] - values[0] <= 20 * height:
        return None, series
    limits = _round_limits(low - 0.5 * height, high + 0.5 * height)
    drawn = []
    for s in series:
        broken: list = list(s)
        for i in range(1, len(s)):
            a, b = s[i - 1], s[i]
            if a is not None and b is not None and abs(b - a) > 2 * height and a * b < 0:
                broken[i] = None
        drawn.append(broken)
    notes.append(
        f"Die y-Achse zeigt nur {_number(limits[0], 3)} bis {_number(limits[1], 3)}, "
        "weil die Funktion darüber hinaus stark wächst. Die Wertedatei enthält alle Werte."
    )
    return limits, drawn


# --- Tabellen ---------------------------------------------------------------

def _table_plot(table: Table, spec: ChartSpec, notes: List[str]) -> _Plot:
    kinds = [table.kind(i) for i in range(len(table.columns))]
    numeric = [i for i, k in enumerate(kinds) if k == "number"]
    if not numeric:
        raise ChartError(
            f"In „{table.source}“ ist keine Zahlenspalte zu erkennen "
            f"(Spalten: {', '.join(table.columns)})."
        )
    wanted = [table.find(name) for name in spec.y]
    if spec.x:
        x_col = table.find(spec.x)
    else:
        free = [i for i, k in enumerate(kinds) if k in ("text", "date") and i not in wanted]
        # Beschriftungen vor Zahlenspalten mit Textresten. Vorn steht meist die Beschriftung,
        # auch wenn sie Zahlen enthält: 2020, 2021, Prognose.
        free.sort(key=lambda i: table.numeric_share(i) > (0 if i else 0.99))
        left = [i for i in numeric if i not in wanted]
        if free:
            x_col = free[0]
        elif left and (wanted or len(numeric) > 1):
            x_col = left[0]
        else:
            raise ChartError("Es fehlt eine Spalte für die waagerechte Achse.")
    y_cols = wanted or [i for i in numeric if i != x_col]
    if x_col in y_cols:
        raise ChartError(f"Die Spalte „{table.columns[x_col]}“ kann nicht beide Achsen belegen.")
    if not y_cols:
        raise ChartError("Es fehlt eine Zahlenspalte für die senkrechte Achse.")
    for i in y_cols:
        if kinds[i] != "number":
            raise ChartError(f"Die Spalte „{table.columns[i]}“ enthält nicht nur Zahlen.")

    if not wanted:
        partly = [name for name in table.partly_numeric() if name != table.columns[x_col]]
        if partly:
            notes.append(NOT_DRAWN + ", ".join(partly))

    x_kind = kinds[x_col]
    kind = spec.kind if spec.kind in ("bar", "line", "scatter") else ""
    if not kind:
        xs = [v for v in table.column(x_col) if v is not None]
        rising = x_kind in ("number", "date") and len(xs) > 2 and _is_rising(xs)
        kind = "line" if rising else "bar"
    if kind == "scatter" and x_kind != "number":
        raise ChartError("Ein Punktdiagramm braucht Zahlen auf der waagerechten Achse.")

    limit = MAX_SCATTER_SERIES if kind == "scatter" else MAX_SERIES
    if len(y_cols) > limit:
        if spec.y:
            raise ChartError(f"Diese Diagrammart zeigt höchstens {limit} Datenreihen.")
        notes.append("Nicht gezeigt (zu viele Datenreihen): "
                     + ", ".join(table.columns[i] for i in y_cols[limit:]))
        y_cols = y_cols[:limit]

    rows = [r for r in table.rows if r[x_col] is not None]
    if len(rows) < len(table.rows):
        notes.append(f"{len(table.rows) - len(rows)} Zeilen ohne Wert in "
                     f"„{table.columns[x_col]}“ sind nicht enthalten.")
    if not rows:
        raise ChartError(f"Die Spalte „{table.columns[x_col]}“ ist leer.")
    if kind == "bar" and len(rows) > MAX_BARS:
        raise ChartError(
            f"{len(rows)} Balken sind nicht lesbar (höchstens {MAX_BARS}). "
            "Bitte ein Liniendiagramm wählen oder die Tabelle zusammenfassen."
        )
    if kind == "line" and x_kind in ("number", "date"):
        ordered = sorted(rows, key=lambda r: _sort_key(r[x_col]))
        if ordered != rows:
            notes.append(f"Die Zeilen sind nach „{table.columns[x_col]}“ sortiert.")
            rows = ordered
        if len({_sort_key(r[x_col]) for r in rows}) < len(rows):
            notes.append(f"„{table.columns[x_col]}“ enthält Werte mehrfach.")
    missing = sum(r[i] is None for r in rows for i in y_cols)
    if missing:
        notes.append(f"{missing} fehlende Werte bleiben als Lücke sichtbar.")
    _check_magnitude([[r[i] for r in rows] for i in y_cols])
    names = [table.columns[i] for i in y_cols]
    x_label = table.columns[x_col]
    units = table.units or [""] * len(table.columns)
    return _Plot(kind, spec.title or f"{', '.join(names)} nach {x_label}", x_label, x_kind,
                 [r[x_col] for r in rows], names, [units[i] for i in y_cols],
                 [[r[i] for r in rows] for i in y_cols], table.source)


def _sort_key(value):
    return datetime(value.year, value.month, value.day) if type(value) is date else value


def _is_rising(values: Sequence) -> bool:
    keys = [_sort_key(v) for v in values]
    return all(a < b for a, b in zip(keys, keys[1:]))


# --- Zeichnen ---------------------------------------------------------------

def _number(value: float, digits: int = 6) -> str:
    """Zahl in deutscher Schreibweise, auf ``digits`` geltende Stellen gerundet."""
    if value == 0:
        return "0"
    if isinstance(value, int) or (float(value).is_integer() and abs(value) < 1e15):
        text = f"{int(value):,}"
    elif 1e-4 <= abs(value) < 1e15:
        places = max(0, digits - 1 - math.floor(math.log10(abs(value))))
        text = f"{value:,.{places}f}"
        if places:
            text = text.rstrip("0").rstrip(".")
    else:
        text = f"{value:.{digits}g}"
    return text.translate(str.maketrans(",.", ".,"))


def _label(value) -> str:
    if isinstance(value, datetime):
        return value.strftime("%d.%m.%Y %H:%M")
    if isinstance(value, date):
        return value.strftime("%d.%m.%Y")
    if isinstance(value, int):
        return str(value)  # Jahreszahlen ohne Tausenderpunkt
    return _number(value) if isinstance(value, float) else str(value)


def _needs_facets(plot: _Plot) -> bool:
    """Getrennte Felder statt einer gemeinsamen Achse, wenn die Skalen nicht zusammenpassen."""
    if len(plot.series) < 2 or plot.kind == "function":
        return False
    if len(set(plot.units)) > 1:
        return True
    peaks = [max((abs(v) for v in s if v is not None), default=0) for s in plot.series]
    peaks = [p for p in peaks if p > 0]
    return len(peaks) > 1 and max(peaks) / min(peaks) >= 50


def _draw_png(plot: _Plot, path: Path, notes: List[str]) -> None:
    from matplotlib import rc_context
    from matplotlib.figure import Figure
    from matplotlib.ticker import FuncFormatter

    facets = _needs_facets(plot)
    if facets:
        notes.append("Die Datenreihen haben verschiedene Einheiten oder Größenordnungen und "
                     "stehen deshalb in getrennten Feldern.")
    panels = [[i] for i in range(len(plot.series))] if facets else [list(range(len(plot.series)))]
    labels = [_label(v) for v in plot.x]
    horizontal = plot.kind == "bar" and (
        len(labels) > 12 or max(map(len, labels)) > 12
    )
    bars = len(labels) * (1 if facets else len(plot.series))
    height = max(4.5, 1.2 + 0.24 * bars) if horizontal else 4.5
    height = height if not facets else (height if horizontal else 2.6) * len(panels) + 0.8
    height = min(height, 60)
    german = FuncFormatter(lambda v, _pos: _number(v))

    # Der Titel kommt aus Dokumenten oder vom Sprachmodell: $…$ nicht als Formelsatz deuten
    with rc_context({"text.parse_math": False, "font.size": 10, "axes.unicode_minus": True}):
        figure = Figure(figsize=(9, height), dpi=150, layout="constrained", facecolor="white")
        axes = figure.subplots(len(panels), 1, squeeze=False)[:, 0]
        figure.suptitle(plot.title[:140], x=0.01, ha="left", fontsize=13, color=_TEXT, wrap=True)
        for ax, members in zip(axes, panels):
            _draw_panel(ax, plot, members, labels, horizontal)
            value_axis = ax.xaxis if horizontal else ax.yaxis
            value_axis.set_major_formatter(german)
            if plot.kind in ("function", "scatter") or (
                plot.kind == "line" and plot.x_kind == "number"
                and not all(isinstance(v, int) for v in plot.x)
            ):
                ax.xaxis.set_major_formatter(german)
            elif plot.kind == "line" and plot.x_kind == "number":
                from matplotlib.ticker import MaxNLocator
                ax.xaxis.set_major_locator(MaxNLocator(integer=True))
                ax.xaxis.set_major_formatter(FuncFormatter(lambda v, _pos: str(int(v))))
            for side in ("top", "right", "left" if not horizontal else "bottom"):
                ax.spines[side].set_visible(False)
            for side in ("left", "bottom"):
                ax.spines[side].set_color(_GRID)
            ax.tick_params(colors=_MUTED, length=0)
            ax.set_axisbelow(True)
            value_axis.grid(True, color=_GRID, linewidth=0.8)
            unit = plot.units[members[0]]
            if len(members) == 1 and plot.kind != "function":
                caption = plot.names[members[0]] + (f" ({unit})" if unit else "")
            else:
                caption = unit
            category = plot.x_label
            ax.set_xlabel(caption if horizontal else category, color=_MUTED)
            ax.set_ylabel(category if horizontal else caption, color=_MUTED)
            if len(members) > 1:
                ax.legend(frameon=False, labelcolor=_TEXT, loc="upper left",
                          bbox_to_anchor=(0, 1.0 + 0.45 / height), ncols=min(4, len(members)),
                          borderaxespad=0)
        figure.supxlabel(f"Quelle: {plot.source}"[:140], x=0.01, ha="left", fontsize=8,
                         color=_MUTED)
        figure.savefig(path, format="png")


def _draw_panel(ax, plot: _Plot, members: List[int], labels: List[str], horizontal: bool) -> None:
    nan = math.nan
    source = plot.drawn or plot.series
    if plot.kind == "bar":
        width = min(0.8 / len(members), 0.55)
        for slot, i in enumerate(members):
            offset = (slot - (len(members) - 1) / 2) * width
            positions = [p + offset for p in range(len(labels))]
            values = [nan if v is None else v for v in plot.series[i]]
            draw = ax.barh if horizontal else ax.bar
            marks = draw(positions, values, width, color=SERIES_COLORS[i], label=plot.names[i],
                         edgecolor="white", linewidth=1)
            if len(members) == 1 and len(labels) <= 25:
                ax.bar_label(marks, ["" if v is None else _number(v) for v in plot.series[i]],
                             padding=3, color=_TEXT, fontsize=9)
        if horizontal:
            ax.set_yticks(range(len(labels)), [_shorten(v) for v in labels])
            ax.invert_yaxis()
            ax.margins(x=0.1)
        else:
            ax.set_xticks(range(len(labels)), labels)
            ax.margins(y=0.1)
        zero = ax.axvline if horizontal else ax.axhline
        if any(v is not None and v < 0 for i in members for v in plot.series[i]):
            zero(0, color=_MUTED, linewidth=1)
        return
    positions = range(len(labels)) if plot.x_kind == "text" else plot.x
    for i in members:
        values = [nan if v is None else v for v in source[i]]
        if plot.kind == "scatter":
            ax.scatter(positions, values, s=42, color=SERIES_COLORS[i], label=plot.names[i],
                       edgecolors="white", linewidths=1.2)
        else:
            marker = "o" if plot.kind == "line" and len(labels) <= 40 else None
            ax.plot(positions, values, color=SERIES_COLORS[i], linewidth=2, label=plot.names[i],
                    marker=marker, markersize=6, markeredgecolor="white",
                    solid_capstyle="round", solid_joinstyle="round")
    if plot.kind == "line" and plot.x_kind == "text":
        step = max(1, len(labels) // 12)
        ax.set_xticks(range(0, len(labels), step), [_shorten(v, 14) for v in labels[::step]])
    elif plot.x_kind == "date":
        from matplotlib.dates import AutoDateLocator, ConciseDateFormatter
        locator = AutoDateLocator(maxticks=9)
        ax.xaxis.set_major_locator(locator)
        ax.xaxis.set_major_formatter(ConciseDateFormatter(
            locator, formats=["%Y", "%m.%Y", "%d.%m.", "%H:%M", "%H:%M", "%S"],
            zero_formats=["", "%Y", "%m.%Y", "%d.%m.", "%H:%M", "%H:%M"], show_offset=False))
    if plot.kind == "function":
        ax.set_xlim(plot.x[0], plot.x[-1])
        if plot.y_limits:
            ax.set_ylim(*plot.y_limits)
        low, high = ax.get_ylim()
        if low < 0 < high:
            ax.axhline(0, color=_MUTED, linewidth=1)
        if plot.x[0] < 0 < plot.x[-1]:
            ax.axvline(0, color=_MUTED, linewidth=1)


def _shorten(text: str, length: int = 40) -> str:
    return text if len(text) <= length else text[:length - 1] + "…"


# --- Excel-Datei ------------------------------------------------------------

def _write_xlsx(plot: _Plot, path: Path, notes: List[str]) -> None:
    from openpyxl import Workbook
    from openpyxl.chart import BarChart, LineChart, Reference, ScatterChart, Series
    from openpyxl.chart.shapes import GraphicalProperties
    from openpyxl.drawing.line import LineProperties
    from openpyxl.styles import Font

    book = Workbook()
    sheet = book.active
    sheet.title = "Diagramm"

    def put(target, row: int, column: int, value) -> None:
        cell = target.cell(row=row, column=column)
        if isinstance(value, str):
            value = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", value)
        cell.value = value
        if isinstance(value, str):
            cell.data_type = "s"  # „=…“ aus fremden Daten bleibt Text, keine Formel
        elif isinstance(value, datetime):
            cell.number_format = "dd.mm.yyyy hh:mm"
        elif isinstance(value, date):
            cell.number_format = "dd.mm.yyyy"

    header = [plot.x_label] + [
        name + (f" ({unit})" if unit else "") for name, unit in zip(plot.names, plot.units)
    ]
    for column, name in enumerate(header, start=1):
        put(sheet, 1, column, name)
        sheet.cell(row=1, column=column).font = Font(bold=True)
        sheet.column_dimensions[sheet.cell(row=1, column=column).column_letter].width = 18
    rows = _rows(plot)
    for row, cells in enumerate(rows, start=2):
        for column, value in enumerate(cells, start=1):
            put(sheet, row, column, value)
    last = len(rows) + 1
    grid = GraphicalProperties(ln=LineProperties(solidFill="E1E0D9"))

    numeric_x = plot.kind in ("function", "scatter") or (
        plot.kind == "line" and plot.x_kind == "number"
    )
    anchor_column = sheet.cell(row=1, column=len(header) + 2).column_letter
    groups = ([[i] for i in range(len(plot.series))] if _needs_facets(plot)
              else [list(range(len(plot.series)))])
    for position, members in enumerate(groups):
        if numeric_x:
            chart = ScatterChart()
            chart.style = 13
            chart.scatterStyle = "lineMarker"
        elif plot.kind == "line":
            chart = LineChart()
        else:
            chart = BarChart()
            chart.type = "col"
        chart.title = plot.title[:140] if len(groups) == 1 else header[members[0] + 1]
        for i in members:
            values = Reference(sheet, min_col=i + 2, min_row=1, max_row=last)
            if numeric_x:
                series = Series(values, Reference(sheet, min_col=1, min_row=2, max_row=last),
                                title_from_data=True)
                if plot.kind == "scatter":
                    series.marker.symbol = "circle"
                    series.marker.graphicalProperties.solidFill = SERIES_COLORS[i][1:]
                    series.graphicalProperties.line.noFill = True
                else:
                    series.marker.symbol = "none"
            else:
                series = Series(values, title_from_data=True)
            if plot.kind == "bar":
                series.graphicalProperties.solidFill = SERIES_COLORS[i][1:]
                series.invertIfNegative = False  # sonst zeichnet Excel negative Balken weiß
            elif plot.kind != "scatter":
                series.graphicalProperties.line.solidFill = SERIES_COLORS[i][1:]
                series.graphicalProperties.line.width = 22000
                series.smooth = False
            chart.series.append(series)
        if not numeric_x:
            chart.set_categories(Reference(sheet, min_col=1, min_row=2, max_row=last))
        chart.x_axis.title = plot.x_label
        if len(members) == 1 and plot.kind != "function":
            chart.y_axis.title = header[members[0] + 1]
        # Ohne diese Angabe legt Excel Titel und Legende über die Zeichnung
        for title in (chart.title, chart.x_axis.title, chart.y_axis.title):
            if title is not None:
                title.overlay = False
        for axis in (chart.x_axis, chart.y_axis):
            axis.delete = False
            axis.tickLblPos = "low"
        chart.x_axis.majorGridlines = None
        chart.y_axis.majorGridlines.spPr = grid
        if numeric_x:
            chart.x_axis.scaling.min = _floor(min(plot.x))
            chart.x_axis.scaling.max = _ceil(max(plot.x))
        if plot.y_limits:
            low, high = plot.y_limits
            chart.y_axis.scaling.min, chart.y_axis.scaling.max = low, high
            chart.y_axis.majorUnit = _tick_step(high - low)
        if len(members) == 1:
            chart.legend = None
        else:
            chart.legend.position = "b"
            chart.legend.overlay = False
        chart.width, chart.height = 22, 12
        sheet.add_chart(chart, f"{anchor_column}{2 + position * 26}")

    info = book.create_sheet("Herkunft")
    lines = [("Titel", plot.title), ("Quelle", plot.source),
             ("Erzeugt mit", f"NoteSpaceLLM, {TOOL_XLSX}")]
    lines += [("Hinweis", note) for note in notes]
    for row, (key, value) in enumerate(lines, start=1):
        put(info, row, 1, key)
        put(info, row, 2, value)
    info.column_dimensions["A"].width = 14
    info.column_dimensions["B"].width = 100
    book.save(path)


def _tick_step(span: float) -> float:
    """Runde Schrittweite für fünf bis zehn Teilstriche."""
    power = 10.0 ** math.floor(math.log10(span / 5))
    return next(f * power for f in (5, 2, 1) if f * power <= span / 5 * 1.0001)


def _round_limits(low: float, high: float) -> Tuple[float, float]:
    """Erweitert einen Bereich auf runde Grenzen."""
    step = _tick_step(high - low)
    return (float(f"{math.floor(low / step) * step:.12g}"),
            float(f"{math.ceil(high / step) * step:.12g}"))


def _rows(plot: _Plot) -> List[list]:
    """Zeilen des Wertblatts.

    An einer Polstelle steht die Zeile doppelt, einmal mit leerer Zelle für die getrennte
    Kurve. So verbindet das Diagramm die Äste nicht, und kein Wert geht verloren.
    """
    rows = []
    for i, x in enumerate(plot.x):
        values = [s[i] for s in plot.series]
        shown = [s[i] for s in plot.drawn] if plot.drawn else values
        if shown != values:
            rows.append([x, *shown])
        rows.append([x, *values])
    return rows


def _step(value: float) -> float:
    return 10 ** math.floor(math.log10(abs(value))) / 10 if value else 1.0


def _floor(value: float) -> float:
    step = _step(value)
    return value if float(value).is_integer() else math.floor(value / step) * step


def _ceil(value: float) -> float:
    step = _step(value)
    return value if float(value).is_integer() else math.ceil(value / step) * step


# --- Einstieg ---------------------------------------------------------------

def available_tools() -> Dict[str, bool]:
    """Welche Zeichenwerkzeuge hier nutzbar sind.

    Geprüft wird das Laden selbst: Windows kann einzelne Programmbibliotheken sperren,
    obwohl das Paket installiert ist.
    """
    tools = {}
    for tool, module in ((TOOL_PNG, "matplotlib.figure"), (TOOL_XLSX, "openpyxl")):
        try:
            importlib.import_module(module)
            tools[tool] = True
        except Exception as exc:  # noqa: BLE001 - NumPy meldet Ladefehler unterschiedlich
            logger.info("Chart tool %s not available (%s).", module, type(exc).__name__)
            tools[tool] = False
    return tools


def create_chart(spec: ChartSpec, directory: Path, stem: str,
                 table: Optional[Table] = None) -> ChartResult:
    """Zeichnet ein Diagramm und legt die Werte daneben ab."""
    notes: List[str] = []
    if spec.kind == "function" or (table is None and spec.expression):
        plot = _function_plot(spec, notes)
    elif table is None:
        raise ChartError("Es fehlt eine Tabelle oder eine Formel.")
    else:
        notes.extend(table.notes)
        plot = _table_plot(table, spec, notes)

    tools = available_tools()
    if not any(tools.values()):
        raise ChartError("Für Diagramme fehlen die Pakete matplotlib und openpyxl.")
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    files: List[ChartFile] = []
    if tools[TOOL_PNG]:
        path = directory / f"{stem}.png"
        _draw_png(plot, path, notes)
        files.append(ChartFile(path, "image", TOOL_PNG))
    else:
        notes.append("Matplotlib fehlt oder lässt sich nicht laden. "
                     "Das Diagramm liegt nur als Excel-Datei vor.")
    if tools[TOOL_XLSX]:
        path = directory / f"{stem}.xlsx"
        _write_xlsx(plot, path, notes)
        files.append(ChartFile(path, "data", TOOL_XLSX))
    names = {"bar": "Balkendiagramm", "line": "Liniendiagramm", "scatter": "Punktdiagramm",
             "function": "Funktionsgraph"}
    description = f"{names[plot.kind]} „{plot.title}“ aus {plot.source}"
    return ChartResult(files, description, notes)


__all__ = ["CHART_KINDS", "ChartError", "ChartFile", "ChartResult", "ChartSpec", "TableError",
           "available_tools", "compile_function", "create_chart", "looks_like_function"]
