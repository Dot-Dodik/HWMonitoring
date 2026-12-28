"""Fleet storage-failure acceptance using SQLSTATE 53100, not a physical disk test."""
import json
import math
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.client import HTTPConnection

LOCAL = "127.0.0.1"
NODES = 1000
SEEDED = 500
CLIENTS = 8
MARKER = b"private-storage-fleet-fixture"


def report(port, agent, i, stamp, cpu, expected=204, replay=False):
    assert type(i) is int and 0 <= i < NODES
    payload = dict(site="storagelab", host=f"storage-{i:04d}",
                   cpu=cpu + i % 10, memory=30 + i // 10 % 10, disk=i // 100)
    headers = {"Authorization": "Bearer " + agent, "Content-Type": "application/json",
               "x-hw-sample-ms": str(stamp)}
    started = time.perf_counter()
    with closing(HTTPConnection(LOCAL, port, timeout=30)) as conn:
        conn.request("POST", "/api/replay" if replay else "/api/ingest",
                     json.dumps(payload), headers)
        response = conn.getresponse()
        body = response.read(65537)
        assert len(body) <= 65536, "oversized synthetic response"
        if response.status != expected or MARKER in body:
            raise RuntimeError(f"storage fixture {i}: expected {expected}, got {response.status}")
    return (time.perf_counter() - started) * 1000


def audit(sql, stamp, cpu, count, historical=False):
    """Independent expected per-host/service values and timestamp, including duplicates."""
    assert count in (SEEDED, NODES)
    assert sql(f"""WITH expected AS (
      SELECT 'storage-'||lpad(i::text,4,'0') host,service,
        CASE service WHEN 'CPU' THEN {cpu}+i%10
          WHEN 'Memory' THEN 30+(i/10)%10 ELSE i/100 END value
      FROM generate_series(0,{count-1}) i
      CROSS JOIN (VALUES ('CPU'),('Memory'),('Filesystem /')) v(service)
    ), actual AS (
      SELECT c.host,c.service,c.site,s.value,s.state,s.ts
      FROM samples s JOIN checks c ON c.id=s.check_id WHERE s.sample_ms={stamp}
    )
    SELECT count(*) FROM expected e FULL JOIN actual a USING(host,service)
    WHERE e.host IS NULL OR a.host IS NULL OR a.site<>'storagelab'
       OR a.value IS DISTINCT FROM e.value::float8
       OR a.ts IS DISTINCT FROM to_timestamp({stamp}::bigint/1000.0)
       OR (a.state IS NULL) IS DISTINCT FROM {str(historical).lower()}""") == "0"
    assert sql(f"""SELECT count(*),count(DISTINCT (check_id,sample_ms))
        FROM samples WHERE sample_ms={stamp}""") == f"{count*3}|{count*3}"


def history_digest(sql, stamp):
    result = sql(f"""SELECT encode(sha256(convert_to(string_agg(to_jsonb(s)::text,
        chr(10) ORDER BY s.check_id),'UTF8')),'hex') FROM samples s WHERE sample_ms={stamp}""")
    assert len(result) == 64 and all(c in "0123456789abcdef" for c in result)
    return result


def dashboard(port, admin, count):
    with closing(HTTPConnection(LOCAL, port, timeout=30)) as conn:
        conn.request("GET", "/api/dashboard?site=storagelab",
                     headers={"Authorization": "Bearer " + admin})
        res = conn.getresponse()
        assert res.status == 200
        body = res.read(262145)
        assert len(body) <= 262144
        data = json.loads(body)
        assert data["hosts"] == count and data["matches"] == count * 3


def percentile95(values):
    return round(sorted(values)[math.ceil(.95 * len(values))-1], 3)


def storage_fleet_lab(port, agent, admin, sql, server):
    """Called by benchmark.run() only, on its newly initialized loopback cluster."""
    from benchmark import live_state

    assert sql("SELECT count(*) FROM monitored_hosts") == "0"
    now = int(time.time() * 1000)
    seed, failed = now - 20000, now - 10000
    with ThreadPoolExecutor(CLIENTS) as pool:
        list(pool.map(lambda i: report(port, agent, i, seed, 20), range(SEEDED)))
        audit(sql, seed, 20, SEEDED)
        sql("UPDATE checks SET ack='storage-fleet-fixture' WHERE service='CPU'")
        before = live_state(sql)
        digest = history_digest(sql, seed)
        dashboard(port, admin, SEEDED)
        sql("""CREATE FUNCTION reject_fleet_sample() RETURNS trigger LANGUAGE plpgsql AS $fault$
          BEGIN
            RAISE EXCEPTION USING ERRCODE='53100', MESSAGE='private-storage-fleet-fixture';
          END; $fault$;
          CREATE TRIGGER fleet_write_fault AFTER INSERT ON samples
            FOR EACH ROW EXECUTE FUNCTION reject_fleet_sample();""")
        try:
            started = time.perf_counter()
            refused = list(pool.map(lambda i: report(port, agent, i, failed, 90, expected=503),
                                    range(NODES)))
            fault_seconds = time.perf_counter() - started
            assert len(refused) == NODES
            # All 500 existing host updates and 500 new registrations must roll back,
            # including events/notification/queue counts and previously committed samples.
            assert live_state(sql) == before
            assert sql("SELECT count(*) FROM samples") == str(SEEDED * 3)
            assert sql(f"SELECT count(*) FROM samples WHERE sample_ms={failed}") == "0"
            audit(sql, seed, 20, SEEDED)
            assert history_digest(sql, seed) == digest
            dashboard(port, admin, SEEDED)
            assert server.poll() is None
        finally:
            sql("DROP TRIGGER fleet_write_fault ON samples; DROP FUNCTION reject_fleet_sample()")
        repaired = time.perf_counter()
        newer = int(time.time() * 1000)
        assert newer > failed
        recovered = list(pool.map(lambda i: report(port, agent, i, newer, 40), range(NODES)))
        audit(sql, newer, 40, NODES)
        assert sql("SELECT count(*) FROM monitored_hosts") == str(NODES)
        assert sql("SELECT count(*) FROM checks") == str(NODES * 3)
        assert sql(f"""SELECT count(*) FROM checks c JOIN samples s ON s.check_id=c.id
          WHERE s.sample_ms={newer} AND c.value=s.value AND c.state=s.state
            AND c.decision='active'""") == str(NODES * 3)
        dashboard(port, admin, NODES)
        sql("UPDATE checks SET ack='storage-fleet-recovered' WHERE service='CPU'")
        current = live_state(sql)
        new_digest = history_digest(sql, newer)
        for _ in range(2):
            list(pool.map(lambda i: report(port, agent, i, failed, 90, replay=True),
                          range(NODES)))
            audit(sql, failed, 90, NODES, historical=True)
            audit(sql, seed, 20, SEEDED)
            audit(sql, newer, 40, NODES)
            assert history_digest(sql, seed) == digest
            assert history_digest(sql, newer) == new_digest
            assert live_state(sql) == current
            assert sql("SELECT count(*) FROM samples") == str((SEEDED+2*NODES)*3)
        assert server.poll() is None
        print(json.dumps(dict(profile="simulated-storage-fleet", hosts=NODES,
            seeded_hosts=SEEDED, failed_existing=SEEDED, failed_new=NODES-SEEDED,
            http_503=len(refused), recovery_http_204=len(recovered),
            replay_http_204=2*NODES, samples=(SEEDED+2*NODES)*3,
            fault_seconds=round(fault_seconds,3),
            fault_p95_ms=percentile95(refused), recovery_p95_ms=percentile95(recovered),
            recovery_with_replay_and_audit_seconds=round(time.perf_counter()-repaired,3),
            failed_wave_absent_before_repair=True, existing_history_unchanged=True,
            recovered_live_state_unchanged_by_replay=True, physical_disk_full=False,
            endurance_24h=False)), flush=True)
