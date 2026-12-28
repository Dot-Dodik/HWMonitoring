"""Real kernel ENOSPC on a dedicated, bounded tmpfs tablespace, never on runner storage."""
from contextlib import closing
import errno
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time

from benchmark import LOCAL, run
from benchmark_storage import binary_digest, state_digest

LIMIT = 64 * 1024 * 1024
SITE = "enospclab"


def mount_info(mount):
    result = subprocess.check_output(
        ["findmnt", "--json", "--target", str(mount), "--output", "TARGET,FSTYPE"], text=True)
    filesystems = json.loads(result)["filesystems"]
    if len(filesystems) != 1 or filesystems[0]["target"] != str(mount) or filesystems[0]["fstype"] != "tmpfs":
        raise RuntimeError("refusing to operate outside the dedicated tmpfs mount")
    space = os.statvfs(mount)
    if not 0 < space.f_blocks * space.f_frsize <= LIMIT:
        raise RuntimeError("refusing an unbounded filesystem")
    return space


def fill(mount):
    """Consume only the available blocks of the explicitly verified bounded tmpfs."""
    space = mount_info(mount)
    size = space.f_bavail * space.f_frsize
    if not 0 < size <= LIMIT:
        raise RuntimeError("invalid bounded filesystem allocation")
    filler = mount / "fault-fill"
    with filler.open("xb") as f:
        os.posix_fallocate(f.fileno(), 0, size)
        os.fsync(f.fileno())
    assert mount_info(mount).f_bavail == 0
    probe = mount / "probe"
    try:
        with probe.open("xb", buffering=0) as f:
            try:
                f.write(b"x" * space.f_frsize)
            except OSError as exc:
                assert exc.errno == errno.ENOSPC
            else:
                raise RuntimeError("kernel did not report ENOSPC on the dedicated filesystem")
    finally:
        probe.unlink(missing_ok=True)
    return filler, size


def report(port, token, host, stamp, value, replay=False):
    assert re.fullmatch(r"fs-(?:existing|new-\d{3})", host)
    assert type(stamp) is int and type(value) is int and 0 <= value <= 100
    with closing(HTTPConnection(LOCAL, port, timeout=10)) as conn:
        conn.request("POST", "/api/replay" if replay else "/api/ingest",
                     json.dumps(dict(site=SITE, host=host, cpu=value, memory=33, disk=45)),
                     {"Authorization": "Bearer " + token, "Content-Type": "application/json",
                      "x-hw-sample-ms": str(stamp)})
        response = conn.getresponse()
        body = response.read(65537)
        assert len(body) <= 65536 and b"No space left on device" not in body
        assert response.status in (204, 503), response.status
        return response.status


def history(sql, condition="true"):
    result = sql(f"""SELECT count(*),count(DISTINCT (check_id,sample_ms)),
        encode(sha256(convert_to(coalesce(string_agg(to_jsonb(s)::text,chr(10)
          ORDER BY check_id,sample_ms),''),'UTF8')),'hex') FROM samples s WHERE {condition}""")
    count, distinct, digest = result.split("|")
    assert count == distinct and count.isdigit() and re.fullmatch("[a-f0-9]{64}", digest)
    return int(count), digest


def exercise(port, agent, admin, sql, server, mount, root):
    binary = binary_digest(server)
    data = Path(sql("SHOW data_directory")).resolve(strict=True)
    if not data.is_relative_to(root) or data.is_relative_to(mount):
        raise RuntimeError("unexpected database directory")
    tablespace = mount / "pgspace"
    tablespace.mkdir(mode=0o700)
    if not re.fullmatch(r"[a-zA-Z0-9/._-]+", str(tablespace)):
        raise RuntimeError("invalid tablespace path")
    # WAL and the rest of the database remain outside this dedicated fault mount.
    sql(f"CREATE TABLESPACE enospc_lab LOCATION '{tablespace}'")
    sql("ALTER TABLE samples SET TABLESPACE enospc_lab")
    relation = data / sql("SELECT pg_relation_filepath('samples')")
    if not relation.resolve(strict=True).is_relative_to(tablespace):
        raise RuntimeError("samples relation is not in the bounded tablespace")
    if (data / "pg_wal").resolve(strict=True).is_relative_to(mount):
        raise RuntimeError("refusing to place WAL on the fault mount")
    sql("ALTER SYSTEM SET log_error_verbosity = 'verbose'")
    assert sql("SELECT pg_reload_conf()") == "t"
    for _ in range(30):
        if sql("SHOW log_error_verbosity") == "verbose":
            break
        time.sleep(0.1)
    else:
        raise RuntimeError("isolated PostgreSQL log verbosity did not reload")
    log = data.parent / "log"
    assert log.is_file() and log.resolve().is_relative_to(root)
    start = int(time.time() * 1000) - 10000
    assert report(port, agent, "fs-existing", start, 20) == 204
    assert history(sql)[0] == 3
    sql("UPDATE checks SET ack='enospc-fixture' WHERE service='CPU'")
    log_offset = log.stat().st_size
    mount_info(mount)
    filler = mount / "fault-fill"
    failures = []
    accepted = 0
    try:
        _, filled_bytes = fill(mount)
        fault_started = time.monotonic()
        # A resident page can still accept rows on a full filesystem. Continue
        # bounded writes until PostgreSQL actually extends the samples relation.
        for kind in ("existing", "new"):
            for i in range(128):
                host = "fs-existing" if kind == "existing" else f"fs-new-{i:03d}"
                stamp = start + 1 + accepted + len(failures)
                value = 90 + i % 10
                before = state_digest(sql)
                prior = history(sql)
                status = report(port, agent, host, stamp, value)
                if status == 204:
                    accepted += 1
                    assert history(sql)[0] == prior[0] + 3
                    continue
                assert state_digest(sql) == before and history(sql) == prior
                assert sql(f"SELECT count(*) FROM samples WHERE sample_ms={stamp}") == "0"
                assert server.poll() is None and mount_info(mount).f_bavail == 0
                failures.append((kind, host, stamp, value))
                break
            else:
                raise RuntimeError(f"no real storage failure observed for {kind} host")
        fault_seconds = time.monotonic() - fault_started
        # Both failures must be explained by PostgreSQL's actual OS ENOSPC,
        # with no trigger or manually raised SQLSTATE used in the experiment.
        with log.open("rb") as stream:
            stream.seek(log_offset)
            recorded = stream.read(1024 * 1024 + 1)
        assert len(recorded) <= 1024 * 1024
        enospc_errors = re.findall(rb"ERROR:\s+53100:.*No space left on device", recorded)
        assert len(enospc_errors) >= 2, "PostgreSQL ENOSPC SQLSTATE evidence missing"
        with closing(HTTPConnection(LOCAL, port, timeout=10)) as conn:
            conn.request("GET", "/api/dashboard?site=enospclab&q=fs-existing",
                         headers={"Authorization": "Bearer " + admin})
            response = conn.getresponse()
            assert response.status == 200
            dashboard = json.loads(response.read(262145))
            assert dashboard["matches"] == 3
            assert {r["service"] for r in dashboard["rows"]} == {"CPU", "Memory", "Filesystem /"}
        before_recovery = history(sql)
        assert before_recovery[0] == 3 * (1 + accepted)
    finally:
        filler.unlink(missing_ok=True)
    available = mount_info(mount).f_bavail * mount_info(mount).f_frsize
    assert available > 0
    recovered = time.monotonic()
    fresh = max(int(time.time() * 1000), failures[-1][2]+1)
    for offset, (_, host, _, _) in enumerate(failures):
        assert report(port, agent, host, fresh+offset, 25+offset) == 204
    current = state_digest(sql)
    for _ in range(2):
        for offset, (_, host, stamp, value) in enumerate(failures):
            assert report(port, agent, host, stamp, value, replay=True) == 204
            assert sql(f"""SELECT count(*) FROM samples s JOIN checks c ON c.id=s.check_id
                WHERE c.site='{SITE}' AND c.host='{host}' AND s.sample_ms={stamp}
                AND s.state IS NULL AND s.ts=to_timestamp({stamp}::bigint/1000.0)
                AND s.value=CASE c.service WHEN 'CPU' THEN {value}
                  WHEN 'Memory' THEN 33 WHEN 'Filesystem /' THEN 45 END""") == "3"
            assert sql(f"""SELECT count(*) FROM checks c JOIN samples s ON c.id=s.check_id
                WHERE c.site='{SITE}' AND c.host='{host}' AND s.sample_ms={fresh+offset}
                AND c.state=s.state AND c.value=s.value""") == "3"
        assert state_digest(sql) == current
        assert history(sql)[0] == before_recovery[0] + 12
    stamps = ",".join(str(f[2]) for f in failures)
    assert history(sql, f"sample_ms<{fresh} AND sample_ms NOT IN ({stamps})") == before_recovery
    assert server.poll() is None and binary_digest(server) == binary
    print(json.dumps(dict(profile="kernel-enospc-tmpfs-tablespace",
        filesystem_bytes=LIMIT, filled_bytes=filled_bytes, available_after_repair_bytes=available,
        kernel_enospc=True, postgresql_53100_errors=len(enospc_errors),
        existing_host_http_503=1, new_host_http_503=1, accepted_before_failure=accepted,
        atomic_rollback=True, dashboard_read_during_fault=True,
        recovery_http_204=2, replay_http_204=4, history_unchanged=True,
        unique_samples=history(sql)[0], binary_sha256=binary,
        fault_seconds=round(fault_seconds,3),
        recovery_replay_audit_seconds=round(time.monotonic()-recovered,3),
        physical_disk_failure=False, endurance_24h=False)), flush=True)


def main():
    # Mounting a filesystem is permitted only on a disposable GitHub-hosted
    # runner; never reuse a user-supplied mount, server, or database.
    if os.environ.get("GITHUB_ACTIONS") != "true" or os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted":
        raise RuntimeError("ENOSPC test requires a disposable GitHub-hosted runner")
    runner = Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
    if not runner.is_dir() or os.getuid() == 0:
        raise RuntimeError("expected a non-root runner with its own temporary directory")
    root = Path(tempfile.mkdtemp(prefix="hwmon-enospc-", dir=runner)).resolve()
    mount = root / "bounded"
    mount.mkdir()
    mounted = False
    try:
        subprocess.run(["sudo", "-n", "mount", "-t", "tmpfs", "-o",
                        f"size={LIMIT},mode=0700,uid={os.getuid()},gid={os.getgid()},nosuid,nodev,noexec",
                        "tmpfs", str(mount)], check=True)
        mounted = True
        mount_info(mount)
        with tempfile.TemporaryDirectory(dir=root, prefix="cluster-") as folder:
            run(Path(folder), lambda port, agent, admin, sql, server:
                exercise(port, agent, admin, sql, server, mount, root))
    finally:
        if mounted:
            # Do not delete a still-mounted directory or unmount another filesystem.
            mount_info(mount)
            subprocess.run(["sudo", "-n", "umount", str(mount)], check=True)
        shutil.rmtree(root)


if __name__ == "__main__":
    main()
