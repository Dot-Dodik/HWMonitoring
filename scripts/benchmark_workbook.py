"""Independent XLSX oracle for short, synthetic concurrent benchmark profiles."""
from collections import Counter
from io import BytesIO
from math import isclose, isfinite
from xml.etree import ElementTree as ET
from zipfile import ZipFile

SHEET_NAMES = ["Ringkasan", "Status layanan", "SLA host 24 jam",
               "SLA layanan 24 jam", "Kejadian 24 jam"]
DAY = 86400


def rows(book, sheet):
    result = []
    root = ET.fromstring(book.read(f"xl/worksheets/sheet{sheet}.xml"))
    for row in root.findall(".//{*}row"):
        cells = {}
        for cell in row.findall("{*}c"):
            col = cell.attrib["r"].rstrip("0123456789")
            assert col not in cells, "duplicate workbook cell"
            if cell.get("t") == "inlineStr":
                cells[col] = "".join(t.text or "" for t in cell.findall(".//{*}t"))
            else:
                value = cell.find("{*}v")
                assert value is not None, "unexpected cell encoding"
                cells[col] = float(value.text)
                assert isfinite(cells[col]), "non-finite workbook value"
        result.append(cells)
    return result


def close(a, b):
    assert isclose(a, b, rel_tol=1e-8, abs_tol=1e-5), "SLA arithmetic mismatch"


def sla(row, host):
    cols = "DEFG" if host else "EFGH"
    up, down, unknown, gap = (row[c] for c in cols)
    assert all(0 <= v <= DAY for v in (up, down, unknown, gap)), "invalid SLA duration"
    close(up + down + unknown + gap, DAY)
    measured = up + down + (unknown if host else 0)
    close(row["H" if host else "I"], 100 * measured / DAY)
    availability = row.get("I" if host else "J")
    if measured == 0:
        assert availability is None, "empty SLA denominator must be blank"
    else:
        close(availability, 100 * up / measured)
    if not host:
        # The fixture creates no maintenance; both denominators must agree.
        assert row["K"] == row["L"] == 0
        close(row["M"], measured)
        if measured:
            close(row["N"], availability)
        else:
            assert "N" not in row


def unique(rows_, columns, expected):
    actual = [tuple(row[c] for c in columns) for row in rows_]
    assert len(actual) == len(expected) and set(actual) == expected, "workbook scope or duplicate identity"


def audit_workbook(data, allowed_values, *, site="load", native_float=False,
                   historical_services=(), expected_events=None):
    """allowed_values maps (site, host, service) to allowed numeric values.

    Before/current values reflect the actual concurrent wave window, not an
    assumption that the export must capture all writes by the end of the wave.
    """
    services = set(allowed_values)
    hosts = {(site, host) for site, host, _ in services}
    historical = set(historical_services)
    assert services.isdisjoint(historical)
    assert all(key[:2] in hosts for key in historical)
    assert not historical or expected_events is not None
    with ZipFile(BytesIO(data)) as book:
        assert book.testzip() is None, "damaged workbook ZIP"
        sheets = ET.fromstring(book.read("xl/workbook.xml"))
        assert [s.attrib["name"] for s in sheets.findall(".//{*}sheet")] == SHEET_NAMES
        meta_rows = rows(book, 1)
        meta = {r["A"]: r.get("B") for r in meta_rows}
        assert len(meta) == len(meta_rows)
        assert meta["Site"] == site
        listed = meta["Host"].split(",")
        assert len(listed) == len(hosts) and {(site, h) for h in listed} == hosts
        assert meta["Jumlah host"] == len(hosts)
        assert meta["Layanan aktif"] == len(services) and meta["Jendela (jam)"] == 24
        assert meta["Seri grafik"] == 0

        live = rows(book, 2)
        assert tuple(live[0].values()) == ("Site", "Host", "Layanan", "Status",
                                             "Waktu (UTC)", "Nilai", "Satuan", "Data")
        unique(live[1:], "ABC", services)
        for row in live[1:]:
            key = tuple(row[c] for c in "ABC")
            value = row["F"]
            # Native usage values can have more digits than an XLSX numeric
            # cell preserves; compare narrowly, and derive state from the
            # unrounded native report. Integer synthetic fixtures stay exact.
            matches = [v for v in allowed_values[key]
                       if value == v or (native_float and isclose(value, v, rel_tol=1e-10, abs_tol=1e-10))]
            assert matches, "wrong concurrent workbook value"
            states = {"CRIT" if v >= 95 else "WARN" if v >= 80 else "OK" for v in matches}
            assert row["D"] in states and row["G"] == "%", "wrong workbook status or unit"
            assert row["H"] in ("CURRENT", "STALE"), "unexpected missing service"

        host_sla, service_sla = rows(book, 3)[1:], rows(book, 4)[1:]
        unique(host_sla, "AB", hosts)
        unique(service_sla, "ABC", services)
        for row in host_sla:
            assert row["C"] == meta["Akhir (UTC)"], "host SLA snapshot differs"
            sla(row, host=True)
        for row in service_sla:
            assert row["D"] == meta["Akhir (UTC)"], "service SLA snapshot differs"
            sla(row, host=False)

        events = rows(book, 5)[1:]
        assert len(events) == meta["Kejadian"]
        assert all(tuple(r[c] for c in "ABC") in services | historical for r in events)
        if expected_events is not None:
            # The export contract includes previous events even when the
            # service is no longer active. Verify the entire multiset,
            # including state, UTC time and kind; not merely the count.
            assert Counter(tuple(r[c] for c in "ABCDEF") for r in events) == Counter(map(tuple, expected_events))
            discovered = Counter(tuple(r[c] for c in "ABC") for r in events if r["F"] == "Discovery")
            assert all(discovered[key] == 1 for key in historical)
    return len(services)
