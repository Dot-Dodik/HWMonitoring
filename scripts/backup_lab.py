"""Shared deterministic oracles for disposable backup and recovery tests."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.client import HTTPConnection
import json
import re
import subprocess as sp
import time

from benchmark import LOCAL

PSQL = ["psql", "-XqAt", "-v", "ON_ERROR_STOP=1"]
DIGEST_SQL = r"""
SET LOCAL timezone='UTC';
SELECT format(
    'SELECT %L,count(*),encode(sha256(convert_to(coalesce(string_agg(payload,chr(10) ORDER BY payload COLLATE "C"),''''),''UTF8'')),''hex'') FROM (SELECT to_jsonb(t)::text AS payload FROM %I.%I t) rows_to_hash',
    tablename, schemaname, tablename)
FROM pg_tables WHERE schemaname='public' ORDER BY tablename
\gexec
"""
SNAPSHOT = re.compile(r"[0-9A-Fa-f]+-[0-9A-Fa-f]+-[0-9]+")


def query(env, sql):
    return sp.check_output(PSQL + ["-c", sql], env=env, text=True, timeout=30).strip()


def manifest(env, snapshot=None):
    prefix = "BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;\n"
    if snapshot is not None:
        assert SNAPSHOT.fullmatch(snapshot)
        prefix += f"SET TRANSACTION SNAPSHOT '{snapshot}';\n"
    result = sp.check_output(PSQL, env=env, text=True,
                             input=prefix + DIGEST_SQL + "\nCOMMIT;\n", timeout=45)
    rows = result.strip().splitlines()
    assert len(rows) >= 25 and all(re.fullmatch(r"[a-z_][a-z_0-9]*\|[0-9]+\|[0-9a-f]{64}", r)
                                   for r in rows)
    assert len({r.split("|")[0] for r in rows}) == len(rows)
    return result


def stamp_ms():
    return time.time_ns() // 1_000_000


def wave(port, agent, hosts, stamp, value, dense=False):
    headers = {"Authorization": "Bearer " + agent, "Content-Type": "application/json",
               "X-HW-Sample-Ms": str(stamp)}

    def send(n):
        report = dict(site="backuplab", host=f"host-{n:04d}",
                      cpu=value, memory=32, disk=43)
        if dense:
            report["services"] = {f"metric-{i:02d}": value+i
                                  for i in range(7 if n < 5000 else 27)}
        report = json.dumps(report)
        with closing(HTTPConnection(LOCAL, port, timeout=15)) as conn:
            conn.request("POST", "/api/ingest", report, headers)
            res = conn.getresponse()
            res.read()
            assert res.status == 204, (n, res.status)

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(send, hosts))


def inventory(sql):
    return sql("""SELECT (SELECT count(*) FROM monitored_hosts),
        (SELECT count(*) FROM checks WHERE decision='active'),
        (SELECT count(*) FROM samples),
        (SELECT count(DISTINCT (check_id,sample_ms)) FROM samples)""")


def audit(sql, waves):
    # Validate every sample's host, service, timestamp and value against an
    # independent deterministic workload, not merely source/copy equality.
    parts = []
    for lo, hi, stamp, cpu, *mode in waves:
        assert len(mode) <= 1 and (not mode or mode == [True])
        host = "'host-'||lpad(n::text,greatest(4,length(n::text)),'0')"
        parts.append(f"""SELECT {host} AS host,
            service,{stamp}::bigint AS stamp,value::float8
            FROM generate_series({lo},{hi}) n
            CROSS JOIN (VALUES ('CPU',{cpu}),('Memory',32),('Filesystem /',43)) v(service,value)""")
        if mode:
            parts.append(f"""SELECT {host} AS host,
                'metric-'||lpad(i::text,2,'0') AS service,{stamp}::bigint AS stamp,
                ({cpu}+i)::float8 AS value
                FROM generate_series({lo},{hi}) n
                CROSS JOIN LATERAL generate_series(0,CASE WHEN n<5000 THEN 6 ELSE 26 END) i""")
    expected = " UNION ALL ".join(parts)
    assert sql(f"""WITH expected AS ({expected}),
        actual AS (SELECT c.site,c.host,c.service,s.sample_ms,s.value,s.ts,s.state
            FROM samples s JOIN checks c ON c.id=s.check_id)
        SELECT count(*) FROM expected e FULL JOIN actual a
        ON a.host=e.host AND a.service=e.service AND a.sample_ms=e.stamp AND a.site='backuplab'
        WHERE e.host IS NULL OR a.host IS NULL OR a.value IS DISTINCT FROM e.value
        OR a.ts IS DISTINCT FROM to_timestamp(e.stamp/1000.0) OR a.state IS NULL""") == "0"
