"""Synthetic loopback transport loss; not a real agent spool or network outage."""
import json
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from http.client import HTTPConnection, RemoteDisconnected
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock, Thread

LOCAL = "127.0.0.1"
PROFILES = (1000, 10000)
CLIENTS = 8


@contextmanager
def relay(backend, agent, nodes=1000):
    """Drop requests before forwarding or drop replies after an upstream 204."""
    assert nodes in PROFILES
    state = {"fault": True, "blocked": set(), "lost": set(), "passed": 0}
    lock = Lock()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            if (self.path not in ("/api/ingest", "/api/replay")
                    or self.headers.get("Authorization") != "Bearer " + agent):
                self.send_error(400)
                return
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 1024:
                self.send_error(400)
                return
            body = self.rfile.read(length)
            payload = json.loads(body)
            host = payload["host"]
            i = int(host.removeprefix("net-"))
            if (payload["site"] != "netlab" or not 0 <= i < nodes
                    or host != f"net-{i:04d}"):
                self.send_error(400)
                return
            with lock:
                fault = state["fault"]
                if fault and self.path == "/api/ingest" and i % 2 == 0:
                    state["blocked"].add(i)
                    self.close_connection = True
                    return
            headers = {k: self.headers[k] for k in
                       ("Authorization", "Content-Type", "x-hw-sample-ms")}
            with closing(HTTPConnection(LOCAL, backend, timeout=30)) as upstream:
                upstream.request("POST", self.path, body, headers)
                response = upstream.getresponse()
                response.read()
                status = response.status
            if fault and self.path == "/api/ingest" and status == 204:
                with lock:
                    state["lost"].add(i)
                self.close_connection = True
                return
            with lock:
                if not fault and status == 204:
                    state["passed"] += 1
            self.send_response(status)
            self.send_header("Content-Length", "0")
            self.end_headers()

    class RelayServer(ThreadingHTTPServer):
        request_queue_size = 16

    with RelayServer((LOCAL, 0), Handler) as server:
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            yield server.server_port, state
        finally:
            server.shutdown()
            thread.join()


def report(port, agent, i, stamp, newer=False, replay=False, missing=False, *, nodes=1000):
    assert nodes in PROFILES and type(i) is int and 0 <= i < nodes
    payload = dict(site="netlab", host=f"net-{i:04d}",
                   cpu=(70 if newer else 10) + i % 10,
                   memory=30 + i // 10 % 10, disk=i // 100)
    headers = {"Authorization": "Bearer " + agent, "Content-Type": "application/json",
               "x-hw-sample-ms": str(stamp)}
    with closing(HTTPConnection(LOCAL, port, timeout=30)) as client:
        client.request("POST", "/api/replay" if replay else "/api/ingest",
                       json.dumps(payload), headers)
        try:
            res = client.getresponse()
        except RemoteDisconnected:
            if missing:
                return i
            raise
        res.read()
        if missing or res.status != 204:
            raise RuntimeError(f"unexpected transport result: host={i} HTTP {res.status}")
    return i


def network_profile(port, agent, admin, sql, server, nodes):
    """Observe missing ACK for every report, repair transport, replay twice."""
    from benchmark_storage import binary_digest, history_digest, state_digest
    assert nodes in PROFILES
    assert sql("SELECT count(*) FROM monitored_hosts") == "0"
    binary = binary_digest(server)
    bytes_before = int(sql("SELECT pg_database_size(current_database())"))
    old = int(time.time() * 1000) - 5000

    def audit(stamp, cpu, subset, expected_state):
        # Independent expected host/service/value identity set.
        assert sql(f"""WITH expected AS (
          SELECT 'net-'||lpad(i::text,4,'0') host,service,
            CASE service WHEN 'CPU' THEN {cpu}+i%10
              WHEN 'Memory' THEN 30+(i/10)%10 ELSE i/100 END value
          FROM generate_series(0,{nodes-1}) i
          CROSS JOIN (VALUES ('CPU'),('Memory'),('Filesystem /')) v(service)
          WHERE {subset}
        ), actual AS (
          SELECT c.host,c.service,s.value,s.state,c.site,s.unit,s.ts
          FROM samples s JOIN checks c ON c.id=s.check_id
          WHERE sample_ms={stamp}
        )
        SELECT count(*) FROM expected e FULL JOIN actual a USING(host,service)
        WHERE e.host IS NULL OR a.host IS NULL OR a.site<>'netlab'
           OR a.value IS DISTINCT FROM e.value::float8
           OR a.ts IS DISTINCT FROM to_timestamp({stamp}::bigint/1000.0)
           OR ({expected_state})""") == "0"
        count = nodes * 3 if subset == "true" else nodes * 3 // 2
        assert sql(f"""SELECT count(*),count(DISTINCT (check_id,sample_ms))
           FROM samples WHERE sample_ms={stamp}""") == f"{count}|{count}"

    def committed_digest():
        return sql(f"""SELECT encode(sha256(convert_to(string_agg(to_jsonb(s)::text, chr(10)
          ORDER BY s.check_id),'UTF8')),'hex') FROM samples s JOIN checks c ON c.id=s.check_id
          WHERE s.sample_ms={old} AND right(c.host,1) IN ('1','3','5','7','9')""")

    with relay(port, agent, nodes) as (gateway, state), ThreadPoolExecutor(CLIENTS) as pool:
        fault_start = time.perf_counter()
        pending = list(pool.map(lambda i: report(gateway, agent, i, old, missing=True, nodes=nodes),
                                range(nodes)))
        fault_seconds = time.perf_counter() - fault_start
        assert pending == list(range(nodes))
        assert state["blocked"] == set(range(0, nodes, 2))
        assert state["lost"] == set(range(1, nodes, 2))
        assert state["passed"] == 0
        assert sql("SELECT count(*) FROM samples") == str(nodes * 3 // 2)
        audit(old, 10, "i%2=1", "a.state IS NULL")
        assert sql("SELECT count(*) FROM monitored_hosts") == str(nodes//2)
        assert sql("SELECT count(*) FROM checks") == str(nodes*3//2)
        assert sql("""SELECT count(*) FROM monitored_hosts WHERE site='netlab'
            AND right(host,1) IN ('1','3','5','7','9')""") == str(nodes//2)
        digest = committed_digest()
        assert len(digest)==64 and all(c in "0123456789abcdef" for c in digest)
        state["fault"] = False
        repair_start = time.perf_counter()
        new = int(time.time() * 1000)
        assert new > old
        list(pool.map(lambda i: report(gateway, agent, i, new, newer=True, nodes=nodes), pending))
        audit(new, 70, "true", "a.state IS NULL")
        assert sql("SELECT count(*) FROM monitored_hosts") == str(nodes)
        assert sql("SELECT count(*) FROM checks") == str(nodes * 3)
        assert sql(f"""SELECT count(*) FROM checks c JOIN samples s ON s.check_id=c.id
          WHERE s.sample_ms={new} AND c.value=s.value AND c.state=s.state
            AND c.decision='active'""") == str(nodes * 3)
        sql("UPDATE checks SET ack='network-fixture' WHERE service='CPU'")
        current = state_digest(sql)
        current_history = history_digest(sql,new)
        for _ in range(2):
            list(pool.map(lambda i: report(gateway, agent, i, old, replay=True, nodes=nodes), pending))
            audit(old, 10, "true", """(right(a.host,1) IN ('1','3','5','7','9'))
                                      IS DISTINCT FROM (a.state IS NOT NULL)""")
            audit(new, 70, "true", "a.state IS NULL")
            assert committed_digest() == digest
            assert history_digest(sql,new) == current_history
            assert state_digest(sql) == current
            assert sql("SELECT count(*) FROM samples") == str(nodes * 6)
        assert state["passed"] == nodes * 3
        assert binary_digest(server) == binary
        bytes_after = int(sql("SELECT pg_database_size(current_database())"))
        assert bytes_after > bytes_before
        recovery_seconds = time.perf_counter() - repair_start
    print(json.dumps(dict(profile="loopback-transport-fleet", hosts=nodes,
        requests_without_ack=len(pending), pre_forward_blocked=len(state["blocked"]),
        upstream_204_lost=len(state["lost"]), recovery_http_204=nodes,
        replay_http_204=2*nodes, samples=nodes*6,
        fault_seconds=round(fault_seconds,3),
        recovery_replay_audit_seconds=round(recovery_seconds,3),
        committed_history_unchanged=True, full_event_queue_row_digests=True,
        active_ack_preserved=True, binary_sha256=binary,
        db_bytes_before=bytes_before,db_bytes_after=bytes_after,
        physical_network_failure=False, agent_spool=False, endurance_24h=False)), flush=True)


def network_fault_lab(port, agent, admin, sql, server):
    return network_profile(port, agent, admin, sql, server, 1000)


def network_fault_scale_lab(port, agent, admin, sql, server):
    return network_profile(port, agent, admin, sql, server, 10000)
