"""Named restore-point recovery from archived WAL in a throwaway hosted lab.

All PostgreSQL and Rust processes bind loopback. No external server, volume,
credentials, or delivery endpoints are accepted. The base backup predates
the named target; both target and post-target WAL segments must be archived.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess as sp
import tempfile
import time

from backup_lab import query, manifest, stamp_ms, wave, inventory, audit
from benchmark import LOCAL, free_port, launch
from benchmark_storage import binary_digest

LSN = re.compile(r"[0-9A-F]+/[0-9A-F]+")
SEGMENT = re.compile(r"[0-9A-F]{24}")


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def ctl(data, *args):
    return ["pg_ctl", "-D", data, "-s", "-w", "-t", "60", *args]


def start(data, log, env):
    assert env["PGHOST"] == LOCAL and env["PGPORT"].isdigit()
    sp.run(ctl(data, "-l", log, "-o", f"-k '' -h {LOCAL} -p {env['PGPORT']}", "start"),
           env=env, check=True, timeout=75)


def stop(data, env):
    if not (data / "postmaster.pid").exists():
        return
    sp.run(ctl(data, "-m", "fast", "stop"), env=env, check=True, timeout=75)


def wait_archive(folder, names, segment_size):
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        if all((folder / name).is_file() and (folder / name).stat().st_size == segment_size
               for name in names):
            return {name: digest(folder / name) for name in names}
        time.sleep(.1)
    raise AssertionError("named target and post-target WAL did not archive")


def named_point(sql, name):
    assert name in ("hwmon_cutoff", "hwmon_after_cutoff")
    lsn = sql(f"SELECT pg_create_restore_point('{name}')")
    assert LSN.fullmatch(lsn)
    segment = sql(f"SELECT pg_walfile_name('{lsn}'::pg_lsn)")
    assert SEGMENT.fullmatch(segment)
    return lsn, segment


def corrupt_base_probe(folder, restored, env, relation_path):
    """A same-length damaged sample page must fail the backup manifest gate."""
    assert re.fullmatch(r"base/[0-9]+/[0-9]+", relation_path)
    bad = folder / "corrupt-base"
    shutil.copytree(restored, bad)
    try:
        original = restored / relation_path
        damaged = bad / relation_path
        assert original.stat().st_size >= 8192
        original_sha = digest(original)
        assert digest(damaged) == original_sha
        with damaged.open("r+b") as f:
            f.seek(128)
            byte = f.read(1)
            assert len(byte) == 1
            f.seek(128)
            f.write(bytes([byte[0] ^ 1]))
        assert damaged.stat().st_size == original.stat().st_size
        assert digest(damaged) != original_sha
        result = sp.run(["pg_verifybackup", bad], env=env, text=True,
                        capture_output=True, timeout=60)
        diagnostic = result.stderr + result.stdout
        assert result.returncode != 0 and "checksum" in diagnostic.lower() and relation_path in diagnostic, (
            "expected corrupted sample page checksum rejection not observed")
        assert digest(original) == original_sha
    finally:
        shutil.rmtree(bad)


def configure_recovery(data, archive, hot_standby):
    assert not (data / "standby.signal").exists()
    assert not (data / "recovery.signal").exists()
    with (data / "postgresql.auto.conf").open("a") as conf:
        conf.write(f"""
archive_mode = off
restore_command = 'cp "{archive}/%f" "%p"'
recovery_target_name = 'hwmon_cutoff'
recovery_target_timeline = 'current'
recovery_target_action = 'promote'
hot_standby = {'on' if hot_standby else 'off'}
""")
    (data / "recovery.signal").touch(mode=0o600)


def missing_wal_probe(folder, base, archive, cutoff, post, env, restored_env):
    """No target WAL means no promotion or writable service, even with later WAL."""
    bad = folder / "missing-wal"
    bad_archive = folder / "missing-archive"
    shutil.copytree(base, bad)
    shutil.copytree(archive, bad_archive, ignore=lambda _path, names: [
        name for name in names if name == cutoff or name.endswith(".partial")])
    assert not (bad / "pg_wal" / cutoff).exists()
    assert not (bad_archive / cutoff).exists() and (bad_archive / post).is_file()
    assert digest(bad_archive / post) == digest(archive / post)
    configure_recovery(bad, bad_archive, hot_standby=False)
    blocked_port = free_port()
    while str(blocked_port) in (env["PGPORT"], restored_env["PGPORT"]):
        blocked_port = free_port()
    bad_env = dict(env, PGPORT=str(blocked_port))
    log = folder / "missing-wal.log"
    try:
        # pg_ctl startup status is not a reliable oracle for the final
        # outcome of archive recovery. Start one process without waiting
        # and observe it until the specific fatal target error and exit.
        sp.run(["pg_ctl", "-D", bad, "-s", "-W", "-l", log,
                "-o", f"-k '' -h {LOCAL} -p {blocked_port}", "start"],
               env=bad_env, stdout=sp.DEVNULL, stderr=sp.DEVNULL, timeout=15, check=True)
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            ready = sp.run(["pg_isready", "-q", "-t", "1", "-h", LOCAL, "-p", str(blocked_port)],
                           env=bad_env, timeout=5).returncode
            assert ready in (1, 2), "missing-WAL instance accepted connections"
            lines = log.read_text().splitlines() if log.exists() else []
            assert not any("database system is ready to accept" in line
                           or "selected new timeline" in line
                           or "archive recovery complete" in line
                           or 'recovery stopping at restore point "hwmon_cutoff"' in line
                           for line in lines), "missing-WAL instance reached readiness or promotion"
            fatal = any("recovery ended before configured recovery target was reached" in line
                        for line in lines)
            if fatal and not (bad / "postmaster.pid").exists():
                assert sp.run(["pg_isready", "-q", "-t", "1", "-h", LOCAL, "-p", str(blocked_port)],
                              env=bad_env, timeout=5).returncode == 2
                assert any(cutoff in line and "No such file" in line for line in lines), (
                    "expected missing archived segment not found")
                break
            time.sleep(.1)
        else:
            raise AssertionError("missing WAL did not produce the required fatal target error and orderly process exit")
    finally:
        stop(bad, bad_env)
    shutil.rmtree(bad)
    shutil.rmtree(bad_archive)


def recover(folder, env, restored_env, port, agent, sql, server, total):
    assert total in (1000, 10000)
    baseline = total // 10
    cutoff = total // 2 if total == 1000 else total
    baseline_samples = 3 * baseline
    cutoff_samples = 3 * (baseline + cutoff)
    source_samples = 3 * (baseline + cutoff + total)
    baseline_inventory = f"{baseline}|{baseline*3}|{baseline_samples}|{baseline_samples}"
    cutoff_inventory = f"{cutoff}|{cutoff*3}|{cutoff_samples}|{cutoff_samples}"
    source_inventory = f"{total}|{total*3}|{source_samples}|{source_samples}"
    copy_inventory = f"{cutoff+1}|{(cutoff+1)*3}|{cutoff_samples+6}|{cutoff_samples+6}"
    new_host = f"host-{total:04d}"
    restored = folder / "restored"
    archive = folder / "archive"
    server_sha = binary_digest(server)
    system_id = sql("SELECT system_identifier FROM pg_control_system()")
    assert system_id.isdigit()
    source_timeline = int(sql("SELECT timeline_id FROM pg_control_checkpoint()"))
    assert source_timeline == 1
    pre = stamp_ms()
    wave(port, agent, range(baseline), pre, 21)
    pre_waves = [(0, baseline-1, pre, 21)]
    assert inventory(sql) == baseline_inventory
    audit(sql, pre_waves)

    # Backup must finish before any cutoff or post-cutoff reports are sent.
    base_start = time.monotonic()
    sp.run(["pg_basebackup", "--no-password", "--checkpoint=fast", "--wal-method=stream",
            "-D", restored], env=env, check=True, timeout=90, stdout=sp.DEVNULL)
    sp.run(["pg_verifybackup", restored], env=env, check=True, timeout=60,
           stdout=sp.DEVNULL)
    base_seconds = time.monotonic() - base_start
    backup_manifest_sha = digest(restored / "backup_manifest")
    corrupt_start = time.monotonic()
    corrupt_base_probe(folder, restored, env, sql("SELECT pg_relation_filepath('public.samples')"))
    corrupt_seconds = time.monotonic() - corrupt_start
    assert digest(restored / "backup_manifest") == backup_manifest_sha
    assert sql("SELECT pg_is_in_recovery()") == "f"
    sql("SELECT pg_create_restore_point('hwmon_backup_boundary')")
    sql("SELECT pg_switch_wal()")  # next named target must require archive WAL.
    cutoff_stamp = stamp_ms()
    assert cutoff_stamp > pre
    wave(port, agent, range(cutoff), cutoff_stamp, 66)
    cutoff_waves = pre_waves + [(0, cutoff-1, cutoff_stamp, 66)]
    assert inventory(sql) == cutoff_inventory
    audit(sql, cutoff_waves)
    expected = manifest(env)
    cutoff_lsn, cutoff_segment = named_point(sql, "hwmon_cutoff")
    assert not (restored / "pg_wal" / cutoff_segment).exists(), "cutoff WAL present in base backup"
    sql("SELECT pg_switch_wal()")  # post-target data goes in a different archived segment.
    post_stamp = stamp_ms()
    assert post_stamp > cutoff_stamp
    wave(port, agent, range(total), post_stamp, 12)
    source_waves = cutoff_waves + [(0, total-1, post_stamp, 12)]
    assert inventory(sql) == source_inventory
    audit(sql, source_waves)
    post_lsn, post_segment = named_point(sql, "hwmon_after_cutoff")
    assert post_segment != cutoff_segment
    assert sql(f"SELECT '{post_lsn}'::pg_lsn > '{cutoff_lsn}'::pg_lsn") == "t"
    sql("SELECT pg_switch_wal()")
    segment_size = int(sql("SELECT pg_size_bytes(current_setting('wal_segment_size'))"))
    assert 1024*1024 <= segment_size <= 64*1024*1024
    wal = wait_archive(archive, (cutoff_segment, post_segment), segment_size)
    source_manifest = manifest(env)
    assert source_manifest != expected
    missing_start = time.monotonic()
    missing_wal_probe(folder, restored, archive, cutoff_segment, post_segment, env, restored_env)
    missing_seconds = time.monotonic() - missing_start
    assert digest(restored / "backup_manifest") == backup_manifest_sha
    assert manifest(env) == source_manifest

    # Base config is copied by pg_basebackup. Override only the isolated
    # recovery instance, turn its archive writes OFF, and create a new timeline.
    # All paths originate in our own freshly created temporary directory.
    configure_recovery(restored, archive, hot_standby=True)
    log = folder / "recovery.log"
    restore_start = time.monotonic()
    start(restored, log, restored_env)

    def restored_sql(statement):
        return query(restored_env, statement)

    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        try:
            if restored_sql("SELECT pg_is_in_recovery()") == "f":
                break
        except sp.CalledProcessError:
            pass
        time.sleep(.2)
    else:
        raise AssertionError("PITR did not promote at named target")
    assert restored_sql("SELECT system_identifier FROM pg_control_system()") == system_id
    assert restored_sql("SELECT current_setting('archive_mode')") == "off"
    assert restored_sql(f"""SELECT pg_last_wal_replay_lsn() >= '{cutoff_lsn}'::pg_lsn
        AND pg_last_wal_replay_lsn() < '{post_lsn}'::pg_lsn""") == "t"
    restored_sql("CHECKPOINT")
    assert int(restored_sql("SELECT timeline_id FROM pg_control_checkpoint()")) > source_timeline
    assert sql("SELECT timeline_id FROM pg_control_checkpoint()") == str(source_timeline)
    # The recovery log must prove the needed archived segment was restored.
    # Never print raw log rows, which could expose unrelated fixture content.
    lines = log.read_text().splitlines()
    assert any(f'restored log file "{cutoff_segment}" from archive' in line for line in lines)
    assert any('recovery stopping at restore point "hwmon_cutoff"' in line for line in lines)
    assert manifest(restored_env) == expected
    assert inventory(restored_sql) == cutoff_inventory
    audit(restored_sql, cutoff_waves)
    assert restored_sql(f"SELECT count(*) FROM samples WHERE sample_ms={post_stamp}") == "0"
    recovered_read_seconds = time.monotonic() - restore_start
    old_max = int(restored_sql("SELECT max(id) FROM checks"))

    def write_probe(copy_port, copy_agent, _ad, _q, copy_server):
        assert binary_digest(copy_server) == server_sha
        stamp = stamp_ms()
        assert stamp > post_stamp
        wave(copy_port, copy_agent, (0, total), stamp, 78)
        assert inventory(restored_sql) == copy_inventory
        audit(restored_sql, cutoff_waves + [(0, 0, stamp, 78), (total, total, stamp, 78)])
        assert int(restored_sql(f"SELECT min(id) FROM checks WHERE host='{new_host}'")) > old_max

    launch(restored_env, restored_sql, write_probe)
    assert manifest(env) == source_manifest
    assert inventory(sql) == source_inventory
    audit(sql, source_waves)
    assert sql(f"SELECT count(*) FROM checks WHERE host='{new_host}'") == "0"
    assert binary_digest(server) == server_sha
    assert all(digest(archive / name) == sha for name, sha in wal.items())
    print(json.dumps(dict(profile="postgresql-named-restore-point" if total == 1000 else "postgresql-named-restore-point-10k",
        baseline_hosts=baseline, baseline_samples=baseline_samples, cutoff_hosts=cutoff,
        cutoff_samples=cutoff_samples, source_hosts=total, source_samples=source_samples,
        post_cutoff_samples_excluded=total*3, restored_new_timeline=True,
        basebackup_verified=True, basebackup_manifest_sha256=backup_manifest_sha,
        same_length_corrupted_base_rejected=True, corrupted_base_probe_seconds=round(corrupt_seconds, 3),
        missing_cutoff_wal_rejected=True, missing_wal_no_promotion=True,
        missing_wal_no_listener=True, missing_wal_probe_seconds=round(missing_seconds, 3),
        cutoff_wal_not_in_basebackup=True, cutoff_wal_archive_read_verified=True,
        post_cutoff_wal_archived=True, wal_segment_bytes=segment_size,
        cutoff_wal_sha256=wal[cutoff_segment], post_cutoff_wal_sha256=wal[post_segment],
        source_exact_oracle=True, restored_exact_oracle=True,
        snapshot_all_public_tables_match=True, source_unchanged=True,
        new_ids_safe=True, basebackup_seconds=round(base_seconds, 3),
        recovery_verify_seconds=round(recovered_read_seconds, 3),
        recovery_write_seconds=round(time.monotonic()-restore_start, 3),
        server_binary_sha256=server_sha, physical_power_loss=False,
        full_vm_restore=False, endurance_24h=False)), flush=True)


def main(total):
    assert os.environ.get("GITHUB_ACTIONS") == "true"
    assert os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted"
    folder = Path(tempfile.mkdtemp(prefix="hwmon-pitr-")).resolve()
    # The temporary path is embedded in PostgreSQL shell commands.
    assert re.fullmatch(r"/[a-zA-Z0-9_./-]+", str(folder))
    source, restored, archive = (folder / name for name in ("source", "restored", "archive"))
    archive.mkdir(mode=0o700)
    first_port, second_port = free_port(), free_port()
    while second_port == first_port:
        second_port = free_port()
    env = dict(PATH=os.environ["PATH"], LC_ALL="C", PGHOST=LOCAL, PGUSER="postgres",
               PGDATABASE="postgres", PGPORT=str(first_port), PGPASSWORD=secrets.token_hex(24))
    restored_env = dict(env, PGPORT=str(second_port))
    try:
        password = folder / "pw"
        with password.open("x") as f:
            password.chmod(0o600)
            f.write(env["PGPASSWORD"] + "\n")
        sp.run(["initdb", "-D", source, "-U", "postgres", "-A", "scram-sha-256",
                "--pwfile", password, "-E", "UTF8"], env=env, check=True,
               stdout=sp.DEVNULL, timeout=60)
        password.unlink()
        with (source / "postgresql.conf").open("a") as conf:
            conf.write(f"""
wal_level = replica
archive_mode = on
archive_command = 'test ! -f "{archive}/%f" && cp "%p" "{archive}/%f.partial" && mv "{archive}/%f.partial" "{archive}/%f" || cmp -s "%p" "{archive}/%f"'
max_wal_senders = 4
""")
        start(source, folder / "source.log", env)

        def sql(statement):
            return query(env, statement)

        assert sql("SELECT current_setting('archive_mode')") == "on"
        def exercise(port, agent, _ad, _sql, server):
            recover(folder, env, restored_env, port, agent, sql, server, total)

        launch(env, sql, exercise)
    finally:
        # Refuse to remove a live cluster's directory if cleanup fails.
        failed = False
        for data, settings in ((folder / "missing-wal", env), (restored, restored_env), (source, env)):
            try:
                stop(data, settings)
            except (sp.SubprocessError, OSError):
                failed = True
        if failed:
            raise RuntimeError("disposable cluster stop failed; directory retained")
        shutil.rmtree(folder)


if __name__ == "__main__":
    for total in (1000, 10000):
        main(total)
