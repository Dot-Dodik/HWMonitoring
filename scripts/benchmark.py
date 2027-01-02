"""Isolated HTTP push test. Never accepts external server or database addresses."""
import hashlib
import json
import os
import secrets
import socket
import subprocess as sp
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.client import HTTPConnection
from pathlib import Path

LOCAL = "127.0.0.1"
HOSTS = 10_000
CLIENTS = 16
SERVER = Path(__file__).resolve().parents[1] / "target/release/server"


def free_port():
    with socket.socket() as sock:
        sock.bind((LOCAL, 0))
        return sock.getsockname()[1]


def cycle(port, token, number):
    headers = {"Authorization": "Bearer " + token, "Content-Type": "application/json"}
    extras = {f"queue{i}": i + number for i in range(17)}

    def send(offset):
        elapsed = []
        with closing(HTTPConnection(LOCAL, port, timeout=30)) as client:
            for i in range(offset, HOSTS, CLIENTS):
                payload = json.dumps(dict(site=f"site{i % 10}", host=f"node{i}",
                                          cpu=20 + number, memory=41, disk=53, services=extras))
                start = time.perf_counter()
                client.request("POST", "/api/ingest", payload, headers)
                res = client.getresponse()
                res.read()
                if res.status != 204:
                    raise RuntimeError(f"node{i}: HTTP {res.status}")
                elapsed.append(1000 * (time.perf_counter() - start))
        return elapsed

    start = time.perf_counter()
    with ThreadPoolExecutor(CLIENTS) as pool:
        times = sorted(t for series in pool.map(send, range(CLIENTS)) for t in series)
    seconds = time.perf_counter() - start
    print(json.dumps(dict(cycle=number, accepted=len(times), seconds=round(seconds, 3),
                          reports_per_second=round(len(times) / seconds, 2),
                          latency_ms={f"p{p}": round(times[len(times)*p//100-1], 2)
                                      for p in (50, 95, 99)})), flush=True)


def candidate_recovery(folder, env, sql, restart_cluster):
    """Cold restore on an independent database in the disposable loopback cluster."""
    from io import BytesIO
    from zipfile import ZipFile

    queues = ("host_cardbook", "contact_queue", "webhook_queue")
    preserved = (*queues, "contact_policy", "report_schedule",
                 "agent_registrations", "agent_retired_leaves", "agent_revocation_archive",
                 "authentication_policy", "google_oidc_identities",
                 "totp_factors", "totp_recovery_codes")
    report = {}

    def manifest():
        result = {}
        for table in ("rustmon_migrations", "monitored_hosts", "host_config_history",
                      "checks", "samples", "host_inventory", "events", "local_admin",
                      "notifications", "directory_sessions", "host_observations", "rule_history", "dashboard_layouts", "service_maintenance",
                      "access_audit", "agent_enrollments", "oidc_login_attempts",
                      "google_oidc_grants", "google_oidc_sessions", "totp_enrollment_requests", *preserved):
            result[table] = sql(f"""SELECT count(*),md5(string_agg(payload, ',' ORDER BY payload))
                FROM (SELECT to_jsonb(t)::text AS payload FROM public.{table} t) records""")
        return result

    def sequence_state():
        # Row checksums cannot detect a missing setval during restore.
        return sql("""SELECT sequencename,start_value,increment_by,min_value,max_value,
                       cycle,cache_size,coalesce(last_value::text,'unused')
                       FROM pg_sequences WHERE schemaname='public' ORDER BY sequencename""")

    # This account exists only in the disposable cluster. Never log credentials.
    password = secrets.token_hex(32)

    def account(port, agent, admin, query, server):
        setup = env["PGDATABASE"] == "postgres"
        body = {"username": "hwadmin", "password": password}
        headers = {"Content-Type": "application/json"}
        if setup:
            body["confirmation"] = password
            headers["Authorization"] = "Bearer " + admin
        with closing(HTTPConnection(LOCAL, port, timeout=10)) as conn:
            conn.request("POST", "/api/local-admin", json.dumps(body), headers)
            res = conn.getresponse()
            if res.status != 200 or json.load(res)["role"] != "admin":
                raise RuntimeError("local account setup or recovery failed")

        if setup:
            target = sql("SELECT id,rule_revision FROM checks WHERE site='fixture' AND unit='%' ORDER BY id LIMIT 1")
            check, revision = target.split("|")
            rule = dict(unit="%", warn=80, crit=95, revision=int(revision))
            with closing(HTTPConnection(LOCAL, port, timeout=10)) as conn:
                conn.request("POST", f"/api/checks/{check}/rule", json.dumps(rule), headers)
                assert conn.getresponse().status == 204
            assert sql("SELECT count(*) FROM rule_history") != "0"
            # Exercise the release scheduler now. The next slot stays well
            # beyond the restore, independent of the CI runner's local time.
            sql(f"""BEGIN;
                INSERT INTO contact_policy(person,zone,daily_at,weekdays,delay_minutes)
                VALUES('supervisor','WIT','08:15',true,15);
                INSERT INTO report_schedule(check_id,days,zone,daily_at,weekdays)
                VALUES({check},1,'WITA',((now() AT TIME ZONE 'Asia/Makassar')+interval '6 hours')::time,true);
                UPDATE report_schedule SET due=now()-interval '1 second' WHERE check_id={check};
                COMMIT;""")
            report["path"] = f"/api/checks/{check}/scheduled?days=1"
            deadline = time.monotonic() + 20
            while sql("SELECT count(*) FROM report_schedule WHERE workbook IS NOT NULL AND failures=0") != "1":
                if time.monotonic() >= deadline or server.poll() is not None:
                    raise RuntimeError("lab schedule did not generate the workbook")
                time.sleep(.25)
        with closing(HTTPConnection(LOCAL, port, timeout=10)) as conn:
            conn.request("GET", report["path"], headers={"Authorization": "Bearer " + admin})
            response = conn.getresponse()
            data = response.read()
            if response.status != 200:
                raise RuntimeError(f"scheduled workbook HTTP {response.status}")
            with ZipFile(BytesIO(data)) as book:
                if book.testzip() is not None or not book.read("xl/worksheets/sheet1.xml"):
                    raise RuntimeError("invalid scheduled workbook")
            digest = hashlib.sha256(data).hexdigest()
            if setup:
                report["sha256"] = digest
            elif digest != report["sha256"]:
                raise RuntimeError("restored workbook differs from generated report")
        layout = dict(site="fixture", revision=0, order=[2, 0, 1, 3], wide=[2], reader="token/operator")
        with closing(HTTPConnection(LOCAL, port, timeout=10)) as conn:
            headers["Authorization"] = "Bearer " + admin
            if setup:
                conn.request("POST", "/api/layouts", json.dumps(layout), headers)
                res = conn.getresponse()
                assert res.status == 200 and json.load(res)["revision"] == 1
            else:
                conn.request("GET", "/api/layouts?site=fixture", headers=headers)
                meta, = json.load(conn.getresponse())
                assert meta["mine"] and meta["reader"] == layout["reader"] and meta["layout"] is None
                conn.request("GET", f"/api/layouts?site=fixture&id={meta['id']}", headers=headers)
                restored, = json.load(conn.getresponse())
                assert restored["layout"] == {"order": layout["order"], "wide": layout["wide"]}

    launch(env, sql, account)
    sql("""INSERT INTO host_observations(host_id,revision,state,actor)
           SELECT id,revision,'UP','restore-lab' FROM monitored_hosts ORDER BY id LIMIT 1""")
    if sql("SELECT count(*) FROM host_observations WHERE actor='restore-lab'") != "1":
        raise RuntimeError("missing observation for restore test")
    # Seed both terminal and delayed jobs while the synthetic server is stopped.
    # No dispatcher, destination URL or external delivery credentials in launch().
    sql("""BEGIN;
        INSERT INTO monitored_hosts(site,host) VALUES ('queuelab','synthetic');
        INSERT INTO checks(site,host,service,value,state)
            VALUES ('queuelab','synthetic','CPU',1,'OK');
        INSERT INTO notifications(check_id,state)
            SELECT c.id,s FROM checks c CROSS JOIN (VALUES ('CRIT'),('OK')) AS states(s)
            WHERE site='queuelab';
        INSERT INTO host_cardbook(host_id,revision,contacts)
            SELECT id,1,'{}' FROM monitored_hosts WHERE site='queuelab';
        INSERT INTO contact_queue(notification,host_id,revision,channel,person,attempts,due,delivered)
            SELECT n.id,h.id,1,'email','pic',2,
                CASE WHEN n.state='OK' THEN now()+interval '1 day' END,
                CASE WHEN n.state='CRIT' THEN now() END
            FROM notifications n JOIN checks c ON c.id=n.check_id
            JOIN monitored_hosts h USING(site,host) WHERE h.site='queuelab';
        INSERT INTO webhook_queue(notification,channel,attempts,due,delivered)
            SELECT q.notification,'synthetic',q.attempts,q.due,q.delivered
            FROM contact_queue q JOIN monitored_hosts h ON q.host_id=h.id WHERE h.site='queuelab';
        COMMIT;""")
    for table in queues[1:]:
        counts = sql(f"""SELECT count(due),count(delivered) FROM {table} q
            JOIN notifications n ON n.id=q.notification JOIN checks c ON c.id=n.check_id
            WHERE c.site='queuelab'""")
        if counts != "1|1":
            raise RuntimeError("incomplete queue fixture")
    from agent_enrollment_lab import exercise as enrollment_lab
    enrollment_lab(sql)
    sql("""INSERT INTO google_oidc_identities(issuer,subject,role)
           VALUES ('https://accounts.google.com','backup-fixture','viewer')""")
    sql("""INSERT INTO oidc_login_attempts
        (state_digest,browser_digest,sealed,policy_revision,created_at,expires_at)
        SELECT decode(repeat('aa',32),'hex'),decode(repeat('bb',32),'hex'),
               decode(repeat('dd',114),'hex'),revision,now(),now()+interval '5 minutes'
        FROM authentication_policy WHERE singleton""")
    sql("""INSERT INTO google_oidc_grants(digest,browser_digest,issuer,subject,policy_revision)
        SELECT decode(repeat('cc',32),'hex'),decode(repeat('bb',32),'hex'),issuer,subject,1
        FROM google_oidc_identities WHERE subject='backup-fixture';
        INSERT INTO google_oidc_sessions(digest,issuer,subject,policy_revision)
        SELECT decode(repeat('dd',32),'hex'),issuer,subject,1
        FROM google_oidc_identities WHERE subject='backup-fixture'""")
    sql("""INSERT INTO totp_factors(provider,subject,generation,sealed,last_step)
        VALUES ('local','hwadmin',decode(repeat('ee',32),'hex'),decode(repeat('ab',48),'hex'),1);
        INSERT INTO totp_recovery_codes(generation,digest)
        VALUES (decode(repeat('ee',32),'hex'),decode(repeat('aa',32),'hex'));
        INSERT INTO totp_enrollment_requests
        VALUES ('ldap','pending-fixture',decode(repeat('aa',32),'hex'),decode(repeat('bb',32),'hex'),
                decode(repeat('cd',48),'hex'),1,now()+interval '10 minutes')""")
    started = time.monotonic()
    if sql("SELECT count(*) FROM access_audit") == "0":
        raise RuntimeError("missing audit evidence before backup")
    original = manifest()
    sequences = sequence_state()
    if not sequences or 'rule_activation_seq|' not in sequences:
        raise RuntimeError('missing source sequence metadata')
    backup = folder / "candidate.dump"
    sp.run(["pg_dump", "-Fc", "-f", backup], env=env, check=True)
    def checksum(path):
        with path.open("rb") as stream:
            digest = hashlib.sha256()
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
            return digest.hexdigest()

    fingerprint = checksum(backup)

    def verify_archive(path):
        if checksum(path) != fingerprint:
            raise ValueError("backup changed before restore")

    # Use a truncated copy for a negative control. Never modify the source dump.
    truncated = folder / "truncated.dump"
    with backup.open("rb") as source, truncated.open("wb") as target:
        target.write(source.read(backup.stat().st_size // 2))
    try:
        verify_archive(truncated)
    except ValueError:
        pass
    else:
        raise RuntimeError("corrupt archive passed checksum verification")

    # Independently test pg_restore rollback in an empty, disposable database.
    sql("CREATE DATABASE damaged_lab TEMPLATE template0")
    failed = sp.run(["pg_restore", "--exit-on-error", "--single-transaction",
                     "-d", "damaged_lab", truncated], env=env, stderr=sp.PIPE, timeout=60)
    if failed.returncode != 1 or b"pg_restore: error:" not in failed.stderr:
        raise RuntimeError("expected a controlled pg_restore failure on the truncated copy")
    env["PGDATABASE"] = "damaged_lab"
    try:
        if sql("SELECT count(*) FROM pg_class WHERE relnamespace='public'::regnamespace") != "0":
            raise RuntimeError("partial relations survived failed restore")
    finally:
        env["PGDATABASE"] = "postgres"
    print("PASS truncated dump rejected by SHA-256 and isolated restore left no public relations")
    sql("CREATE DATABASE candidate_restore TEMPLATE template0")
    verify_archive(backup)
    restore_start = time.monotonic()
    sp.run(["pg_restore", "--exit-on-error", "--single-transaction",
            "-d", "candidate_restore", backup], env=env, check=True)
    env["PGDATABASE"] = "candidate_restore"
    try:
        if manifest() != original:
            raise RuntimeError("candidate restore differs from source")
        if sequence_state() != sequences:
            raise RuntimeError("restored sequence values or settings differ from source")
        print(f"PASS restored PostgreSQL sequence state: {len(sequences.splitlines())} sequences")
        # Invalidate interactive sessions and unused enrollment tokens from the
        # snapshot before starting the copy. A backup may predate consumption.
        if sql("SELECT count(*) FROM directory_sessions") == "0":
            raise RuntimeError("expected a pre-backup session")
        sql("DELETE FROM directory_sessions")
        if sql("SELECT count(*) FROM directory_sessions") != "0":
            raise RuntimeError("restored sessions were not cleared")
        assert sql("SELECT count(*) FROM agent_enrollments") == "3"
        for table in ("oidc_login_attempts", "google_oidc_grants", "google_oidc_sessions",
                      "totp_enrollment_requests"):
            assert sql(f"SELECT count(*) FROM {table}") == "1"
            sql(f"DELETE FROM {table}")
            assert sql(f"SELECT count(*) FROM {table}") == "0"
        print("PASS restored OIDC pending attempts, grants and sessions cleared")
        sql("DELETE FROM agent_enrollments")
        assert sql("SELECT count(*) FROM agent_enrollments") == "0"
        assert sql("SELECT count(*) FROM agent_registrations") == "3"
        assert sql("SELECT count(*) FROM agent_retired_leaves") == "1"
        assert sql("SELECT count(*) FROM agent_revocation_archive") == "1"
        print("PASS restored agent identities preserved and enrollment tokens cleared")
        # Only the restored copy receives this probe, so an accidental reconnect
        # to the original database cannot pass the HTTP test.
        sql("""INSERT INTO monitored_hosts(site,host) VALUES ('restorelab','marker');
            INSERT INTO checks(site,host,service,value,state,seen)
            VALUES ('restorelab','marker','CPU',5,'OK',now());""")

        readiness = {}

        def probe(port, agent, admin, query, server):
            account(port, agent, admin, query, server)
            for site, count in (("restorelab", 1), ("fixture", 1515)):
                with closing(HTTPConnection(LOCAL, port, timeout=10)) as conn:
                    conn.request("GET", "/api/dashboard?site=" + site,
                                 headers={"Authorization": "Bearer " + admin})
                    res = conn.getresponse()
                    if res.status != 200 or json.load(res)["matches"] != count:
                        raise RuntimeError("restored HTTP inventory mismatch")

            readiness["read"] = time.monotonic() - restore_start
            body = json.dumps(dict(site="restorelab", host="write-probe", cpu=17, memory=28, disk=39))
            with closing(HTTPConnection(LOCAL, port, timeout=10)) as conn:
                conn.request("POST", "/api/ingest", body, {"Content-Type": "application/json",
                                                          "Authorization": "Bearer " + agent})
                assert conn.getresponse().status == 204
            verify_values(port, admin)
            readiness["write_visible"] = time.monotonic() - restore_start

        def verify_values(port, admin):
            with closing(HTTPConnection(LOCAL, port, timeout=10)) as conn:
                conn.request("GET", "/api/dashboard?site=restorelab&q=write-probe",
                             headers={"Authorization": "Bearer " + admin})
                res = conn.getresponse()
                assert res.status == 200
                values = {row["service"]: row["value"] for row in json.load(res)["rows"]}
                assert values == {"CPU": 17, "Memory": 28, "Filesystem /": 39}

        def cold_read(port, agent, admin, query, server):
            account(port, agent, admin, query, server)
            verify_values(port, admin)

        launch(env, sql, probe)
        persisted = sql("""SELECT count(*),count(DISTINCT c.id)
            FROM checks c JOIN samples s ON c.id=s.check_id
            WHERE c.site='restorelab' AND c.host='write-probe'""")
        assert persisted == "3|3", persisted
        recovered = time.monotonic() - restore_start
        before_restart = manifest()
        restored_sequences = sequence_state()
        startup = sql("SELECT pg_postmaster_start_time()")
        restart_start = time.monotonic()
        restart_cluster()
        if sql("SELECT pg_postmaster_start_time()") == startup:
            raise RuntimeError("temporary PostgreSQL did not restart")
        if manifest() != before_restart or sequence_state() != restored_sequences:
            raise RuntimeError("restored data changed during PostgreSQL restart")
        launch(env, sql, cold_read)
        restart_seconds = time.monotonic() - restart_start
        print(f"PASS lab PostgreSQL restart, {len(before_restart)} tables, sequence state, login, XLSX and HTTP values "
              f"without re-ingest, restart_probe_seconds={restart_seconds:.3f}")
        after = manifest()
        if any(after[table] != original[table] for table in preserved):
            raise RuntimeError("restored queue, policy, schedule or agent identity changed after isolated restart")
    finally:
        env["PGDATABASE"] = "postgres"
    if manifest() != original or sequence_state() != sequences:
        raise RuntimeError("original lab database changed during recovery")
    print(f"PASS candidate recovery: {len(original)} table checksums, sha256={fingerprint}, hwadmin login, cleared sessions, isolated marker, original preserved, queues unchanged, scheduled XLSX verified, "
          f"read_seconds={readiness['read']:.3f}, write_visible_seconds={readiness['write_visible']:.3f}, "
          f"persisted_samples=3, restore_probe_seconds={recovered:.2f}, "
          f"seconds={time.monotonic()-started:.2f}", flush=True)


def run(folder, exercise=None, prepare=None, starts=1, verify_restore=None, restore_candidate=False,
        local_agent_port=None, relay_ports=None, replica_exercise=None, exercise_with_env=None):
    if replica_exercise is not None:
        if exercise is not None:
            raise ValueError("choose one exercise")

        def exercise(first_port, _first_agent, first_admin, sql, _first_server):
            def with_replica(second_port, _second_agent, second_admin, sql, _second_server):
                return replica_exercise((first_port, first_admin), (second_port, second_admin), sql)

            return launch(env, sql, with_replica)

    if exercise_with_env is not None:
        if exercise is not None:
            raise ValueError("choose one exercise")

        def exercise(port, agent, admin, sql, server):
            return exercise_with_env(folder, env, port, agent, admin, sql, server)

    env = dict(PATH=os.environ["PATH"], LC_ALL="C", PGUSER="postgres", PGHOST=LOCAL,
               PGDATABASE="postgres", PGPORT=str(free_port()), PGPASSWORD=secrets.token_hex(24))
    password = folder / "pw"
    password.write_text(env["PGPASSWORD"] + "\n")
    data = folder / "db"
    sp.run(["initdb", "-D", data, "-U", "postgres", "-A", "scram-sha-256",
            "--pwfile", password, "-E", "UTF8"], env=env, check=True, stdout=sp.DEVNULL)
    password.unlink()
    ctl = ["pg_ctl", "-D", data, "-w", "-s"]
    sp.run(ctl + ["-l", folder / "log", "-o", f"-k '' -h {LOCAL} -p {env['PGPORT']}", "start"],
           check=True, env=env)
    try:
        def sql(statement):
            return sp.check_output(["psql", "-XAtq", "-v", "ON_ERROR_STOP=1", "-c", statement],
                                   env=env, text=True).strip()

        if prepare:
            prepare(sql)
        if verify_restore:
            backup = folder / "baseline.dump"
            sp.run(["pg_dump", "-Fc", "-f", backup], env=env, check=True)
        result = None
        for _ in range(starts):
            result = launch(env, sql, exercise, local_agent_port, relay_ports)
        if restore_candidate:
            def restart_cluster():
                # Only run() owns this initdb directory. Reuse the loopback-only options.
                sp.run(ctl + ["-m", "fast", "-l", folder / "log", "restart"], env=env, check=True)

            candidate_recovery(folder, env, sql, restart_cluster)
        if verify_restore:
            # The migrated DB stays intact. Only the disposable cluster is reachable.
            sql("CREATE DATABASE restored TEMPLATE template0")
            sp.run(["pg_restore", "--exit-on-error", "--single-transaction",
                    "-d", "restored", backup], env=env, check=True)
            env["PGDATABASE"] = "restored"
            verify_restore(sql)
        return result
    finally:
        sp.run(ctl + ["-m", "fast", "stop"], env=env, check=True)


def launch(env, sql, exercise, local_agent_port=None, relay_ports=None):
    relays = {}
    if relay_ports is not None:
        if len(relay_ports) not in (2, 3) or not all(
            type(p) is int and 0 < p < 65536 for p in relay_ports
        ):
            raise ValueError("expected local simulator ports")
        http, smtp = relay_ports[:2]
        relays = dict(WHATSAPP_URL=f"http://{LOCAL}:{http}/wa",
                      TELEGRAM_URL=f"http://{LOCAL}:{http}/tg",
                      SMTP_URL=f"smtp://{LOCAL}:{smtp}", SMTP_FROM="lab@example.invalid")
        if len(relay_ports) == 3:
            relays.update(WEBHOOK_ID="restore-probe",
                          WEBHOOK_URL=f"http://{LOCAL}:{relay_ports[2]}/events")
    targets = ""
    if local_agent_port is not None:
        assert type(local_agent_port) is int and 0 < local_agent_port < 65536
        targets = f"fixture/PC-99=cmkagent:{LOCAL}:{local_agent_port}"
    port = free_port()
    admin, agent = secrets.token_hex(24), secrets.token_hex(24)
    operator = secrets.token_hex(24)
    slots = "8" if exercise is operator_lab else "64"
    database = env["PGDATABASE"]
    if database not in ("postgres", "candidate_restore"):
        raise RuntimeError("unexpected lab database")
    url = f"postgresql://postgres:{env['PGPASSWORD']}@{LOCAL}:{env['PGPORT']}/{database}"
    with sp.Popen([SERVER], env=dict(DATABASE_URL=url, ADMIN_TOKEN=admin, AGENT_TOKEN=agent,
                                     OPERATOR_TOKEN=operator, MAX_PENDING_PUSH=slots, PULL_TARGETS=targets,
                                     BIND_ADDR=f"{LOCAL}:{port}", POLL_ROLE="central", **relays),
                  stdout=sp.DEVNULL, stderr=sp.PIPE if exercise is storage_lab else sp.DEVNULL) as server:
        try:
            for _ in range(150):
                if server.poll() is not None:
                    raise RuntimeError("server exited")
                try:
                    with closing(HTTPConnection(LOCAL, port, timeout=2)) as conn:
                        conn.request("GET", "/healthz")
                        if conn.getresponse().status == 200:
                            break
                except OSError:
                    pass
                time.sleep(.1)
            else:
                raise RuntimeError("server startup timeout")
            if exercise is operator_lab:
                return operator_lab(port, agent, operator, sql, server, env)
            if exercise is not None:
                return exercise(port, agent, admin, sql, server)
            cycle(port, agent, 0)
            # Fixture setup only. Discovery leaves non-core services pending.
            sql("UPDATE checks SET decision='active' WHERE decision='new'")
            sql("ANALYZE")
            for n in (1, 2):
                cycle(port, agent, n)
                counts = sql("""SELECT count(*), min(total), max(total), sum(points)
                    FROM (SELECT site, host, count(distinct id) total, count(check_id) points
                    FROM checks LEFT JOIN samples ON id=check_id
                    WHERE decision='active' GROUP BY site,host) inventory""")
                if counts != f"{HOSTS}|20|20|{HOSTS*(3+20*n)}":
                    raise RuntimeError(counts)
                invalid = sql(f"""SELECT count(*) FROM (
                    SELECT id FROM checks LEFT JOIN samples ON id=check_id
                    GROUP BY id HAVING count(check_id) <> {n} +
                    CASE WHEN service IN ('CPU','Memory','Filesystem /') THEN 1 ELSE 0 END
                    ) mismatches""")
                if invalid != "0":
                    raise RuntimeError(f"{invalid} inconsistent series")
                print("hosts|min|max|samples", counts, flush=True)
            for path, key, expected in (("dashboard", "matches", HOSTS*20),
                                        ("reports", "total", HOSTS)):
                with closing(HTTPConnection(LOCAL, port, timeout=60)) as conn:
                    start = time.perf_counter()
                    conn.request("GET", "/api/" + path, headers={"Authorization": "Bearer " + admin})
                    res = conn.getresponse()
                    if res.status != 200 or json.load(res)[key] != expected:
                        raise RuntimeError(path)
                    print(path, expected, round(time.perf_counter()-start, 3), "seconds")
            sql(Path(__file__).with_name("test-native-load.sql").read_text())
            checks = sql("SELECT id FROM checks WHERE service='CPU' ORDER BY id LIMIT 16")
            started = time.perf_counter()
            for check in checks.splitlines():
                with closing(HTTPConnection(LOCAL, port, timeout=30)) as conn:
                    conn.request("GET", f"/api/checks/{check}/xlsx?days=30",
                                 headers={"Authorization": "Bearer " + admin})
                    response = conn.getresponse()
                    if response.status != 200 or not response.read().startswith(b"PK"):
                        raise RuntimeError("native XLSX benchmark")
            if len(checks.splitlines()) != 16:
                raise RuntimeError("missing CPU series")
            print("PASS 16 sequential workbooks in", round(time.perf_counter()-started, 3), "seconds")
        finally:
            server.terminate()
            try:
                server.wait(timeout=5)
            except sp.TimeoutExpired:
                server.kill()


def mixed_load(port, agent, admin, sql, server):
    """Grow a fresh loopback fleet. Each of 20 waves has one API visibility probe."""
    from math import ceil
    from threading import Barrier
    from benchmark_workbook import audit_workbook

    def request(path, body=None, stamp=None, expected=None):
        key = agent if body is not None else admin
        headers = {"Authorization": "Bearer " + key, "Content-Type": "application/json"}
        if stamp is not None:
            assert body is not None
            headers["x-hw-sample-ms"] = str(stamp)
        with closing(HTTPConnection(LOCAL, port, timeout=60)) as conn:
            conn.request("POST" if body else "GET", "/api/" + path, body, headers)
            response = conn.getresponse()
            raw = response.read()
            if response.status != (expected if expected is not None else (204 if body else 200)):
                raise RuntimeError(f"{path}: HTTP {response.status}")
            return raw

    def name(i):
        return f"lab-{i:05d}"

    def values(i, cpu):
        # The triplet is unique for every host in a stage (0..9999).
        return cpu + i % 10, 33 + i // 10 % 10, i // 100

    def send(i, cpu, stamp=None):
        cpu_value, memory, disk = values(i, cpu)
        payload = json.dumps(dict(site="load", host=name(i), cpu=cpu_value, memory=memory, disk=disk,
                                  services={f"queue{k}": k for k in range(27 if skew and i >= 5000 else 7)}))
        begin = time.perf_counter()
        request("ingest", payload, stamp)
        return begin, 1000 * (time.perf_counter() - begin)

    def writer(offset, first, stop, value, stamp, gate):
        gate.wait()
        return [send(i, value, stamp) for i in range(first + offset, stop, 8)]

    def history_rows(exclude=None):
        # Full canonical sample rows, including timestamps, units and state.
        # JSON rows are short and each series has only a few observations here.
        condition = "" if exclude is None else f" AND s.sample_ms IS DISTINCT FROM {exclude}"
        return f"""SELECT c.id,count(s.check_id) AS points,
                   sha256(convert_to(coalesce(string_agg(to_jsonb(s)::text, chr(10)
                      ORDER BY to_jsonb(s)::text COLLATE "C")
                      FILTER (WHERE s.check_id IS NOT NULL),''),'UTF8')) AS digest
                   FROM checks c LEFT JOIN samples s ON c.id=s.check_id{condition}
                   GROUP BY c.id"""

    def audit_wave(count, cpu, skew, stamp, service_count):
        # Independent SQL oracle derives the expected full service set and values
        # from the host index, not from what the HTTP or DB happened to return.
        assert int(sql(f"SELECT count(*) FROM samples WHERE sample_ms={stamp}")) == service_count
        current_query = f"""WITH expected AS (
            SELECT 'lab-'||lpad(i::text,5,'0') AS host,
                   CASE j WHEN 0 THEN 'CPU' WHEN 1 THEN 'Memory'
                          WHEN 2 THEN 'Filesystem /' ELSE 'queue'||(j-3)::text END AS service,
                   CASE j WHEN 0 THEN {cpu}+i%10 WHEN 1 THEN 33+(i/10)%10
                          WHEN 2 THEN i/100 ELSE j-3 END AS value
            FROM generate_series(0,{count-1}) i
            CROSS JOIN LATERAL generate_series(0,
                 CASE WHEN {str(skew).lower()} AND i>=5000 THEN 29 ELSE 9 END) j
        ), current_checks AS (
            SELECT id,host,service,value,decision FROM checks WHERE site='load'
        )
        SELECT count(*) FROM expected e FULL JOIN current_checks c USING(host,service)
        LEFT JOIN samples s ON s.check_id=c.id AND s.sample_ms={stamp}
        WHERE e.host IS NULL OR c.id IS NULL OR c.decision<>'active'
           OR s.check_id IS NULL OR c.value IS DISTINCT FROM e.value::float8
           OR s.value IS DISTINCT FROM e.value::float8"""
        history_query = f"""WITH wave_after AS ({history_rows(stamp)})
            SELECT count(*) FROM wave_baseline b FULL JOIN wave_after a USING(id)
            WHERE b.id IS NULL OR a.id IS NULL OR a.points<>b.points OR a.digest<>b.digest"""

        def verify():
            mismatch = sql(current_query)
            assert mismatch == "0", f"current/stamped sample mismatch: {mismatch}"
            mismatch = sql("SET timezone='UTC'; " + history_query)
            assert mismatch == "0", f"prior history mismatch: {mismatch}"

        verify()
        if count == 1000:
            # Negative checks in rollback-only transactions. A changed number,
            # with the same count, must be rejected by both independent gates.
            for condition, query in (
                (f"sample_ms={stamp}", current_query),
                (f"sample_ms IS DISTINCT FROM {stamp}", history_query),
            ):
                mismatch = sql(f"""BEGIN; SET LOCAL timezone='UTC';
                    UPDATE samples SET value=value+1 WHERE ctid=(
                        SELECT ctid FROM samples WHERE {condition} LIMIT 1);
                    {query}; ROLLBACK;""")
                assert int(mismatch) == 1, f"same-count corruption not detected: {mismatch}"
            verify()
            print("PASS same-count wave and historical value corruption rejected; transactions rolled back", flush=True)

    def view(count, first, gate):
        gate.wait()
        begin = time.perf_counter()
        result = json.loads(request("dashboard?site=load"))
        elapsed = 1000 * (time.perf_counter() - begin)
        assert (result["hosts"], result["matches"], len(result["rows"])) == (count, service_count, 50)
        page = first // 50
        offset = page * 50
        begin = time.perf_counter()
        hosts = json.loads(request(f"hosts?site=load&status=enabled&page={page}"))
        host_ms = 1000 * (time.perf_counter() - begin)
        assert [h["host"] for h in hosts] == [name(i) for i in range(offset, min(count, offset + 51))]
        assert all(h["site"] == "load" for h in hosts)
        begin = time.perf_counter()
        exact = json.loads(request("hosts?site=load&q=" + name(first)))
        filter_ms = 1000 * (time.perf_counter() - begin)
        assert len(exact) == 1 and exact[0]["host"] == name(first) and exact[0]["site"] == "load"
        return elapsed, host_ms, filter_ms

    def workbook(gate, first, width, cpu, skew, previous):
        # Cover the active write wave, including dense hosts in the final profile.
        # 5*10 + 15*30 reaches the exact 500-service export limit.
        if not skew:
            selected = list(range(first, first + 20))
        elif first < 5000:
            offset = (first // width) * 15
            selected = list(range(first, first + 5)) + list(range(5000 + offset, 5015 + offset))
        else:
            offset = ((first - 5000) // width) * 5
            selected = list(range(offset, offset + 5)) + list(range(first, first + 15))
        expected = {}
        for i in selected:
            baseline = 20 if (skew and i >= 5000) or i >= previous else cpu - 1
            cpus = {cpu} if i < first else {baseline} if i >= first + width else {baseline, cpu}
            readings = {"CPU": {values(i, v)[0] for v in cpus},
                        "Memory": {values(i, cpu)[1]}, "Filesystem /": {values(i, cpu)[2]}}
            readings.update({f"queue{k}": {k} for k in range(27 if skew and i >= 5000 else 7)})
            expected.update({("load", name(i), service): allowed for service, allowed in readings.items()})
        assert len(expected) == (500 if skew else 200)
        hosts = ",".join(name(i) for i in selected)
        gate.wait()
        begin = time.perf_counter()
        data = request("reports/xlsx?scope=full&site=load&hosts=" + hosts)
        end = time.perf_counter()
        verified = audit_workbook(data, expected)
        return begin, end, verified

    def stats(values):
        ordered = sorted(values)
        assert ordered and ordered[0] >= 0
        return dict(n=len(values), p95_ms=round(ordered[ceil(len(values)*.95)-1], 3),
                    p99_ms=round(ordered[ceil(len(values)*.99)-1], 3),
                    max_ms=round(ordered[-1], 3))

    # Measure the disposable Linux runner at stage boundaries. RSS summed over
    # PostgreSQL processes can count shared pages repeatedly, so report it separately.
    def memory_fields(path):
        return {line.split(":")[0]: int(line.split()[1])
                for line in path.read_text().splitlines() if line.startswith(("VmRSS:", "VmHWM:", "MemTotal:", "MemAvailable:"))}

    def resources():
        from shutil import disk_usage
        rust = memory_fields(Path(f"/proc/{server.pid}/status"))
        assert 0 < rust["VmRSS"] <= rust["VmHWM"]
        system = memory_fields(Path("/proc/meminfo"))
        pids = sql("SELECT pid FROM pg_stat_activity WHERE pid<>pg_backend_pid()").splitlines()
        backend_rss, sampled = 0, 0
        for pid in pids:
            try:
                fields = memory_fields(Path(f"/proc/{int(pid)}/status"))
                backend_rss += fields["VmRSS"]
                sampled += 1
            except (FileNotFoundError, PermissionError, KeyError):
                # A backend can exit between the SQL snapshot and /proc read.
                continue
        data_dir = Path(sql("SHOW data_directory"))
        disk = disk_usage(data_dir)
        return dict(rust_rss_kib=rust["VmRSS"], rust_peak_kib=rust["VmHWM"],
                    postgres_backend_rss_kib_sum=backend_rss, postgres_backends_sampled=sampled,
                    postgres_backends_observed=len(pids), db_bytes=int(sql("SELECT pg_database_size(current_database())")),
                    runner_ram_kib=system["MemTotal"], runner_available_kib=system["MemAvailable"],
                    data_filesystem_free_bytes=disk.free)

    binary_sha256 = hashlib.sha256(SERVER.read_bytes()).hexdigest()
    previous = 0
    previous_stamp = 0
    with ThreadPoolExecutor(10) as pool:
        for count, cpu, skew in ((1000, 31, False), (5000, 32, False),
                                 (10000, 33, False), (10000, 34, True)):
            service_count = count * (20 if skew else 10)
            # In the final stage only the upper half grows from 10 to 30 services.
            list(pool.map(lambda i: send(i, 20), range(5000 if skew else previous, count)))
            sql("UPDATE checks SET decision='active' WHERE decision='new'; ANALYZE checks")
            before = int(sql("SELECT count(*) FROM samples"))
            sql("SET timezone='UTC'; CREATE TABLE wave_baseline AS " + history_rows())
            assert int(sql("SELECT count(*) FROM wave_baseline")) == service_count
            width = count // 20
            ingest, visible, search, dashboard, books = [], [], [], [], []
            host_list, host_filter = [], []
            verified_workbook_rows, overlapping_workbooks = 0, 0
            resource_before = resources()
            stamp = int(time.time() * 1000)
            assert stamp > previous_stamp
            assert sql(f"SELECT count(*) FROM samples WHERE sample_ms={stamp}") == "0"
            for first in range(0, count, width):
                gate = Barrier(11, timeout=30)
                tasks = [pool.submit(writer, n, first+1, first+width, cpu, stamp, gate) for n in range(8)]
                overview = pool.submit(view, count, first, gate)
                report = pool.submit(workbook, gate, first, width, cpu, skew, previous)
                gate.wait()
                started, latency = send(first, cpu, stamp)
                ingest.append(latency)
                begin = time.perf_counter()
                result = json.loads(request("dashboard?site=load&q=" + name(first) + "%20CPU"))
                end = time.perf_counter()
                row, = result["rows"]
                assert result["matches"] == 1 and row["host"] == name(first)
                assert row["service"] == "CPU" and row["value"] == values(first, cpu)[0]
                visible.append(1000 * (end - started))
                search.append(1000 * (end - begin))
                dashboard_ms, host_ms, filter_ms = overview.result()
                dashboard.append(dashboard_ms)
                host_list.append(host_ms)
                host_filter.append(filter_ms)
                book_begin, book_end, verified = report.result()
                books.append(1000 * (book_end - book_begin))
                verified_workbook_rows += verified
                writes = [(started, latency)]
                for task in tasks:
                    batch = task.result()
                    writes.extend(batch)
                    ingest.extend(ms for _, ms in batch)
                assert any(start < book_end and start + ms / 1000 > book_begin
                           for start, ms in writes), "XLSX fetch did not overlap acknowledged ingest"
                overlapping_workbooks += 1
            assert len(ingest) == count and server.poll() is None
            assert int(sql("SELECT count(*) FROM samples")) - before == service_count
            audit_started = time.perf_counter()
            audit_wave(count, cpu, skew, stamp, service_count)
            audit_seconds = round(time.perf_counter() - audit_started, 3)
            sql("DROP TABLE wave_baseline")
            if skew:
                # The same fixture proves overflow is rejected, not truncated.
                oversized = list(range(6)) + list(range(5000, 5015))
                request("reports/xlsx?scope=full&site=load&hosts=" +
                        ",".join(name(i) for i in oversized), expected=413)
                print("PASS 510-service workbook rejected HTTP 413", flush=True)
            resource_after = resources()
            assert len(host_list) == len(host_filter) == len(books) == overlapping_workbooks == 20
            assert verified_workbook_rows == 20 * (500 if skew else 200)
            host_stats, filter_stats, visible_stats = stats(host_list), stats(host_filter), stats(visible)
            dashboard_stats, search_stats = stats(dashboard), stats(search)
            targets = dict(host_list_p95=host_stats["p95_ms"] <= 1500,
                           host_filter_p95=filter_stats["p95_ms"] <= 1000,
                           visibility_p95=visible_stats["p95_ms"] <= 30000,
                           dashboard_p95=dashboard_stats["p95_ms"] <= 1500,
                           exact_search_p95=search_stats["p95_ms"] <= 1000)
            print(json.dumps(dict(profile="concurrent", hosts=count, services=service_count,
                                  services_per_host=[10, 30] if skew else [10],
                                  binary_sha256=binary_sha256, runner_logical_cpus=os.cpu_count(),
                                  ingest=stats(ingest), probe_to_dashboard=visible_stats,
                                  exact_search=search_stats, dashboard=dashboard_stats,
                                  xlsx=stats(books), verified_workbook_service_rows=verified_workbook_rows,
                                  overlapping_workbooks=overlapping_workbooks, host_list=host_stats, host_filter=filter_stats,
                                  resources_before=resource_before, resources_after=resource_after,
                                  targets=targets, wave_sample_ms=stamp,
                                  verified_wave_samples=service_count,
                                  prior_history_digest_matches=True,
                                  audit_seconds=audit_seconds)), flush=True)
            assert all(targets.values()), f"concurrent latency budget failed: {targets}"
            previous = count
            previous_stamp = stamp


def stamped_push(port, agent, host, stamp, cpu, replay=False, expected=204):
    payload = dict(site="fault", host=host, cpu=cpu, memory=33, disk=45)
    headers = {"Authorization": "Bearer " + agent, "Content-Type": "application/json",
               "x-hw-sample-ms": str(stamp)}
    with closing(HTTPConnection(LOCAL, port, timeout=10)) as conn:
        conn.request("POST", "/api/replay" if replay else "/api/ingest", json.dumps(payload), headers)
        response = conn.getresponse()
        body = response.read()
        if response.status != expected or b"private-fixture" in body:
            raise RuntimeError(f"unexpected lab response HTTP {response.status}")


def live_state(sql):
    return sql("""SELECT jsonb_build_array(
        (SELECT jsonb_agg(to_jsonb(h) ORDER BY id) FROM monitored_hosts h),
        (SELECT jsonb_agg(to_jsonb(c) ORDER BY id) FROM checks c),
        (SELECT count(*) FROM events), (SELECT count(*) FROM notifications),
        (SELECT count(*) FROM contact_queue), (SELECT count(*) FROM webhook_queue))""")


def storage_lab(port, agent, admin, sql, server):
    """Inject disk_full at sample insertion only in a separate disposable cluster."""
    import select
    now = int(time.time() * 1000)
    stamped_push(port, agent, "storage", now-10000, 20)
    sql("UPDATE checks SET ack='fixture' WHERE service='CPU'")
    before = live_state(sql)
    sql("""CREATE FUNCTION reject_lab_sample() RETURNS trigger LANGUAGE plpgsql AS $fault$
           BEGIN
             RAISE EXCEPTION USING ERRCODE='53100', MESSAGE='private-fixture';
           END; $fault$;
           CREATE TRIGGER lab_write_fault AFTER INSERT ON samples
             FOR EACH ROW EXECUTE FUNCTION reject_lab_sample();""")
    try:
        stamped_push(port, agent, "storage", now, 99, expected=503)
        assert live_state(sql) == before and sql("SELECT count(*) FROM samples") == "3"
        stamped_push(port, agent, "storage", now-20000, 15, replay=True, expected=503)
        assert live_state(sql) == before and sql("SELECT count(*) FROM samples") == "3"
        assert select.select([server.stderr], [], [], 3)[0]
        log = os.read(server.stderr.fileno(), 65536)
        assert b"SQLSTATE 53100" in log and b"private-fixture" not in log
    finally:
        sql("DROP TRIGGER lab_write_fault ON samples; DROP FUNCTION reject_lab_sample()")
    stamped_push(port, agent, "storage", now, 99)
    assert sql("SELECT value FROM checks WHERE service='CPU'") == "99"
    recovered = live_state(sql)
    for _ in range(2):
        stamped_push(port, agent, "storage", now-20000, 15, replay=True)
    assert live_state(sql) == recovered
    assert sql("""SELECT count(*),count(DISTINCT (check_id,sample_ms)),count(state)
                  FROM samples""") == "9|9|6"
    assert server.poll() is None
    print("PASS simulated SQLSTATE 53100, redacted logs, atomic ingest and replay recovery")


def disconnect_lab(port, agent, admin, sql, server):
    """Discard the response after committing a synthetic report, then replay history."""
    stamp = int(time.time()*1000)-5000
    headers = {"Authorization": "Bearer " + agent, "Content-Type": "application/json",
               "x-hw-sample-ms": str(stamp)}
    body = dict(site="fault", host="disconnect", cpu=25, memory=33, disk=45)
    with closing(HTTPConnection(LOCAL, port, timeout=10)) as conn:
        conn.request("POST", "/api/ingest", json.dumps(body), headers)
        deadline = time.monotonic()+10
        while sql("SELECT count(*) FROM samples") != "3":
            if time.monotonic() >= deadline:
                raise RuntimeError("initial commit not visible")
            time.sleep(.05)
        # Close without reading any HTTP status. The synthetic client has no acknowledgement.
    stamped_push(port, agent, "disconnect", stamp+1000, 35)
    current = live_state(sql)
    stamped_push(port, agent, "disconnect", stamp, 25, replay=True)
    assert live_state(sql) == current
    assert sql("SELECT count(*),count(DISTINCT (check_id,sample_ms)) FROM samples") == "6|6"
    assert sql("SELECT value FROM checks WHERE service='CPU'") == "35"
    print("PASS discarded HTTP response, replay deduplication and preservation of newer state")


def operator_lab(port, agent, operator, sql, server, env):
    """Independent 1k fleet. The server and DB are both created by run() on loopback."""
    import math
    from concurrent.futures import wait
    from contextlib import contextmanager

    def request(path, key=operator, body=None, expected=(200,), binary=False):
        with closing(HTTPConnection(LOCAL, port, timeout=20)) as conn:
            conn.request("POST" if body is not None else "GET", "/api/" + path,
                         json.dumps(body) if body is not None else None,
                         {"Authorization": "Bearer " + key, "Content-Type": "application/json"})
            response = conn.getresponse()
            raw = response.read()
            if response.status not in expected:
                raise RuntimeError(f"{path}: HTTP {response.status}")
            if binary:
                return raw
            return json.loads(raw) if raw and response.status == 200 else response.status

    def push(n, cpu=30, allow_busy=False):
        payload = dict(host=f"host-{n:04d}", site="fleet", cpu=cpu, memory=45, disk=20,
                       services={f"lab.{k}": k for k in range(22)})
        return request("ingest", agent, payload, (204, 429) if allow_busy else (204,))

    def samples():
        return int(sql("SELECT count(*) FROM samples"))

    def memory():
        fields = Path(f"/proc/{server.pid}/status").read_text().splitlines()
        return int(next(line for line in fields if line.startswith("VmHWM:")).split()[1])

    def db_size():
        return int(sql("SELECT pg_database_size(current_database())"))

    @contextmanager
    def pause_writes():
        # Lock only this disposable database. Reading the dashboard must remain possible.
        with sp.Popen(["psql", "-XAtq", "-v", "ON_ERROR_STOP=1"], env=env, text=True,
                      stdin=sp.PIPE, stdout=sp.PIPE) as lock:
            try:
                lock.stdin.write("BEGIN; SET LOCAL idle_in_transaction_session_timeout='15s';"
                                 "LOCK TABLE checks IN SHARE MODE; SELECT 1;\n")
                lock.stdin.flush()
                assert lock.stdout.readline().strip() == "1"
                yield
            finally:
                lock.stdin.close()
                lock.wait(timeout=5)  # EOF rolls back the lock transaction.

    start_bytes = db_size()
    with ThreadPoolExecutor(8) as pool, ThreadPoolExecutor(1) as reader:
        assert list(pool.map(push, range(1000))) == [204] * 1000
        sql("UPDATE checks SET decision='active' WHERE decision='new'")
        sql("ANALYZE checks")
        assert samples() == 3000
        # Release the dashboard, a full 500-service report and eight writers together.
        from threading import Barrier
        start = Barrier(10, timeout=10)

        def workbook():
            from io import BytesIO
            from xml.etree import ElementTree
            from zipfile import ZipFile
            start.wait()
            begin = time.perf_counter()
            raw = request(report, binary=True)
            elapsed = 1000 * (time.perf_counter() - begin)
            with ZipFile(BytesIO(raw)) as book:
                assert book.testzip() is None
                for index, count in ((2, 500), (3, 20), (4, 500)):
                    sheet = ElementTree.fromstring(book.read(f"xl/worksheets/sheet{index}.xml"))
                    rows = sheet.findall(".//{*}row")[1:]
                    assert len(rows) == count
                    assert {row.findall(".//{*}t")[1].text for row in rows} == set(selected)
            print(f"PASS concurrent workbook services=500 ms={elapsed:.2f} bytes={len(raw)}", flush=True)

        selected = [f"host-{n:04d}" for n in range(20)]
        report = "reports/xlsx?scope=full&site=fleet&hosts=" + ",".join(selected)
        assert request(report + ",host-0020", expected=(413,)) == 413
        download = reader.submit(workbook)

        def load(offset):
            start.wait()
            for n in range(offset, 1000, 8):
                push(n, 99 if n % 10 == 0 else 30)

        workers = [pool.submit(load, n) for n in range(8)]
        start.wait()
        timings = []
        while any(not task.done() for task in workers):
            begin = time.perf_counter()
            view = request("dashboard?site=fleet")
            timings.append(1000 * (time.perf_counter() - begin))
            assert (view["hosts"], view["services"], len(view["rows"])) == (1000, 25000, 50)
        for task in workers:
            task.result()
        download.result()
        assert timings and samples() == 28000
        p95 = sorted(timings)[math.ceil(.95 * len(timings)) - 1]
        print(f"PASS concurrent dashboard reads={len(timings)} p95_ms={p95:.2f}", flush=True)

    # Walk every host page as Operator, then follow one incident to its graph and ACK.
    fleet = set()
    for page in range(20):
        rows = request(f"hosts?site=fleet&status=enabled&page={page}")
        assert len(rows) == (51 if page < 19 else 50)
        for row in rows[:50]:
            assert sum(row["states"].values()) == row["active"] == 25
            fleet.add(row["host"])
    assert len(fleet) == 1000
    host, = request("hosts?site=fleet&q=host-0000")
    assert host["states"]["CRIT"] == 1
    services = request(f"hosts/{host['id']}")["services"]
    cpu, = [s for s in services if s["name"] == "CPU"]
    path = f"checks/{cpu['id']}"
    assert request("dashboard?site=fleet&status=CRIT")["matches"] == 100
    assert request("dashboard?site=fleet&status=CRIT&noc=true")["matches"] == 100
    detail = request(path)
    assert detail["check"]["state"] == "CRIT" and detail["history"][-1]["value"] == 99
    assert request(path + "/series?days=1")["points"][-1]["high"] == 99
    request(path + "/ack", operator, dict(note="lab", changed=detail["check"]["changed"]), (204,))
    assert request("dashboard?site=fleet&status=ACK")["matches"] == 1
    push(0)
    assert request("dashboard?site=fleet&status=ACK")["matches"] == 0
    assert request("dashboard?site=fleet&status=CRIT&noc=true")["matches"] == 99
    print("PASS operator 1000 hosts / 25000 services, NOC, history, ACK and recovery", flush=True)

    # Force overload with 16 requests and eight slots. Retry only explicit refusals.
    before = samples()
    with ThreadPoolExecutor(16) as pool:
        with pause_writes():
            pending = {pool.submit(push, n, 35, True): n for n in range(16)}
            completed, waiting = wait(pending, timeout=1.5)
            assert len(completed) == len(waiting) == 8
            assert all(f.result() == 429 for f in completed)
            assert request("dashboard?site=fleet")["hosts"] == 1000
            released = time.perf_counter()
        assert all(f.result() == 204 for f in waiting)
        retries = [pool.submit(push, pending[f], 35) for f in completed]
        assert all(f.result() == 204 for f in retries)
        recovery_ms = (time.perf_counter() - released) * 1000
    assert samples() - before == 16 * 25
    assert sql("SELECT count(*) FROM checks WHERE host<'host-0016' AND service='CPU' "
               "AND value=35") == "16"
    print(f"PASS pressure 8 accepted + 8 retried, recovery_ms={recovery_ms:.2f} "
          f"server_peak_kib={memory()} db_growth_bytes={db_size()-start_bytes}", flush=True)


if __name__ == "__main__":
    from benchmark_network import network_fault_lab, network_fault_scale_lab
    from benchmark_storage import storage_fleet_lab, storage_fleet_scale_lab

    for scenario in (storage_lab, disconnect_lab, network_fault_lab, network_fault_scale_lab, storage_fleet_lab, storage_fleet_scale_lab):
        with tempfile.TemporaryDirectory() as directory:
            run(Path(directory), scenario)
    with tempfile.TemporaryDirectory() as directory:
        run(Path(directory), operator_lab)
    with tempfile.TemporaryDirectory() as directory:
        run(Path(directory), mixed_load)
    with tempfile.TemporaryDirectory() as directory:
        run(Path(directory))

