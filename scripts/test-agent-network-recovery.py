"""Exercise the native agent backlog across a refused loopback connection."""
from contextlib import closing
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, HTTPServer
import os
from pathlib import Path
import subprocess
import tempfile
import threading

from benchmark import LOCAL, run


def exercise(port, agent, _admin, sql, _server):
    forwarded = []

    def send(path, body, stamp):
        with closing(HTTPConnection(LOCAL, port, timeout=10)) as client:
            client.request("POST", path, body, {
                "Authorization": "Bearer " + agent,
                "Content-Type": "application/json",
                "X-HW-Sample-Ms": stamp,
            })
            response = client.getresponse()
            response.read()
            return response.status

    class Relay(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            stamp = self.headers["X-HW-Sample-Ms"]
            status = send(self.path, body, stamp)
            forwarded.append((self.path, stamp, body, status))
            self.send_response(status)
            self.end_headers()

    def samples():
        return sql("""SELECT count(*), count(DISTINCT (check_id, sample_ms)),
            count(DISTINCT sample_ms), count(state) FROM samples""")

    executable = Path("target/debug/agent")
    with tempfile.TemporaryDirectory() as folder, HTTPServer(
        (LOCAL, 0), Relay, bind_and_activate=False
    ) as relay:
        # Bind but do not listen. Nothing can receive these first two reports.
        relay.server_bind()
        env = dict(PATH=os.environ["PATH"], AGENT_PROTOCOL="1", SITE="lab",
                   MONITOR_HOST="network-recovery", AGENT_TOKEN=agent, BUFFER_DIR=folder,
                   SERVER_ADDR=f"{LOCAL}:{relay.server_port}")
        for count in (1, 2):
            result = subprocess.run([executable, "--once"], env=env, timeout=30)
            assert result.returncode != 0
            assert len(list(Path(folder).rglob("*.json"))) == count
        backlog = sorted(file.read_bytes() for file in Path(folder).rglob("*.json"))
        assert samples() == "0|0|0|0"

        relay.server_activate()
        worker = threading.Thread(target=relay.serve_forever, daemon=True)
        worker.start()
        try:
            subprocess.run([executable, "--once"], env=env, timeout=30, check=True)
        finally:
            relay.shutdown()
            worker.join()
        assert not list(Path(folder).rglob("*.json"))

    assert [(path, status) for path, _, _, status in forwarded] == [
        ("/api/ingest", 204), ("/api/replay", 204), ("/api/replay", 204),
    ]
    assert sorted(body for _, _, body, _ in forwarded[1:]) == backlog
    fresh = int(forwarded[0][1])
    offline = [int(stamp) for _, stamp, _, _ in forwarded[1:]]
    assert offline[0] < offline[1] < fresh
    assert samples() == "9|9|3|3"
    timeline = sql("""SELECT string_agg(sample_ms::text || ':' || points::text, ',' ORDER BY sample_ms)
        FROM (SELECT sample_ms, count(*) AS points FROM samples GROUP BY sample_ms) t""")
    assert timeline == ",".join(f"{stamp}:3" for stamp in [*offline, fresh])

    def latest():
        return sql(f"""SELECT count(*) FROM checks c JOIN samples s ON s.check_id=c.id
            WHERE c.site='lab' AND c.host='network-recovery' AND s.sample_ms={fresh}
            AND c.value IS NOT DISTINCT FROM s.value AND c.state=s.state""")

    assert latest() == "3"
    for path, stamp, body, _ in forwarded[1:]:
        assert send(path, body, stamp) == 204
    assert samples() == "9|9|3|3" and latest() == "3"
    print("PASS connection refused, two buffered agent reports, recovery and replay deduplication")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        run(Path(directory), exercise)
