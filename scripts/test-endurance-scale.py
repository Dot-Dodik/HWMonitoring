"""Large direct-SQL history fixture and short HTTP load, NOT 24-hour endurance."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import hashlib
from http.client import HTTPConnection
from io import BytesIO
from math import ceil
import json
import os
from pathlib import Path
import shutil
import tempfile
from threading import Barrier
import time
from xml.etree import ElementTree
from zipfile import ZipFile

from benchmark import LOCAL, SERVER, run
from endurance import final_inventory, lab_resources

HOSTS = 10_000
SERVICES = HOSTS * 3
ROUNDS = 720
BATCH = 3_000
GIB = 1024 ** 3


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def name(i):
    return f"node-{i:05d}"


def stats(values):
    ordered = sorted(values)
    return dict(n=len(ordered), p95_ms=round(ordered[ceil(len(ordered)*.95)-1], 3),
                max_ms=round(ordered[-1], 3))


def mixed_http(port, token, admin, sql, server, data_dir):
    """One real report per host over the large, synthetic history fixture."""
    def request(path, body=None):
        headers = {"Authorization": "Bearer " + (token if body is not None else admin),
                   "Content-Type": "application/json"}
        started = time.perf_counter()
        with closing(HTTPConnection(LOCAL, port, timeout=60)) as conn:
            conn.request("POST" if body is not None else "GET", "/api/" + path, body, headers)
            res = conn.getresponse()
            raw = res.read()
            require(res.status == (204 if body is not None else 200),
                    f"{path}: HTTP {res.status}")
        return raw, 1000*(time.perf_counter()-started)

    def send(i):
        payload = json.dumps(dict(site="synthetic", host=name(i), cpu=31, memory=33, disk=40))
        return request("ingest", payload)[1]

    def writer(first, stop, gate):
        gate.wait()
        return [send(i) for i in range(first, stop, 8)]

    def view(first, gate):
        gate.wait()
        raw, dashboard_ms = request("dashboard?site=synthetic")
        result = json.loads(raw)
        require((result["hosts"], result["matches"], len(result["rows"])) == (HOSTS, SERVICES, 50),
                "incorrect large-history dashboard counts")
        page = first // 50
        raw, host_ms = request(f"hosts?site=synthetic&status=enabled&page={page}")
        hosts = json.loads(raw)
        require([h["host"] for h in hosts] == [name(i) for i in range(page*50, min(HOSTS, page*50+51))]
                and all(h["site"] == "synthetic" for h in hosts), "incorrect large-history host page")
        raw, filter_ms = request("hosts?site=synthetic&q=" + name(first))
        matches = json.loads(raw)
        require(len(matches) == 1 and matches[0]["host"] == name(first)
                and matches[0]["site"] == "synthetic", "incorrect exact host filter")
        return dashboard_ms, host_ms, filter_ms

    def workbook(first, gate):
        gate.wait()
        selected = {name(i) for i in range(first, first+20)}
        raw, elapsed = request("reports/xlsx?scope=full&site=synthetic&hosts=" + ",".join(sorted(selected)))
        with ZipFile(BytesIO(raw)) as book:
            require(book.testzip() is None, "invalid worksheet archive")
            root = ElementTree.fromstring(book.read("xl/worksheets/sheet2.xml"))
            rows = root.findall(".//{*}row")[1:]
            require(len(rows) == 60 and {r.findall(".//{*}t")[1].text for r in rows} == selected,
                    "incorrect worksheet scope")
        return elapsed

    before = lab_resources(sql, data_dir)
    ingest, visible, search, dashboard, host_list, host_filter, books = [], [], [], [], [], [], []
    begin = time.monotonic()
    with ThreadPoolExecutor(10) as pool:
        for first in range(0, HOSTS, 500):
            gate = Barrier(11, timeout=30)
            writers = [pool.submit(writer, first+1+n, first+500, gate) for n in range(8)]
            overview = pool.submit(view, first, gate)
            report = pool.submit(workbook, first, gate)
            gate.wait()
            then = time.perf_counter()
            ingest.append(send(first))
            raw, search_ms = request("dashboard?site=synthetic&q=" + name(first) + "%20CPU")
            visible.append(1000*(time.perf_counter()-then))
            search.append(search_ms)
            result = json.loads(raw)
            require(result["matches"] == 1 and len(result["rows"]) == 1, "ambiguous CPU probe")
            row = result["rows"][0]
            require((row["host"], row["service"], row["value"]) == (name(first), "CPU", 31),
                    "stale CPU value after accepted ingest")
            dashboard_ms, host_ms, filter_ms = overview.result()
            dashboard.append(dashboard_ms)
            host_list.append(host_ms)
            host_filter.append(filter_ms)
            books.append(report.result())
            for task in writers:
                ingest.extend(task.result())
    elapsed = time.monotonic()-begin
    require(len(ingest) == HOSTS and server.poll() is None, "incomplete HTTP workload")
    require(sql("""SELECT count(*) FROM checks WHERE site='synthetic' AND
        ((service='CPU' AND value=31) OR (service='Memory' AND value=33)
         OR (service='Filesystem /' AND value=40))""") == str(SERVICES), "unexpected final values")
    audit_started = time.monotonic()
    inventory = final_inventory(sql, HOSTS, ROUNDS+1)
    audit_seconds = time.monotonic()-audit_started
    require(audit_seconds <= 125, "post-HTTP inventory audit exceeded time budget")
    require(inventory["raw_samples"] == SERVICES*ROUNDS and inventory["rollup_observations"] == SERVICES,
            "unexpected post-HTTP retention split")
    host_stats, filter_stats, vis_stats = stats(host_list), stats(host_filter), stats(visible)
    dashboard_stats = stats(dashboard)
    print(json.dumps(dict(profile="http-large-history", endurance_24h=False,
                          initial_observations=SERVICES*ROUNDS, http_reports=len(ingest),
                          added_observations=SERVICES, elapsed_seconds=round(elapsed, 3),
                          ingest=stats(ingest), probe_to_dashboard=vis_stats, exact_search=stats(search),
                          dashboard=dashboard_stats, host_list=host_stats, host_filter=filter_stats,
                          xlsx=stats(books), before=before, after=lab_resources(sql, data_dir),
                          audit_seconds=round(audit_seconds, 3), final_inventory=inventory,
                          targets=dict(dashboard_p95=dashboard_stats["p95_ms"] <= 1500,
                                       host_list_p95=host_stats["p95_ms"] <= 1500,
                                       host_filter_p95=filter_stats["p95_ms"] <= 1000,
                                       visibility_p95=vis_stats["p95_ms"] <= 30000))), flush=True)
    return inventory


def publish_inventory(sql):
    """Refresh fixture checks before making enabled hosts visible to the stale worker."""
    require(sql("SELECT count(*) FROM monitored_hosts") == "0",
            "scale fixture inventory was published prematurely")
    # The worker must not see a stale, enabled host between these operations.
    # Rollback on any error; no retry or modification of the production worker.
    sql("""BEGIN;
        UPDATE checks SET seen=now() WHERE site='synthetic';
        INSERT INTO monitored_hosts(site,host,last_seen)
            SELECT DISTINCT site,host,now() FROM checks WHERE site='synthetic';
        COMMIT;""")
    require(sql("SELECT count(*) FROM monitored_hosts WHERE site='synthetic' AND status='enabled'") == str(HOSTS),
            "scale fixture enabled inventory mismatch")
    require(sql("""SELECT count(*) FROM checks WHERE site='synthetic'
        AND (seen<now()-interval '180 seconds' OR state IS DISTINCT FROM 'OK')""") == "0",
            "scale fixture freshness or initial state mismatch")
    sql("ANALYZE monitored_hosts; ANALYZE checks")


def exercise(port, token, admin, sql, server):
    data_dir = Path(sql("SHOW data_directory"))
    initial_free = shutil.disk_usage(data_dir).free
    require(initial_free >= 12 * GIB, "audit fixture requires at least 12 GiB free")
    require(sql("SELECT count(*) FROM checks") == "0", "expected empty disposable database")
    start = time.monotonic()
    sql("""INSERT INTO checks(site,host,service,value,state,decision)
        SELECT 'synthetic','node-'||lpad(h::text,5,'0'),service,20,'OK','active'
        FROM generate_series(0,9999) h CROSS JOIN
        (VALUES ('CPU'),('Memory'),('Filesystem /')) AS metrics(service)""")
    first, last, count = map(int, sql("SELECT min(id),max(id),count(*) FROM checks").split("|"))
    require(count == SERVICES and last-first+1 == SERVICES, "unexpected fixture check IDs")
    # Seed and compact the oldest sample of each series, before filling the
    # large raw table. The subsequent timestamps are compressed into minutes.
    sql("""INSERT INTO samples(check_id,ts,value,state)
        SELECT id,now()-interval '25 hours',20,'OK' FROM checks""")
    for _ in range(6):
        sql("SELECT compact_samples()")
        if sql("SELECT coalesce(sum(observations),0) FROM sample_rollups") == str(SERVICES):
            break
    else:
        raise RuntimeError("fixture rollups did not converge")
    require(sql("SELECT count(*) FROM samples") == "0", "old fixture samples not compacted")

    for offset in range(first, last+1, BATCH):
        high = min(last, offset+BATCH-1)
        require(shutil.disk_usage(data_dir).free >= 4 * GIB, "low disposable disk space")
        # Real migrated indexes and FK remain enabled, including sample_ms
        # deduplication. No fake report counters or endurance timestamps.
        sql(f"""SET statement_timeout='180s';
            INSERT INTO samples(check_id,ts,value,state,sample_ms)
            SELECT c.id, t.ts, 20, 'OK', (extract(epoch FROM t.ts)*1000)::bigint
            FROM checks c CROSS JOIN generate_series(1,719) n
            CROSS JOIN LATERAL (SELECT date_trunc('second', now()) - n*interval '1 second' AS ts) t
            WHERE c.id BETWEEN {offset} AND {high}""")
        print(json.dumps(dict(profile="sql-scale-seed", services=high-first+1,
                              elapsed_seconds=round(time.monotonic()-start, 3))), flush=True)
    sql("ANALYZE samples")
    sql("ANALYZE sample_rollups")
    seed_seconds = time.monotonic()-start
    begin = time.monotonic()
    observed = final_inventory(sql, HOSTS, ROUNDS)
    audit_seconds = time.monotonic()-begin
    require(audit_seconds <= 125, "scale audit exceeded final audit budget")
    require(observed["raw_samples"] == SERVICES*(ROUNDS-1)
            and observed["rollup_observations"] == SERVICES, "unexpected scale retention split")
    db_bytes = int(sql("SELECT pg_database_size(current_database())"))
    # Populate enabled inventory after the direct SQL history is in place.
    # This is fixture setup, not measured HTTP ingestion.
    publish_inventory(sql)
    mixed_http(port, token, admin, sql, server, data_dir)
    # Total observations remains unchanged, but one series loses one
    # observation and another gains one. The per-series audit must reject it.
    sql("""DELETE FROM sample_rollups
        WHERE check_id=(SELECT min(check_id) FROM sample_rollups);
        UPDATE sample_rollups SET observations=observations+1
        WHERE check_id=(SELECT max(check_id) FROM sample_rollups)""")
    begin = time.monotonic()
    try:
        final_inventory(sql, HOSTS, ROUNDS+1)
    except RuntimeError as error:
        if not str(error).startswith("final inventory differs:"):
            raise
    else:
        raise RuntimeError("balanced loss and duplication escaped the per-series audit")
    rejected_seconds = time.monotonic()-begin
    require(rejected_seconds <= 125, "negative audit exceeded time budget")
    with SERVER.open("rb") as binary:
        digest = hashlib.file_digest(binary, "sha256").hexdigest()
    print(json.dumps(dict(profile="sql-scale-inventory", direct_sql_fixture=True,
                          endurance_24h=False, loss_and_duplicate_rejected=True,
                          server_sha256=digest, runner_logical_cpus=os.cpu_count(),
                          pg_version=sql("SHOW server_version"),
                          seed_seconds=round(seed_seconds, 3), audit_seconds=round(audit_seconds, 3),
                          negative_audit_seconds=round(rejected_seconds, 3), negative_audit_after_http=True,
                          database_bytes_before_http=db_bytes,
                          database_bytes_after_http=int(sql("SELECT pg_database_size(current_database())")),
                          initial_free_bytes=initial_free,
                          final_free_bytes=shutil.disk_usage(data_dir).free, **observed)), flush=True)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        run(Path(directory), exercise)
