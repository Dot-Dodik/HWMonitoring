"""Exercise the internal enrollment registry on the disposable recovery cluster.

The SQL layer accepts only material produced by the trusted signer; the
certificate bytes here are markers, not TLS certificates. Crypto is tested
separately in agent_pki. No listener, device or external destination is used.
"""
import hashlib
import re
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier


def exercise(sql):
    root_a, root_b = "11" * 32, "22" * 32
    uuid_a = "12345678-1234-4234-8234-123456789abc"
    uuid_b = "12345678-1234-4234-8234-123456789abd"
    uuid_c = "12345678-1234-4234-8234-123456789abe"

    def stage(site, host, pin=root_a, revision=1, ttl=900):
        return sql(f"SELECT stage_agent_enrollment('{site}','{host}',{revision},"
                   f"decode('{pin}','hex'),{ttl})")

    def digest(token):
        assert re.fullmatch(r"e\.[0-9a-f]{64}", token)
        return hashlib.sha256(token.encode()).hexdigest()

    def consume(site, host, token, uuid, cert, pin=root_a):
        return sql(f"SELECT consume_agent_enrollment('{site}','{host}',"
                   f"decode('{digest(token)}','hex'),'{uuid}',"
                   f"decode('{pin}','hex'),decode('{cert.encode().hex()}','hex'))")

    def race(*calls):
        gate = Barrier(len(calls))

        def run(call):
            gate.wait(timeout=10)
            return call()

        with ThreadPoolExecutor(max_workers=len(calls)) as pool:
            return list(pool.map(run, calls))

    sql("""INSERT INTO monitored_hosts(site,host,mode,status) VALUES
        ('enroll-a','fixture','pull','enabled'),
        ('enroll-b','fixture','pull','enabled'),
        ('enroll-a','expired','pull','enabled'),
        ('enroll-a','stale','pull','enabled'),
        ('enroll-a','race-a','pull','enabled'),
        ('enroll-b','race-b','pull','enabled'),
        ('enroll-a','paused','pull','paused'),
        ('enroll-a','push','push','enabled')""")
    assert stage("enroll-a", "missing") == ""
    assert stage("enroll-a", "paused") == ""
    assert stage("enroll-a", "push") == ""
    assert stage("enroll-a", "fixture", ttl=901) == ""
    assert stage("enroll-a", "fixture", pin="11") == ""
    first = stage("enroll-a", "fixture")
    token_a = stage("enroll-a", "fixture")
    token_b = stage("enroll-b", "fixture", root_b)
    assert first != token_a != token_b
    assert sql("SELECT encode(token_digest,'hex') FROM agent_enrollments "
               "WHERE site='enroll-a' AND host='fixture'") == digest(token_a)
    assert consume("enroll-a", "fixture", first, uuid_a, "cert-a") == "f"
    assert consume("enroll-b", "fixture", token_a, uuid_a, "cert-a", root_b) == "f"
    assert consume("enroll-a", "fixture", token_a, uuid_a, "cert-a", root_b) == "f"
    assert consume("enroll-a", "fixture", token_a, uuid_a, "") == "f"
    assert sorted(race(
        lambda: consume("enroll-a", "fixture", token_a, uuid_a, "cert-a"),
        lambda: consume("enroll-a", "fixture", token_a, uuid_a, "cert-a")
    )) == ["f", "t"]
    assert stage("enroll-a", "fixture") == ""
    assert consume("enroll-a", "fixture", token_a, uuid_a, "cert-a") == "f"
    # Same UUID under another site cannot overwrite the original; the other
    # site's token remains usable for a different verified identity.
    assert consume("enroll-b", "fixture", token_b, uuid_a, "cert-b", root_b) == "f"
    assert consume("enroll-b", "fixture", token_b, uuid_b, "cert-a", root_b) == "f"
    assert consume("enroll-b", "fixture", token_b, uuid_b, "cert-b", root_b) == "t"
    assert sql("SELECT encode(leaf_pin,'hex') FROM agent_registrations "
               "WHERE agent_uuid='" + uuid_a + "'") == hashlib.sha256(b"cert-a").hexdigest()

    def rotate(site, uuid, old, new, pin=root_a):
        return sql(f"SELECT rotate_agent_leaf('{site}','{uuid}',"
                   f"decode('{pin}','hex'),decode('{old}','hex'),"
                   f"decode('{new.encode().hex()}','hex'))")

    first_pin = hashlib.sha256(b"cert-a").hexdigest()
    assert rotate("enroll-b", uuid_a, first_pin, "cert-next", root_b) == "f"
    assert rotate("enroll-a", uuid_a, first_pin, "cert-next", root_b) == "f"
    assert rotate("enroll-a", uuid_a, "33" * 32, "cert-next") == "f"
    assert rotate("enroll-a", uuid_a, first_pin, "cert-a") == "f"
    assert sorted(race(
        lambda: rotate("enroll-a", uuid_a, first_pin, "cert-next-a"),
        lambda: rotate("enroll-a", uuid_a, first_pin, "cert-next-b")
    )) == ["f", "t"]
    next_pin = sql("SELECT encode(leaf_pin,'hex') FROM agent_registrations "
                   "WHERE agent_uuid='" + uuid_a + "'")
    assert next_pin != first_pin
    assert rotate("enroll-a", uuid_a, first_pin, "cert-late") == "f"
    assert rotate("enroll-a", uuid_a, next_pin, "cert-a") == "f"
    assert sql("SELECT count(*) FROM agent_retired_leaves WHERE site='enroll-a' "
               f"AND agent_uuid='{uuid_a}' AND previous_pin=decode('{first_pin}','hex') "
               f"AND next_pin=decode('{next_pin}','hex')") == "1"
    sql("UPDATE monitored_hosts SET revision=revision+1 WHERE site='enroll-a' AND host='fixture'")
    assert rotate("enroll-a", uuid_a, next_pin, "cert-stale") == "f"
    sql("UPDATE monitored_hosts SET revision=revision-1 WHERE site='enroll-a' AND host='fixture'")
    print("PASS agent leaf rotation: site, CA, current pin, revision, race and retired pin")

    def recover(pin, old, ttl=900):
        return sql("SELECT recover_agent_enrollment("
                   "(SELECT id FROM monitored_hosts WHERE site='enroll-b' AND host='fixture'),"
                   f"'enroll-b',1,decode('{pin}','hex'),decode('{old}','hex'),"
                   f"{ttl},'synthetic/recovery')")

    pin_b = hashlib.sha256(b"cert-b").hexdigest()
    assert recover(root_b, pin_b) == ""
    sql("UPDATE agent_registrations SET revoked_at=now(),revoked_by='synthetic/admin' "
        "WHERE site='enroll-b' AND host='fixture'")
    assert rotate("enroll-b", uuid_b, pin_b, "cert-b-late", root_b) == "f"
    assert recover(root_a, pin_b) == ""
    assert recover(root_b, pin_b, ttl=0) == ""
    recovered = recover(root_b, pin_b)
    assert digest(recovered)
    assert recover(root_b, pin_b) == ""
    assert consume("enroll-b", "fixture", recovered, uuid_b, "cert-new-b", root_b) == "f"
    replacement = "12345678-1234-4234-8234-123456789abf"
    assert consume("enroll-b", "fixture", recovered, replacement, "cert-new-b", root_b) == "t"
    assert sql("SELECT count(*) FROM agent_revocation_archive WHERE site='enroll-b' "
               f"AND agent_uuid='{uuid_b}' AND leaf_pin=decode('{pin_b}','hex') "
               "AND revoked_by='synthetic/admin' AND recovered_by='synthetic/recovery'") == "1"
    print("PASS agent recovery: old UUID retired, replacement token consumed once")

    expired = stage("enroll-a", "expired", ttl=30)
    sql("""UPDATE agent_enrollments SET created_at=now()-interval '2 minutes',
        expires_at=now()-interval '1 minute' WHERE host='expired'""")
    assert consume("enroll-a", "expired", expired, uuid_c, "cert-c") == "f"
    stale = stage("enroll-a", "stale")
    sql("UPDATE monitored_hosts SET revision=revision+1,alias='edited' WHERE host='stale'")
    assert consume("enroll-a", "stale", stale, uuid_c, "cert-c") == "f"
    assert stage("enroll-a", "stale", revision=2)
    race_a = stage("enroll-a", "race-a")
    race_b = stage("enroll-b", "race-b", root_b)
    assert sorted(race(
        lambda: consume("enroll-a", "race-a", race_a, uuid_c, "cert-c1"),
        lambda: consume("enroll-b", "race-b", race_b, uuid_c, "cert-c2", root_b)
    )) == ["f", "t"]
    assert sql("SELECT count(*) FROM agent_registrations") == "3"
    assert sql("SELECT count(*) FROM agent_enrollments WHERE host LIKE 'race-%'") == "1"
    assert sql("SELECT count(*) FROM agent_enrollments") == "3"
    print("PASS agent enrollment: bound digest, TTL, revision, replacement, replay, "
          "same-host and cross-site UUID races")
