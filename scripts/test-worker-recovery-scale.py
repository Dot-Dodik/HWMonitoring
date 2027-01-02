"""Prove native pull recovery after worker, transport and storage failures.

Every endpoint is a unique synthetic loopback HTTP agent. All workers and the
central server run the same compiled Rust binary against a fresh PostgreSQL
cluster. The only scheduling fixture after startup defers *completed* hosts
to avoid mixing the next regular cycle with the recovery of abandoned claims.
"""
import asyncio
from collections import Counter
from concurrent.futures import Future
from contextlib import ExitStack, closing, contextmanager
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import re
import resource
import secrets
import subprocess as sp
import tempfile
from threading import Lock, Thread
import time

from backup_lab import query
from benchmark import LOCAL, SERVER, run
from benchmark_storage import binary_digest

CLAIMS = 32  # Two 16-host batches fill the 32-slot pull window.
SITE = "workerlab"


def hostname(n):
    return f"pull-{n:04d}"


def payload(n):
    return json.dumps(dict(site=SITE, host=hostname(n), cpu=10+n % 60,
                           memory=20+n % 50, disk=30+n % 40)).encode()


class Agents:
    def __init__(self, hosts, network_fault=False):
        assert hosts in (1000, 10000)
        self.total_listeners = hosts + 3
        self.token = secrets.token_hex(24)
        self.lock = Lock()
        self.hold = not network_fault
        self.network_fault = network_fault
        self.dropped = set()
        self.unavailable = set()
        self.held = set()
        self.abandoned = set()
        self.requests = [0] * self.total_listeners
        self.sent = [0] * self.total_listeners
        self.arrivals = [[] for _ in range(self.total_listeners)]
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
            for n in range(self.total_listeners):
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
                fault = self.network_fault and n < CLAIMS and self.requests[n] == 1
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
            if fault:
                # A distinct transport-only profile: no process is killed.
                # Half close before a response; half return an HTTP error.
                if n < CLAIMS // 2:
                    with self.lock:
                        self.dropped.add(n)
                else:
                    writer.write(b"HTTP/1.1 503 Service Unavailable\r\n"
                                 b"Content-Length: 0\r\nConnection: close\r\n\r\n")
                    await writer.drain()
                    with self.lock:
                        self.unavailable.add(n)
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

    def unaffected_sent(self, hosts):
        with self.lock:
            assert not self.errors, self.errors
            return 0 not in self.sent[CLAIMS:hosts]

    def fault_snapshot(self):
        with self.lock:
            assert not self.errors, self.errors
            return set(self.dropped), set(self.unavailable)

    def retry_arrivals(self):
        with self.lock:
            return [tuple(self.arrivals[n]) for n in range(CLAIMS)]

    def release(self):
        with self.lock:
            self.hold = False

    def __enter__(self):
        soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
        minimum = self.total_listeners + 256
        if soft != resource.RLIM_INFINITY and soft < minimum:
            assert hard == resource.RLIM_INFINITY or hard >= minimum, "insufficient lab FD limit"
            resource.setrlimit(resource.RLIMIT_NOFILE, (minimum, hard))
        self.thread.start()
        self.ports = self.ready.result(timeout=30)
        assert len(set(self.ports)) == self.total_listeners
        return self

    def __exit__(self, *_):
        self.loop.call_soon_threadsafe(self.shutdown.set)
        self.thread.join(timeout=10)
        assert not self.thread.is_alive(), "agent fixtures did not stop"


@contextmanager
def worker(folder, env, agents, name, indices):
    assert env["PGHOST"] == LOCAL and env["PGDATABASE"] == "postgres"
    targets = ",".join(f"{SITE}/{hostname(n)}={LOCAL}:{port}"
                       for n, port in ((i, agents.ports[i]) for i in indices))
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


def audit(sql, hosts):
    assert sql("SELECT count(*) FROM monitored_hosts") == str(hosts+4)
    assert sql("SELECT count(*) FROM monitored_hosts WHERE last_seen IS NOT NULL AND mode='pull'") == str(hosts)
    assert sql("SELECT count(*) FROM checks WHERE decision='active'") == str(hosts*3)
    assert sql("SELECT count(*) FROM samples") == str(hosts*3)
    assert sql(f"""WITH expected AS (
        SELECT 'pull-'||lpad(n::text,4,'0') AS host,service,value::float8
        FROM generate_series(0,{hosts-1}) n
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


def seed_inventory(sql, hosts):
    sql(f"""INSERT INTO monitored_hosts(site,host,mode,next_poll)
        SELECT '{SITE}','pull-'||lpad(n::text,4,'0'),'pull',now()-interval '1 second'
        FROM generate_series(0,{hosts-1}) n ORDER BY n;
        INSERT INTO monitored_hosts(site,host,mode,status,next_poll,last_seen) VALUES
        ('{SITE}','{hostname(hosts)}','pull','paused',now(),NULL),
        ('{SITE}','{hostname(hosts+1)}','push','enabled',now(),NULL),
        ('{SITE}','{hostname(hosts+2)}','hybrid','enabled',now(),now()),
        ('{SITE}','{hostname(hosts+3)}','pull','enabled',now(),NULL);""")


def exercise(folder, env, port, _agent, admin, _sql, central, hosts):
    assert hosts in (1000, 10000)
    shard_size = 1000 if hosts == 1000 else 2000
    shards = [range(n, min(n+shard_size, hosts) + (3 if n+shard_size == hosts else 0))
              for n in range(0, hosts, shard_size)]
    assert [i for shard in shards for i in shard] == list(range(hosts+3))
    assignments = {"survivor-a": shards[0], "survivor-b": shards[0]}
    assignments.update({f"shard-{n}": shard for n, shard in enumerate(shards[1:], 1)})
    expected_workers = {"crash", *assignments}
    def sql(statement):
        return query(env, statement)

    server_sha = binary_digest(central)
    seed_inventory(sql, hosts)
    blocked_names = ",".join(f"'{hostname(n)}'" for n in range(CLAIMS))
    claim_sql = f"""SELECT host,extract(epoch FROM next_poll) FROM monitored_hosts
        WHERE host IN ({blocked_names}) ORDER BY host"""
    with Agents(hosts) as agents:
        with worker(folder, env, agents, "crash", shards[0]) as dead:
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
        with ExitStack() as stack:
            workers = tuple(stack.enter_context(worker(folder, env, agents, name, indices))
                            for name, indices in assignments.items())
            # Do not touch abandoned claims. Complete all *other* eligible
            # hosts before the first lease expires, then postpone only
            # successful hosts' next regular cycle.
            wait_until(lambda: sql("SELECT count(*) FROM samples") == str((hosts-CLAIMS)*3),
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
                assert sum(requests) <= hosts+CLAIMS, "unexpected extra poll"
                count = int(sql("SELECT count(*) FROM samples"))
                assert count <= hosts*3
                return count == hosts*3

            wait_until(recovered, 80, "abandoned lease recovery timeout", workers)
            recovered_seconds = time.monotonic()-killed_at
            audit(sql, hosts)
            held, abandoned, requests, sent = agents.snapshot()
            assert held == abandoned == set(range(CLAIMS))
            assert requests == [2]*CLAIMS + [1]*(hosts-CLAIMS) + [0]*3
            assert sent == [1]*hosts + [0]*3
            assert all(len(stamps) == 2 and stamps[1] >= deadlines[hostname(n)]
                       for n, stamps in enumerate(agents.retry_arrivals())), "early lease retry"

            def counters():
                rows = api_workers(port, admin)
                assert set(rows) <= expected_workers
                assert all(r["failed"] == 0 for r in rows.values())
                done = sum(r["succeeded"] for r in rows.values())
                assert done <= hosts
                if set(rows) == expected_workers and done == hosts:
                    assert not rows["crash"]["online"] and rows["crash"]["succeeded"] == 0
                    assert all(rows[n]["online"] and rows[n]["sites"] == [SITE]
                               for n in assignments)
                    assert rows["survivor-a"]["succeeded"] + rows["survivor-b"]["succeeded"] == shard_size
                    assert all(rows[n]["succeeded"] == shard_size
                               for n in assignments if n.startswith("shard-"))
                    return rows
                return None

            rows = wait_until(counters, 10, "worker outcome counters incomplete", workers)
            audit(sql, hosts)
        assert binary_digest(central) == server_sha
    print(json.dumps(dict(profile="pull-worker-killed-lease-recovery" if hosts == 1000 else
        "pull-worker-killed-lease-recovery-10k", hosts=hosts,
        assigned_hosts=hosts, excluded_hosts=4, abandoned_claims=CLAIMS,
        killed_worker_tcp_closed=True, natural_lease_preserved=True,
        surviving_worker_processes=len(assignments), target_shards=len(shards),
        max_targets_per_worker=max(map(len, shards)), unblocked_recovery_seconds=round(ready_seconds,3),
        abandoned_recovery_seconds=round(recovered_seconds,3), lease_seconds=60,
        unique_samples=hosts*3, acknowledged_reports=hosts,
        agent_http_requests=hosts+CLAIMS, duplicate_samples=0,
        successful_workers={n: rows[n]["succeeded"] for n in assignments},
        exact_value_and_state_oracle=True, completed_cycle_postponed_by_fixture=True,
        server_binary_sha256=server_sha, simulated_http_agent=True,
        external_network=False, endurance_24h=False)), flush=True)


def failure_diagnostics(folder, sql, agents, names, hosts, port, admin, storage):
    """Report bounded, synthetic-only evidence; never dump raw worker logs or tokens."""
    with agents.lock:
        requests = list(agents.requests)
        sent = list(agents.sent)
        errors = Counter(agents.errors)
    missing = sql(f"""SELECT host FROM monitored_hosts WHERE site='{SITE}'
        AND host>='{hostname(CLAIMS)}' AND host<='{hostname(hosts-1)}' AND length(host)=9
        AND last_seen IS NULL ORDER BY host LIMIT 16""").splitlines()
    worker_errors = {}
    for name in names:
        with (folder / f"{name}.log").open("rb") as log:
            end = log.seek(0, os.SEEK_END)
            log.seek(max(0, end - 256 * 1024))
            tail = log.read().decode("utf-8", errors="replace")
        failures = re.findall(
            rf"^pull {SITE}/(pull-\d{{4}}): (\d{{3}})\b", tail, re.MULTILINE)
        worker_errors[name] = dict(
            status_counts=Counter(status for _, status in failures),
            sqlstate_counts=Counter(re.findall(r"^postgres: SQLSTATE ([A-Z0-9]{5}|unavailable)$",
                                               tail, re.MULTILINE)),
            unexpected_failed_hosts=[host for host, _ in failures
                                     if int(host.split("-")[1]) >= CLAIMS][:16])
    print(json.dumps(dict(profile="pull-fault-timeout-diagnostics",
        storage=storage, expected_unaffected_samples=(hosts-CLAIMS)*3,
        samples=int(sql("SELECT count(*) FROM samples")),
        unaffected_without_last_seen=int(sql(f"""SELECT count(*) FROM monitored_hosts
            WHERE site='{SITE}' AND host>='{hostname(CLAIMS)}' AND host<='{hostname(hosts-1)}' AND length(host)=9
              AND last_seen IS NULL""")),
        missing_host_examples=missing,
        unaffected_request_histogram=Counter(requests[CLAIMS:hosts]),
        unaffected_response_histogram=Counter(sent[CLAIMS:hosts]),
        fixture_errors=errors, worker_counters=api_workers(port, admin),
        worker_errors=worker_errors, external_network=False)), flush=True)


def exercise_fault(folder, env, port, _agent, admin, _sql, central, *, storage=False):
    """Run independent 10k transport or simulated SQL storage-failure profiles."""
    hosts = 10000
    shards = [range(n, n+2000+(3 if n==8000 else 0))
              for n in range(0, hosts, 2000)]
    assert [i for shard in shards for i in shard] == list(range(hosts+3))
    names = [f"{'storage' if storage else 'network'}-{n}" for n in range(len(shards))]

    def sql(statement):
        return query(env, statement)

    server_sha = binary_digest(central)
    seed_inventory(sql, hosts)
    blocked_names = ",".join(f"'{hostname(n)}'" for n in range(CLAIMS))
    claim_sql = f"""SELECT host,extract(epoch FROM next_poll) FROM monitored_hosts
        WHERE host IN ({blocked_names}) ORDER BY host"""
    if storage:
        # AFTER INSERT observes the check created by the same report statement.
        # PostgreSQL rolls back the entire statement on the injected error.
        # This is SQLSTATE 53100 fault injection, not physical ENOSPC.
        sql(f"""CREATE FUNCTION reject_pull_sample() RETURNS trigger LANGUAGE plpgsql AS $fault$
            BEGIN
                IF EXISTS (SELECT 1 FROM checks WHERE id=NEW.check_id
                    AND site='{SITE}' AND host IN ({blocked_names})) THEN
                    RAISE EXCEPTION USING ERRCODE='53100', MESSAGE='private-pull-storage-fixture';
                END IF;
                RETURN NEW;
            END; $fault$;
            CREATE TRIGGER pull_storage_fault AFTER INSERT ON samples
                FOR EACH ROW EXECUTE FUNCTION reject_pull_sample();""")
    with Agents(hosts, network_fault=not storage) as agents, ExitStack() as stack:
        if storage:
            agents.release()
        start = time.monotonic()
        workers = tuple(stack.enter_context(worker(folder, env, agents, name, shard))
                        for name, shard in zip(names, shards))
        if storage:
            wait_until(lambda: agents.snapshot()[3][:CLAIMS] == [1]*CLAIMS,
                       10, "32 valid HTTP reports did not reach storage fault", workers)
        else:
            wait_until(lambda: agents.fault_snapshot() ==
                       (set(range(CLAIMS//2)), set(range(CLAIMS//2, CLAIMS))),
                       10, "transport faults did not reach 32 distinct endpoints", workers)
        claims = sql(claim_sql)
        deadlines = {name: float(stamp) for name, stamp in
                     (row.split("|") for row in claims.splitlines())}
        assert len(deadlines) == CLAIMS
        expiry = min(deadlines.values())
        assert 45 < expiry-time.time() <= 60
        assert all(binary_digest(proc) == server_sha for proc in workers)
        try:
            # Avoid repeated full table scans during ingestion. Responses alone
            # never establish success: require the exact persisted sample count.
            wait_until(lambda: agents.unaffected_sent(hosts) and
                       sql("SELECT count(*) FROM samples") == str((hosts-CLAIMS)*3),
                       35, "unaffected hosts incomplete", workers)
        except AssertionError:
            try:
                failure_diagnostics(folder, sql, agents, names, hosts, port, admin, storage)
            except Exception as error:
                # Diagnostic failure must not hide the original acceptance failure.
                print(json.dumps(dict(profile="pull-fault-diagnostic-error",
                                      error=type(error).__name__)), flush=True)
            raise
        assert expiry-time.time() > 8
        assert sql(claim_sql) == claims
        assert agents.snapshot()[2][:CLAIMS] == [1]*CLAIMS
        assert sql(f"""SELECT count(*) FROM monitored_hosts
            WHERE host IN ({blocked_names}) AND last_seen IS NULL""") == str(CLAIMS)
        # Only isolate the next regular cycle of already completed hosts.
        sql(f"""UPDATE monitored_hosts SET next_poll=now()+interval '10 minutes'
            WHERE site='{SITE}' AND mode='pull' AND status='enabled'
              AND last_seen IS NOT NULL AND host NOT IN ({blocked_names})""")
        assert sql(claim_sql) == claims
        ready_seconds = time.monotonic()-start

        def counters_complete():
            rows = api_workers(port, admin)
            assert set(rows) <= set(names)
            assert all(row["online"] and row["sites"] == [SITE] for row in rows.values())
            assert sum(row["failed"] for row in rows.values()) <= CLAIMS
            if set(rows) == set(names) and sum(row["failed"] for row in rows.values()) == CLAIMS:
                assert rows[names[0]]["failed"] == CLAIMS
                assert all(rows[n]["failed"] == 0 for n in names[1:])
                return rows
            return None

        wait_until(counters_complete, 8, "worker counters did not record all faults", workers)
        if storage:
            assert agents.snapshot()[3] == [1]*hosts + [0]*3
            assert sql(f"""SELECT count(*) FROM checks
                WHERE site='{SITE}' AND host IN ({blocked_names})""") == "0"
            assert sql(f"""SELECT count(*) FROM monitored_hosts
                WHERE site='{SITE}' AND host IN ({blocked_names}) AND last_seen IS NULL""") == str(CLAIMS)
            assert sql("SELECT count(*) FROM samples") == str((hosts-CLAIMS)*3)
            # Remove only the injected write fault; leave retry scheduling untouched.
            sql("DROP TRIGGER pull_storage_fault ON samples; DROP FUNCTION reject_pull_sample();")
            assert sql(claim_sql) == claims
        assert time.time() < expiry
        assert agents.snapshot()[2][:CLAIMS] == [1]*CLAIMS

        def recovered():
            requests = agents.snapshot()[2]
            if time.time() < expiry:
                assert requests[:CLAIMS] == [1]*CLAIMS
            assert sum(requests) <= hosts+CLAIMS
            return sql("SELECT count(*) FROM samples") == str(hosts*3)

        wait_until(recovered, 80, "fault lease recovery timeout", workers)
        recovered_seconds = time.monotonic()-start
        audit(sql, hosts)
        held, abandoned, requests, sent = agents.snapshot()
        assert not held and not abandoned
        assert requests == [2]*CLAIMS + [1]*(hosts-CLAIMS) + [0]*3
        assert sent == ([2]*CLAIMS+[1]*(hosts-CLAIMS)+[0]*3 if storage else
                        [1]*hosts+[0]*3)
        assert all(len(stamps) == 2 and stamps[1] >= deadlines[hostname(n)]
                   for n, stamps in enumerate(agents.retry_arrivals()))

        def final_counters():
            rows = counters_complete()
            if rows and sum(row["succeeded"] for row in rows.values()) == hosts:
                assert all(rows[n]["succeeded"] == 2000 for n in names)
                return rows
            return None

        rows = wait_until(final_counters, 10, "worker recovery counters incomplete", workers)
        audit(sql, hosts)
        assert all(binary_digest(proc) == server_sha for proc in workers)
        assert binary_digest(central) == server_sha
    print(json.dumps(dict(profile="pull-storage-recovery-10k" if storage else
        "pull-transport-recovery-10k", hosts=hosts,
        excluded_hosts=4, disconnected_before_response=0 if storage else CLAIMS//2,
        http_503=0 if storage else CLAIMS//2,
        sqlstate_53100_injection=storage, physical_enospc=False,
        valid_http_reports_rolled_back=CLAIMS if storage else 0,
        worker_processes_survived=len(workers), failed_worker_polls=CLAIMS,
        natural_lease_preserved=True, lease_seconds=60,
        unaffected_recovery_seconds=round(ready_seconds,3),
        total_recovery_seconds=round(recovered_seconds,3),
        successful_workers={n: rows[n]["succeeded"] for n in names},
        unique_samples=hosts*3, acknowledged_reports=hosts,
        agent_http_requests=hosts+CLAIMS, duplicate_samples=0,
        exact_value_and_state_oracle=True, completed_cycle_postponed_by_fixture=True,
        server_binary_sha256=server_sha, simulated_http_agent=True,
        external_network=False, endurance_24h=False)), flush=True)


if __name__ == "__main__":
    assert os.environ.get("GITHUB_ACTIONS") == "true"
    assert os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted"
    for hosts in (1000, 10000):
        with tempfile.TemporaryDirectory(prefix="hwmon-pull-worker-") as directory:
            def profile(folder, env, port, agent, admin, sql, server):
                return exercise(folder, env, port, agent, admin, sql, server, hosts)

            run(Path(directory), exercise_with_env=profile)
    with tempfile.TemporaryDirectory(prefix="hwmon-pull-network-") as directory:
        run(Path(directory), exercise_with_env=exercise_fault)
    with tempfile.TemporaryDirectory(prefix="hwmon-pull-storage-") as directory:
        def storage_profile(*args):
            return exercise_fault(*args, storage=True)

        run(Path(directory), exercise_with_env=storage_profile)
