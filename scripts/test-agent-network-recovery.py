"""Exercise the native agent backlog across a refused loopback connection."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer
from functools import partial
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time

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


def fleet_exercise(port, agent, _admin, sql, server, *, host_count=100, fault=True, cadence=False):
    """Run pinned native agents in bounded waves; fault mode also exercises the real spool."""
    assert (host_count, fault) in ((100, True), (1000, True), (10000, False), (10000, True))
    assert not cadence or (host_count == 10000 and not fault)
    from benchmark_storage import binary_digest, state_digest

    hosts = [f"spool-{i:04d}" for i in range(host_count)]
    lost_hosts = set(hosts[::2]) if fault else set()
    large_fault = fault and host_count == 10000
    natural_stale = not fault or large_fault
    clients = 128 if cadence or large_fault else 10 if host_count == 100 else 20
    rounds = 2 if cadence else 1
    upstream_limit = min(clients, 48)
    launched = inflight = peak_inflight = 0
    site = "spoollab"
    build_profile = "debug" if host_count == 100 else "release"
    executable = Path("target") / build_profile / "agent"
    executable = executable.resolve(strict=True)
    server_sha = binary_digest(server)
    forwarded = {host: [] for host in hosts}
    lost = set()
    lock = threading.Lock()
    upstream = threading.BoundedSemaphore(upstream_limit)
    upstream_active = peak_upstream = 0
    receipts = {host: [] for host in hosts}
    wave_starts, wave_metrics = [], []
    offline_wave_seconds = []
    retry_wave_seconds = None
    replay_receipts = []
    second_wave_receipts = []
    mixed_read_metrics = None
    probe_thresholds = list(range(250, 9750, 475))
    probe_ready = [threading.Event() for _ in probe_thresholds]

    def send(path, body, stamp):
        nonlocal upstream_active, peak_upstream
        # The relay bounds concurrent requests below the server's 64 slots.
        # Queueing is part of the measured report wave; no retry hides errors.
        with upstream:
            with lock:
                upstream_active += 1
                peak_upstream = max(peak_upstream, upstream_active)
            try:
                with closing(HTTPConnection(LOCAL, port, timeout=10)) as conn:
                    conn.request("POST", path, body, {
                        "Authorization": "Bearer " + agent, "Content-Type": "application/json",
                        "X-HW-Sample-Ms": str(stamp)})
                    response = conn.getresponse()
                    response.read()
                    return response.status
            finally:
                with lock:
                    upstream_active -= 1

    def percentile(samples, fraction):
        assert samples
        return round(sorted(samples)[math.ceil(fraction * len(samples)) - 1], 3)

    def concurrent_native_reads(done):
        """Probe real 204 receipts during the second native wave."""
        from benchmark_workbook import audit_workbook

        groups = []
        all_timings = {label: [] for label in ("dashboard", "host_list", "host_filter",
                                               "exact_search", "visible", "xlsx")}
        windows = {label: [] for label in ("dashboard", "host_list", "host_filter", "exact_search", "xlsx")}
        rows_verified = 0
        events_verified = 0
        historical_events_verified = 0
        workbook_hosts = set()

        def get(path, label):
            started = time.perf_counter()
            with closing(HTTPConnection(LOCAL, port, timeout=30)) as conn:
                conn.request("GET", "/api/" + path,
                             headers={"Authorization": "Bearer " + _admin})
                response = conn.getresponse()
                assert response.status == 200, (label, response.status)
                payload = response.read()
            ended = time.perf_counter()
            all_timings[label].append((ended-started)*1000)
            windows[label].append((started, ended))
            return payload, ended

        # The first wave already created all hosts. Probe once per roughly
        # 500 actual receipts in wave two; select only hosts whose new
        # reports have committed, so the expected usage values are exact.
        for threshold, ready in zip(probe_thresholds, probe_ready):
            deadline = time.monotonic() + 150
            while True:
                with lock:
                    if len(second_wave_receipts) >= threshold:
                        selected = list(second_wave_receipts[threshold-20:threshold])
                        break
                assert not done.is_set() and time.monotonic() < deadline, ("probe threshold", threshold)
                time.sleep(.025)
            assert len(selected) == 20
            host, _stamp, body, relay_started, _received = selected[-1]
            group_started = time.perf_counter()
            ready.set()
            data = json.loads(body)
            result, visible_at = get("dashboard?site=spoollab&q=" + host + "%20CPU", "exact_search")
            result = json.loads(result)
            row, = result["rows"]
            assert result["matches"] == 1 and row["host"] == host and row["site"] == site
            assert row["service"] == "CPU" and row["value"] == data["cpu"]
            all_timings["visible"].append((visible_at-relay_started)*1000)

            # Require a new actual committed ingestion inside the group
            # before issuing the remaining reads. No receipt is fabricated,
            # delayed by the relay, or inferred from an idle process.
            while True:
                with lock:
                    if len(second_wave_receipts) > threshold:
                        break
                assert not done.is_set() and time.monotonic() < deadline, ("overlap receipt", threshold)
                time.sleep(.025)

            result = json.loads(get("dashboard?site=spoollab", "dashboard")[0])
            assert (result["hosts"], result["matches"], len(result["rows"])) == (host_count, host_count*3, 50)
            page = int(host.rsplit("-",1)[1]) // 50
            result = json.loads(get(f"hosts?site=spoollab&status=enabled&page={page}", "host_list")[0])
            assert [r["host"] for r in result] == hosts[page*50:page*50+51]
            assert all(r["site"] == site for r in result)
            result = json.loads(get("hosts?site=spoollab&q=" + host, "host_filter")[0])
            assert len(result) == 1 and result[0]["host"] == host and result[0]["site"] == site

            expected = {}
            historical_services = set()
            for selected_host, _, selected_body, _, _ in selected:
                payload = json.loads(selected_body)
                assert payload["host"] == selected_host and payload["site"] == site
                for service, field in (("CPU", "cpu"), ("Memory", "memory"), ("Filesystem /", "disk")):
                    expected[(site, selected_host, service)] = {float(payload[field])}
                with lock:
                    first_payload = json.loads(forwarded[selected_host][0][2])
                # Both native receipts define discovery candidates. They
                # must stay absent from live/SLA rows, while the report's
                # documented historical event sheet includes their events.
                historical_services.update((site, selected_host, svc)
                    for svc in set(first_payload["services"]) | set(payload["services"]))
            assert len(expected) == 60
            chosen = {r[0] for r in selected}
            assert len(chosen) == 20 and workbook_hosts.isdisjoint(chosen)
            workbook_hosts.update(chosen)
            names = ",".join(r[0] for r in selected)
            host_literals = ",".join(f"'{h}'" for h in sorted(chosen))

            def event_oracle():
                # All selected hosts have completed their second report
                # and will receive no further writes in this wave.
                return json.loads(sql(f"""SELECT coalesce(json_agg(json_build_array(
                        c.site,c.host,c.service,e.state,
                        to_char(e.ts AT TIME ZONE 'UTC','YYYY-MM-DD HH24:MI:SS'),
                        CASE e.note WHEN 'Discovered' THEN 'Discovery'
                            WHEN 'State changed' THEN 'Status' WHEN 'ACK removed' THEN 'ACK removed'
                            ELSE 'Other' END) ORDER BY e.id),'[]'::json)
                        FROM events e JOIN checks c ON c.id=e.check_id
                        WHERE c.site='spoollab' AND c.host IN ({host_literals})"""))

            events = event_oracle()
            workbook, group_ended = get("reports/xlsx?scope=full&site=spoollab&hosts=" + names, "xlsx")
            assert event_oracle() == events, "selected committed host events changed during export"
            rows_verified += audit_workbook(workbook, expected, site=site, native_float=True,
                                            historical_services=historical_services, expected_events=events)
            events_verified += len(events)
            historical_events_verified += sum(tuple(event[:3]) in historical_services for event in events)
            groups.append((group_started, group_ended))
        assert len(groups) == 20 and rows_verified == 1200 and len(workbook_hosts) == 400
        return groups, all_timings, windows, rows_verified, events_verified, historical_events_verified

    class Relay(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            length = int(self.headers["Content-Length"])
            assert 0 < length <= 16384
            body = self.rfile.read(length)
            stamp = int(self.headers["X-HW-Sample-Ms"])
            data = json.loads(body)
            host = data["host"]
            assert self.path in ("/api/ingest", "/api/replay")
            assert host in forwarded and data["site"] == site
            assert self.headers["Authorization"] == "Bearer " + agent
            started = time.perf_counter()
            status = send(self.path, body, stamp)
            elapsed_ms = (time.perf_counter() - started) * 1000
            with lock:
                forwarded[host].append((self.path, stamp, body, status))
                if self.path == "/api/ingest":
                    receipts[host].append(elapsed_ms)
                    if cadence and len(receipts[host]) == 2:
                        assert status == 204
                        second_wave_receipts.append((host, stamp, body, started, time.perf_counter()))
                else:
                    replay_receipts.append(elapsed_ms)
                if self.path == "/api/replay" and status == 204 and host in lost_hosts and host not in lost:
                    lost.add(host)
                    self.close_connection = True
                    return
            self.send_response(status)
            self.end_headers()

    class FleetRelay(ThreadingHTTPServer):
        request_queue_size = 256

    with executable.open("rb") as agent_file, tempfile.TemporaryDirectory() as folder, FleetRelay(
        (LOCAL, 0), Relay, bind_and_activate=False
    ) as relay, ThreadPoolExecutor(max_workers=clients) as pool:
        relay.server_bind()
        # A short-lived process can exit (or be observed while exec is still
        # completing) before a parent-side /proc/<pid>/exe lookup. Instead
        # execute the exact open ELF descriptor; keep it alive across the
        # fleet, and verify its bytes again before closing it.
        agent_fd = agent_file.fileno()
        assert agent_file.read(4) == b"\x7fELF"
        agent_file.seek(0)
        agent_sha = hashlib.file_digest(agent_file, "sha256").hexdigest()
        pinned_executable = f"/proc/self/fd/{agent_fd}"

        def buffer(host):
            return Path(folder) / f"site-{site}" / f"host-{host}"

        def queued(host):
            files = sorted(buffer(host).glob("*.json"), key=lambda f: int(f.stem))
            assert not list(buffer(host).glob("*.tmp"))
            return [(int(f.stem), f.read_bytes()) for f in files]

        def launch(host, expected_success):
            nonlocal launched, inflight, peak_inflight
            env = dict(PATH=os.environ["PATH"], AGENT_PROTOCOL="1", SITE=site,
                       MONITOR_HOST=host, AGENT_TOKEN=agent, BUFFER_DIR=folder,
                       SERVER_ADDR=f"{LOCAL}:{relay.server_port}")
            with subprocess.Popen([executable, "--once"], executable=pinned_executable,
                                  pass_fds=(agent_fd,), env=env,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as proc:
                with lock:
                    launched += 1
                    inflight += 1
                    peak_inflight = max(peak_inflight, inflight)
                try:
                    result = proc.wait(timeout=30)
                    assert (result == 0) == expected_success, (host, result)
                finally:
                    if proc.poll() is None:
                        proc.kill()
                    with lock:
                        inflight -= 1

        start = time.monotonic()
        if fault:
            for count in (1, 2):
                wave_started = time.monotonic()
                list(pool.map(lambda h: launch(h, False), hosts))
                offline_wave_seconds.append(round(time.monotonic() - wave_started, 3))
                assert all(len(queued(h)) == count for h in hosts)
        backlog = {host: queued(host) for host in hosts}
        if fault:
            assert all(items[0][0] < items[1][0] for items in backlog.values())
        else:
            assert all(not items for items in backlog.values())
        assert sql("SELECT count(*) FROM samples") == "0"
        assert sql("SELECT count(*) FROM monitored_hosts") == "0"
        refused_seconds = time.monotonic() - start
        relay.server_activate()
        worker = threading.Thread(target=relay.serve_forever)
        worker.start()
        try:
            recovered = time.monotonic()
            for ordinal in range(rounds):
                if ordinal:
                    # This is the actual laboratory scheduling interval,
                    # not an artificial acceleration or endurance substitute.
                    delay = 120 - (time.monotonic() - wave_starts[-1])
                    if delay > 0:
                        time.sleep(delay)
                wave_starts.append(time.monotonic())
                if cadence and ordinal == 1:
                    # Separate probe worker, not a slot from the agent pool.
                    done = threading.Event()
                    with ThreadPoolExecutor(max_workers=1) as reader:
                        probe = reader.submit(concurrent_native_reads, done)
                        try:
                            # Bound submission at each probe threshold, then
                            # release the next batch only after its read group
                            # begins. This keeps the genuine ingest workload
                            # concurrent even when the reader is descheduled.
                            # All waits count in the measured wave duration.
                            offset = 0
                            for threshold, ready in zip(probe_thresholds, probe_ready):
                                list(pool.map(lambda h: launch(h, True), hosts[offset:threshold]))
                                offset = threshold
                                deadline = time.monotonic() + 150
                                while not ready.wait(.1):
                                    if probe.done():
                                        probe.result()
                                        raise AssertionError("probe ended before threshold")
                                    assert time.monotonic() < deadline, ("probe start", threshold)
                            list(pool.map(lambda h: launch(h, True), hosts[offset:]))
                            wave_duration = time.monotonic() - wave_starts[-1]
                        finally:
                            done.set()
                        groups, timings, windows, verified_rows, verified_events, historical_events = probe.result()
                    assert len(second_wave_receipts) == host_count
                    # A read group must overlap actual successful ingest; also
                    # report how many individual API requests have that overlap.
                    completed = [r[4] for r in second_wave_receipts]

                    def overlap(interval):
                        return any(interval[0] <= t <= interval[1] for t in completed)

                    overlapping_groups = sum(map(overlap, groups))
                    assert overlapping_groups == len(groups)
                    endpoints = {label: sum(map(overlap, intervals)) for label, intervals in windows.items()}
                    # Report endpoint-specific overlap without requiring that
                    # millisecond reads contain a new 204 acknowledgement.
                    metrics = {label: dict(n=len(values), p95_ms=percentile(values,.95),
                                           p99_ms=percentile(values,.99), max_ms=round(max(values),3))
                               for label, values in timings.items()}
                    limits = {"dashboard":1500, "host_list":1500, "host_filter":1000,
                              "exact_search":1000, "visible":30000}
                    assert all(metrics[label]["p95_ms"] <= limit for label,limit in limits.items()), metrics
                    mixed_read_metrics = dict(metrics=metrics, limits_ms=limits,
                        groups=len(groups), overlapping_groups=overlapping_groups,
                        endpoint_overlapping_reads=endpoints, verified_workbook_service_rows=verified_rows,
                        verified_event_rows=verified_events, verified_historical_only_events=historical_events,
                        exact_post_ack_native_value=True, visible_from_relay_start=True,
                        submission_profile="threshold_coordinated_batches",
                        all_submission_waits_in_wave_seconds=True)
                else:
                    list(pool.map(lambda h: launch(h, h not in lost_hosts), hosts))
                    wave_duration = time.monotonic() - wave_starts[-1]
                if not fault:
                    assert all(len(receipts[h]) == ordinal + 1 for h in hosts)
                    assert sql("SELECT count(*),count(DISTINCT (check_id,sample_ms)) FROM samples") == (
                        f"{host_count*3*(ordinal+1)}|{host_count*3*(ordinal+1)}")
                    aged, unknown = map(int, sql("""SELECT
                        count(*) FILTER (WHERE seen<now()-interval '180 seconds'),
                        count(*) FILTER (WHERE state='UNKNOWN') FROM checks
                        WHERE site='spoollab' AND decision='active'""").split("|"))
                    timings = [receipts[h][ordinal] for h in hosts]
                    wave_metrics.append(dict(ordinal=ordinal+1, reports=host_count,
                        seconds=round(wave_duration,3), upstream_receipt_p95_ms=percentile(timings,.95),
                        upstream_receipt_p99_ms=percentile(timings,.99),
                        stale_active_checks_at_boundary=aged, unknown_active_checks_at_boundary=unknown))
            assert lost == lost_hosts
            assert all(queued(h) == (backlog[h] if h in lost_hosts else []) for h in hosts)
            if fault:
                # Each unaffected host committed one fresh and two historical
                # reports; an affected host committed only fresh + first replay.
                committed = (3 * host_count - len(lost_hosts)) * 3
                assert sql("SELECT count(*),count(DISTINCT (check_id,sample_ms)) FROM samples") == (
                    f"{committed}|{committed}")
                assert sql("SELECT count(*) FROM monitored_hosts") == str(host_count)
                # Exactly one committed replay has lost its ACK for each affected host.
                retry_started = time.monotonic()
                list(pool.map(lambda h: launch(h, True), sorted(lost_hosts)))
                retry_wave_seconds = round(time.monotonic() - retry_started, 3)
            assert all(not queued(h) for h in hosts)
            report_wave_seconds = time.monotonic() - recovered
        finally:
            relay.shutdown()
            worker.join()

        expected = {}
        latest = {}
        pending = set()
        for host, records in forwarded.items():
            paths = [r[0] for r in records]
            expected_paths = (["/api/ingest", "/api/replay", "/api/ingest", "/api/replay", "/api/replay"]
                              if host in lost_hosts else
                              ["/api/ingest", "/api/replay", "/api/replay"] if fault else ["/api/ingest"] * rounds)
            assert paths == expected_paths and all(r[3] == 204 for r in records)
            historical = [(r[1], r[2]) for r in records if r[0] == "/api/replay"]
            assert historical == ([backlog[host][0]] + backlog[host] if host in lost_hosts else backlog[host])
            fresh = [r for r in records if r[0] == "/api/ingest"]
            if fault:
                assert backlog[host][-1][0] < fresh[0][1]
            assert all(a[1] < b[1] for a, b in zip(fresh, fresh[1:]))
            latest[host] = fresh[-1][1]
            for path, stamp, body, _ in records:
                data = json.loads(body)
                if path == "/api/ingest":
                    # Native Linux reports CPU.iowait and, if present, Swap.
                    # They are discovered as pending until the operator accepts them.
                    extras = data["services"]
                    assert "CPU.iowait" in extras and set(extras) <= {"CPU.iowait", "Swap"}
                    assert all(math.isfinite(v) and 0 <= v <= 100 for v in extras.values())
                    pending.update((host, service) for service in extras)
                for service, field in (("CPU", "cpu"), ("Memory", "memory"), ("Filesystem /", "disk")):
                    value = float(data[field])
                    assert math.isfinite(value) and 0 <= value <= 100
                    key = (host, service, stamp)
                    # Core usage metrics use inclusive WARN=80/CRIT=95.
                    # Historical replay must leave the sample state NULL.
                    state = ("CRIT" if value >= 95 else "WARN" if value >= 80 else "OK"
                             ) if path == "/api/ingest" else None
                    row = (value, state)
                    assert key not in expected or expected[key] == row
                    expected[key] = row
        fresh_reports = host_count * rounds + len(lost_hosts)
        historical_reports = host_count * 2 if fault else 0
        unique_samples = (fresh_reports + historical_reports) * 3
        assert len(expected) == unique_samples
        assert len(replay_receipts) == historical_reports + len(lost_hosts)
        assert sum(map(len, receipts.values())) == fresh_reports
        assert launched == host_count * rounds + historical_reports + len(lost_hosts)
        assert inflight == 0 and 1 < peak_inflight <= clients

        def audit(*, stale=False):
            # Bound each SQL argument below Linux's per-argument size limit.
            # A complete per-host oracle plus exact global counts also rejects
            # an extra row outside any expected host set.
            inventory = {(h, svc, "active") for h in hosts
                         for svc in ("CPU", "Memory", "Filesystem /")}
            inventory.update((h, svc, "new") for h, svc in pending)
            for offset in range(0, host_count, 100):
                batch = set(hosts[offset:offset + 100])
                host_literals = ",".join(f"'{h}'" for h in sorted(batch))
                values = ",".join(
                    f"('{h}','{svc}',{ts},'{value!r}'::float8,"
                    + ("NULL::text" if state is None else f"'{state}'::text") + ")"
                    for (h, svc, ts), (value, state) in sorted(expected.items()) if h in batch)

                assert len(values.encode()) < 100000
                mismatches = sql(f"""WITH expected(host,service,stamp,value,state) AS (VALUES {values}),
                    actual AS (SELECT c.host,c.service,s.sample_ms,s.value,s.state,s.ts,s.unit
                     FROM samples s JOIN checks c ON c.id=s.check_id
                     WHERE c.site='spoollab' AND c.host IN ({host_literals}))
                    SELECT count(*) FILTER (WHERE a.host IS NULL),
                     count(*) FILTER (WHERE e.host IS NULL),
                     count(*) FILTER (WHERE a.host IS NOT NULL AND e.host IS NOT NULL
                         AND a.value IS DISTINCT FROM e.value),
                     count(*) FILTER (WHERE a.host IS NOT NULL AND e.host IS NOT NULL
                         AND a.ts IS DISTINCT FROM to_timestamp(e.stamp::bigint/1000.0)),
                     count(*) FILTER (WHERE a.host IS NOT NULL AND e.host IS NOT NULL
                         AND a.state IS DISTINCT FROM e.state),
                     count(*) FILTER (WHERE a.host IS NOT NULL AND a.unit IS DISTINCT FROM '%'),
                     coalesce(max(abs(a.value-e.value)),0)
                    FROM expected e FULL JOIN actual a
                     ON a.host=e.host AND a.service=e.service AND a.sample_ms=e.stamp""")
                fields = mismatches.split("|")
                assert len(fields) == 7 and fields[:6] == ["0"] * 6, (
                    "sample audit missing|unexpected|value|timestamp|state|unit|max_abs_value_delta", mismatches)
                stamps = ",".join(f"('{h}',{ts})" for h, ts in sorted(latest.items()) if h in batch)
                if stale:
                    state_condition = "c.state='UNKNOWN' AND c.seen<now()-interval '180 seconds'"
                elif not natural_stale:
                    state_condition = "c.state=s.state"
                else:
                    # Long native wave: reports age on a single runner. The
                    # real 15-second maintenance loop can change an expired
                    # current check to UNKNOWN, never its historical sample.
                    state_condition = """(c.state=s.state OR
                     (c.state='UNKNOWN' AND c.seen<now()-interval '180 seconds'))"""
                matched = sql(f"""WITH expected(host,stamp) AS (VALUES {stamps})
                    SELECT count(*) FROM checks c JOIN expected e ON e.host=c.host
                    JOIN samples s ON s.check_id=c.id AND s.sample_ms=e.stamp
                    WHERE c.site='spoollab' AND c.value IS NOT DISTINCT FROM s.value
                     AND c.unit=s.unit AND c.seen>=s.ts-interval '1 second'
                     AND c.seen<=s.ts+interval '180 seconds'
                     AND ({state_condition}) AND c.decision='active'""")
                assert matched == str(len(batch) * 3), ("latest audit", offset, matched, len(batch)*3, stale)
                fixtures = ",".join(f"('{h}','{svc}','{decision}')"
                                   for h, svc, decision in sorted(inventory) if h in batch)
                assert sql(f"""WITH expected(host,service,decision) AS (VALUES {fixtures}),
                    actual AS (SELECT host,service,decision FROM checks
                     WHERE site='spoollab' AND host IN ({host_literals}))
                    SELECT count(*) FROM expected e FULL JOIN actual a USING(host,service)
                    WHERE e.host IS NULL OR a.host IS NULL OR a.decision IS DISTINCT FROM e.decision""") == "0"

            assert sql("SELECT count(*),count(DISTINCT (check_id,sample_ms)),count(state) FROM samples") == (
                f"{unique_samples}|{unique_samples}|{fresh_reports * 3}")
            assert sql("SELECT count(*) FROM checks") == str(len(inventory))
            assert sql("""SELECT count(*) FROM samples s JOIN checks c ON c.id=s.check_id
                WHERE c.decision<>'active'""") == "0"
            assert sql("SELECT count(*) FROM monitored_hosts") == str(host_count)

        audit()
        stale_wait = 0.0
        if natural_stale:
            # Wait for the actual 180-second stale window and maintenance
            # tick, not an SQL rewrite of timestamps or a shortened timeout.
            # This also gives the digest a stable baseline before replay.
            entered = time.monotonic()
            deadline = entered + 225
            expected_stale = f"{host_count*3}|{host_count*3}|{host_count*3}"
            while True:
                counts = sql("""SELECT count(*) FILTER (WHERE seen<now()-interval '180 seconds'),
                    count(*) FILTER (WHERE state='UNKNOWN'),count(*)
                    FROM checks WHERE site='spoollab' AND decision='active'""")
                if counts == expected_stale:
                    break
                if time.monotonic() >= deadline:
                    raise AssertionError(("natural stale transition", counts, expected_stale))
                time.sleep(3)
            stale_wait = time.monotonic() - entered
            audit(stale=True)
        before = state_digest(sql)
        sample_hash = sql("""SELECT encode(sha256(convert_to(string_agg(to_jsonb(s)::text,chr(10)
            ORDER BY check_id,sample_ms),'UTF8')),'hex') FROM samples s""")
        assert len(sample_hash) == 64
        explicit_replay_started = time.monotonic()
        if fault:
            def duplicate_backlog(host):
                for stamp, body in backlog[host]:
                    assert send("/api/replay", body, stamp) == 204
            if large_fault:
                list(pool.map(duplicate_backlog, hosts))
            else:
                for host in hosts:
                    duplicate_backlog(host)
        else:
            # Re-submit the exact fresh report with its original timestamp.
            # Use /api/replay, never a new sample or a mutated receipt.
            def duplicate(host):
                for _, stamp, body, _ in forwarded[host]:
                    assert send("/api/replay", body, stamp) == 204
            list(pool.map(duplicate, hosts))
        explicit_replay_seconds = time.monotonic() - explicit_replay_started
        audit(stale=natural_stale)
        assert state_digest(sql) == before
        assert sql("""SELECT encode(sha256(convert_to(string_agg(to_jsonb(s)::text,chr(10)
            ORDER BY check_id,sample_ms),'UTF8')),'hex') FROM samples s""") == sample_hash
        assert binary_digest(server) == server_sha
        agent_file.seek(0)
        assert hashlib.file_digest(agent_file, "sha256").hexdigest() == agent_sha
        with executable.open("rb") as f:
            assert hashlib.file_digest(f, "sha256").hexdigest() == agent_sha
        wave_gaps = [round(b-a,3) for a,b in zip(wave_starts,wave_starts[1:])]
        intervals = [(forwarded[h][1][1]-forwarded[h][0][1])/1000 for h in hosts] if cadence else []
        met = (all(w["seconds"] <= 120 and not w["stale_active_checks_at_boundary"]
                   and not w["unknown_active_checks_at_boundary"] for w in wave_metrics)
               and all(120-.001 <= gap <= 121 for gap in wave_gaps)) if cadence else None
        assert upstream_active == 0 and peak_upstream <= upstream_limit
        print(json.dumps(dict(profile="native-agent-spool-10k" if large_fault else
            "native-agent-spool-fleet" if fault else
            "native-agent-cadence-10k" if cadence else "native-agent-ingest-10k",
            hosts=len(hosts), agent_processes=launched, max_parallel_launches=clients,
            upstream_limit=upstream_limit, peak_upstream_requests=peak_upstream,
            rounds=rounds, waves=wave_metrics, wave_start_gaps_seconds=wave_gaps,
            concurrent_native_reads=mixed_read_metrics,
            offline_wave_seconds=offline_wave_seconds,
            recovery_first_wave_seconds=round(wave_duration,3) if fault else None,
            retry_wave_seconds=retry_wave_seconds,
            replay_receipt_p95_ms=percentile(replay_receipts,.95) if replay_receipts else None,
            replay_receipt_p99_ms=percentile(replay_receipts,.99) if replay_receipts else None,
            explicit_replay_seconds=round(explicit_replay_seconds,3),
            wave_target_120s_met=met, host_interval_p95_seconds=percentile(intervals,.95) if intervals else None,
            host_interval_p99_seconds=percentile(intervals,.99) if intervals else None,
            host_interval_max_seconds=max(intervals) if intervals else None,
            hosts_sample_interval_over_120s=sum(x>120 for x in intervals) if intervals else None,
            runner_logical_cpus=os.cpu_count(),
            peak_inflight_launches=peak_inflight, connection_refused=historical_reports,
            offline_files=historical_reports,
            offline_payload_bytes=sum(len(body) for items in backlog.values() for _, body in items),
            replay_ack_lost=len(lost),
            fresh_reports=fresh_reports, historical_reports=historical_reports,
            replay_requests_including_lost_and_retry=historical_reports+len(lost),
            explicit_duplicate_replay_requests=historical_reports if fault else fresh_reports,
            replay_ack_retry_duplicates=len(lost), unique_samples=unique_samples,
            current_samples=fresh_reports*3, active_services=host_count*3,
            pending_discovered_services=len(pending), pending_samples=0, backlog_drained=True,
            exact_values_timestamps_units_and_historical_states=True,
            sample_and_live_state_unchanged=True, stale_active_checks_verified=host_count*3 if natural_stale else 0,
            natural_stale_wait_seconds=round(stale_wait,3),
            agent_executable_sha256=agent_sha, agent_build_profile=build_profile, agent_executed_pinned_elf_fd=True,
            server_binary_sha256=server_sha,
            offline_seconds=round(refused_seconds,3),
            report_wave_seconds=round(report_wave_seconds,3),
            recovery_replay_audit_seconds=round(time.monotonic()-recovered,3),
            synthetic_loopback=True, simultaneous_10000_agent_processes=False,
            physical_network_failure=False, endurance_24h=False)), flush=True)

        if large_fault:
            # Return only the audited snapshot metadata and an original
            # native spool payload for the independent restore probe.
            return dict(agent_sha=agent_sha, server_sha=server_sha,
                        sample_hash=sample_hash, cutoff=max(latest.values()),
                        host=hosts[0], backlog=backlog[hosts[0]],
                        unique_samples=unique_samples)


def restore_fleet_exercise(folder, env, port, agent, admin, sql, server):
    """Cold logical restore of a native fleet, followed by real native writes."""
    from benchmark import launch
    from benchmark_storage import binary_digest
    from backup_lab import manifest, query

    assert env["PGHOST"] == LOCAL and env["PGDATABASE"] == "postgres"
    proof = fleet_exercise(port, agent, admin, sql, server, host_count=10000)
    assert proof["unique_samples"] == 105000 and len(proof["backlog"]) == 2
    # Stop only the source server owned by benchmark.run. This fixes the
    # cutoff without modifying timestamps or application data.
    server.terminate()
    server.wait(timeout=10)
    assert server.poll() is not None
    source = manifest(env)

    def sequences(q):
        return q("""SELECT sequencename,start_value,increment_by,min_value,max_value,
                    cycle,cache_size,coalesce(last_value::text,'unused')
                    FROM pg_sequences WHERE schemaname='public' ORDER BY sequencename""")

    sequence_before = sequences(sql)
    assert sequence_before
    max_host = int(sql("SELECT max(id) FROM monitored_hosts"))
    max_check = int(sql("SELECT max(id) FROM checks"))

    def original_samples(q):
        return q(f"""SELECT count(*),encode(sha256(convert_to(string_agg(to_jsonb(s)::text,
                    chr(10) ORDER BY check_id,sample_ms),'UTF8')),'hex')
                    FROM samples s WHERE sample_ms<={proof['cutoff']}""")

    history = f"{proof['unique_samples']}|{proof['sample_hash']}"
    assert original_samples(sql) == history
    archive = folder / "native-fleet.dump"
    started = time.monotonic()
    subprocess.run(["pg_dump", "-Fc", "-f", archive], env=env, check=True, timeout=90)
    with archive.open("rb") as stream:
        archive_sha = hashlib.file_digest(stream, "sha256").hexdigest()
    assert archive.stat().st_size > 0
    backup_seconds = time.monotonic() - started

    restore_started = time.monotonic()
    sql("CREATE DATABASE candidate_restore TEMPLATE template0")
    restored_env = dict(env, PGDATABASE="candidate_restore")
    subprocess.run(["pg_restore", "--single-transaction", "--exit-on-error",
                    "-d", "candidate_restore", archive],
                   env=restored_env, check=True, timeout=90)

    def restored_sql(statement):
        return query(restored_env, statement)

    assert manifest(restored_env) == source
    assert sequences(restored_sql) == sequence_before
    assert original_samples(restored_sql) == history
    restore_verified_seconds = time.monotonic() - restore_started

    old_host, new_host = proof["host"], "restore-native-new"
    assert restored_sql(f"SELECT count(*) FROM monitored_hosts WHERE host='{old_host}'") == "1"
    assert restored_sql(f"SELECT count(*) FROM monitored_hosts WHERE host='{new_host}'") == "0"
    executable = (Path("target") / "release" / "agent").resolve(strict=True)
    with executable.open("rb") as agent_file, tempfile.TemporaryDirectory() as spool:
        assert agent_file.read(4) == b"\x7fELF"
        agent_file.seek(0)
        assert hashlib.file_digest(agent_file, "sha256").hexdigest() == proof["agent_sha"]
        agent_fd = agent_file.fileno()
        old_dir = Path(spool) / "site-spoollab" / f"host-{old_host}"
        old_dir.mkdir(parents=True)
        # Re-present the two original, already committed reports without
        # rewriting their timestamps or JSON. The native agent must drain them.
        for stamp, body in proof["backlog"]:
            assert stamp <= proof["cutoff"]
            (old_dir / f"{stamp}.json").write_bytes(body)

        def verify_write(copy_port, copy_agent, copy_admin, q, copy_server):
            assert binary_digest(copy_server) == proof["server_sha"]
            with closing(HTTPConnection(LOCAL, copy_port, timeout=30)) as conn:
                conn.request("GET", "/api/dashboard?site=spoollab",
                             headers={"Authorization": "Bearer " + copy_admin})
                response = conn.getresponse()
                assert response.status == 200
                dashboard = json.load(response)
                assert dashboard["hosts"] == 10000 and dashboard["matches"] == 30000
            recorded = []

            class RestoreRelay(BaseHTTPRequestHandler):
                def log_message(self, *_args):
                    pass

                def do_POST(self):
                    length = int(self.headers["Content-Length"])
                    assert 0 < length <= 16384
                    body = self.rfile.read(length)
                    stamp = int(self.headers["X-HW-Sample-Ms"])
                    assert self.path in ("/api/ingest", "/api/replay")
                    assert self.headers["Authorization"] == "Bearer " + copy_agent
                    with closing(HTTPConnection(LOCAL, copy_port, timeout=10)) as conn:
                        conn.request("POST", self.path, body, {
                            "Authorization": "Bearer " + copy_agent,
                            "Content-Type": "application/json",
                            "X-HW-Sample-Ms": str(stamp)})
                        response = conn.getresponse()
                        response.read()
                        status = response.status
                    recorded.append((self.path, stamp, body, status))
                    self.send_response(status)
                    self.end_headers()

            with HTTPServer((LOCAL, 0), RestoreRelay) as relay:
                worker = threading.Thread(target=relay.serve_forever)
                worker.start()
                try:
                    for host in (old_host, new_host):
                        child_env = dict(PATH=os.environ["PATH"], AGENT_PROTOCOL="1",
                                         SITE="spoollab", MONITOR_HOST=host,
                                         AGENT_TOKEN=copy_agent, BUFFER_DIR=spool,
                                         SERVER_ADDR=f"{LOCAL}:{relay.server_port}")
                        subprocess.run([executable, "--once"], executable=f"/proc/self/fd/{agent_fd}",
                                       pass_fds=(agent_fd,), env=child_env, check=True, timeout=30,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                finally:
                    relay.shutdown()
                    worker.join()
            assert [r[0] for r in recorded] == ["/api/ingest", "/api/replay", "/api/replay", "/api/ingest"]
            assert all(r[3] == 204 for r in recorded)
            assert [(r[1], r[2]) for r in recorded if r[0] == "/api/replay"] == proof["backlog"]
            fresh = [r for r in recorded if r[0] == "/api/ingest"]
            for host, (_, stamp, body, _) in zip((old_host, new_host), fresh):
                data = json.loads(body)
                assert data["host"] == host and data["site"] == "spoollab"
                assert stamp > proof["cutoff"]
                for service, field in (("CPU", "cpu"), ("Memory", "memory"), ("Filesystem /", "disk")):
                    value = float(data[field])
                    assert math.isfinite(value) and 0 <= value <= 100
                    assert q(f"""SELECT count(*) FROM samples s JOIN checks c ON c.id=s.check_id
                            WHERE c.site='spoollab' AND c.host='{host}' AND c.service='{service}'
                            AND s.sample_ms={stamp} AND s.value={value!r}::float8""") == "1"
            assert not list(Path(spool).rglob("*.json"))
            assert not list(Path(spool).rglob("*.tmp"))
            assert original_samples(q) == history
            assert q("SELECT count(*),count(DISTINCT (check_id,sample_ms)) FROM samples") == "105006|105006"
            assert q("SELECT count(*) FROM monitored_hosts") == "10001"
            assert q("SELECT count(*) FROM checks WHERE decision='active'") == "30003"
            assert int(q(f"SELECT min(id) FROM monitored_hosts WHERE host='{new_host}'")) > max_host
            assert int(q(f"SELECT min(id) FROM checks WHERE host='{new_host}'")) > max_check
            # The fresh reports must be genuine new samples for precisely the
            # two test hosts, with the native core metrics and matching state.
            assert q(f"""SELECT count(*),count(DISTINCT c.host),count(DISTINCT (c.host,c.service))
                    FROM samples s JOIN checks c ON c.id=s.check_id
                    WHERE s.sample_ms>{proof['cutoff']} AND c.site='spoollab'
                    AND c.host IN ('{old_host}','{new_host}')
                    AND c.service IN ('CPU','Memory','Filesystem /')
                    AND c.decision='active' AND s.unit='%' AND s.value BETWEEN 0 AND 100
                    AND s.ts=to_timestamp(s.sample_ms/1000.0)
                    AND s.state=CASE WHEN s.value>=95 THEN 'CRIT' WHEN s.value>=80 THEN 'WARN' ELSE 'OK' END
                    AND c.value IS NOT DISTINCT FROM s.value AND c.state=s.state""") == "6|2|6"
            assert q("""SELECT count(*) FROM samples s JOIN checks c ON c.id=s.check_id
                    WHERE c.decision<>'active'""") == "0"
            assert binary_digest(copy_server) == proof["server_sha"]

        launch(restored_env, restored_sql, verify_write)
        agent_file.seek(0)
        assert hashlib.file_digest(agent_file, "sha256").hexdigest() == proof["agent_sha"]

    assert manifest(env) == source
    assert sequences(sql) == sequence_before
    assert original_samples(sql) == history
    with archive.open("rb") as stream:
        assert hashlib.file_digest(stream, "sha256").hexdigest() == archive_sha
    print(json.dumps(dict(profile="native-spool-10k-cold-restore", source_hosts=10000,
        source_samples=105000, restored_hosts=10000, restored_samples=105000,
        restored_all_public_tables=True, restored_sequences=True,
        native_agent_duplicate_spool_reports=2, native_agent_fresh_reports=2,
        exact_replay_payloads_acknowledged=True, exact_fresh_sample_oracle=True,
        copied_samples_after_replay=105006, copied_hosts_after_replay=10001,
        original_samples_exact=True, source_unchanged=True, new_ids_safe=True,
        archive_sha256=archive_sha, archive_bytes=archive.stat().st_size,
        backup_seconds=round(backup_seconds,3),
        restore_to_verified_snapshot_seconds=round(restore_verified_seconds,3),
        restore_to_verified_write_seconds=round(time.monotonic()-restore_started,3),
        agent_executable_sha256=proof["agent_sha"], server_binary_sha256=proof["server_sha"],
        full_vm_restore=False, physical_network_failure=False, endurance_24h=False)), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--scale", type=int, choices=(1000, 10000))
    parser.add_argument("--cadence", action="store_true",
                        help="two native 10000-host waves at the real 120-second target")
    parser.add_argument("--spool", action="store_true",
                        help="10,000 native hosts, two refused reports and recovery with lost replay ACK")
    parser.add_argument("--restore", action="store_true",
                        help="cold restore the 10,000-host spool snapshot and verify native replay")
    args = parser.parse_args()
    if args.restore and not (args.scale == 10000 and args.spool and not args.cadence):
        parser.error("--restore requires --scale 10000 --spool")
    if (args.cadence or args.spool) and args.scale != 10000:
        parser.error("--cadence and --spool require --scale 10000")
    if args.cadence and args.spool:
        parser.error("--cadence and --spool are separate profiles")
    if args.scale is None:
        with tempfile.TemporaryDirectory() as directory:
            run(Path(directory), exercise)
        selected = fleet_exercise
    else:
        selected = partial(fleet_exercise, host_count=args.scale, fault=args.scale == 1000 or args.spool, cadence=args.cadence)
    with tempfile.TemporaryDirectory() as directory:
        if args.restore:
            run(Path(directory), exercise_with_env=restore_fleet_exercise)
        else:
            run(Path(directory), selected)
