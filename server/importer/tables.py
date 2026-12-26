"""Spreadsheet previews keep coordinates and literal formulas. Never execute a cell."""

import csv
import io

from .comics import Refused


def sheets(data: bytes, ext: str) -> list[dict]:
    from openpyxl import load_workbook
    from openpyxl.utils import get_column_letter

    rows: list[dict] = []
    remaining = 20_000

    def add(name, number, cells):
        nonlocal remaining
        remaining -= len(cells)
        if len(rows) >= 2000 or remaining < 0 or len(cells) > 256:
            raise Refused("Split the table into smaller sheets or row ranges.")
        rows.append({"locator": f"{name}!{number}", "cells": [
            {"address": f"{get_column_letter(i)}{number}", "value": value, "format": fmt}
            for i, (value, fmt) in enumerate(cells, 1)]})

    if ext != ".xlsx":
        text = data.decode("utf-8-sig")
        for n, row in enumerate(csv.reader(io.StringIO(text, newline=""),
                                           delimiter="\t" if ext == ".tsv" else ",", strict=True), 1):
            add("Table", n, [(value, "") for value in row])
        return rows
    book = load_workbook(io.BytesIO(data), read_only=True, keep_links=False, data_only=False)
    try:
        for sheet in book.worksheets:
            if (sheet.max_column or 0) > 256 or (sheet.max_row or 0) > 2000:
                raise Refused("Sheet dimensions exceed preview limits.")
            sheet.reset_dimensions()
            for n, cells in enumerate(sheet.iter_rows(), 1):
                add(sheet.title, n, [("" if c.value is None else str(c.value), c.number_format or "") for c in cells])
    finally:
        book.close()
    return rows
