"""Tabellen lesen, Diagramme und Funktionsgraphen zeichnen."""

import math
from datetime import date, datetime

import pytest

from src.core.tables import AmbiguousTextError, TableError, find_table, read_table_file
from src.reports.charts import (
    ChartError,
    ChartSpec,
    compile_function,
    create_chart,
    looks_like_function,
)

SALES = "Monat;Umsatz;Kosten\nJan;1.234,50;900\nFeb;2.000,00;1.100\nMär;-350,25;"


def test_german_numbers_and_gaps_are_read():
    table = find_table(SALES)
    assert table.columns == ["Monat", "Umsatz", "Kosten"]
    assert table.column(1) == [1234.5, 2000, -350.25]
    assert table.column(2) == [900, 1100, None]


def test_english_numbers_are_read_from_a_markdown_table():
    table = find_table("| Item | Price |\n|---|---|\n| A | 1,234.50 |\n| B | 7.25 |")
    assert table.column(1) == [1234.5, 7.25]


def test_decimal_sign_can_be_forced():
    text = "Ort;Wert\nA;1.234\nB;2.345"
    assert find_table(text, decimal=",").column(1) == [1234, 2345]
    assert find_table(text, decimal=".").column(1) == [1.234, 2.345]


@pytest.mark.parametrize("text", [
    "Umsatz je Monat:\nJanuar 12,5\nFebruar 13,7\nMärz 14,1",
    "Monat, Umsatz\nJanuar 12,5\nFebruar 13,7",
    "Nord: 1.234,50\nSüd: 2.000,00\nWest: 3.100,00",
    "Nord 12,5 %\nSüd 13,7 %\nWest 14,1 %",
    "Monat,Umsatz\nJanuar 12,5\nFebruar 13,7",
    "Monat,Umsatz\nJanuar 12,5",
])
def test_decimal_commas_in_free_text_are_not_split(text):
    with pytest.raises(AmbiguousTextError, match="Semikolon"):
        find_table(text)


@pytest.mark.parametrize("text", [
    "Zeige den Umsatz für 2020, 2021\nund markiere die Jahre 2021, 2022",
    "Zeichne die Parabel zwischen den Nullstellen 1, 2\nund zeige den Bereich bis 5, 6",
    "Der Umsatz lag im Januar bei 12,5\nund im Februar dann schon bei 13,7",
])
def test_sentences_with_commas_are_no_table(text):
    assert find_table(text) is None


@pytest.mark.parametrize("rows, first", [
    ("Q1,100\nQ2,120", "Q1"), ("KW 1,5\nKW 2,7", "KW 1"),
    ("Jan 2024,100\nFeb 2024,120", "Jan 2024"), ("01/2024,5\n02/2024,7", "01/2024"),
    ("iPhone 15,200\niPhone 16,300", "iPhone 15"),
    ('"iPhone 15",200\n"Galaxy 24",300', "iPhone 15"), ("Q1, 100\nQ2, 120", "Q1"),
])
def test_labels_that_end_with_a_number(rows, first):
    header = "Name, Wert" if ", " in rows else "Name,Wert"
    table = find_table(f"{header}\n{rows}")
    assert table.column(0)[0] == first and table.kind(1) == "number"
    assert any("Spaltentrenner" in note for note in table.notes)


def test_comma_separated_numbers_are_read_and_mentioned():
    table = find_table("Jahr,Umsatz\n2020,10\n2021,20")
    assert table.column(0) == [2020, 2021] and table.column(1) == [10, 20]
    assert any("2020 | 10" in note for note in table.notes)


@pytest.mark.parametrize("text", ["Nord;12\nSüd;13\nWest;14", "12,5\n13,7\n14,1", "1;2\n3;4"])
def test_a_missing_header_does_not_swallow_the_first_row(text):
    with pytest.raises(TableError, match="Kopfzeile"):
        find_table(text)


@pytest.mark.parametrize("header", [
    "Region;2020;2021", "Messung;1;2", "Region;Q1 2020;Q2 2020", "Produkt;01.01.2024;01.02.2024",
    "Produkt;31.12.2023;31.12.2024", "Produkt;01.2024;02.2024", "Produkt;2024-01;2024-02",
])
def test_years_dates_and_counters_are_allowed_as_headers(header):
    assert find_table(f"{header}\nNord;10;20\nSüd;30;40").column(1) == [10, 30]


@pytest.mark.parametrize("header", ["Alter;18;30;50", "Dosis;0;10;20"])
def test_rising_numbers_are_a_header_and_mentioned(header, tmp_path):
    text = f"{header}\nNord;10;20;5\nSüd;30;40;6"
    path = tmp_path / "a.csv"
    path.write_text(text, encoding="utf-8")
    for table in (find_table(text), read_table_file(path)):
        assert table.columns == header.split(";")
        assert any("als Überschrift" in note for note in table.notes)


@pytest.mark.parametrize("cell", ["12 34", "1 2 3", "2024 2025", "1'2", "1.234 567"])
def test_spaces_only_group_thousands(cell):
    assert find_table(f"Ort;Wert;Zahl\nA;{cell};1\nB;{cell};2").column(1) == [cell, cell]


def test_grouped_thousands_are_read():
    table = find_table("Ort;Wert\nA;12 345,5\nB;1 234 567,0")
    assert table.column(1) == [12345.5, 1234567]
    assert any("12 345,5" in note for note in table.notes)
    assert find_table("Ort;Wert\nA;12'345\nB;1'000").column(1) == [12345, 1000]


def test_plain_text_is_not_a_table():
    assert find_table("Bitte ein Diagramm zeichnen.\nDanke, bis morgen.") is None


def test_csv_with_windows_encoding(tmp_path):
    path = tmp_path / "a.csv"
    path.write_bytes("Größe;Zahl\nÄ;1\nB;2\n".encode("cp1252"))
    table = read_table_file(path)
    assert table.columns == ["Größe", "Zahl"]
    assert table.column(1) == [1, 2]


def test_xlsx_dates_numbers_and_missing_formula_values(tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.append(["Datum", "Wert"])
    sheet.append([datetime(2026, 1, 1), 3])
    sheet.append([datetime(2026, 2, 1), 4.5])
    good = tmp_path / "gut.xlsx"
    book.save(good)
    table = read_table_file(good)
    assert table.kind(0) == "date" and table.column(1) == [3, 4.5]
    assert table.column(0)[0] in (date(2026, 1, 1), datetime(2026, 1, 1))

    sheet.append([datetime(2026, 3, 1), "=B2+B3"])
    formula = tmp_path / "formel.xlsx"
    book.save(formula)
    with pytest.raises(TableError):
        read_table_file(formula)


@pytest.mark.parametrize("expression, x, expected", [
    ("y = x^2 - 3", 2, 1),
    ("f(x) = 2x + 1", 3, 7),
    ("0,5x", 4, 2),
    ("sin(pi/2) + 3(x+1)", 1, 7),
    ("e^x", 0, 1),
    ("-x^2", 3, -9),
])
def test_formulas(expression, x, expected):
    assert compile_function(expression)(x) == pytest.approx(expected)


@pytest.mark.parametrize("expression", [
    '__import__("os").system("echo")', "x.real", "lambda x: x", "(x", "open(x)", "[x]", "",
])
def test_formulas_are_not_python_code(expression):
    with pytest.raises(ChartError):
        compile_function(expression)


def test_huge_powers_and_undefined_values_stay_gaps():
    assert math.isnan(compile_function("9^9^9^9")(1))
    assert math.isnan(compile_function("ln(x)")(-1))


def test_only_formulas_look_like_functions():
    assert looks_like_function("y = x^2")
    assert not looks_like_function("Zeichne die Umsätze als Balken")


def test_chart_writes_png_and_workbook_with_the_same_values(tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    pytest.importorskip("matplotlib.figure", exc_type=ImportError)
    result = create_chart(ChartSpec(), tmp_path, "d", find_table(SALES))
    files = {f.path.suffix: f for f in result.files}
    assert files[".png"].path.read_bytes().startswith(b"\x89PNG")
    assert "Matplotlib" in files[".png"].tool

    book = openpyxl.load_workbook(files[".xlsx"].path)
    sheet = book.worksheets[0]
    rows = [[c.value for c in row] for row in sheet.iter_rows()]
    start = next(i for i, row in enumerate(rows) if "Umsatz" in row)
    column = rows[start].index("Umsatz")
    assert [row[column] for row in rows[start + 1:start + 4]] == [1234.5, 2000, -350.25]
    assert sheet._charts
    book.close()


def test_text_from_a_table_cannot_become_a_formula(tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    table = find_table('Name;Wert\n=HYPERLINK("http://example.org");1\nB;2')
    result = create_chart(ChartSpec(), tmp_path, "d", table)
    book = openpyxl.load_workbook(next(f.path for f in result.files if f.path.suffix == ".xlsx"))
    assert all(cell.data_type != "f" for row in book.worksheets[0].iter_rows() for cell in row
               if isinstance(cell.value, str) and "HYPERLINK" in cell.value)
    book.close()


def test_chart_works_without_matplotlib(tmp_path, monkeypatch):
    pytest.importorskip("openpyxl")
    from src.reports import charts

    monkeypatch.setattr(charts, "available_tools",
                        lambda: {charts.TOOL_PNG: False, charts.TOOL_XLSX: True})
    result = create_chart(ChartSpec(), tmp_path, "d", find_table(SALES))
    assert [f.path.suffix for f in result.files] == [".xlsx"]
    assert any("Matplotlib" in note for note in result.notes)


def test_different_units_are_reported_as_separate_panels(tmp_path):
    table = find_table("Ort;Einwohner;Quote\nA;120000;12 %\nB;98000;9 %")
    result = create_chart(ChartSpec(), tmp_path, "d", table)
    assert any("getrennten Feldern" in note for note in result.notes)


def test_table_without_numbers_is_rejected(tmp_path):
    with pytest.raises((ChartError, TableError)):
        create_chart(ChartSpec(), tmp_path, "d", find_table("A;B\nx;y\nz;w"))


def test_poles_separate_the_curve_and_keep_every_value(tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    spec = ChartSpec(kind="function", expression="1/x; x", x_min=-1, x_max=2)
    result = create_chart(spec, tmp_path, "d")
    book = openpyxl.load_workbook(next(f.path for f in result.files if f.path.suffix == ".xlsx"))
    rows = [[c.value for c in row[:3]] for row in book.worksheets[0].iter_rows(min_row=2)]
    book.close()
    gap = next(i for i, row in enumerate(rows) if row[1] is None)
    assert rows[gap][2] is not None  # die zweite Kurve bleibt durchgezogen
    assert rows[gap - 1][1] < 0 < rows[gap + 1][1]
    limits = next(note for note in result.notes if "y-Achse" in note)
    assert "Wertedatei enthält alle Werte" in limits


def test_columns_that_cannot_be_drawn_are_named(tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    book = openpyxl.Workbook()
    for row in (["Soll", "Ist", "Plan", "Bemerkung"], ["12,5", 10, 1, "gut"],
                ["13,5", 11, "#DIV/0!", "mittel"], ["14,5", 12, 3, "gut"]):
        book.active.append(row)
    path = tmp_path / "werte.xlsx"
    book.save(path)
    result = create_chart(ChartSpec(), tmp_path / "aus", "d", read_table_file(path))
    note = next(n for n in result.notes if n.startswith("Nicht gezeichnet"))
    assert note.endswith(": Soll, Plan")
    assert "Ist nach Bemerkung" in result.description


@pytest.mark.parametrize("expression", ["1.000,5*x", "1.000*x", "1,000*x", "1.000.000*x"])
def test_grouped_thousands_in_formulas_are_refused(expression):
    with pytest.raises(ChartError, match="Tausendertrennung"):
        compile_function(expression)


def test_three_decimals_in_a_formula_are_mentioned(tmp_path):
    assert compile_function("1,125*x")(2) == 2.25
    result = create_chart(ChartSpec(kind="function", expression="1,125*x"), tmp_path, "d")
    assert any("1,125" in note for note in result.notes)
    result = create_chart(ChartSpec(kind="function", expression="0,125*x"), tmp_path, "d")
    assert not result.notes


def test_values_beyond_drawing_are_refused(tmp_path):
    with pytest.raises(ChartError, match="zu groß"):
        create_chart(ChartSpec(kind="function", expression="x*1e300"), tmp_path, "d")


@pytest.mark.parametrize("text", ["y = 1.000,5*x", "f(x) = x + 1.000", "1.000.000*x"])
def test_an_ambiguous_formula_is_not_passed_on(text):
    with pytest.raises(ChartError, match="mehrdeutig"):
        looks_like_function(text)


@pytest.mark.parametrize("text", ["Umsatz 1.000,5 im Mai", "Ort;Wert\nA;1.000,5"])
def test_numbers_in_other_text_are_no_formula_problem(text):
    assert not looks_like_function(text)


def test_an_incomplete_first_column_stays_the_label(tmp_path):
    table = find_table("Jahr;Umsatz;Kommentar\n2020;10;gut\nPrognose;14;offen")
    result = create_chart(ChartSpec(), tmp_path, "d", table)
    assert "nach Jahr" in result.description


@pytest.mark.parametrize("delimiter", ",;")
def test_years_with_a_forecast_are_labels(delimiter):
    table = find_table("Jahr,Umsatz\n2020,10\n2021,12\nPrognose,14".replace(",", delimiter))
    assert [table.kind(i) for i in (0, 1)] == ["text", "number"]
    assert table.column(0) == ["2020", "2021", "Prognose"]
    assert any("„Jahr“ ist als Beschriftung gelesen" in note for note in table.notes)


def test_a_broken_number_is_still_reported():
    with pytest.raises(TableError, match="keine lesbare Zahl"):
        find_table("Jahr;Umsatz\n2020;10\n2021;12\n2022;n. v.")
