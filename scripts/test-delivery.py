"""Test a restart, a retry and recovery using only disposable loopback services."""
from http.server import BaseHTTPRequestHandler, HTTPServer
from http.client import HTTPConnection
import json
import io
import zipfile
import xml.etree.ElementTree as ET
import os
from pathlib import Path
import secrets
import subprocess as sp
import tempfile
import threading
import socketserver
import time

received = []
contacts = []
mail = []


class Relay(socketserver.StreamRequestHandler):
    def handle(self):
        self.connection.settimeout(5)
        self.wfile.write(b"220 localhost ready\r\n")
        for line in self.rfile:
            if line.startswith(b"QUIT"):
                self.wfile.write(b"221 Bye\r\n")
                break
            if line.startswith(b"DATA"):
                self.wfile.write(b"354 Continue\r\n")
                body = []
                for part in self.rfile:
                    if part == b".\r\n":
                        break
                    body.append(part)
                mail.append(b"".join(body))
            self.wfile.write(b"250 OK\r\n")


class Receiver(BaseHTTPRequestHandler):
    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path != "/events":
            contacts.append((self.path, self.headers["Idempotency-Key"], data))
            self.send_response(503 if self.path == "/wa" and sum(x[0] == "/wa" for x in contacts) == 1 else 200)
            self.end_headers()
            return
        received.append((self.headers["Idempotency-Key"], data))
        self.send_response(503 if len(received) == 1 else 204)
        self.end_headers()


def api(path, report=None):
    with_connection = HTTPConnection("127.0.0.1", 18085, timeout=4)
    token = env["AGENT_TOKEN" if report else "ADMIN_TOKEN"]
    try:
        with_connection.request("POST" if report else "GET", "/api/" + path,
                                json.dumps(report) if report else None,
                                {"Content-Type": "application/json", "Authorization": "Bearer " + token})
        res = with_connection.getresponse()
        assert res.status == (204 if report else 200), res.status
        if not report:
            return json.load(res)
    finally:
        with_connection.close()


def sql(query):
    return sp.check_output(["psql", env["DATABASE_URL"], "-XAt", "-v", "ON_ERROR_STOP=1", "-c", query], text=True).strip()


def first_failure_persisted():
    return sql("""SELECT count(*) FROM webhook_queue
        WHERE channel='lab' AND attempts=1 AND response=503
          AND delivered IS NULL AND due IS NOT NULL""") == "1"


def verify_xlsx(check, scheduled=False):
    path = "scheduled" if scheduled else "xlsx"
    if scheduled:
        cases = [("days=1", 200), ("days=30", 404), ("seconds=300", 400), ("days=7", 400)]
    else:
        cases = [(f"days={day}", 200) for day in (1, 7, 30, 90, 180, 365, 730, 1460, 1825)]
        cases += [(f"seconds={span}", 200) for span in (300, 900, 1800, 3600, 18000, 43200, 86400)]
        cases += [("days=0", 400), ("seconds=1", 400), ("days=1&seconds=300", 400)]
    for query, expected in cases:
        daily = query in ("days=1", "seconds=86400")
        conn = HTTPConnection("127.0.0.1", 18085, timeout=4)
        try:
            conn.request("GET", f"/api/checks/{check}/{path}?{query}",
                         headers={"Authorization": "Bearer " + env["ADMIN_TOKEN"]})
            res = conn.getresponse()
            assert res.status == expected, res.status
            if expected == 200:
                assert "no-store" in res.getheader("Cache-Control", "")
                assert res.getheader("Content-Disposition", "").startswith("attachment")
                with zipfile.ZipFile(io.BytesIO(res.read())) as book:
                    assert book.testzip() is None
                    for name in book.namelist():
                        if name.endswith((".xml", ".rels")):
                            content = book.read(name)
                            ET.fromstring(content)
                            assert b"pic@example.invalid" not in content
                            assert b"62811111111" not in content
                    chart = ET.fromstring(book.read("xl/charts/chart1.xml"))
                    assert len(chart.findall(".//{*}ser")) == 3
                    manifest = ET.fromstring(book.read("xl/workbook.xml"))
                    sheets = {node.attrib["name"]: node.attrib["sheetId"]
                              for node in manifest.findall(".//{*}sheet")}
                    assert "Data" in sheets and "Grafik" in sheets
                    assert ("SLA 24 jam" in sheets) == daily
                    graph = book.read(f"xl/worksheets/sheet{sheets['Grafik']}.xml")
                    assert b"sample" in graph
                    if daily:
                        sla = book.read(f"xl/worksheets/sheet{sheets['SLA 24 jam']}.xml")
                        assert len(ET.fromstring(sla).findall(".//{*}row")) == 25
        finally:
            conn.close()


def wait(predicate):
    for _ in range(120):
        try:
            if predicate():
                return
        except ConnectionRefusedError:
            pass
        time.sleep(.1)
    raise RuntimeError("delivery timeout")


with tempfile.TemporaryDirectory() as tmp, HTTPServer(("127.0.0.1", 0), Receiver) as mock:
    relay = socketserver.TCPServer(("127.0.0.1", 0), Relay)
    threading.Thread(target=relay.serve_forever, daemon=True).start()
    threading.Thread(target=mock.serve_forever, daemon=True).start()
    db = Path(tmp) / "db"
    sp.run(["initdb", "-D", db, "-A", "trust", "-U", "postgres"], check=True, stdout=sp.DEVNULL)
    ctl = ["pg_ctl", "-D", db, "-s", "-w"]
    sp.run(ctl + ["-l", Path(tmp) / "log", "-o", "-p 55647 -k '' -h 127.0.0.1", "start"], check=True)
    try:
        env = dict(PATH=os.environ["PATH"], WEBHOOK_ID="lab",
                   WHATSAPP_URL=f"http://127.0.0.1:{mock.server_port}/wa",
                   TELEGRAM_URL=f"http://127.0.0.1:{mock.server_port}/tg",
                   SMTP_URL=f"smtp://127.0.0.1:{relay.server_address[1]}",
                   SMTP_FROM="alerts@example.invalid",
                   WEBHOOK_URL=f"http://127.0.0.1:{mock.server_port}/events",
                   ADMIN_TOKEN=secrets.token_hex(24), AGENT_TOKEN=secrets.token_hex(24),
                   DATABASE_URL="postgresql://postgres@127.0.0.1:55647/postgres",
                   BIND_ADDR="127.0.0.1:18085", POLL_ROLE="central")
        critical = dict(site="lab", host="sample", cpu=98, memory=10, disk=20)
        for run in range(2):
            with sp.Popen(["target/debug/server"], env=env) as proc:
                try:
                    wait(lambda: api("delivery")["channel"] == "lab")
                    if run == 0:
                        api("ingest", critical)
                        api("ingest", critical)
                        wait(lambda: len(received) == 1)
                        # The mock can observe the request before the delivery worker
                        # commits the HTTP result. Restart only after the 503 and its
                        # retry are durable, otherwise this is an interrupted-lease test.
                        wait(first_failure_persisted)
                        assert api("delivery")["pending"] == 1
                    else:
                        wait(lambda: api("delivery")["sent"] == 1)
                        assert sql("""SELECT count(*) FROM webhook_queue
                            WHERE channel='lab' AND attempts=2 AND response=204
                              AND delivered IS NOT NULL AND due IS NULL""") == "1"
                        sql("""INSERT INTO host_cardbook(host_id,contacts)
                            SELECT id,'{"pic":{"whatsapp":"+62811111111","email":"pic@example.invalid"},
                             "it_ops":{"telegram_chat_id":"-123"},
                             "supervisor":{"whatsapp":"62811111111","telegram_chat_id":"456"}}'
                            FROM monitored_hosts WHERE site='lab' AND host='sample'""")
                        api("ingest", dict(critical, cpu=10))
                        wait(lambda: sql("SELECT count(delivered) FROM contact_queue") == "4")
                        assert len(mail) == 1 and b"To: pic@example.invalid" in mail[0]
                        wa = [x for x in contacts if x[0] == "/wa"]
                        assert len(wa) == 2 and wa[0] == wa[1] and "OK" in wa[0][2]["message"]
                        assert sorted(x[2]["chat_id"] for x in contacts if x[0] == "/tg") == ["-123", "456"]
                        wait(lambda: api("delivery")["sent"] == 2)
                        assert api("delivery") == dict(channel="lab", sent=2, pending=0, failed=0)
                        sql(Path(__file__).with_name("test-policy.sql").read_text())
                        sql(Path(__file__).with_name("test-retention.sql").read_text())
                        check = sql("SELECT min(id) FROM checks WHERE host='sample'")
                        verify_xlsx(check)
                        sql(f"INSERT INTO report_schedule(check_id,days,daily_at) VALUES({int(check)},1,'08:00')")
                        sql("UPDATE report_schedule SET due=now()")
                        wait(lambda: sql("SELECT count(workbook) FROM report_schedule") == "1")
                        verify_xlsx(check, scheduled=True)
                        assert sql("SELECT due>now() AND failures=0 FROM report_schedule") == "t"
                        sql("UPDATE report_schedule SET days=30")
                        assert sql("SELECT count(workbook) FROM report_schedule") == "0"
                finally:
                    proc.terminate()
            if run == 0:
                # Check after process exit that the retry belongs to the next
                # server process, not to another attempt before the restart.
                assert len(received) == 1
                assert first_failure_persisted()
        assert len(received) == 3 and received[0] == received[1]
        assert received[0][0] != received[2][0]
        assert [r["state"] for _, r in received] == ["CRIT", "CRIT", "OK"]
        assert all(set(r) == {"id","time","site","host","service","previous","state"} for _, r in received)
        print("PASS webhook recovery, stable retry key, transition deduplication and restart")
    finally:
        sp.run(ctl + ["-m", "fast", "stop"], check=True)
        mock.shutdown()
        relay.shutdown()
        relay.server_close()
