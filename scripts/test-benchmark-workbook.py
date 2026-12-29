"""Negative controls for the concurrent workbook oracle (no server/network)."""
from copy import deepcopy
from io import BytesIO
from xml.etree import ElementTree as ET
from zipfile import ZipFile
import unittest

from benchmark_workbook import audit_workbook, SHEET_NAMES

END = "2026-01-01 00:00:00"
ALLOWED = {("load", "a", "CPU"): {20, 30}, ("load", "b", "CPU"): {95}}


def fixture():
    return [
        [["Site", "load"], ["Host", "a,b"], ["Akhir (UTC)", END],
         ["Jendela (jam)", 24], ["Layanan aktif", 2], ["Kejadian", 0],
         ["Seri grafik", 0], ["Jumlah host", 2]],
        [["Site", "Host", "Layanan", "Status", "Waktu (UTC)", "Nilai", "Satuan", "Data"],
         ["load", "a", "CPU", "OK", END, 30, "%", "CURRENT"],
         ["load", "b", "CPU", "CRIT", END, 95, "%", "CURRENT"]],
        [["header"], ["load", "a", END, 20, 0, 0, 86380, 20*100/86400, 100],
         ["load", "b", END, 0, 0, 0, 86400, 0, None]],
        [["header"], ["load", "a", "CPU", END, 20, 0, 0, 86380, 20*100/86400, 100, 0, 0, 20, 100],
         ["load", "b", "CPU", END, 0, 0, 20, 86380, 0, None, 0, 0, 0, None]],
        [["header"]],
    ]


def pack(sheets):
    out = BytesIO()
    with ZipFile(out, "w") as book:
        wb = ET.Element("workbook")
        listed = ET.SubElement(wb, "sheets")
        for name in SHEET_NAMES:
            ET.SubElement(listed, "sheet", name=name)
        book.writestr("xl/workbook.xml", ET.tostring(wb))
        for i, rows in enumerate(sheets, 1):
            root = ET.Element("worksheet")
            table = ET.SubElement(root, "sheetData")
            for n, vals in enumerate(rows, 1):
                row = ET.SubElement(table, "row", r=str(n))
                for j, val in enumerate(vals):
                    if val is None:
                        continue
                    cell = ET.SubElement(row, "c", r=chr(65+j)+str(n))
                    if isinstance(val, str):
                        cell.set("t", "inlineStr")
                        ET.SubElement(ET.SubElement(cell, "is"), "t").text = val
                    else:
                        ET.SubElement(cell, "v").text = str(val)
            book.writestr(f"xl/worksheets/sheet{i}.xml", ET.tostring(root))
    return out.getvalue()


class WorkbookAudit(unittest.TestCase):
    def test_valid_and_previous_wave(self):
        sheets = fixture()
        self.assertEqual(audit_workbook(pack(sheets), ALLOWED), 2)
        sheets[1][1][5] = 20
        self.assertEqual(audit_workbook(pack(sheets), ALLOWED), 2)

    def test_native_float_and_site(self):
        sheets = fixture()
        for sheet in sheets:
            for row in sheet:
                for i, value in enumerate(row):
                    if value == "load":
                        row[i] = "spoollab"
        # Rounded numeric cell can land exactly on the WARN boundary while
        # the original native sample was slightly below it.
        sheets[1][1][5] = 80
        allowed = {("spoollab", "a", "CPU"): {79.99999999999},
                   ("spoollab", "b", "CPU"): {95}}
        self.assertEqual(audit_workbook(pack(sheets), allowed, site="spoollab", native_float=True), 2)
        with self.assertRaises(AssertionError):
            audit_workbook(pack(sheets), allowed, site="spoollab")
        sheets[1][1][3] = "WARN"
        with self.assertRaises(AssertionError):
            audit_workbook(pack(sheets), allowed, site="spoollab", native_float=True)
        sheets[1][1][3] = "OK"
        sheets[1][1][5] = 80.01
        with self.assertRaises(AssertionError):
            audit_workbook(pack(sheets), allowed, site="spoollab", native_float=True)

    def test_pending_discovery_history_not_live(self):
        sheets = fixture()
        event = ["load", "a", "CPU.iowait", "OK", END, "Discovery"]
        sheets[0][5][1] = 1
        sheets[4].append(event)
        history = {("load", "a", "CPU.iowait")}
        with self.assertRaises(AssertionError):
            audit_workbook(pack(sheets), ALLOWED)
        self.assertEqual(audit_workbook(pack(sheets), ALLOWED, historical_services=history,
                                        expected_events=[event]), 2)
        for invalid in ([], [event[:-1]+["Other"]], [event,event]):
            with self.assertRaises(AssertionError):
                audit_workbook(pack(sheets), ALLOWED, historical_services=history,
                               expected_events=invalid)

    def test_same_count_corruption(self):
        for sheet, row, col, value in [
            (1, 2, 1, "a"), (1, 1, 5, 31), (1, 2, 3, "OK"),
            (1, 2, 6, "bytes"), (2, 1, 6, 86379), (3, 2, 9, 100),
            (3, 1, 3, "other"), (3, 2, 1, "a"), (0, 4, 1, 1),
        ]:
            with self.subTest(sheet=sheet, row=row, col=col):
                sheets = deepcopy(fixture())
                sheets[sheet][row][col] = value
                with self.assertRaises(AssertionError):
                    audit_workbook(pack(sheets), ALLOWED)


if __name__ == "__main__":
    unittest.main()
