"""Loopback-only Cardbook transport tests for the disposable Rust server."""
import json
import socketserver
import tempfile
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from benchmark import LOCAL, run


class Gateway(BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        calls = self.server.calls[self.path]
        calls.append((time.monotonic(), self.headers.get("Idempotency-Key"), json.loads(body)))
        # A transient WhatsApp outage and a persistent Telegram outage.
        self.send_response(204 if self.path == "/wa" and len(calls) > 1 else 503)
        self.end_headers()

    def log_message(self, *args):
        pass


class Mailbox(socketserver.StreamRequestHandler):
    timeout = 8

    def handle(self):
        self.wfile.write(b"220 lab.invalid ESMTP\r\n")
        recipient = None
        while line := self.rfile.readline(4096):
            verb = line.split()[0].upper()
            if verb == b"QUIT":
                self.wfile.write(b"221 bye\r\n")
                return
            if verb == b"RCPT":
                recipient = line.strip()
            if verb == b"DATA":
                self.wfile.write(b"354 go ahead\r\n")
                message = []
                while part := self.rfile.readline(4096):
                    if part == b".\r\n":
                        break
                    message.append(part)
                else:
                    return
                self.server.calls.append((recipient, b"".join(message)))
            self.wfile.write(b"250 ok\r\n")


@contextmanager
def listening(kind, handler, calls):
    with kind((LOCAL, 0), handler) as listener:
        listener.calls = calls
        worker = threading.Thread(target=listener.serve_forever, daemon=True)
        worker.start()
        try:
            yield listener.server_address[1]
        finally:
            listener.shutdown()
            worker.join()


def delivery_lab():
    calls, mail = {"/wa": [], "/tg": []}, []

    def exercise(port, token, admin, sql, server):
        def until(query, expected, seconds):
            deadline = time.monotonic() + seconds
            while True:
                result = sql(query)
                if result == expected:
                    return
                if server.poll() is not None or time.monotonic() >= deadline:
                    raise AssertionError((query, expected, result, {p: len(c) for p, c in calls.items()}, len(mail)))
                time.sleep(.25)

        until("SELECT cardinality(enabled) FROM delivery_channels", "3", 10)
        sql("""BEGIN;
            INSERT INTO monitored_hosts(site,host) VALUES('loop','node');
            INSERT INTO host_cardbook(host_id,contacts)
              SELECT id,'{"pic":{"whatsapp":"000001","telegram_chat_id":"-000002","email":"pic@example.invalid"}}'
              FROM monitored_hosts WHERE site='loop';
            INSERT INTO checks(site,host,service,value,state) VALUES('loop','node','CPU',99,'CRIT');
            COMMIT;""")
        # Let the real worker back off for 2, 4, 8 and 16 seconds. Do not edit due.
        until("SELECT count(*) FROM contact_queue WHERE due IS NULL", "3", 75)
        rows = sql("""SELECT channel,id,attempts,delivered IS NOT NULL,notification
                      FROM contact_queue ORDER BY channel""").splitlines()
        jobs = {name: (key, int(n), ok, event)
                for name, key, n, ok, event in (line.split("|") for line in rows)}
        assert len(rows) == 3 and len({job[3] for job in jobs.values()}) == 1, rows
        assert jobs["email"][1:3] == (1, "t") and len(mail) == 1, rows
        recipient, body = mail[0]
        assert recipient == b"RCPT TO:<pic@example.invalid>", recipient
        assert ("Subject: HWMonitoring #" + jobs["email"][0] + "\r\n").encode() in body
        message = "CRIT loop node CPU"
        assert message.encode() in body
        for path, channel, attempts, delivered, payload in [
            ("/wa", "whatsapp", 2, "t", {"phone": "000001", "message": message}),
            ("/tg", "telegram_chat_id", 5, "f", {"chat_id": "-000002", "text": message}),
        ]:
            key, count, status, _ = jobs[channel]
            records = calls[path]
            assert (count, status, len(records)) == (attempts, delivered, attempts), rows
            assert all(k == "contact-" + key and data == payload for _, k, data in records)
            for i, (before, after) in enumerate(zip(records, records[1:]), 1):
                assert after[0] - before[0] >= 2**i - .05
        print("PASS loopback SMTP recipient, HTTP retry keys, recovery and five-attempt cutoff")

        # Simulate abandoned leases after one claim. A changed address book
        # must invalidate the old destination even after the lease expires.
        sql("""BEGIN;
            UPDATE checks SET state='WARN' WHERE site='loop';
            UPDATE contact_queue SET attempts=1,due=now()-interval '1 second'
              WHERE due IS NOT NULL;
            UPDATE host_cardbook SET revision=revision+1 WHERE host_id IN
              (SELECT id FROM monitored_hosts WHERE site='loop');
            COMMIT;""")
        until("""SELECT count(*) FROM contact_queue WHERE attempts=2
                 AND due IS NULL AND delivered IS NULL""", "3", 12)
        assert len(mail) == 1 and len(calls["/wa"]) == 2 and len(calls["/tg"]) == 5
        print("PASS expired leases with stale Cardbook revision suppressed on all channels")

    with tempfile.TemporaryDirectory() as folder, \
            listening(HTTPServer, Gateway, calls) as http, \
            listening(socketserver.TCPServer, Mailbox, mail) as smtp:
        run(Path(folder), exercise, relay_ports=(http, smtp))


if __name__ == "__main__":
    delivery_lab()
