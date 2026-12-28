"""Verify retention tiers and archive-weighted XLSX after a disposable DB restore.

A deterministic SQL fixture accelerates historical timestamps, not elapsed time.
No production connection, real-time retention or endurance claim is made.
"""
from contextlib import closing
import hashlib
from http.client import HTTPConnection
from io import BytesIO
import json
import math
from pathlib import Path
import subprocess as sp
import tempfile
import time
from xml.etree import ElementTree
from zipfile import ZipFile

from backup_lab import manifest, query
from benchmark import LOCAL, launch, run
from benchmark_storage import binary_digest

HOSTS = 10000
CHECKS = HOSTS * 3
SERVICES = ("CPU", "Memory", "Filesystem /")
IDENTITIES = """SELECT 'node-'||lpad(n::text,4,'0') AS host,service
    FROM generate_series(0,9999) n
    CROSS JOIN (VALUES ('CPU'),('Memory'),('Filesystem /')) v(service)"""


def seed(sql, anchor):
    sql(f"""BEGIN;
        INSERT INTO monitored_hosts(site,host,last_seen)
        SELECT 'retentionlab','node-'||lpad(n::text,4,'0'),now()
        FROM generate_series(0,9999) n;
        INSERT INTO checks(site,host,service,value,state,decision,unit)
        SELECT 'retentionlab',host,service,15,'OK','active','%'
        FROM ({IDENTITIES}) i;
        INSERT INTO samples(check_id,ts,sample_ms,value,state,unit)
        SELECT c.id,to_timestamp({anchor}+v.delta),({anchor}::bigint+v.delta)*1000,v.value,v.state,v.unit
        FROM checks c CROSS JOIN (VALUES
            (-300,5,'OK','%'),(-120,15,'WARN','%'),
            (-172770,10,'OK','%'),(-172740,20,'OK','%'),
            (-172710,4,'WARN','%'),(-172680,999,'OK','ms'),(-172650,5,NULL,'%'),
            (-3455970,30,'OK','%'),(-3455940,50,'OK','%'),
            (-63071970,60,'OK','%'),(-63071940,80,'OK','%'),
            (-189215970,1000,'OK','%')
        ) v(delta,value,state,unit) WHERE c.site='retentionlab';
        COMMIT;""")


def compact(sql):
    # Each maintenance invocation moves at most 25k per tier. A bounded
    # drain exercises real batching, including five-year expiry.
    for passes in range(1, 41):
        sql("SELECT compact_samples()")
        pending = sql("""SELECT
            (SELECT count(*) FROM samples WHERE ts<now()-interval '24 hours')+
            (SELECT count(*) FROM sample_rollups WHERE
                (resolution=300 AND bucket<=now()-interval '30 days'-interval '5 minutes')
                OR (resolution=3600 AND bucket<=now()-interval '1 year'-interval '1 hour')
                OR (resolution=86400 AND bucket<=now()-interval '5 years'-interval '1 day'))""")
        if pending == "0":
            return passes
    raise AssertionError("retention did not drain within 40 bounded batches")


def audit(sql, anchor, late=False):
    assert sql("""SELECT count(*) FROM monitored_hosts
        WHERE site='retentionlab' AND status='enabled'""") == str(HOSTS)
    assert sql("SELECT count(*) FROM monitored_hosts") == str(HOSTS)
    assert sql(f"""WITH expected AS ({IDENTITIES})
        SELECT count(*) FROM expected e FULL JOIN checks c
        ON c.site='retentionlab' AND c.host=e.host AND c.service=e.service
        WHERE e.host IS NULL OR c.host IS NULL OR c.decision<>'active'
          OR c.unit<>'%' OR c.value IS DISTINCT FROM 15::float8 OR c.state<>'OK'""") == "0"
    assert sql(f"""WITH expected AS (
        SELECT host,service,({anchor}::bigint+delta)*1000 AS stamp,value,state,unit
        FROM ({IDENTITIES}) i CROSS JOIN (VALUES
            (-300,5,'OK','%'),(-120,15,'WARN','%')) v(delta,value,state,unit)
        ), actual AS (
            SELECT c.site,c.host,c.service,s.* FROM samples s JOIN checks c ON c.id=s.check_id
        )
        SELECT count(*) FROM expected e FULL JOIN actual a
        ON a.site='retentionlab' AND a.host=e.host AND a.service=e.service AND a.sample_ms=e.stamp
        WHERE e.host IS NULL OR a.host IS NULL OR a.value IS DISTINCT FROM e.value::float8
           OR a.state IS DISTINCT FROM e.state OR a.unit IS DISTINCT FROM e.unit
           OR a.ts IS DISTINCT FROM to_timestamp(e.stamp/1000.0)""") == "0"
    # Explicit per-key oracle, independent of compact_samples' implementation.
    five = (anchor - 2 * 86400) // 300 * 300
    hour = (anchor - 40 * 86400) // 3600 * 3600
    day = (anchor - 730 * 86400) // 86400 * 86400
    n, total, high = (3, 120, 90) if late else (2, 30, 20)
    assert sql(f"""WITH expected AS (
        SELECT host,service,resolution,bucket,unit,state,n,total,low,high
        FROM ({IDENTITIES}) i CROSS JOIN (VALUES
          (300,{five},'%','OK',{n},{total},10,{high}),
          (300,{five},'%','WARN',1,4,4,4),
          (300,{five},'ms','OK',1,999,999,999),
          (300,{five},'%','UNRATED',1,5,5,5),
          (3600,{hour},'%','OK',2,80,30,50),
          (86400,{day},'%','OK',2,140,60,80)
        ) v(resolution,bucket,unit,state,n,total,low,high)
        ), actual AS (
            SELECT c.site,c.host,c.service,r.* FROM sample_rollups r JOIN checks c ON c.id=r.check_id
        )
        SELECT count(*) FROM expected e FULL JOIN actual a
        ON a.site='retentionlab' AND a.host=e.host AND a.service=e.service
           AND a.resolution=e.resolution AND a.bucket=to_timestamp(e.bucket)
           AND a.unit=e.unit AND a.state=e.state
        WHERE e.host IS NULL OR a.host IS NULL OR a.observations IS DISTINCT FROM e.n
           OR a.total IS DISTINCT FROM e.total OR a.low IS DISTINCT FROM e.low::float8
           OR a.high IS DISTINCT FROM e.high::float8""") == "0"
    assert sql("SELECT count(*) FROM samples") == str(CHECKS*2)
    assert sql("SELECT count(*),sum(observations) FROM sample_rollups") == (
        f"{CHECKS*6}|{CHECKS*(10 if late else 9)}")


def workbook(port, admin, late=False):
    # Verify actual Rust-generated XLSX, not a reconstructed report.
    for host in ("node-0000", "node-5000", "node-9999"):
        path = f"/api/reports/xlsx?site=retentionlab&host={host}&scope=rrd&range=1460d"
        with closing(HTTPConnection(LOCAL, port, timeout=30)) as conn:
            conn.request("GET", path, headers={"Authorization": "Bearer " + admin})
            response = conn.getresponse()
            data = response.read()
            assert response.status == 200, (host, response.status)
        with ZipFile(BytesIO(data)) as book:
            assert book.testzip() is None
            sheet = ElementTree.fromstring(book.read("xl/worksheets/sheet1.xml"))
            header, *rows = sheet.findall(".//{*}row")
            assert [v.text for v in header.findall(".//{*}t")][-3:] == [
                "Last mentah", "Last mentah (UTC)", "Sampel arsip"]
            assert len(rows) == 3
            found = set()
            for row in rows:
                site, name, service, unit = [v.text for v in row.findall(".//{*}t")][:4]
                assert (site, name, unit) == ("retentionlab", host, "%")
                found.add(service)
                values = [float(v.text) for v in row.findall(".//{*}v")]
                expected = [11, 4, 369/11, 90, 15, 9] if late else [10, 4, 279/10, 80, 15, 8]
                assert len(values) == len(expected)
                assert all(math.isclose(a, b, rel_tol=0, abs_tol=1e-8)
                           for a, b in zip(values, expected)), (host, service, values)
            assert found == set(SERVICES)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def exercise(folder, env, port, _agent, admin, sql, server):
    assert env["PGHOST"] == LOCAL and env["PGDATABASE"] == "postgres"
    server_sha = binary_digest(server)
    anchor = int(sql("SELECT extract(epoch FROM date_trunc('hour',now()))::bigint"))
    seed(sql, anchor)
    passes = compact(sql)
    audit(sql, anchor)
    workbook(port, admin)
    source = manifest(env)
    backup = folder / "retention.dump"
    started = time.monotonic()
    sp.run(["pg_dump", "-Fc", "-f", backup], check=True, env=env, timeout=120)
    backup_seconds = time.monotonic() - started
    archive_sha = digest(backup)
    sql("CREATE DATABASE candidate_restore TEMPLATE template0")
    restored = dict(env, PGDATABASE="candidate_restore")
    started = time.monotonic()
    sp.run(["pg_restore", "--single-transaction", "--exit-on-error", "-d", "candidate_restore", backup],
           check=True, env=restored, timeout=120)
    assert manifest(restored) == source
    restore_seconds = time.monotonic() - started

    def copy_sql(statement):
        return query(restored, statement)

    def copy_exercise(copy_port, _agent, copy_admin, _sql, copy_server):
        assert binary_digest(copy_server) == server_sha
        audit(copy_sql, anchor)
        workbook(copy_port, copy_admin)
        stamp = anchor - 172800 + 180
        copy_sql(f"""INSERT INTO samples(check_id,ts,sample_ms,value,state,unit)
            SELECT id,to_timestamp({stamp}),{stamp}::bigint*1000,90,'OK','%'
            FROM checks WHERE site='retentionlab'""")
        copy_passes = compact(copy_sql)
        audit(copy_sql, anchor, late=True)
        before = manifest(restored)
        copy_sql("SELECT compact_samples(); SELECT compact_samples()")
        audit(copy_sql, anchor, late=True)
        assert manifest(restored) == before
        workbook(copy_port, copy_admin, late=True)
        return copy_passes

    copy_passes = launch(restored, copy_sql, copy_exercise)
    audit(sql, anchor)
    assert manifest(env) == source
    assert digest(backup) == archive_sha
    assert binary_digest(server) == server_sha
    print(json.dumps(dict(profile="retention-tier-restore", hosts=HOSTS, active_checks=CHECKS,
        seeded_samples=CHECKS*12, expired_observations=CHECKS, raw_samples=CHECKS*2,
        archive_rows=CHECKS*6, archive_observations=CHECKS*9, retained_observations=CHECKS*11,
        restored_late_observations=CHECKS, restored_archive_observations=CHECKS*10,
        full_table_hashes_match=True, exact_tier_oracle=True, weighted_xlsx_verified=True,
        late_merge_idempotent=True, source_and_archive_unchanged=True,
        compact_passes=passes, restored_compact_passes=copy_passes,
        backup_seconds=round(backup_seconds, 3), restore_verify_seconds=round(restore_seconds, 3),
        archive_sha256=archive_sha, server_binary_sha256=server_sha,
        fixture_sql=True, real_time_retention=False, full_vm_restore=False,
        endurance_24h=False)), flush=True)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="hwmon-retention-restore-") as directory:
        run(Path(directory), exercise_with_env=exercise)
