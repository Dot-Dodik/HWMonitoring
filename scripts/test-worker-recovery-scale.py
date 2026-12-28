"""Prove a killed native pull worker's claims expire and are recovered.

Every endpoint is a unique synthetic loopback HTTP agent. All workers and the
central server run the same compiled Rust binary against a fresh PostgreSQL
cluster. The only scheduling fixture after startup defers *completed* hosts
to avoid mixing the next regular cycle with the recovery of abandoned claims.
"""
import asyncio
from concurrent.futures import Future
from contextlib import closing, contextmanager
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import resource
import secrets
import subprocess as sp
import tempfile
from threading import Lock, Thread
import time

from backup_lab import query
from benchmark import LOCAL, SERVER, run
from benchmark_storage import binary_digest

HOSTS = 1000
CLAIMS = 32  # Two 16-host batches fill the 32-slot pull window.
TOTAL_LISTENERS = HOSTS + 3
SITE = "workerlab"


def hostname(n):
    return f"pull-{n:04d}"


def payload(n):
    return json.dumps(dict(site=SITE, host=hostname(n), cpu=10+n % 60,
                           memory=20+n % 50, disk=30+n % 40)).encode()


class Agents:
    def __init__(self):
        self.token = secrets.token_hex(24)
        self.lock = Lock()
        self.hold = True
        self.held = set()
        self.abandoned = set()
        self.requests = [0] * TOTAL_LISTENERS
        self.sent = [0] * TOTAL_LISTENERS
        self.arrivals = [[] for _ in range(TOTAL_LISTENERS)]
        self.errors = []
        self.ready = Future()
        self.thread = Thread(target=self._run, daemon=True)

    def _run(self):
        try:
            asyncio.run(self._serve())
        except BaseException as error:
            if not self.ready.done():
                self.ready.set_exception(error)
            else:
                with self.lock:
                    self.errors.append(type(error).__name__)

    async def _serve(self):
        self.loop = asyncio.get_running_loop()
        self.shutdown = asyncio.Event()
        listeners = []
        try:
            for n in range(TOTAL_LISTENERS):
                listener = await asyncio.start_server(
                    lambda reader, writer, index=n: self.handle(index, reader, writer),
                    LOCAL, 0, limit=8192)
                listeners.append(listener)
            self.ready.set_result([listener.sockets[0].getsockname()[1] for listener in listeners])
            await self.shutdown.wait()
        finally:
            for listener in listeners:
                listener.close()
            await asyncio.gather(*(listener.wait_closed() for listener in listeners))

    async def handle(self, n, reader, writer):
        try:
            assert writer.get_extra_info("peername")[0] == LOCAL
            raw = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 5)
            lines = raw.decode("ascii").splitlines()
            assert lines[0] == "GET /v1/report HTTP/1.1"
            headers = {k.lower(): v.strip() for k, v in
                       (line.split(":", 1) for line in lines[1:] if line)}
            assert headers.get("authorization") == "Bearer " + self.token
            with self.lock:
                self.requests[n] += 1
                self.arrivals[n].append(time.time())
                hold = self.hold
                if hold:
                    assert n not in self.held
                    self.held.add(n)
            if hold:
                # The poller's real TCP connection stays open without a
                # response. Killing that process must close the connection.
                try:
                    assert await asyncio.wait_for(reader.read(1), 10) == b""
                except ConnectionResetError:
                    # A reset also proves the killed process closed its TCP session.
                    pass
                with self.lock:
                    self.abandoned.add(n)
                return
            body = payload(n)
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                         + f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode()
                         + body)
            await writer.drain()
            with self.lock:
                self.sent[n] += 1
        except Exception as error:
            with self.lock:
                self.errors.append(type(error).__name__)
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except (ConnectionResetError, BrokenPipeError):
                pass

    def snapshot(self):
        with self.lock:
            assert not self.errors, self.errors
            return set(self.held), set(self.abandoned), list(self.requests), list(self.sent)

    def retry_arrivals(self):
        with self.lock:
            return [tuple(self.arrivals[n]) for n in range(CLAIMS)]

    def release(self):
        with self.lock:
            self.hold = False

    def __enter__(self):
        soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
        minimum = TOTAL_LISTENERS + 256
        if soft != resource.RLIM_INFINITY and soft < minimum:
            assert hard == resource.RLIM_INFINITY or hard >= minimum, "insufficient lab FD limit"
            resource.setrlimit(resource.RLIMIT_NOFILE, (minimum, hard))
        self.thread.start()
        self.ports = self.ready.result(timeout=30)
        assert len(set(self.ports)) == TOTAL_LISTENERS
        return self

    def __exit__(self, *_):
        self.loop.call_soon_threadsafe(self.shutdown.set)
        self.thread.join(timeout=10)
        assert not self.thread.is_alive(), "agent fixtures did not stop"


@contextmanager
def worker(folder, env, agents, name):
    assert env["PGHOST"] == LOCAL and env["PGDATABASE"] == "postgres"
    targets = ",".join(f"{SITE}/{hostname(n)}={LOCAL}:{port}"
                       for n, port in enumerate(agents.ports))
    assert len(targets.encode()) < 120000  # Linux per-environment-string ceiling.
    config = dict(DATABASE_URL=f"postgresql://postgres:{env['PGPASSWORD']}@"
                 f"{LOCAL}:{env['PGPORT']}/postgres", POLL_ROLE="worker", WORKER_ID=name,
                 PULL_TARGETS=targets, PULL_TOKEN=agents.token)
    with (folder / f"{name}.log").open("wb") as log:
        with sp.Popen([SERVER], env=config, stdout=log, stderr=log) as proc:
            try:
                yield proc
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except sp.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=5)


def wait_until(predicate, timeout, reason, workers=()):
    deadline = time.monotonic() + timeout
    while True:
        assert all(proc.poll() is None for proc in workers), "pull worker exited"
        result = predicate()
        if result:
            return result
        assert time.monotonic() < deadline, reason
        time.sleep(.1)


def api_workers(port, admin):
    with closing(HTTPConnection(LOCAL, port, timeout=5)) as conn:
        conn.request("GET", "/api/workers", headers={"Authorization": "Bearer "+admin})
        response = conn.getresponse()
        assert response.status == 200
        return {row["name"]: row for row in json.load(response)}


def audit(sql):
    assert sql("SELECT count(*) FROM monitored_hosts") == str(HOSTS+4)
    assert sql("SELECT count(*) FROM monitored_hosts WHERE last_seen IS NOT NULL AND mode='pull'") == str(HOSTS)
    assert sql("SELECT count(*) FROM checks WHERE decision='active'") == str(HOSTS*3)
    assert sql("SELECT count(*) FROM samples") == str(HOSTS*3)
    assert sql(f"""WITH expected AS (
        SELECT 'pull-'||lpad(n::text,4,'0') AS host,service,value::float8
        FROM generate_series(0,{HOSTS-1}) n
        CROSS JOIN LATERAL (VALUES ('CPU',10+n%60),('Memory',20+n%50),
                                 ('Filesystem /',30+n%40)) v(service,value)
        ), actual AS (
            SELECT c.site,c.host,c.service,c.value AS current,c.state AS current_state,
                   s.value,s.unit,s.state,s.ts
            FROM checks c LEFT JOIN samples s ON s.check_id=c.id
        )
        SELECT count(*) FROM expected e FULL JOIN actual a
        ON a.site='{SITE}' AND a.host=e.host AND a.service=e.service
        WHERE e.host IS NULL OR a.host IS NULL OR a.value IS DISTINCT FROM e.value
          OR a.current IS DISTINCT FROM e.value OR a.state IS DISTINCT FROM 'OK'
          OR a.current_state IS DISTINCT FROM 'OK' OR a.unit IS DISTINCT FROM '%'
          OR a.ts IS NULL""") == "0"
    assert sql("SELECT count(*) FROM (SELECT check_id FROM samples GROUP BY check_id HAVING count(*)<>1) d") == "0"


def exercise(folder, env, port, _agent, admin, _sql, central):
    def sql(statement):
        return query(env, statement)

    server_sha = binary_digest(central)
    sql(f"""INSERT INTO monitored_hosts(site,host,mode,next_poll)
        SELECT '{SITE}','pull-'||lpad(n::text,4,'0'),'pull',now()-interval '1 second'
        FROM generate_series(0,{HOSTS-1}) n ORDER BY n;
        INSERT INTO monitored_hosts(site,host,mode,status,next_poll,last_seen) VALUES
        ('{SITE}','{hostname(HOSTS)}','pull','paused',now(),NULL),
        ('{SITE}','{hostname(HOSTS+1)}','push','enabled',now(),NULL),
        ('{SITE}','{hostname(HOSTS+2)}','hybrid','enabled',now(),now()),
        ('{SITE}','{hostname(HOSTS+3)}','pull','enabled',now(),NULL);""")
    blocked_names = ",".join(f"'{hostname(n)}'" for n in range(CLAIMS))
    claim_sql = f"""SELECT host,extract(epoch FROM next_poll) FROM monitored_hosts
        WHERE host IN ({blocked_names}) ORDER BY host"""
    with Agents() as agents:
        with worker(folder, env, agents, "crash") as dead:
            wait_until(lambda: agents.snapshot()[0] == set(range(CLAIMS)), 5,
                       "full 32-slot window did not reach blocked endpoints", (dead,))
            assert binary_digest(dead) == server_sha
            assert sql("SELECT count(*) FROM samples") == "0"
            assert sql(f"""SELECT count(*) FROM monitored_hosts
                WHERE host IN ({blocked_names}) AND next_poll>now() AND last_seen IS NULL""") == str(CLAIMS)
            claims = sql(claim_sql)
            assert len(claims.splitlines()) == CLAIMS
            deadlines = {name: float(stamp) for name, stamp in
                         (row.split("|") for row in claims.splitlines())}
            expiry = min(deadlines.values())
            assert 45 < expiry-time.time() <= 60, "not a fresh, natural lease"
            killed_at = time.monotonic()
            dead.kill()
            assert dead.wait(timeout=5) == -9
            wait_until(lambda: agents.snapshot()[1] == set(range(CLAIMS)), 5,
                       "killed worker connections did not close")
        assert sql("SELECT count(*) FROM samples") == "0"
        assert sql(claim_sql) == claims
        agents.release()
        with worker(folder, env, agents, "survivor-a") as first, worker(folder, env, agents, "survivor-b") as second:
            workers = (first, second)
            # Do not touch abandoned claims. Complete all *other* eligible
            # hosts before the first lease expires, then postpone only
            # successful hosts' next regular cycle.
            wait_until(lambda: sql("SELECT count(*) FROM samples") == str((HOSTS-CLAIMS)*3),
                       35, "unblocked inventory incomplete", workers)
            assert all(binary_digest(proc) == server_sha for proc in workers)
            assert expiry-time.time() > 8, "insufficient time to isolate next regular cycle"
            assert sql(claim_sql) == claims
            assert agents.snapshot()[2][:CLAIMS] == [1]*CLAIMS
            assert sql(f"""SELECT count(*) FROM monitored_hosts
                WHERE host IN ({blocked_names}) AND last_seen IS NULL""") == str(CLAIMS)
            sql(f"""UPDATE monitored_hosts SET next_poll=now()+interval '10 minutes'
                WHERE site='{SITE}' AND mode='pull' AND status='enabled'
                  AND last_seen IS NOT NULL AND host NOT IN ({blocked_names})""")
            assert sql(claim_sql) == claims
            ready_seconds = time.monotonic()-killed_at

            def recovered():
                held, abandoned, requests, sent = agents.snapshot()
                if time.time() < expiry:
                    assert requests[:CLAIMS] == [1]*CLAIMS, "reclaimed before natural lease expired"
                assert sum(requests) <= HOSTS+CLAIMS, "unexpected extra poll"
                count = int(sql("SELECT count(*) FROM samples"))
                assert count <= HOSTS*3
                return count == HOSTS*3

            wait_until(recovered, 80, "abandoned lease recovery timeout", workers)
            recovered_seconds = time.monotonic()-killed_at
            audit(sql)
            held, abandoned, requests, sent = agents.snapshot()
            assert held == abandoned == set(range(CLAIMS))
            assert requests == [2]*CLAIMS + [1]*(HOSTS-CLAIMS) + [0]*3
            assert sent == [1]*HOSTS + [0]*3
            assert all(len(stamps) == 2 and stamps[1] >= deadlines[hostname(n)]
                       for n, stamps in enumerate(agents.retry_arrivals())), "early lease retry"

            def counters():
                rows = api_workers(port, admin)
                assert set(rows) <= {"crash", "survivor-a", "survivor-b"}
                assert all(r["failed"] == 0 for r in rows.values())
                done = sum(r["succeeded"] for r in rows.values())
                assert done <= HOSTS
                if set(rows) == {"crash", "survivor-a", "survivor-b"} and done == HOSTS:
                    assert not rows["crash"]["online"] and rows["crash"]["succeeded"] == 0
                    assert all(rows[n]["online"] and rows[n]["sites"] == [SITE]
                               for n in ("survivor-a", "survivor-b"))
                    return rows
                return None

            rows = wait_until(counters, 10, "worker outcome counters incomplete", workers)
            audit(sql)
        assert binary_digest(central) == server_sha
    print(json.dumps(dict(profile="pull-worker-killed-lease-recovery", hosts=HOSTS,
        assigned_hosts=HOSTS, excluded_hosts=4, abandoned_claims=CLAIMS,
        killed_worker_tcp_closed=True, natural_lease_preserved=True,
        surviving_worker_processes=2, unblocked_recovery_seconds=round(ready_seconds,3),
        abandoned_recovery_seconds=round(recovered_seconds,3), lease_seconds=60,
        unique_samples=HOSTS*3, acknowledged_reports=HOSTS,
        agent_http_requests=HOSTS+CLAIMS, duplicate_samples=0,
        successful_workers={n: rows[n]["succeeded"] for n in ("survivor-a","survivor-b")},
        exact_value_and_state_oracle=True, completed_cycle_postponed_by_fixture=True,
        server_binary_sha256=server_sha, simulated_http_agent=True,
        external_network=False, endurance_24h=False)), flush=True)


if __name__ == "__main__":
    assert os.environ.get("GITHUB_ACTIONS") == "true"
    assert os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted"
    with tempfile.TemporaryDirectory(prefix="hwmon-pull-worker-") as directory:
        run(Path(directory), exercise_with_env=exercise)
