"""Read the first Excel worksheet for Workspace preview or materialization.

The workbook remains the durable source. A private, short-lived CSV carries
values to DuckDB with explicit types, so its sniffer cannot turn codes into
numbers or stop at a blank row. Never calculate formulas or follow links.
"""
from __future__ import annotations

import csv
import math
import tempfile
from contextlib import ExitStack, closing, contextmanager
from datetime import date, datetime, time
from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZipFile, is_zipfile

import duckdb


class WorkbookError(ValueError):
    """Safe for the analyze endpoint, which displays the exception message."""


def _kind(value):
    if isinstance(value, bool):
        return "BOOLEAN"
    if isinstance(value, int):
        return "BIGINT" if -(2**63) <= value < 2**63 else "VARCHAR"
    if isinstance(value, float):
        if not math.isfinite(value):
            raise WorkbookError("The workbook contains a non-finite number.")
        return "DOUBLE"
    if isinstance(value, datetime):
        return "TIMESTAMP"
    if isinstance(value, date):
        return "DATE"
    if isinstance(value, time):
        return "TIME"
    return "VARCHAR"


def _merge(before, current):
    if before is None or before == current:
        return current
    if {before, current} == {"BIGINT", "DOUBLE"}:
        return "DOUBLE"
    if {before, current} == {"DATE", "TIMESTAMP"}:
        return "TIMESTAMP"
    return "VARCHAR"


def _check_rows(xml):
    """Validate before openpyxl normalizes duplicate rows or overwrites cells."""
    from openpyxl.utils.cell import coordinate_to_tuple
    from openpyxl.xml.constants import SHEET_MAIN_NS

    ns = "{" + SHEET_MAIN_NS + "}"
    previous = 0
    data = None
    for event, node in ElementTree.iterparse(xml, events=("start", "end")):
        if event == "start" and node.tag == ns + "sheetData":
            data = node
        if event != "end" or node.tag != ns + "row":
            continue
        number = int(node.get("r", previous + 1))
        if not previous < number <= 1_048_576:
            raise WorkbookError("Excel rows must have distinct, increasing row numbers.")
        previous = number
        column = 0
        for cell in node.iterfind(ns + "c"):
            ref = cell.get("r")
            row, col = coordinate_to_tuple(ref) if ref else (number, column + 1)
            if row != number or not column < col <= 16_384:
                raise WorkbookError("Invalid or repeated cell address in the Excel worksheet.")
            column = col
            if cell.find(ns + "f") is not None and not cell.findtext(ns + "v"):
                raise WorkbookError("A formula has no saved result. Recalculate and save the workbook.")
        node.clear()
        if data is not None:
            data.clear()


def _project(path, target, load_workbook):
    with ExitStack() as stack:
        # openpyxl skips absent worksheet parts. A damaged first sheet must
        # never cause a later, unrelated sheet to replace the selected data.
        archive = stack.enter_context(ZipFile(path))
        if len(archive.namelist()) != len(set(archive.namelist())):
            raise WorkbookError("The workbook contains duplicate parts.")
        index = ElementTree.fromstring(archive.read("xl/workbook.xml"))
        sheets = [node.get("name") for node in index.findall("{*}sheets/{*}sheet")]
        source = stack.enter_context(path.open("rb"))
        book = stack.enter_context(closing(load_workbook(
            source, read_only=True, keep_links=False, data_only=True)))
        if not book.worksheets or book.sheetnames != sheets:
            raise WorkbookError("A worksheet is missing from the workbook.")
        sheet = book.worksheets[0]
        # Use the same relationship selected by the reader, even if the
        # workbook was reordered and its first worksheet isn't sheet1.xml.
        with archive.open(sheet._worksheet_path) as xml:
            _check_rows(xml)
        # Some writers leave stale dimension hints after adding columns.
        sheet.reset_dimensions()
        headers = []
        kinds = []
        stream = stack.enter_context(target.open("w", encoding="utf-8", newline=""))
        writer = csv.writer(stream)
        for row in sheet.iter_rows():
            values = []
            for cell in row:
                if cell.data_type == "e":
                    raise WorkbookError("Correct the Excel cell errors before importing.")
                values.append(cell.value)
            while values and values[-1] is None:
                values.pop()
            if not values:
                continue
            if not headers:
                headers = [str(v) if v is not None else "" for v in values]
                if (any(not h.strip() or "\x00" in h for h in headers)
                        or len({h.strip().casefold() for h in headers}) != len(headers)):
                    raise WorkbookError("Use a unique, nonblank header for each Excel column.")
                kinds = [None] * len(headers)
                writer.writerow(headers)
                continue
            if len(values) > len(headers):
                raise WorkbookError("An Excel row contains data beyond the column headers.")
            for i, value in enumerate(values):
                if value is not None:
                    kinds[i] = _merge(kinds[i], _kind(value))
            writer.writerow(values + [None] * (len(headers) - len(values)))
        if not headers:
            raise WorkbookError("The first worksheet is empty. Include a header row.")
        return dict(zip(headers, kinds))


@contextmanager
def workbook_source(path: Path):
    """Yield a scoped DuckDB source expression, or defer to the native reader."""
    if path.suffix.lower() not in {".xlsx", ".xls"}:
        yield None
        return
    if not is_zipfile(path):
        if path.suffix.lower() == ".xls":
            raise WorkbookError("Legacy .xls files are unsupported. Save the workbook as .xlsx.")
        raise WorkbookError("Invalid Excel workbook. Check the file and save it as .xlsx.")
    try:
        from openpyxl import load_workbook
    except ImportError:
        # Lean installations can still use DuckDB's existing Excel extension.
        yield None
        return
    with tempfile.TemporaryDirectory(prefix="px-excel-") as folder:
        target = Path(folder) / "sheet.csv"
        try:
            columns = _project(path, target, load_workbook)
        except WorkbookError:
            raise
        except Exception:
            # Parser exceptions can contain cell values or private paths.
            raise WorkbookError("Invalid Excel workbook. Check the file and save it as .xlsx.") from None
        types = ", ".join("'" + name.replace("'", "''") + f"':'{kind or 'VARCHAR'}'"
                          for name, kind in columns.items())
        filename = target.as_posix().replace("'", "''")
        try:
            yield (f"""read_csv('{filename}', header=true, auto_detect=false, """
                   f"""delim=',', quote='"', escape='"', columns={{{types}}})""")
        except duckdb.Error:
            raise WorkbookError("The Excel values could not be read consistently.") from None
