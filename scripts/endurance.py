"""Continuous lab test using a disposable database and local release server."""
import argparse
import hashlib
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timezone
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import secrets
import shutil
import tempfile
import time

from benchmark import LOCAL, SERVER, run


def emit(event, **fields):
    print(json.dumps(dict(event=event, utc=datetime.now(timezone.utc).isoformat(), **fields)),
          flush=True)


def binary_signature(path):
    stat = path.stat()
    return (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns)


def check_binary_identity(expected, running, signature):
    if binary_signature(expected) != signature or binary_signature(running) != signature:
        raise RuntimeError("server executable identity changed")


def running_digest(expected, running, signature):
    # Hash the executable of the running process, not a replacement at its path.
    check_binary_identity(expected, running, signature)
    digest = hashlib.sha256()
    with running.open("rb") as binary:
        for part in iter(lambda: binary.read(1024 * 1024), b""):
            digest.update(part)
    check_binary_identity(expected, running, signature)
    return digest.hexdigest()


def memory_fields(path):
    return {line.split(":", 1)[0]: int(line.split()[1])
            for line in path.read_text().splitlines()
            if line.startswith(("VmRSS:", "MemTotal:", "MemAvailable:"))}


def server_memory(status_path, previous_peak):
    # Linux procfs RSS/HWM counters are approximate and can regress slightly
    # between reads. Preserve both raw observations and report the cumulative
    # maximum of observed values for this verified executable/process only.
    fields = {line.split()[0]: int(line.split()[1])
              for line in status_path.read_text().splitlines()
              if line.startswith(("VmHWM:", "VmRSS:"))}
    hwm, rss = fields["VmHWM:"], fields["VmRSS:"]
    if hwm <= 0 or rss <= 0 or type(previous_peak) is not int or previous_peak < 0:
        raise RuntimeError("invalid server memory observation")
    return dict(server_kernel_hwm_kib=hwm, server_rss_kib=rss,
                server_peak_kib=max(previous_peak, hwm, rss))


def lab_resources(sql, data_dir, proc=Path("/proc")):
    # The SQL callback belongs to benchmark.run's disposable loopback cluster.
    # Summed RSS can count shared pages repeatedly and is not physical RAM usage.
    pids = {int(pid) for pid in sql(
        "SELECT pid FROM pg_stat_activity WHERE pid<>pg_backend_pid()").splitlines()}
    total, sampled = 0, 0
    for pid in pids:
        try:
            rss = memory_fields(proc / str(pid) / "status")["VmRSS"]
        except (FileNotFoundError, PermissionError, KeyError):
            # A backend can exit between the query and the process snapshot.
            continue
        if rss > 0:
            total += rss
            sampled += 1
    system = memory_fields(proc / "meminfo")
    if not sampled or not 0 <= system["MemAvailable"] <= system["MemTotal"] or system["MemTotal"] <= 0:
        raise RuntimeError("missing or inconsistent lab resource measurement")
    return dict(postgres_backend_rss_kib_sum=total, postgres_backends_sampled=sampled,
                postgres_backends_observed=len(pids), runner_ram_kib=system["MemTotal"],
                runner_available_kib=system["MemAvailable"],
                free_bytes=shutil.disk_usage(data_dir).free)


def cpu_counters(pid, proc=Path("/proc")):
    # Linux aggregate CPU counters. Guest ticks are already in user/nice.
    fields = (proc / "stat").read_text().splitlines()[0].split()
    if fields[0] != "cpu" or len(fields) < 9:
        raise RuntimeError("missing aggregate CPU counters")
    ticks = [int(value) for value in fields[1:9]]
    total = sum(ticks)
    busy = total - ticks[3] - ticks[4]  # exclude idle and iowait
    # comm may contain whitespace and parentheses. Split after its last ')'.
    tail = (proc / str(pid) / "stat").read_text().rpartition(")")[2].split()
    if len(tail) < 20:
        raise RuntimeError("missing process CPU counters")
    user, system, started = (int(tail[i]) for i in (11, 12, 19))
    if min(ticks + [user, system]) < 0 or total <= 0 or started <= 0:
        raise RuntimeError("invalid CPU counters")
    return dict(runner_cpu_total_ticks=total, runner_cpu_busy_ticks=busy,
                server_cpu_ticks=user + system, server_start_ticks=started)


def check_cpu_progress(previous, current, final=False):
    total, busy, server = (current[field] - previous[field] for field in
                           ("runner_cpu_total_ticks", "runner_cpu_busy_ticks", "server_cpu_ticks"))
    if (current["server_start_ticks"] != previous["server_start_ticks"]
            or not (total > 0 or final and total == 0)
            or not 0 <= busy <= total or server < 0):
        raise RuntimeError("CPU counters or server process identity changed")


def final_inventory(sql, hosts, rounds):
    """Audit raw and archived observations in one consistent disposable DB snapshot."""
    observed = sql("""SET statement_timeout = '120s';
        WITH contributions AS (
            SELECT check_id, count(*) AS raw_n, 0::bigint AS rollup_n
            FROM samples GROUP BY check_id
            UNION ALL
            SELECT check_id, 0::bigint, sum(observations)::bigint
            FROM sample_rollups GROUP BY check_id
        ), per_check AS (
            SELECT check_id, sum(raw_n) AS raw_n, sum(rollup_n) AS rollup_n
            FROM contributions GROUP BY check_id
        )
        SELECT count(*), count(DISTINCT c.host),
            count(*) FILTER (WHERE c.site='synthetic' AND c.decision='active'),
            coalesce(sum(p.raw_n+p.rollup_n),0),
            coalesce(min(coalesce(p.raw_n+p.rollup_n,0)),0),
            coalesce(max(coalesce(p.raw_n+p.rollup_n,0)),0),
            coalesce(sum(p.raw_n),0), coalesce(sum(p.rollup_n),0)
        FROM checks c FULL JOIN per_check p ON p.check_id=c.id""")
    expected = (hosts*3, hosts, hosts*3, hosts*3*rounds, rounds, rounds)
    try:
        values = tuple(int(value) for value in observed.split("|"))
    except ValueError as error:
        raise RuntimeError("invalid final inventory result") from error
    if (len(values) != 8 or values[:6] != expected or min(values[6:]) < 0
            or sum(values[6:]) != expected[3]):
        raise RuntimeError(f"final inventory differs: {values}, expected {expected} and matching split")
    return dict(zip(("checks", "hosts", "active_checks", "samples",
                     "min_samples_per_check", "max_samples_per_check",
                     "raw_samples", "rollup_observations"), values))


def test(port, token, admin, sql, server, short):
    hosts, interval, rounds = (100, 4, 3) if short else (10_000, 120, 720)
    batch = 100
    batches = hosts // batch
    mode = "smoke" if short else "24h"
    headers = {"Authorization": "Bearer " + token, "Content-Type": "application/json"}
    accepted = 0
    run_id = secrets.token_hex(16)
    running = Path(f"/proc/{server.pid}/exe")
    signature = binary_signature(SERVER)
    digest = running_digest(SERVER, running, signature)
    data_dir = Path(sql("SHOW data_directory"))
    cpu_count = os.cpu_count()
    if not cpu_count:
        raise RuntimeError("missing runner CPU count")
    hz = os.sysconf("SC_CLK_TCK")
    if hz <= 0:
        raise RuntimeError("missing CPU tick frequency")
    initial_cpu = previous_cpu = cpu_counters(server.pid)
    start = time.monotonic()

    # Use full-width host suffixes so substring searches match one host.
    def probe_index(cycle):
        return hosts - 1 - cycle % (hosts * 9 // 10)

    def send(offset, cycle):
        payload = json.dumps(dict(site="synthetic", host=f"node-{offset}", cpu=20 + cycle % 50,
                                  memory=55, disk=37))
        then = time.monotonic()
        with closing(HTTPConnection(LOCAL, port, timeout=10)) as conn:
            conn.request("POST", "/api/ingest", payload, headers)
            res = conn.getresponse()
            res.read()
            if res.status != 204:
                raise RuntimeError(f"ingest HTTP {res.status}")
        ack = time.monotonic()
        ingest_ms = (ack - then) * 1000
        if offset != probe_index(cycle):
            return ingest_ms, None
        path = f"/api/dashboard?site=synthetic&q=node-{offset}%20CPU"
        with closing(HTTPConnection(LOCAL, port, timeout=10)) as conn:
            conn.request("GET", path, headers={"Authorization": "Bearer " + admin})
            response = conn.getresponse()
            if response.status != 200:
                raise RuntimeError(f"visibility probe HTTP {response.status}")
            data = json.load(response)
        end = time.monotonic()
        if data["matches"] != 1 or len(data["rows"]) != 1:
            raise RuntimeError("ambiguous CPU probe")
        row = data["rows"][0]
        if (row["host"], row["service"], row["value"]) != (f"node-{offset}", "CPU", 20 + cycle % 50):
            raise RuntimeError("stale or incorrect CPU probe")
        return ingest_ms, dict(host=offset, ingest_ms=round(ingest_ms, 3),
                               search_ms=round((end - ack) * 1000, 3),
                               visible_ms=round((end - then) * 1000, 3))

    def wait(deadline):
        gap = deadline - time.monotonic()
        if gap < -min(15, interval):
            raise RuntimeError("missed scheduled batch")
        if gap > 0:
            time.sleep(gap)
        if time.monotonic() - deadline > min(15, interval):
            raise RuntimeError("clock gap during test")
        if server.poll() is not None:
            raise RuntimeError("server stopped")

    emit("start", run_id=run_id, mode=mode, hosts=hosts, interval=interval, rounds=rounds,
         server_sha256=digest, binary_identity="proc-exe-v1", running_server_sha256=digest,
         metrics_per_host=3, batch=batch, visibility_probe="cpu-v1",
         telemetry="p99-rss-v1", memory_telemetry="observed-peak-v1", lab_telemetry="postgres-rss-v1",
         runner_logical_cpus=cpu_count, cpu_telemetry="proc-cpu-v1",
         cpu_ticks_per_second=hz, final_inventory="retained-series-v2", **initial_cpu)
    observed_peak = 0
    with ThreadPoolExecutor(12) as workers:
        for cycle in range(rounds):
            # Use database time so client clock skew cannot hide missing samples.
            boundary = sql("SELECT extract(epoch FROM clock_timestamp())")
            times, probes = [], []
            for part in range(batches):
                wait(start + interval * (cycle + part / batches))
                first = part * batch
                for latency, probe in workers.map(lambda i: send(i, cycle), range(first, first + batch)):
                    times.append(latency)
                    if probe is not None:
                        probes.append(probe)
            if len(probes) != 1:
                raise RuntimeError("expected one CPU visibility probe per round")
            accepted += len(times)
            times.sort()
            check = sql("""SELECT count(*), count(distinct host),
                count(*) filter (where state <> 'OK' or seen < now()-interval '180 seconds')
                FROM checks WHERE site='synthetic' AND decision='active'""")
            if check != f"{hosts*3}|{hosts}|0":
                raise RuntimeError(f"inconsistent inventory {check}")
            observed = sql(f"""SELECT count(*),count(DISTINCT c.id),
                    count(*) FILTER (WHERE s.value IS DISTINCT FROM c.value)
                FROM samples s JOIN checks c ON c.id=s.check_id
                WHERE c.site='synthetic' AND s.ts>=to_timestamp({boundary})""")
            if observed != f"{hosts*3}|{hosts*3}|0":
                raise RuntimeError(f"missing, duplicated or stale samples: {observed}")
            with closing(HTTPConnection(LOCAL, port, timeout=10)) as conn:
                conn.request("GET", "/api/dashboard?site=synthetic",
                             headers={"Authorization": "Bearer " + admin})
                res = conn.getresponse()
                if res.status != 200 or json.load(res)["matches"] != hosts * 3:
                    raise RuntimeError("dashboard mismatch")
            resources = lab_resources(sql, data_dir)
            if resources["free_bytes"] < 1024 ** 3:
                raise RuntimeError("low space on disposable volume")
            memory = server_memory(Path(f"/proc/{server.pid}/status"), observed_peak)
            observed_peak = memory["server_peak_kib"]
            check_binary_identity(SERVER, running, signature)
            cpu = cpu_counters(server.pid)
            check_cpu_progress(previous_cpu, cpu)
            previous_cpu = cpu
            emit("round", **cpu, **memory, p99_ms=round(times[hosts*99//100-1], 2), run_id=run_id, probe=probes[0], verified_samples=accepted*3, **resources, mode=mode, number=cycle+1, accepted=accepted,
                 elapsed=round(time.monotonic()-start, 3), p95_ms=round(times[hosts*95//100-1], 2),
                 max_ms=round(times[-1], 2), database_bytes=int(sql("SELECT pg_database_size(current_database())")))
    wait(start + interval * rounds)
    final_cpu = cpu_counters(server.pid)
    check_cpu_progress(previous_cpu, final_cpu, final=True)
    elapsed = time.monotonic() - start
    if elapsed < interval * rounds or accepted != hosts * rounds or sql("SELECT 1") != "1":
        raise RuntimeError("incomplete run")
    audit_start = time.monotonic()
    inventory = final_inventory(sql, hosts, rounds)
    audit_seconds = time.monotonic() - audit_start
    if audit_seconds > 125:
        raise RuntimeError("final inventory audit exceeded time budget")
    final_digest = running_digest(SERVER, running, signature)
    if final_digest != digest:
        raise RuntimeError("server executable digest changed")
    return dict(mode=mode, run_id=run_id, verified_samples=accepted*3, seconds=elapsed,
                accepted=accepted, hosts=hosts, rounds=rounds, running_server_sha256=final_digest,
                final_inventory=inventory, audit_seconds=audit_seconds, **final_cpu)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["smoke", "24h"])
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        result = run(Path(directory), lambda *params: test(*params, args.mode == "smoke"))
    emit("passed", **result)
