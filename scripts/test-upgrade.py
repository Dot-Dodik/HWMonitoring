"""Start the release server twice against supported disposable databases."""
import json
import io
import zipfile
from xml.etree import ElementTree
import tempfile
from pathlib import Path
from contextlib import closing
from http.client import HTTPConnection
import subprocess as sp
import socketserver
import threading
import time

from benchmark import run, LOCAL

BASELINES = (
    ("v2.4.0", "41a5ac6e10fd0abfbd6bc5ee5d6bd0444aa0cfe75bb0058e1b53052d1f466a1d", 16),
    ("v2.3.0", "1c4660d544b114964c07e3bef1a1b55e445c87293d01e341b8a45accda8ae4ce", 15),
    ("v1.0.0", "9a8b276c60d2448a520697a2e4bcf55540e15d9af4468f3d7aa89c029af68598", 9),
    ("v1.8.0", "a80d0e0e020cef0aae1be8d44215cf51072ddfd5504f87fae3055444020a4228", 13),
)


def seed(sql, commit, revision):
    schema = sp.check_output(["git", "show", commit + ":src/schema.sql"], text=True)
    sql("BEGIN; CREATE TABLE rustmon_migrations(revision integer PRIMARY KEY);"
        f"INSERT INTO rustmon_migrations VALUES ({revision});" + schema + """
        INSERT INTO monitored_hosts(site,host,alias) VALUES ('lab','legacy','Before upgrade');
        INSERT INTO checks(site,host,service,value,state,ack,rule_warn,rule_crit,rule_unit)
        VALUES ('lab','legacy','CPU',95,'CRIT','investigating',70,90,'%');
        INSERT INTO samples(check_id,value,state) SELECT id,value,state FROM checks;
        COMMIT;""")
    if revision == 16:
        sql("""INSERT INTO contact_policy(person,zone,daily_at,weekdays,delay_minutes,cooldown_minutes)
            VALUES ('pic','WITA','08:30',true,0,0),
                   ('supervisor','WIT',NULL,false,45,0),
                   ('it_ops','WIB',NULL,false,0,15)""")
    if revision == 15:
        # A real v2.3 queue row has neither digest metadata nor a policy.
        sql("""BEGIN;
            INSERT INTO host_cardbook(host_id,revision,contacts)
            VALUES(1,7,'{"pic":{"email":"legacy@example.invalid"}}');
            INSERT INTO contact_queue(notification,host_id,revision,channel,person,attempts,due)
            SELECT id,1,7,'email','pic',2,now()+interval '1 day'
            FROM notifications WHERE check_id=1 ORDER BY id LIMIT 1;
            COMMIT;""")


def verify_oidc_attempts(sql):
    state = "decode(repeat('aa',32),'hex')"
    browser = "decode(repeat('bb',32),'hex')"
    other = "decode(repeat('cc',32),'hex')"
    sealed = "decode(repeat('dd',114),'hex')"
    stage = f"SELECT stage_oidc_attempt({state},{browser},{sealed},300)"
    consume = f"SELECT count(*) FROM consume_oidc_attempt({state},{browser})"
    assert sql(stage) == "f"
    sql("UPDATE authentication_policy SET totp_enabled=true")
    assert sql(stage) == "f"
    sql("UPDATE authentication_policy SET google_oidc_enabled=true,totp_enabled=false")
    assert sql(stage) == "t"
    assert sql(stage) == "f"
    assert sql(f"SELECT count(*) FROM consume_oidc_attempt({state},{other})") == "0"
    assert sql(f"SELECT count(*) FROM consume_oidc_attempt({other},{browser})") == "0"
    assert sql(consume) == "1"
    assert sql(consume) == "0"
    assert sql(stage) == "t"
    sql("UPDATE authentication_policy SET revision=revision+1")
    assert sql(consume) == "0"
    sql("""UPDATE oidc_login_attempts SET policy_revision=2,
           created_at=now()-interval '6 minutes',expires_at=now()-interval '1 minute'""")
    assert sql(consume) == "0"
    sql("DELETE FROM oidc_login_attempts")
    sql("UPDATE authentication_policy SET google_oidc_enabled=false,revision=1")
    print("PASS OIDC attempt policy, browser binding, replay and expiry")


def verify_google_identity(sql):
    issuer = "'https://accounts.google.com'"
    subject = "'Fixture-01'"
    lookup = f"SELECT coalesce(google_oidc_role({issuer},{subject},1),'denied')"
    assert sql(lookup) == "denied"
    sql(f"""DO $check$
        BEGIN
            INSERT INTO google_oidc_identities(issuer,subject,role)
            VALUES ({issuer},'forbidden-admin','admin');
            RAISE EXCEPTION 'OIDC allowlist accepted administrative role';
        EXCEPTION WHEN check_violation THEN NULL;
        END $check$""")
    sql(f"INSERT INTO google_oidc_identities(issuer,subject,role) VALUES ({issuer},{subject},'operator')")
    assert sql(lookup) == "denied"
    sql("UPDATE authentication_policy SET google_oidc_enabled=true")
    assert sql(lookup) == "operator"
    assert sql(f"SELECT coalesce(google_oidc_role({issuer},{subject},2),'denied')") == "denied"
    assert sql(f"SELECT coalesce(google_oidc_role({issuer},'fixture-01',1),'denied')") == "denied"
    assert sql(f"SELECT coalesce(google_oidc_role('https://example.invalid',{subject},1),'denied')") == "denied"
    sql("UPDATE google_oidc_identities SET enabled=false")
    assert sql(lookup) == "denied"
    sql("DELETE FROM google_oidc_identities")
    sql("UPDATE authentication_policy SET google_oidc_enabled=false")
    print("PASS explicit Google issuer and subject mapping at current policy revision")


def verify_google_session(sql):
    from concurrent.futures import ThreadPoolExecutor

    issuer = "'https://accounts.google.com'"
    subject = "'session-fixture'"
    grant = "decode(repeat('aa',32),'hex')"
    browser = "decode(repeat('bb',32),'hex')"
    wrong = "decode(repeat('cc',32),'hex')"
    session = "decode(repeat('dd',32),'hex')"
    stage = f"SELECT stage_google_grant({grant},{browser},{issuer},{subject},1)"
    consume = f"SELECT consume_google_grant({grant},{browser},{session})"
    lookup = f"SELECT subject,role FROM google_session_identity({session})"
    sql(f"INSERT INTO google_oidc_identities(issuer,subject,role) VALUES ({issuer},{subject},'viewer')")
    assert sql(stage) == "f"
    sql("UPDATE authentication_policy SET google_oidc_enabled=true,totp_enabled=true")
    assert sql(stage) == "t"
    assert sql(consume) == "f"
    sql("UPDATE authentication_policy SET totp_enabled=false")
    assert sql(stage) == "f"
    assert sql(f"SELECT consume_google_grant({grant},{wrong},{session})") == "f"
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(sql, [consume, consume])) == ["f", "t"]
    assert sql(consume) == "f"
    assert sql(lookup) == "session-fixture|viewer"
    sql("UPDATE authentication_policy SET totp_enabled=true")
    assert sql(lookup) == ""
    sql("UPDATE authentication_policy SET totp_enabled=false,revision=2")
    assert sql(lookup) == ""
    assert sql(stage) == "f"
    sql("UPDATE authentication_policy SET revision=1")
    assert sql(stage) == "t"
    sql("UPDATE google_oidc_grants SET expires_at=now()-interval '1 second'")
    assert sql(consume) == "f"
    sql("UPDATE google_oidc_sessions SET expires_at=now()-interval '1 second'")
    assert sql(lookup) == ""
    sql(f"DELETE FROM google_oidc_identities WHERE issuer={issuer} AND subject={subject}")
    assert sql("SELECT count(*) FROM google_oidc_sessions") == "0"
    assert sql("SELECT count(*) FROM google_oidc_grants") == "0"
    sql("UPDATE authentication_policy SET google_oidc_enabled=false")
    print("PASS Google session handoff binding, single use, expiry and policy revocation")


def verify_totp_storage(sql):
    from concurrent.futures import ThreadPoolExecutor

    generation = "decode(repeat('ee',32),'hex')"
    wrong_generation = "decode(repeat('ff',32),'hex')"
    digest = "decode(repeat('aa',32),'hex')"
    current = "floor(extract(epoch FROM clock_timestamp())/30)::bigint"
    sql(f"""INSERT INTO totp_factors(provider,subject,generation,sealed)
          VALUES ('local','hwadmin',{generation},decode(repeat('12',48),'hex'));
        INSERT INTO totp_recovery_codes(generation,digest) VALUES ({generation},{digest})""")
    use_code = f"SELECT consume_totp_recovery('local','hwadmin',{generation},{digest},1)"
    sql("UPDATE authentication_policy SET google_oidc_enabled=true")
    assert sql(use_code) == "f"
    sql("UPDATE authentication_policy SET google_oidc_enabled=false,totp_enabled=true")
    assert sql(f"SELECT consume_totp_step('local','hwadmin',{wrong_generation},{current},1)") == "f"
    assert sql(f"SELECT consume_totp_step('local','hwadmin',{generation},{current}-3,1)") == "f"
    assert sql(f"SELECT consume_totp_step('local','hwadmin',{generation},{current}+3,1)") == "f"
    step = sql(f"SELECT {current}")
    use_step = f"SELECT consume_totp_step('local','hwadmin',{generation},{step},1)"
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(sql, [use_step, use_step])) == ["f", "t"]
    assert sql(use_step) == "f"
    assert sql(f"SELECT consume_totp_recovery('ldap','hwadmin',{generation},{digest},1)") == "f"
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(sql, [use_code, use_code])) == ["f", "t"]
    sql(f"INSERT INTO totp_recovery_codes(generation,digest) VALUES ({generation},{digest})")
    sql("UPDATE authentication_policy SET revision=2")
    assert sql(use_step) == "f"
    assert sql(use_code) == "f"
    assert sql(f"SELECT consume_totp_recovery('local','hwadmin',{generation},{digest},2)") == "t"
    sql("DELETE FROM totp_factors")
    sql("UPDATE authentication_policy SET totp_enabled=false,revision=1")
    print("PASS TOTP enrollment binding, accepted window, replay and one-time recovery codes")


def verify_restore(sql):
    result = sql("""SELECT (SELECT max(revision) FROM rustmon_migrations),
        h.alias,c.ack,c.rule_warn,c.rule_crit,s.value,b.revision,
        b.contacts->'pic'->>'email',q.attempts,
        (SELECT count(*) FROM monitored_hosts)
        FROM monitored_hosts h JOIN checks c USING(site,host)
        JOIN samples s ON s.check_id=c.id
        JOIN host_cardbook b ON b.host_id=h.id
        JOIN contact_queue q ON q.host_id=h.id AND q.revision=b.revision
        WHERE c.service='CPU' AND h.host='legacy'""")
    if result != "15|Before upgrade|investigating|70|90|95|7|legacy@example.invalid|2|1":
        raise RuntimeError("restored v2.3 snapshot differs from seed")
    print("PASS v2.3 database restore after two starts")


def verify_export(data):
    with zipfile.ZipFile(io.BytesIO(data)) as book:
        if book.testzip() is not None:
            raise RuntimeError("invalid export CRC")
        cells = []
        for name in book.namelist():
            if name.startswith("xl/worksheets/sheet") and name.endswith(".xml"):
                cells.extend(ElementTree.fromstring(book.read(name)).itertext())
        content = " ".join(cells)
        if "SLA 24 jam" not in book.read("xl/workbook.xml").decode():
            raise RuntimeError("missing daily SLA worksheet")
        hourly = [ElementTree.fromstring(book.read(name)) for name in book.namelist()
                  if name.startswith("xl/worksheets/sheet") and name.endswith(".xml")
                  and b"Tanpa data (detik)" in book.read(name)]
        if len(hourly) != 1 or len(hourly[0].findall(".//{*}row")) != 25:
            raise RuntimeError("expected hourly header plus 24 rows")
        print("PASS daily XLSX with 24 SLA rows")
        if "legacy" not in content or "CPU" not in content or "legacy@example.invalid" in content:
            raise RuntimeError("unexpected service or contact in migrated export")


def verify(port, token, admin, sql, server, revision):
    def request(path, key, payload=None):
        with closing(HTTPConnection(LOCAL, port, timeout=8)) as c:
            c.request("POST" if payload else "GET", "/api/" + path,
                      json.dumps(payload) if payload else None,
                      {"Authorization": "Bearer " + key, "Content-Type": "application/json"})
            res = c.getresponse()
            if res.status != (204 if payload else 200):
                raise RuntimeError(f"{path} returned {res.status}")
            if not payload:
                if "/xlsx?" in path:
                    return res.read()
                return json.load(res)

    item = request("checks/1", admin)
    check = item["check"]
    if (check["host"], check["ack"], check["rule_warn"], check["rule_crit"]) != (
            "legacy", "investigating", 70, 90) or item["history"][0]["value"] != 95:
        raise RuntimeError("legacy data changed")
    if sql("SELECT alias FROM monitored_hosts WHERE host='legacy'") != "Before upgrade":
        raise RuntimeError("host alias changed")
    if sql(f"SELECT count(*) FROM rustmon_migrations WHERE revision IN ({revision},18,19,20,21,22,23,24,25,26,27,28,29,30,31,32,33,34,35,36,37,38,39,40,41,42,43,44,45,46,47,48,49)") != "33":
        raise RuntimeError("missing migrations")
    if request("auth-policy", admin) != {
        "revision": 1, "google_oidc_enabled": False, "totp_enabled": False
    }:
        raise RuntimeError("expected both candidate login providers to be disabled")
    if request("local-admin", admin) != {"setup": True}:
        raise RuntimeError("expected uninitialized local admin after legacy upgrade")
    if revision == 15:
        verify_oidc_attempts(sql)
        verify_google_identity(sql)
        verify_google_session(sql)
        verify_totp_storage(sql)
        verify_export(request("checks/1/xlsx?days=1", admin))
        saved = sql("""SELECT b.revision,b.contacts->'pic'->>'email',q.attempts,
            q.digest_at IS NULL AND q.items IS NULL AND NOT q.escalation,
            contact_message(q) FROM contact_queue q JOIN host_cardbook b USING(host_id)
            WHERE q.revision=b.revision AND q.due>now()""")
        if saved != "7|legacy@example.invalid|2|t|CRIT lab legacy CPU":
            raise RuntimeError("legacy contact delivery changed")
    elif sql("SELECT count(*) FROM host_cardbook") != "0":
        raise RuntimeError("unexpected contacts")
    expected_policies = 3 if revision == 16 else 0
    if sql("SELECT count(*) FROM report_schedule") != "0" or (
            sql("SELECT count(*) FROM contact_policy") != str(expected_policies)):
        raise RuntimeError("upgrade changed scheduling")
    if revision == 16:
        preserved = sql("""SELECT count(*) FROM contact_policy WHERE
            (person='pic' AND zone='WITA' AND daily_at=time '08:30' AND weekdays
             AND delay_minutes=0 AND cooldown_minutes=0) OR
            (person='supervisor' AND zone='WIT' AND daily_at IS NULL AND NOT weekdays
             AND delay_minutes=45 AND cooldown_minutes=0) OR
            (person='it_ops' AND zone='WIB' AND daily_at IS NULL AND NOT weekdays
             AND delay_minutes=0 AND cooldown_minutes=15)""")
        if preserved != "3":
            raise RuntimeError("v2.4 Cardbook policies changed")
        print("PASS v2.4 digest schedule, escalation and cooldown")
    if sql("SELECT count(*) FROM webhook_queue") != "0":
        raise RuntimeError("unexpected notification")
    if len(item["history"]) == 1:
        request("ingest", token, dict(site="lab", host="legacy", cpu=98, memory=40, disk=40))
        request("ingest", token, dict(site="lab", host="mobile", version=2, complete=True,
                metrics=[dict(id="Memory", unit="percent", value=40, limits=None)]))
    if len(request("checks/1", admin)["history"]) != 2:
        raise RuntimeError("legacy ingestion")
    if sql("SELECT count(*) FROM monitored_hosts WHERE site='lab'") != "2":
        raise RuntimeError("mobile ingestion")
    print("PASS legacy data, ACK, rule, alias and v1/v2 ingestion")


def inventory_check(port, token, admin, sql):
    def call(body=None, key=token, status=204):
        path = "/api/inventory" if body else "/api/hosts/" + host_id
        with closing(HTTPConnection(LOCAL, port, timeout=10)) as conn:
            conn.request("POST" if body else "GET", path, json.dumps(body) if body else None,
                         {"Authorization": "Bearer " + key, "Content-Type": "application/json"})
            res = conn.getresponse()
            assert res.status == status, (path, status, res.status)
            if status == 200:
                return json.load(res)["inventory"]

    host_id = sql("SELECT id FROM monitored_hosts WHERE site='fixture' AND host='node-1'")
    assert call(None, admin, 200) is None
    packages = [[f"sample-{n}", "1.0"] for n in range(1200)]
    report = dict(site="fixture", host="node-1", cpu="Lab CPU", memory_kib=8388608,
                  os="Linux", packages=packages)
    call(report, "invalid", 401)
    call(dict(report, site="other"), status=404)
    call(dict(report, memory_kib=-1), status=422)
    call(dict(report, packages=[["pkg", ""]]), status=422)
    call(report)
    inv = call(None, admin, 200)
    assert not inv["stale"] and inv["data"]["packages"] == packages
    sql("UPDATE host_inventory SET received_at=now()-interval '49 hours'")
    assert call(None, admin, 200)["stale"]
    call(dict(report, packages=[], model="Lab workstation"))
    updated = call(None, admin, 200)
    assert updated["data"]["packages"] == [] and not updated["stale"]
    assert updated["data"]["model"] == "Lab workstation"
    assert sql("SELECT count(*) FROM host_inventory") == "1"
    assert sql("SELECT count(*) FROM checks") == "1515"
    print("PASS inventory validation, isolation, replacement and freshness")


def bulk_check(port, admin, sql):
    def call(payload=None, status=200):
        with closing(HTTPConnection(LOCAL, port, timeout=10)) as conn:
            conn.request("POST" if payload else "GET", "/api/bulk",
                         json.dumps(payload) if payload else None,
                         {"Authorization": "Bearer " + admin, "Content-Type": "application/json"})
            response = conn.getresponse()
            assert response.status == status, (response.status, response.read())
            if status == 200:
                return json.load(response)

    def target(service):
        return json.loads(sql("SELECT json_build_object('id',id,'changed',changed,"
                              "'revision',downtime_revision) FROM checks "
                              f"WHERE service='service-{service}'"))

    ok, warn = target(1), target(1340)
    req = dict(action="ack", start=0, minutes=0, note="lab",
               targets=[ok, warn], request_id="a"*32)
    call(dict(req, targets=[warn, warn]), 400)
    call(dict(req, targets=[]), 400)
    call(dict(req, targets=[warn]*51), 400)
    result = call(req)
    assert {r["id"]: r["result"] for r in result} == {ok["id"]: "ok", warn["id"]: "applied"}
    assert call(req) == result and len(call()) == 1
    call(dict(req, note="conflict"), 409)
    assert call(dict(req, targets=[warn], request_id="b"*32))[0]["result"] == "acknowledged"

    maintenance = dict(req, action="downtime", minutes=60, targets=[ok], request_id="c"*32)
    call(dict(maintenance, minutes=0), 400)
    call(dict(maintenance, minutes=10081), 400)
    assert call(maintenance)[0]["result"] == "applied"
    assert call(maintenance)[0]["result"] == "applied"
    assert target(1)["revision"] == 1
    assert call(dict(maintenance, request_id="d"*32, targets=[target(1)]))[0]["result"] == "overlap"
    check_id = ok["id"]
    count = f"SELECT count(*) FROM notifications WHERE check_id={check_id}"
    before = sql(count)
    sql(f"UPDATE checks SET state='CRIT',changed=now() WHERE id={check_id}")
    assert sql(count) == before
    assert sql(f"SELECT count(*) FROM events WHERE state='CRIT' AND check_id={check_id}") != "0"
    assert call(dict(req, targets=[ok], request_id="e"*32))[0]["result"] == "stale"
    cancel = dict(req, action="cancel", targets=[target(1)], request_id="f"*32)
    assert call(cancel)[0]["result"] == "applied"
    assert call(dict(cancel, request_id="1"*32))[0]["result"] == "stale"
    sql(f"UPDATE checks SET state='OK',changed=now() WHERE id={check_id}")
    assert int(sql(count)) == int(before) + 1
    future = int(sql("SELECT extract(epoch FROM now())::bigint + 3600"))
    scheduled = dict(maintenance, targets=[target(1)], start=future, request_id="2"*32)
    assert call(scheduled)[0]["result"] == "applied"
    sql(f"UPDATE checks SET state='WARN',changed=now() WHERE id={check_id}")
    assert int(sql(count)) == int(before) + 2
    sql(f"UPDATE checks SET downtime_start=1,downtime_end=2 WHERE id={check_id}")
    sql(f"UPDATE checks SET state='OK',changed=now() WHERE id={check_id}")
    assert int(sql(count)) == int(before) + 3
    assert call()[0]["action"] == "downtime"
    print("PASS bulk actions, idempotency, audit, stale targets and downtime boundaries")


def setup_check(port, admin, sql):
    def call(path, body=None, code=200):
        with closing(HTTPConnection(LOCAL, port, timeout=10)) as conn:
            conn.request("GET" if body is None else "POST", "/api/" + path,
                         None if body is None else json.dumps(body),
                         {"Authorization": "Bearer " + admin, "Content-Type": "application/json"})
            response = conn.getresponse()
            if code is None and response.status == 409:
                return None
            assert response.status == (code or 200), (path, response.status, response.read())
            if response.status == 200:
                return json.load(response)

    # No dispatcher or contact URLs in this disposable cluster.
    path = "hosts/" + sql("SELECT id FROM monitored_hosts WHERE site='fixture' AND host='node-1'") + "/contacts"
    first, second = call(path), call(path)
    assert first == second == dict(revision=0, contacts={})
    first["contacts"] = {"pic": {"name": "Synthetic", "email": "one@example.invalid"}}
    call(path, first, 204)
    call(path, second, 409)
    newer = call(path)
    assert newer == dict(revision=1, contacts=first["contacts"])
    call(path, dict(revision=1, contacts={"pic": {"email": "invalid"}}), 422)
    assert call(path) == newer
    call(path, dict(revision=1, contacts={}), 204)
    call(path, newer, 409)
    assert call(path) == dict(revision=2, contacts={})
    print("PASS Cardbook competing edits, invalid address, clear and stale revision")

    # Insert the owner's copy last, so ID ordering alone would hide it.
    sql("""INSERT INTO dashboard_layouts(owner,site,reader,layout)
        SELECT 'ldap/fixture-'||n,'pages',
               CASE WHEN n<=105 THEN 'token/admin' ELSE NULL END,'{}'::jsonb
        FROM generate_series(1,110) AS n;""")
    layout = dict(site="pages", revision=0, reader="token/viewer", order=[0,1,2,3], wide=[])
    saved = call("layouts", layout)
    path = "layouts?site=pages"
    first = call(path)
    assert len(first) == 100 and first[0]["mine"] and first[0]["id"] == saved["id"]
    cursor = str(first[-1]["id"])
    second = call(path + "&after=" + cursor)
    assert len(second) == 6 and len({r["id"] for r in first + second}) == 106
    assert all(r["layout"] is None and not r["mine"] for r in second)
    call(path + "&after=0", code=400)
    call(path + "&after=" + cursor + "&id=" + str(saved["id"]), code=400)
    layout.update(id=saved["id"], revision=saved["revision"], reader=None)
    call("layouts", layout)
    assert call(path)[0]["reader"] is None
    print("PASS paged layout ACL, owner priority, private rows and revocation")

    def config(index):
        return dict(site="fixture", host=f"node-{index}", alias="", status="paused",
                    id=int(sql(f"SELECT id FROM monitored_hosts WHERE host='node-{index}'")),
                    mode="push", revision=1)

    a, b = config(2), config(3)
    endpoint = "host-changes"
    host = "hosts/" + str(a["id"])
    before = call(host)
    call(endpoint, [], 400)
    call(endpoint, [a, a], 400)
    call(endpoint, [a, dict(b, site="other")], 409)
    call(endpoint, [a, dict(b, revision=2)], 409)
    call(endpoint, [a, dict(b, mode="pull", status="enabled")], 422)
    assert call(host)["host"]["status"] == "enabled"
    assert call(host + "/history") == []
    assert len(call(endpoint, [a, b])) == 2
    call(endpoint, [a, b], 409)
    history = call(host + "/history")
    assert len(history) == 1 and history[0]["status"] == "enabled"
    assert call(host)["host"]["status"] == "paused"
    restored = [dict(item, status="enabled", revision=2) for item in (a, b)]
    assert len(call(endpoint, restored)) == 2
    assert call(host)["services"] == before["services"]
    for revision in range(3, 25):
        call("hosts", dict(restored[0], revision=revision, alias=f"rev-{revision}"))
    revisions = call(host + "/history")
    assert [row["revision"] for row in revisions] == list(range(24, 4, -1))
    check = before["services"][0]
    service = host + "/services/" + str(check["id"])
    decision = dict(previous="active", decision="ignored", seen=check["seen"], misses=0)
    call(service, dict(decision, decision="active"), 400)
    call(service, decision, 204)
    call(service, decision, 409)
    call(service, dict(decision, previous="ignored", decision="active"), 204)
    # Lab only. Simulate a competing administrator before the second batch.
    batches = [[dict(config(i), alias="pilot", status="enabled") for i in (n, n+1)]
               for n in (4, 6, 8)]
    call("hosts", dict(batches[1][1], alias="concurrent"))
    undo = []
    recipe = dict(revision=2, interval=30, plugins=["queue"])
    for batch in batches:
        applied = call(endpoint, batch, code=None)
        if applied is None:
            break
        assert sorted(row["id"] for row in applied) == sorted(item["id"] for item in batch)
        for item in batch:
            path = "hosts/" + str(item["id"])
            old = call(path + "/history")[0]
            undo.append(dict(item, alias=old["alias"], mode=old["mode"],
                             status=old["status"], revision=old["revision"] + 1))
            call(path + "/profile", dict(recipe, plugins=["queue", "queue"]), 400)
            assert call(path + "/profile", recipe) == dict(
                recipe, version=1, site="fixture", host=item["host"], mode="push")
    assert len(undo) == 2
    assert len(call(endpoint, undo)) == 2
    for item in undo:
        path = "hosts/" + str(item["id"])
        call(path + "/profile", recipe, 409)
        current = call(path)["host"]
        assert current["revision"] == 3
        assert all(current[key] == item[key] for key in ("alias", "mode", "status"))
    assert call("hosts/" + str(batches[1][1]["id"]))["host"]["alias"] == "concurrent"
    for item in [batches[1][0], *batches[2]]:
        assert call("hosts/" + str(item["id"]) + "/history") == []
    print("PASS profile batches stop on conflict and restore pilot settings")
    print("PASS grouped activation, stale rollback, 20 revisions and discovery conflicts")


def poll_window_check(sql):
    """Exercise real claim SQL in a transaction invisible to other sessions."""
    claim = (Path(__file__).resolve().parents[1] / "src/claim.sql").read_text()
    result = sql("""
        BEGIN;
        CREATE TEMP TABLE monitored_hosts
            (LIKE public.monitored_hosts INCLUDING ALL) ON COMMIT DROP;
        INSERT INTO monitored_hosts(site,host,mode,status,last_seen,next_poll)
        SELECT 'window', 'node-'||n,
            CASE WHEN n=1 THEN 'push' WHEN n IN (2,7) THEN 'hybrid' ELSE 'pull' END,
            CASE WHEN n=3 THEN 'paused' WHEN n=4 THEN 'archived' ELSE 'enabled' END,
            CASE WHEN n=2 THEN now() ELSE now()-interval '3 minutes' END,
            CASE WHEN n=5 THEN now()+interval '1 hour' ELSE now()-interval '1 minute' END
        FROM generate_series(1,10000) n ORDER BY n;
        CREATE FUNCTION pg_temp.targets() RETURNS text[] LANGUAGE SQL AS $targets$
            SELECT array_agg('window/node-'||n) FROM generate_series(1,10000) n WHERE n<>6
        $targets$;
        PREPARE take_hosts(text[],text,text[],text[]) AS """ + claim + """;
        EXECUTE take_hosts(pg_temp.targets(), '', ARRAY[]::text[], ARRAY[]::text[]);
        EXECUTE take_hosts(pg_temp.targets(), '', ARRAY[]::text[], ARRAY[]::text[]);
        SELECT count(*) FROM monitored_hosts WHERE next_poll=now()+interval '60 seconds';
        ROLLBACK;
    """).splitlines()
    assert result[-1] == "32", result[-1:]
    for batch, start in enumerate((7, 23)):
        expected = {f"window|node-{i}|1|" for i in range(start, start+16)}
        assert set(result[16*batch:16*(batch+1)]) == expected, result
    print("PASS 10000 synthetic candidates, two disjoint poll windows and hybrid eligibility")
    result = sql("""
        BEGIN;
        CREATE TEMP TABLE monitored_hosts
            (LIKE public.monitored_hosts INCLUDING ALL) ON COMMIT DROP;
        INSERT INTO monitored_hosts(site,host,mode,status,next_poll,pull_endpoint,dynamic_pull_endpoint)
        SELECT site,host,'pull',status,now()-interval '1 minute',endpoint,endpoint
        FROM (VALUES
          ('lan','allowed','enabled','192.168.250.10:6556'),
          ('lan','wrong-port','enabled','192.168.250.10:8081'),
          ('lan','wrong-subnet','enabled','192.168.251.10:6556'),
          ('lan','network','enabled','192.168.250.0:6556'),
          ('lan','broadcast','enabled','192.168.250.255:6556'),
          ('lan','bad-ip','enabled','malformed:6556'),
          ('lan','static-conflict','enabled','192.168.250.11:6556'),
          ('other','wrong-site','enabled','192.168.250.10:6556'),
          ('lan','paused','paused','192.168.250.12:6556')
        ) AS v(site,host,status,endpoint);
        PREPARE take_lan(text[],text,text[],text[]) AS """ + claim + """;
        EXECUTE take_lan(ARRAY['lan/static-conflict'], 'lan',
            ARRAY['192.168.250.0/24'], ARRAY['6556']);
        EXECUTE take_lan(ARRAY['lan/static-conflict'], 'lan',
            ARRAY['192.168.250.0/24'], ARRAY['6556']);
        ROLLBACK;
    """).splitlines()
    assert result == ["lan|allowed|1|192.168.250.10:6556"], result
    print("PASS dynamic claims honor subnet, port, site, status and static conflict")


def workbook_sla_check(port, admin, sql):
    # Fixed, expired spans keep totals stable across two independent HTTP reads.
    from math import isclose
    # Bulk-action tests already scheduled and cancelled maintenance on the first check.
    check = int(sql("""SELECT min(c.id) FROM checks c WHERE c.site='fixture'
        AND c.downtime_revision=0
        AND NOT EXISTS (SELECT 1 FROM service_maintenance m WHERE m.check_id=c.id)
        AND NOT EXISTS (SELECT 1 FROM samples s WHERE s.check_id=c.id)"""))
    def get(suffix, status=200):
        with closing(HTTPConnection(LOCAL, port, timeout=10)) as conn:
            conn.request("GET", f"/api/checks/{check}{suffix}",
                         headers={"Authorization": "Bearer " + admin})
            res = conn.getresponse()
            assert res.status == status, (suffix, res.status)
            return res.read()

    def verify(empty):
        sla = json.loads(get(""))["sla"]
        with zipfile.ZipFile(io.BytesIO(get("/xlsx?days=1"))) as book:
            assert book.testzip() is None
            manifest = ElementTree.fromstring(book.read("xl/workbook.xml"))
            ids = {node.attrib["name"]: node.attrib["sheetId"]
                   for node in manifest.findall(".//{*}sheet")}
            assert ("Grafik" in ids) == (not empty)
            def numbers(name):
                sheet = ElementTree.fromstring(book.read(f"xl/worksheets/sheet{ids[name]}.xml"))
                return {c.attrib["r"]: float(c.findtext("{*}v")) for c in sheet.findall(".//{*}c")
                        if c.find("{*}v") is not None and c.get("t") != "s"}
            summary = numbers("Ringkasan SLA")
            hours = numbers("SLA 24 jam")
            for i, code in enumerate(("WIB", "WITA", "WIT"), 21):
                period = sla["office_hours"][code]
                for col, field in zip("BCDEFGH", ("window_seconds", "up_seconds", "down_seconds",
                                                 "unknown_state_seconds", "gap_seconds",
                                                 "maintenance_seconds", "measured_seconds")):
                    # The API and XLSX windows end at different instants.
                    assert isclose(summary[f"{col}{i}"], period[field], abs_tol=5)
                assert (f"I{i}" in summary) == (summary[f"H{i}"] > 0)
                if summary[f"H{i}"] > 0:
                    assert isclose(summary[f"I{i}"], 100 * summary[f"C{i}"] / summary[f"H{i}"])
                assert isclose(sum(summary[f"{col}{i}"] for col in "CDEF"), summary[f"B{i}"])
            assert summary["B5"] == 86400
            for col, row, field in [("B", 6, "up_seconds"), ("C", 7, "down_seconds"),
                                    ("G", 8, "unknown_state_seconds"), ("H", 9, "gap_seconds"),
                                    ("J", 15, "maintenance_seconds"), ("K", 16, "maintenance_down_seconds"),
                                    ("L", 17, "outside_measured_seconds")]:
                total = sum(hours[f"{col}{i}"] for i in range(2, 26))
                assert isclose(total, summary[f"B{row}"]) and isclose(total, sla[field])
            for i in range(2, 26):
                measured = hours[f"I{i}"]
                assert isclose(measured, hours[f"B{i}"] + hours[f"C{i}"])
                assert isclose(hours[f"D{i}"], hours[f"G{i}"] + hours[f"H{i}"])
                assert isclose(measured + hours[f"D{i}"], 3600)
                assert (f"F{i}" in hours) == (measured > 0)
                assert (f"M{i}" in hours) == (hours[f"L{i}"] > 0)
                assert 0 <= hours[f"K{i}"] <= hours[f"J{i}"] <= 3600
            assert isclose(summary["B11"], sla["coverage_pct"])
            if empty:
                assert summary["B10"] == 0 and "B12" not in summary
                assert "B18" not in summary and sla["outside_availability_pct"] is None
                assert sla["availability_pct"] is None and summary["B9"] == 86400
            else:
                assert summary["B10"] == 360 and summary["B8"] == 180
                assert summary["B12"] == sla["availability_pct"] == 50
                assert (summary["B15"], summary["B16"], summary["B17"]) == (340, 180, 180)
                assert summary["B18"] == sla["outside_availability_pct"] == 100

    # Cancel both a future slot and an active slot on the same transaction clock.
    cancelled = sql(f"""BEGIN;
        UPDATE checks SET downtime_start=floor(extract(epoch FROM now()))::bigint+60,
            downtime_end=floor(extract(epoch FROM now()))::bigint+180,
            downtime_revision=downtime_revision+1 WHERE id={check};
        UPDATE checks SET downtime_start=0,downtime_end=0,downtime_revision=downtime_revision+1
            WHERE id={check};
        UPDATE checks SET downtime_start=floor(extract(epoch FROM now()))::bigint-60,
            downtime_end=floor(extract(epoch FROM now()))::bigint+180,
            downtime_revision=downtime_revision+1 WHERE id={check};
        UPDATE checks SET downtime_start=0,downtime_end=0,downtime_revision=downtime_revision+1
            WHERE id={check};
        SELECT count(*) FILTER (WHERE ends=starts),count(*) FILTER (WHERE ends=now() AND starts<ends)
          FROM service_maintenance WHERE check_id={check};
        ROLLBACK;""")
    assert cancelled == "1|1", cancelled
    verify(True)
    get("/xlsx?days=7", 404)
    sql(f"""INSERT INTO samples(check_id,ts,value,state,unit)
        SELECT c.id,now()-age*interval '1 second',1,t.state,c.unit FROM checks c
        CROSS JOIN (VALUES (7200,'OK'),(5400,'CRIT'),(3600,'UNKNOWN')) AS t(age,state)
        WHERE c.id={check}""")
    sql(f"""INSERT INTO service_maintenance(check_id,revision,starts,ends)
        SELECT {check},rev,now()-a*interval '1 second',now()-b*interval '1 second'
        FROM (VALUES (9001,5460,5280),(9002,5340,5220),(9003,3650,3550)) t(rev,a,b)""")
    verify(False)
    print("PASS maintenance union, cross-hour allocation, unadjusted and adjusted SLA")
    print("PASS daily XLSX and API reconciliation, UNKNOWN, gaps and zero coverage")


def hourly_check(sql):
    # Keep the query and all samples on a single transaction clock.
    query = (Path(__file__).resolve().parents[1] / "src/detail.sql").read_text()
    check = int(sql("SELECT min(id) FROM checks WHERE site='fixture'"))
    result = sql(f"""
        BEGIN;
        CREATE TEMP TABLE samples (LIKE public.samples INCLUDING DEFAULTS) ON COMMIT DROP;
        INSERT INTO samples(check_id,ts,value,state)
        SELECT {check},now()-age*interval '1 second',0,state FROM (VALUES
            (86460,'WARN'), (3660,'CRIT'), (3650,'CRIT'), (3630,NULL), (3540,'OK'),
            (3510,'UNKNOWN'), (90,'WARN')) AS times(age,state);
        PREPARE history(bigint) AS """ + query + f""";
        EXECUTE history({check});
        TRUNCATE samples;
        EXECUTE history({check});
        INSERT INTO samples(check_id,ts,value,state)
        SELECT {check},now()-i*interval '1 second',0,
               CASE WHEN i%2=0 THEN 'OK' ELSE 'WARN' END
        FROM generate_series(1,300) AS g(i);
        EXECUTE history({check});
        ROLLBACK;
    """)
    measured, empty, busy = [json.loads(line)["sla"] for line in result.splitlines()]
    assert [(i["state"], i["seconds"]) for i in measured["timeline"]] == [
        ("WARN", 120), ("GAP", 82620), ("CRIT", 120), ("OK", 30),
        ("UNKNOWN", 180), ("GAP", 3240), ("WARN", 90)]
    assert not measured["timeline_truncated"] and not empty["timeline_truncated"]
    assert [(i["state"], i["seconds"]) for i in empty["timeline"]] == [("GAP", 86400)]
    assert busy["timeline_truncated"] and len(busy["timeline"]) == 256
    assert busy["up_seconds"] == 300 and busy["gap_seconds"] == 86100
    for report in (measured, empty, busy):
        spans = report["timeline"]
        assert spans[-1]["end"] == report["end"]
        assert all(a["end"] == b["start"] for a, b in zip(spans, spans[1:]))
        assert sum(i["seconds"] for i in spans) == (256 if report is busy else 86400)
    print("PASS chronological SLA intervals, gaps, merged states and bounded history")
    def calendar_at(clock):
        fixed = query.replace("now()", f"timestamptz '{clock}'")
        rows = sql(f"""BEGIN;
            SET LOCAL TIME ZONE 'America/New_York';
            CREATE TEMP TABLE samples (LIKE public.samples INCLUDING DEFAULTS) ON COMMIT DROP;
            CREATE TEMP TABLE service_maintenance(check_id bigint, starts timestamptz, ends timestamptz);
            INSERT INTO samples(check_id,ts,value,state) VALUES
              ({check},'2026-12-21 00:59:30+00',1,'WARN'),
              ({check},'2026-12-21 08:59:00+00',1,'CRIT');
            INSERT INTO service_maintenance VALUES
              ({check},'2026-12-21 08:59:30+00','2026-12-21 09:00:30+00');
            PREPARE office(bigint) AS {fixed};
            EXECUTE office({check});
            ROLLBACK;""")
        return json.loads(rows)["sla"]["office_hours"]

    monday = calendar_at("2026-12-21 09:02:00+00")
    for zone, duration, up, down, maint in [
        ("WIB", 28920, 150, 180, 60), ("WITA", 32400, 180, 60, 30), ("WIT", 32400, 180, 0, 0)
    ]:
        entry = monday[zone]
        assert (entry["window_seconds"], entry["up_seconds"], entry["down_seconds"],
                entry["maintenance_seconds"]) == (duration, up, down, maint), entry
        assert entry["gap_seconds"] == duration - up - down
    sunday = calendar_at("2026-12-20 09:02:00+00")
    assert all(p["window_seconds"] == 0 and p["availability_pct"] is None for p in sunday.values())
    tuesday = calendar_at("2026-12-22 05:00:00+00")
    assert all(p["window_seconds"] == 32400 for p in tuesday.values())
    print("PASS service calendars WIB WITA WIT, weekend, maintenance and two local dates")
    hours = measured["hours"]
    assert len(hours) == 24 and hours[0]["up_seconds"] == 120
    assert hours[-2]["down_seconds"] == hours[-1]["down_seconds"] == 60
    assert hours[-1]["up_seconds"] == 120
    for field in ("up_seconds", "down_seconds", "unknown_seconds", "unknown_state_seconds", "gap_seconds"):
        assert sum(item[field] for item in hours) == measured[field]
    assert measured["up_seconds"] == 240 and measured["down_seconds"] == 120
    assert measured["unknown_state_seconds"] == 180 and measured["gap_seconds"] == 85860
    assert hours[-1]["unknown_state_seconds"] == 180
    assert empty["unknown_state_seconds"] == 0 and empty["gap_seconds"] == 86400
    for hour in hours + empty["hours"]:
        assert hour["unknown_seconds"] == hour["gap_seconds"] + hour["unknown_state_seconds"]
        assert hour["up_seconds"] + hour["down_seconds"] + hour["unknown_seconds"] == 3600
    assert empty["availability_pct"] is None and empty["unknown_seconds"] == 86400
    assert len(empty["hours"]) == 24
    assert all(item["availability_pct"] is None and item["coverage_pct"] == 0
               for item in empty["hours"])
    print("PASS hourly SLA boundaries, gaps, replay, empty coverage and daily totals")


def scoped_workbooks(port, admin, sql):
    def download(query, status=200, dates=None):
        with closing(HTTPConnection(LOCAL, port, timeout=12)) as conn:
            conn.request("GET", "/api/reports/xlsx?" + query,
                         headers={"Authorization": "Bearer " + admin})
            response = conn.getresponse()
            assert response.status == status, (query, response.status)
            data = response.read()
            if status != 200:
                return
            assert "no-store" in response.getheader("Cache-Control")
        with zipfile.ZipFile(io.BytesIO(data)) as book:
            assert book.testzip() is None
            sheet = ElementTree.fromstring(book.read("xl/worksheets/sheet1.xml"))
            if dates is not None:
                period = ElementTree.fromstring(book.read("xl/worksheets/sheet2.xml"))
                assert [n.text for n in period.findall(".//{*}t")][1::2] == dates
            assert not sheet.findall(".//{*}f")
            return [[o.text for o in row.findall(".//{*}t")]
                    for row in sheet.findall(".//{*}row")][1:]

    live = "scope=live_services&site=fixture"
    history = "scope=alerts&site=fixture&host=node-1"
    rows = download(live)
    assert len(rows) == 1515 and all(r[0] == "fixture" for r in rows)
    assert any(r[-1] == "STALE" for r in rows)
    subset = download(live + "&host=node-1")
    assert len(subset) == 23 and all(r[1] == "node-1" for r in subset)
    download("scope=service_sla&site=fixture", 413)
    service_sla = "scope=service_sla&site=fixture&host=node-1"
    for preset in ("5m", "15m", "30m", "1h", "5h", "12h", "24h"):
        assert len(download(service_sla + "&range=" + preset)) == 23
    download(service_sla + "&range=7d", 400)
    download(live + "&range=5m", 400)
    download(live + "&host=absent", 404)
    download("scope=full&site=fixture", 400)
    download("scope=alerts", 400)
    download(live + "&page=1", 400)
    check = int(sql("SELECT min(id) FROM checks WHERE site='fixture' AND host='node-1'"))
    sql(f"""INSERT INTO events(check_id,ts,state,note) VALUES
        ({check},now()-interval '25 hours','CRIT','old fixture'),
        ({check},now(),'WARN','private fixture')""")
    events = download(history)
    assert len(events) == 24 and all(r[1] == "node-1" for r in events)
    assert events[0][-1] == "Other" and "private fixture" not in str(events)
    sql(f"""INSERT INTO events(check_id,ts,state,note) VALUES
        ({check},'2020-02-28 23:59:59+00','OK','outside fixture'),
        ({check},'2020-02-29 00:00:00+00','OK','start fixture'),
        ({check},'2020-02-29 23:59:59+00','CRIT','last fixture'),
        ({check},'2020-03-01 00:00:00+00','WARN','outside fixture')""")
    day = "2020-02-29"
    dates = download(history + f"&from={day}&through={day}", dates=[day, day])
    assert [(row[3], row[4]) for row in dates] == [
        ("CRIT", "2020-02-29 23:59:59"), ("OK", "2020-02-29 00:00:00")]
    for suffix in ("&from=2020-02-29", "&from=2021-02-29&through=2021-03-01",
                   "&from=2020-03-01&through=2020-02-29", "&from=2020-01-01&through=2020-02-01",
                   "&through=2020-02-29"):
        download(history + suffix, 400)
    download(live + f"&from={day}&through={day}", 400)
    download(history + "&from=2020-03-02&through=2020-03-02", 404)
    assert len(download(history + "&from=2020-02-01&through=2020-03-02")) == 4
    print("PASS UTC incident XLSX date boundaries, validation, legacy fallback and period sheet")
    sql(f"""INSERT INTO events(check_id,ts,state,note) VALUES
        ({check},now()-interval '3 minutes','CRIT','preset fixture'),
        ({check},now()-interval '10 minutes','WARN','preset fixture'),
        ({check},now()+interval '10 minutes','UNKNOWN','preset fixture')""")
    first = download(history + "&range=5m", dates=["5 menit"])
    second = download(history + "&range=15m", dates=["15 menit"])
    stamps = dict(row.split("|") for row in sql(f"""SELECT state || '|' ||
        to_char(ts AT TIME ZONE 'UTC','YYYY-MM-DD HH24:MI:SS')
        FROM events WHERE check_id={check} AND note='preset fixture'""").splitlines())
    def includes(rows, state):
        return any(r[3:5] == [state, stamps[state]] for r in rows)
    assert includes(first, "CRIT") and not includes(first, "WARN")
    assert includes(second, "WARN") and not includes(second, "UNKNOWN")
    week = download(history + "&range=7d", dates=["7 hari"])
    assert len(week) == len(download(history)) + 1
    download(history + "&range=30d", dates=["30 hari"])
    download(history + "&range=90d", 400)
    download(history + f"&range=5m&from={day}&through={day}", 400)
    download(live + "&range=5m", 400)
    print("PASS rolling incident XLSX presets, UTC bounds, retention cap and date conflict")
    sql(f"""INSERT INTO events(check_id,state,note)
        SELECT {check},'WARN','overflow fixture' FROM generate_series(1,10001)""")
    download(history, 413)
    download("scope=full&site=fixture&host=node-1", 413)
    sql(f"DELETE FROM events WHERE check_id={check} AND note LIKE '% fixture'")
    print("PASS scoped service and event XLSX, UTC window, note exclusion, host filter and overflow")


def period_comparison(port, admin, sql):
    from datetime import datetime

    check = int(sql("""INSERT INTO monitored_hosts(site,host) VALUES ('period','node');
        INSERT INTO checks(site,host,service,value,state,unit)
        VALUES ('period','node','Load',0,'OK','%') RETURNING id"""))

    def compare(query="seconds=300", status=200, key=admin):
        with closing(HTTPConnection(LOCAL, port, timeout=10)) as conn:
            conn.request("GET", f"/api/checks/{check}/comparison?" + query,
                         headers={"Authorization": "Bearer " + key} if key else {})
            res = conn.getresponse()
            assert res.status == status, (status, res.status)
            if status == 200:
                return json.load(res)

    compare(status=401, key=None)
    compare("seconds=300&days=1", 400)
    compare("seconds=301", 400)
    empty = compare("days=1825")
    for label in ("previous", "current"):
        assert len(empty[label]) == 1825
        assert all(p["samples"] == 0 and p["value"] is None for p in empty[label])
    sql(f"""BEGIN;
        INSERT INTO samples(check_id,ts,value,state,unit)
        SELECT {check},now()-age*interval '1 second',v,'OK',u FROM (VALUES
           (630,88,'%'),(570,0,'%'),(330,30,'%'),(270,10,'%'),(90,70,'%'),
           (80,900,'ms'),(-90,999,'%')) AS x(age,v,u);
        INSERT INTO sample_rollups(check_id,bucket,resolution,observations,total,low,high,unit,state)
        VALUES ({check},now()-interval '265 seconds',300,3,90,20,40,'%','OK');
        COMMIT;""")
    data = compare()
    assert (data["unit"], data["span"], data["seconds"]) == ("%", 300, 60)
    previous, current = data["previous"], data["current"]
    assert [p["value"] for p in previous] == [0, None, None, None, 30]
    assert [p["value"] for p in current] == [25, None, None, 70, None]
    assert (current[0]["low"], current[0]["high"], current[0]["samples"]) == (10, 40, 4)
    times = [datetime.fromisoformat(p["ts"].replace("Z", "+00:00")) for p in previous + current]
    assert all((b-a).total_seconds() == 60 for a, b in zip(times, times[1:]))
    print("PASS adjacent graph windows, gaps, zero, unit filter, weighted rollups and bounds")


def comparison_workbooks(port, admin, sql):
    from urllib.parse import urlencode

    def fetch(scope, names=None, code=200, host="probe", hosts=None, metric=None,
              host_regex=None, site="compare", range_=None, from_=None, through=None):
        query = dict(site=site, scope=scope)
        if from_ is not None:
            query["from"] = from_
        if through is not None:
            query["through"] = through
        if range_ is not None:
            query["range"] = range_
        if host_regex is not None:
            query["host_regex"] = host_regex
        if hosts is not None:
            query["hosts"] = ",".join(hosts)
        if metric is not None:
            query["metric"] = metric
        if host:
            query["host"] = host
        if names:
            query["services"] = "||".join(names)
        with closing(HTTPConnection(LOCAL, port, timeout=12)) as conn:
            conn.request("GET", "/api/reports/xlsx?" + urlencode(query),
                         headers={"Authorization": "Bearer " + admin})
            res = conn.getresponse()
            assert res.status == code, (scope, names, res.status)
            if code == 200:
                return zipfile.ZipFile(io.BytesIO(res.read()))

    sql("""BEGIN;
        INSERT INTO monitored_hosts(site,host) VALUES ('compare','probe');
        INSERT INTO checks(site,host,service,value,state,unit)
        SELECT 'compare','probe',name,0,'OK',unit FROM (VALUES
          ('Loss A','%'),('Loss B','%'),('Delay','ms')) AS s(name,unit);
        INSERT INTO samples(check_id,ts,value,state,unit)
        SELECT c.id,now()-age*interval '1 sec',v,s,c.unit
        FROM checks c CROSS JOIN (VALUES
          (7100,10,'OK'),(7050,20,'CRIT'),(5400,40,'UNKNOWN')) AS d(age,v,s)
        WHERE site='compare' AND service='Loss A';
        INSERT INTO service_maintenance(check_id,revision,starts,ends)
        SELECT id,rev,now()-a*interval '1 second',now()-b*interval '1 second'
        FROM checks CROSS JOIN (VALUES (1,7050,6950),(2,7000,6870)) AS d(rev,a,b)
        WHERE site='compare' AND service='Loss A';
        COMMIT;""")
    with fetch("service_sla") as book:
        sheet = ElementTree.fromstring(book.read("xl/worksheets/sheet1.xml"))
        records = sheet.findall(".//{*}row")[1:]
        assert len(records) == 3
        for row in records:
            values = {c.attrib["r"][0]: float(c.findtext("{*}v")) for c in row.findall("{*}c")
                      if c.find("{*}v") is not None}
            if row.findall(".//{*}t")[2].text == "Loss A":
                assert values["E"] == 50 and values["F"] == values["G"] == 180
                assert abs(values["J"] - 5000 / 230) < 1e-6
                assert [values[col] for col in "KLMN"] == [180, 180, 50, 100]
            else:
                assert values["H"] == 86400 and "J" not in values
                assert values["K"] == values["L"] == values["M"] == 0 and "N" not in values
    names = ["Loss B", "Loss A"]
    with fetch("rrd_matrix", names) as book:
        assert book.testzip() is None
        sheet = ElementTree.fromstring(book.read("xl/worksheets/sheet1.xml"))
        assert len(sheet.findall(".//{*}row")) == 289
        assert [n.text for n in sheet.findall(".//{*}row")[0].findall(".//{*}t")][1:] == names
        numbers = [(c.attrib["r"][0], float(c.findtext("{*}v"))) for c in sheet.findall(".//{*}c")
                   if c.find("{*}v") is not None]
        assert numbers == [("C", 15), ("C", 40)], numbers
        chart = ElementTree.fromstring(book.read("xl/charts/chart1.xml"))
        assert len(chart.findall(".//{*}ser")) == 2
        assert chart.find(".//{*}dispBlanksAs").get("val") == "gap"
    for preset, count in [("5m", 5), ("15m", 15), ("30m", 30), ("1h", 60),
                          ("5h", 60), ("12h", 144), ("24h", 288)]:
        with fetch("rrd_matrix", names, range_=preset) as book:
            sheet = ElementTree.fromstring(book.read("xl/worksheets/sheet1.xml"))
            assert len(sheet.findall(".//{*}row")) == count + 1
            chart = ElementTree.fromstring(book.read("xl/charts/chart1.xml"))
            formulas = [n.text for n in chart.findall(".//{*}f")]
            assert any(f"$C${count + 1}" in ref for ref in formulas)
            assert chart.find(".//{*}dispBlanksAs").get("val") == "gap"
    sql("""BEGIN;
        INSERT INTO monitored_hosts(site,host) VALUES ('compare','archive-matrix');
        INSERT INTO checks(site,host,service,value,state,unit)
        VALUES ('compare','archive-matrix','Load',10,'OK','%'),
               ('compare','archive-matrix','Empty',0,'OK','%');
        INSERT INTO samples(check_id,ts,value,unit)
        SELECT id,date_bin(interval '1 day',now(),timestamptz 'epoch')-interval '2 hours'+interval '9 minutes',10,'%'
        FROM checks WHERE site='compare' AND host='archive-matrix' AND service='Load';
        INSERT INTO sample_rollups(check_id,unit,state,resolution,bucket,observations,total,low,high)
        SELECT id,'%', 'OK',300,date_bin(interval '1 day',now(),timestamptz 'epoch')-interval '2 hours',2,40,18,22
        FROM checks WHERE site='compare' AND host='archive-matrix' AND service='Load';
        INSERT INTO sample_rollups(check_id,unit,state,resolution,bucket,observations,total,low,high)
        SELECT id,'ms', 'OK',300,date_bin(interval '1 day',now(),timestamptz 'epoch')-interval '2 hours',2,1000,490,510
        FROM checks WHERE site='compare' AND host='archive-matrix' AND service='Load';
        COMMIT;""")
    for preset, count in [("7d", 168), ("30d", 720), ("90d", 90), ("180d", 180),
                          ("365d", 365), ("730d", 730), ("1460d", 1460)]:
        with fetch("rrd_matrix", ["Load", "Empty"], host="archive-matrix", range_=preset) as book:
            sheet = ElementTree.fromstring(book.read("xl/worksheets/sheet1.xml"))
            assert len(sheet.findall(".//{*}row")) == count + 1
            numbers = [(c.attrib["r"][0], float(c.findtext("{*}v"))) for c in sheet.findall(".//{*}c")
                       if c.find("{*}v") is not None]
            assert len(numbers) == 1 and numbers[0][0] == "B"
            assert abs(numbers[0][1] - 50 / 3) < 1e-8
    with fetch("rrd_matrix", ["Loss A"], range_="5m") as book:
        sheet = ElementTree.fromstring(book.read("xl/worksheets/sheet1.xml"))
        assert len(sheet.findall(".//{*}row")) == 6
        chart = ElementTree.fromstring(book.read("xl/charts/chart1.xml"))
        assert len(chart.findall(".//{*}ser")) == 1
        assert chart.find(".//{*}dispBlanksAs").get("val") == "gap"
    fetch("rrd_matrix", code=400)
    fetch("full", ["Loss A"], code=400)
    fetch("rrd_matrix", names, range_="8d", code=400)
    fetch("full", range_="7d", code=400)
    fetch("full", names, range_="8d", code=400)
    print("PASS fourteen matrix presets, weighted archive, chart bounds, gaps and scope validation")
    # A full report uses one transaction timestamp across all sheets.
    for series in (None, names):
        with fetch("full", series) as book:
            assert book.testzip() is None
            manifest = ElementTree.fromstring(book.read("xl/workbook.xml"))
            titles = [node.get("name") for node in manifest.findall(".//{*}sheet")]
            expected = ["Ringkasan", "Status layanan", "SLA host 24 jam",
                        "SLA layanan 24 jam", "Kejadian 24 jam"]
            assert titles == expected + (["Matriks", "Grafik"] if series else []), titles

            def sheet_rows(index):
                root = ElementTree.fromstring(book.read(f"xl/worksheets/sheet{index}.xml"))
                assert not root.findall(".//{*}f")
                return root.findall(".//{*}row")

            summary = sheet_rows(1)
            end = summary[2].findall(".//{*}t")[1].text
            assert summary[0].findall(".//{*}t")[1].text == "compare"
            assert summary[1].findall(".//{*}t")[1].text == "probe"
            assert len(sheet_rows(2)) == len(sheet_rows(4)) == 4
            assert int(summary[4].findtext(".//{*}v")) == len(sheet_rows(2)) - 1
            assert int(summary[5].findtext(".//{*}v")) == len(sheet_rows(5)) - 1
            assert sheet_rows(3)[1].findall(".//{*}t")[2].text == end
            assert all(row.findall(".//{*}t")[3].text == end for row in sheet_rows(4)[1:])
            assert int(summary[6].findtext(".//{*}v")) == len(series or [])
            if series:
                assert len(sheet_rows(6)) == 289
                chart = ElementTree.fromstring(book.read("xl/charts/chart1.xml"))
                refs = [n.text for n in chart.findall(".//{*}f")]
                assert any("Matriks" in ref and "$C$289" in ref for ref in refs), refs
            else:
                assert "xl/charts/chart1.xml" not in book.namelist()
    sql("""BEGIN;
        INSERT INTO monitored_hosts(site,host) VALUES
            ('compare','peer'),('compare','outside'),('other-lab','peer');
        INSERT INTO checks(site,host,service,value,state,unit)
        VALUES ('compare','peer','Loss A',73,'OK','%'),
               ('compare','peer','Delay',1,'OK','%'),
               ('compare','outside','Loss A',85,'OK','%'),
               ('other-lab','peer','Loss A',92,'OK','%');
        INSERT INTO samples(check_id,ts,value,state,unit)
        SELECT id,now()-interval '20 minutes',value,state,unit FROM checks
        WHERE site IN ('compare','other-lab') AND host IN ('peer','outside') AND service='Loss A';
        COMMIT;""")
    def common(hosts, code=200, with_auth=True):
        params = urlencode(dict(site="compare", hosts=",".join(hosts)))
        with closing(HTTPConnection(LOCAL, port, timeout=10)) as conn:
            conn.request("GET", "/api/reports/metrics?" + params,
                         headers={"Authorization": "Bearer " + admin} if with_auth else {})
            response = conn.getresponse()
            assert response.status == code, (response.status, response.read())
            if code == 200:
                return json.load(response)

    group = ["peer", "probe"]
    assert common(group) == [{"name": "Loss A", "unit": "%"}]
    assert common(["peer", "missing"]) == []
    common(group, 401, False)
    common(["peer", "peer"], 400)
    common([f"peer{i}" for i in range(9)], 400)
    print("PASS one shared metric, mixed units omitted, missing host, role and group bounds")
    for metric in (None, "Loss A"):
        with fetch("full", host=None, hosts=group, metric=metric) as book:
            assert book.testzip() is None
            assert int(sheet_rows(1)[8].findtext(".//{*}v")) == 2
            for row in sheet_rows(4)[1:]:
                _, host_name, service = [n.text for n in row.findall(".//{*}t")[:3]]
                expected = 180 if (host_name, service) == ("probe", "Loss A") else 0
                cells = {c.attrib["r"][0]: float(c.findtext("{*}v")) for c in row.findall("{*}c")
                         if c.find("{*}v") is not None}
                assert cells["K"] == cells["L"] == expected
                if expected:
                    assert cells["M"] == 50 and cells["N"] == 100
            print("PASS maintenance SLA isolated across multi-host workbook rows")
            for index, count in [(2, 5), (3, 2), (4, 5)]:
                rows = sheet_rows(index)[1:]
                assert len(rows) == count
                assert {tuple(n.text for n in r.findall(".//{*}t")[:2]) for r in rows} == {
                    ("compare", "peer"), ("compare", "probe")}
            if metric:
                matrix = sheet_rows(6)
                assert [n.text for n in matrix[0].findall(".//{*}t")][1:] == [
                    "peer / Loss A", "probe / Loss A"]
                numbers = [(c.attrib["r"][0], float(c.findtext("{*}v")))
                           for row in matrix for c in row.findall("{*}c") if c.find("{*}v") is not None]
                assert numbers == [("C", 15), ("C", 40), ("B", 73)], numbers
                assert "xl/charts/chart1.xml" in book.namelist()
            else:
                assert "xl/worksheets/sheet6.xml" not in book.namelist()
    for invalid in [["probe"], ["probe", "probe"], ["probe", ""], [f"h{i}" for i in range(51)]]:
        fetch("full", host=None, hosts=invalid, code=400)
    fetch("full", host=None, hosts=[f"h{i}" for i in range(9)], metric="Loss A", code=400)
    fetch("full", host=None, hosts=["probe", "missing"], code=404)
    fetch("full", host=None, hosts=group, metric="Loss B", code=404)
    fetch("full", host=None, hosts=group, metric="Delay", code=400)
    fetch("full", hosts=group, code=400)
    fetch("full", names, host=None, hosts=group, code=400)
    fetch("alerts", host=None, hosts=group, code=400)
    fetch("full", metric="Loss A", code=400)
    print("PASS multi-host workbook isolation, ordered series, limits and unit mismatch")
    sql("""INSERT INTO monitored_hosts(site,host,status) VALUES ('compare','peer-paused','paused');
        INSERT INTO monitored_hosts(site,host)
        SELECT 'regex-lab','router-'||n FROM generate_series(1,51) AS n;""")
    pattern = "^(peer(-paused)?|probe)$"
    with fetch("full", host=None, host_regex=pattern) as book:
        summary = sheet_rows(1)
        assert summary[1].findall(".//{*}t")[1].text == "peer,probe"
        assert int(summary[8].findtext(".//{*}v")) == 2
        assert [n.text for n in summary[9].findall(".//{*}t")] == ["Pola host", pattern]
        assert {tuple(n.text for n in row.findall(".//{*}t")[:2]) for row in sheet_rows(3)[1:]} == {
            ("compare", "peer"), ("compare", "probe")}
        assert "xl/charts/chart1.xml" not in book.namelist()
    with fetch("full", host=None, host_regex="^probe$") as book:
        assert int(sheet_rows(1)[8].findtext(".//{*}v")) == 1
    fetch("full", host=None, host_regex="^missing$", code=404)
    fetch("full", host=None, host_regex="[", site="empty-regex-lab", code=400)
    fetch("full", host=None, host_regex="x" * 97, code=400)
    fetch("full", host=None, host_regex=" ", code=400)
    fetch("full", host_regex=pattern, code=400)
    fetch("full", host=None, hosts=group, host_regex=pattern, code=400)
    with fetch("full", host=None, host_regex=pattern, metric="Loss A") as book:
        assert int(sheet_rows(1)[6].findtext(".//{*}v")) == 2
        assert [n.text for n in sheet_rows(6)[0].findall(".//{*}t")][1:] == [
            "peer / Loss A", "probe / Loss A"]
        assert len(sheet_rows(6)) == 289 and "xl/charts/chart1.xml" in book.namelist()
        numbers = [(c.attrib["r"][0], float(c.findtext("{*}v"))) for row in sheet_rows(6)
                   for c in row.findall(".//{*}c") if c.find("{*}v") is not None]
        assert numbers == [("C", 15), ("C", 40), ("B", 73)], numbers
    fetch("full", host=None, host_regex="^probe$", metric="Loss A", code=400)
    fetch("full", host=None, host_regex=pattern, metric="Loss B", code=404)
    fetch("full", host=None, host_regex=pattern, metric="Delay", code=400)
    fetch("full", host=None, host_regex=pattern, metric="", code=400)
    fetch("full", host=None, host_regex="^router-", site="regex-lab", metric="Loss A", code=413)
    print("PASS regex workbook chart order, same snapshot, missing metric, unit mismatch and host limits")

    for preset, count, resolution, target in [
        ("5m", 5, "1 menit", dict(names=names)),
        ("7d", 168, "1 jam", dict(host=None, hosts=group, metric="Loss A")),
        ("1460d", 1460, "1 hari", dict(host=None, host_regex=pattern, metric="Loss A")),
    ]:
        with fetch("full", range_=preset, **target) as book:
            summary = ElementTree.fromstring(book.read("xl/worksheets/sheet1.xml"))
            labels = {n.findtext(".//{*}t"): n for n in summary.findall(".//{*}row")}
            assert int(labels["Jendela (jam)"].findtext(".//{*}v")) == 24
            assert [n.text for n in labels["Resolusi grafik"].findall(".//{*}t")][-1] == resolution
            assert "Rentang grafik" in labels
            sheet = ElementTree.fromstring(book.read("xl/worksheets/sheet6.xml"))
            rows = sheet.findall(".//{*}row")
            assert len(rows) == count + 1
            assert labels["Awal grafik (UTC)"].findall(".//{*}t")[-1].text == rows[1].findtext(".//{*}t")
            assert (labels["Awal bucket grafik terakhir (UTC)"].findall(".//{*}t")[-1].text
                    == rows[-1].findtext(".//{*}t"))
            chart = ElementTree.fromstring(book.read("xl/charts/chart1.xml"))
            assert any(f"$C${count+1}" in n.text for n in chart.findall(".//{*}f"))
    fetch("full", host=None, hosts=group, range_="5m", code=400)
    fetch("full", host=None, host_regex=pattern, range_="5m", code=400)
    print("PASS combined chart presets for exact host, group and regex without changing the SLA window")
    fetch("full", names, host=None, host_regex=pattern, code=400)
    fetch("alerts", host=None, host_regex=pattern, code=400)
    fetch("full", host=None, host_regex="^router-", site="regex-lab", code=413)
    print("PASS host regex workbook site isolation, active hosts, exact snapshot and overflow")
    fetch("full", names, 400, host=None)
    fetch("full", names, 404, host="missing")
    fetch("full", ["Loss A", "Delay"], 400)
    fetch("full", ["Loss A", "missing"], 404)
    print("PASS full XLSX snapshot, counts, aligned cutoffs, optional matrix and chart references")
    fetch("rrd_matrix", names, 400, host=None)
    fetch("rrd_matrix", ["Loss A", "Loss A"], 400)
    fetch("rrd_matrix", ["Loss A", "Delay"], 400)
    fetch("rrd_matrix", ["Loss A", "missing"], 404)
    fetch("service_sla", names, 400)
    print("PASS service SLA, sparse matrix, target order, mean, chart, missing and mixed units")


    sql("""BEGIN;
        INSERT INTO monitored_hosts(site,host,status)
        VALUES ('statistics','node','enabled'),('statistics','paused','paused'),
               ('other-statistics','node','enabled'),('statistics','large','enabled');
        INSERT INTO checks(site,host,service,value,state,unit,decision)
        VALUES ('statistics','node','CPU',70,'OK','%','active'),
               ('statistics','node','Empty',5,'OK','ms','active'),
               ('statistics','node','Pending',99,'OK','%','new'),
               ('statistics','node','Status',0,'OK','state','active'),
               ('statistics','paused','CPU',10,'OK','%','active'),
               ('other-statistics','node','CPU',999,'OK','%','active');
        INSERT INTO checks(site,host,service,value,state,unit)
        SELECT 'statistics','large','metric-'||n,0,'OK','%' FROM generate_series(1,501) n;
        INSERT INTO samples(check_id,ts,value,unit)
        SELECT c.id,now()-v.age*interval '1 second',v.value,v.series_unit
          FROM checks c CROSS JOIN (VALUES
            (500,11,'%'),(180,70,'%'),(120,30,'%'),(30,999,'ms'),
            (90000,999,'%'),(-60,999,'%')) v(age,value,series_unit)
          WHERE c.site='statistics' AND c.host='node' AND c.service='CPU';
        COMMIT;""")
    with fetch("rrd", host="node", site="statistics") as workbook:
        sheet = ElementTree.fromstring(workbook.read("xl/worksheets/sheet1.xml"))
        rows = sheet.findall(".//{*}row")
        assert [v.text for v in rows[0].findall(".//{*}t")][4:] == [
            "Sampel", "Min", "Avg", "Peak", "Last", "Last (UTC)"]
        assert len(rows) == 3 and not sheet.findall(".//{*}f")
        cpu, empty = rows[1:]
        assert [v.text for v in cpu.findall(".//{*}t")][:4] == ["statistics", "node", "CPU", "%"]
        assert [float(v.text) for v in cpu.findall(".//{*}v")] == [3, 11, 37, 70, 30]
        assert len(cpu.findall(".//{*}t")) == 5
        assert [v.text for v in empty.findall(".//{*}t")] == ["statistics", "node", "Empty", "ms"]
        assert [float(v.text) for v in empty.findall(".//{*}v")] == [0]
    cases = [
        ("5m", "5 menit", [2, 30, 50, 70, 30]),
        ("15m", "15 menit", [3, 11, 37, 70, 30]),
        ("30m", "30 menit", [3, 11, 37, 70, 30]),
        ("1h", "1 jam", [3, 11, 37, 70, 30]),
        ("5h", "5 jam", [3, 11, 37, 70, 30]),
        ("12h", "12 jam", [3, 11, 37, 70, 30]),
        ("24h", "24 jam", [3, 11, 37, 70, 30]),
    ]
    for preset, label, expected in cases:
        with fetch("rrd", host="node", site="statistics", range_=preset) as workbook:
            manifest = ElementTree.fromstring(workbook.read("xl/workbook.xml"))
            assert manifest.find(".//{*}sheet").get("name") == "Statistik metrik " + label
            sheet = ElementTree.fromstring(workbook.read("xl/worksheets/sheet1.xml"))
            cpu = sheet.findall(".//{*}row")[1]
            assert [float(v.text) for v in cpu.findall(".//{*}v")] == expected
    fetch("rrd", host="node", site="statistics", range_="8d", code=400)
    fetch("rrd", host="node", site="statistics", range_="", code=400)
    fetch("live_services", host="node", site="statistics", range_="5m", code=400)
    print("PASS seven metric statistics presets, window cutoff, sheet titles and validation")
    fetch("rrd", host=None, site="statistics", code=400)
    fetch("rrd", host="missing", site="statistics", code=404)
    fetch("rrd", host="paused", site="statistics", code=404)
    fetch("rrd", host="large", site="statistics", code=413)
    fetch("rrd", ["CPU"], host="node", site="statistics", code=400)
    print("PASS 24-hour metric statistics, latest value, units, empty, overflow and site isolation")

    sql("""BEGIN;
        INSERT INTO monitored_hosts(site,host) VALUES ('statistics','archive');
        INSERT INTO checks(site,host,service,value,state,unit)
        VALUES ('statistics','archive','CPU',10,'OK','%'),
               ('statistics','archive','Archive only',10,'OK','%'),
               ('statistics','archive','Window edge',10,'OK','%');
        INSERT INTO samples(check_id,ts,value,unit)
        SELECT id,now()-interval '1 minute',10,'%' FROM checks
        WHERE site='statistics' AND host='archive' AND service='CPU';
        INSERT INTO sample_rollups(check_id,unit,state,resolution,bucket,observations,total,low,high)
        SELECT c.id,'%', 'OK', resolution, now()-age*interval '1 day',2,2*v,v-3,v+3
        FROM checks c CROSS JOIN (VALUES
          (2,300,20),(8,300,30),(45,3600,40),(100,3600,50),
          (200,3600,60),(450,86400,70),(800,86400,80)) AS r(age,resolution,v)
        WHERE c.site='statistics' AND c.host='archive' AND c.service='CPU';
        INSERT INTO sample_rollups(check_id,unit,state,resolution,bucket,observations,total,low,high)
        SELECT id,'%', 'OK',300,now()-interval '2 days',2,100,40,60 FROM checks
        WHERE site='statistics' AND host='archive' AND service='Archive only';
        INSERT INTO sample_rollups(check_id,unit,state,resolution,bucket,observations,total,low,high)
        SELECT id,'%', 'OK',86400,now()-interval '7 days 1 hour',2,100,40,60 FROM checks
        WHERE site='statistics' AND host='archive' AND service='Window edge';
        INSERT INTO sample_rollups(check_id,unit,state,resolution,bucket,observations,total,low,high)
        SELECT id,'ms', 'OK',300,now()-interval '2 days',30,3000,90,110 FROM checks
        WHERE site='statistics' AND host='archive' AND service='CPU';
        COMMIT;""")
    for cohorts, preset in enumerate(["7d", "30d", "90d", "180d", "365d", "730d", "1460d"], 1):
        with fetch("rrd", host="archive", site="statistics", range_=preset) as workbook:
            sheet = ElementTree.fromstring(workbook.read("xl/worksheets/sheet1.xml"))
            header, archived, cpu, edge = sheet.findall(".//{*}row")
            coverage = ElementTree.fromstring(workbook.read("xl/worksheets/sheet2.xml"))
            labels = [r.findtext(".//{*}t") for r in coverage.findall(".//{*}row")]
            assert labels == ["Mulai (UTC)", "Akhir (UTC)", "Sampel arsip", "Last mentah"]
            assert [v.text for v in header.findall(".//{*}t")][-3:] == [
                "Last mentah", "Last mentah (UTC)", "Sampel arsip"]
            count = 1 + 2 * cohorts
            values = [float(v.text) for v in cpu.findall(".//{*}v")]
            expected_mean = (10 + sum(20 * n for n in range(2, cohorts + 2))) / count
            assert values[:2] == [count, 10] and abs(values[2] - expected_mean) < 1e-8
            assert values[3:] == [13 + 10 * cohorts, 10, 2 * cohorts]
            assert [float(v.text) for v in archived.findall(".//{*}v")] == [2, 40, 50, 60, 2]
            assert len(archived.findall(".//{*}t")) == 4
            edge_values = [float(v.text) for v in edge.findall(".//{*}v")]
            assert edge_values == ([0, 0] if cohorts == 1 else [2, 40, 50, 60, 2])
    print("PASS seven long metric presets, weighted raw plus archive, unit isolation and partial buckets")

    # Calendar dates use UTC midnight boundaries, independently of the session timezone.
    # Archive fixtures use yesterday; the raw fixture uses today to avoid retention rollover.
    yesterday = sql("SELECT ((now() AT TIME ZONE 'UTC')::date-1)::text")
    today = sql("SELECT (now() AT TIME ZONE 'UTC')::date::text")
    tomorrow = sql("SELECT ((now() AT TIME ZONE 'UTC')::date+1)::text")
    sql("""BEGIN;
        INSERT INTO monitored_hosts(site,host)
        VALUES ('statistics','calendar'),('statistics','calendar-raw'),('statistics','calendar-mixed');
        INSERT INTO checks(site,host,service,value,state,unit)
        VALUES ('statistics','calendar','CPU',10,'OK','%'),
               ('statistics','calendar','Empty',0,'OK','ms'),
               ('statistics','calendar-raw','CPU',40,'OK','%'),
               ('statistics','calendar-mixed','CPU',15,'OK','%');
        WITH day AS (
          SELECT (date_trunc('day',now() AT TIME ZONE 'UTC')-interval '1 day')
                 AT TIME ZONE 'UTC' AS start
        )
        INSERT INTO sample_rollups(check_id,unit,state,resolution,bucket,observations,total,low,high)
        SELECT c.id,unit_name,'OK',300,start+offset_seconds*interval '1 second',n,total,low,high
        FROM checks c CROSS JOIN day CROSS JOIN (VALUES
          ('%',0,2,40,10,30),('%',86100,3,90,20,40),
          ('%',-1,2,1998,999,999),('%',86399,2,1998,999,999),
          ('%',86400,2,1998,999,999),('ms',300,2,1998,999,999)
        ) AS r(unit_name,offset_seconds,n,total,low,high)
        WHERE c.site='statistics' AND c.host='calendar' AND c.service='CPU';
        WITH day AS (
          SELECT date_trunc('day',now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC' AS start
        )
        INSERT INTO samples(check_id,ts,value,unit)
        SELECT c.id,ts,v,series_unit FROM checks c CROSS JOIN day CROSS JOIN LATERAL
          (VALUES (start,20,'%'),(now(),40,'%'),
                  (start-interval '1 second',999,'%'),
                  (start+interval '24 hours',999,'%'),(now(),999,'ms')) r(ts,v,series_unit)
        WHERE c.site='statistics' AND c.host='calendar-raw' AND c.service='CPU';
        INSERT INTO sample_rollups(check_id,unit,state,resolution,bucket,observations,total,low,high)
        SELECT id,'%', 'OK',300,(date_trunc('day',now() AT TIME ZONE 'UTC')-interval '1 day')
          AT TIME ZONE 'UTC',2,60,20,40 FROM checks
        WHERE site='statistics' AND host='calendar-mixed' AND service='CPU';
        INSERT INTO samples(check_id,ts,value,unit)
        SELECT id,now(),15,'%' FROM checks
        WHERE site='statistics' AND host='calendar-mixed' AND service='CPU';
        COMMIT;""")
    with fetch("rrd", host="calendar", site="statistics",
               from_=yesterday, through=yesterday) as workbook:
        manifest = ElementTree.fromstring(workbook.read("xl/workbook.xml"))
        assert [sheet.get("name") for sheet in manifest.findall(".//{*}sheet")] == [
            "Statistik metrik tanggal UTC", "Cakupan statistik"]
        sheet = ElementTree.fromstring(workbook.read("xl/worksheets/sheet1.xml"))
        header, cpu, empty = sheet.findall(".//{*}row")
        assert [float(v.text) for v in cpu.findall(".//{*}v")] == [5, 10, 26, 40, 5]
        assert len(cpu.findall(".//{*}t")) == 4  # no Last raw value or timestamp
        assert [float(v.text) for v in empty.findall(".//{*}v")] == [0, 0]
        coverage = ElementTree.fromstring(workbook.read("xl/worksheets/sheet2.xml"))
        details = {r.findall(".//{*}t")[0].text: r.findall(".//{*}t")[1].text
                   for r in coverage.findall(".//{*}row")}
        assert details["Mulai (UTC)"] == yesterday + " 00:00:00.000"
        assert details["Akhir (UTC, eksklusif)"] == today + " 00:00:00.000"
        assert details["Tanggal mulai (UTC)"] == details["Tanggal akhir (UTC, inklusif)"] == yesterday
    with fetch("rrd", host="calendar-raw", site="statistics",
               from_=today, through=today) as workbook:
        sheet = ElementTree.fromstring(workbook.read("xl/worksheets/sheet1.xml"))
        cpu = sheet.findall(".//{*}row")[1]
        assert [float(v.text) for v in cpu.findall(".//{*}v")] == [2, 20, 30, 40, 40, 0]
    with fetch("rrd", host="calendar-mixed", site="statistics",
               from_=yesterday, through=today) as workbook:
        sheet = ElementTree.fromstring(workbook.read("xl/worksheets/sheet1.xml"))
        cpu = sheet.findall(".//{*}row")[1]
        assert [float(v.text) for v in cpu.findall(".//{*}v")] == [3, 15, 25, 40, 15, 2]
    for args in [
        dict(from_=today), dict(through=today), dict(from_=today, through=yesterday),
        dict(from_="2024-02-30", through="2024-03-01"),
        dict(from_="2024-01-01", through="2024-02-01"),
        dict(from_=today, through=today, range_="24h"),
    ]:
        fetch("rrd", host="calendar", site="statistics", code=400, **args)
    fetch("rrd", host="calendar", site="statistics", from_=tomorrow, through=tomorrow, code=404)
    fetch("live_services", host="calendar", site="statistics",
          from_=today, through=today, code=400)
    fetch("rrd", host=None, site="statistics", from_=today, through=today, code=400)
    fetch("rrd", host="paused", site="statistics", from_=today, through=today, code=404)
    with fetch("rrd", host="calendar", site="statistics",
               from_="2024-02-01", through="2024-03-02") as workbook:
        assert workbook.testzip() is None  # valid 31-day window including leap day
    print("PASS UTC metric date windows, exact bounds, archive weights, future and validation")

    sql("""BEGIN;
        INSERT INTO monitored_hosts(site,host)
        VALUES ('statistics','calendar-chart'),('statistics','calendar-chart-mixed');
        INSERT INTO checks(site,host,service,value,state,unit)
        VALUES ('statistics','calendar-chart','Loss A',10,'OK','%'),
               ('statistics','calendar-chart','Loss B',10,'OK','%'),
               ('statistics','calendar-chart','Delay',10,'OK','ms'),
               ('statistics','calendar-chart-mixed','CPU',15,'OK','%');
        INSERT INTO sample_rollups(check_id,unit,state,resolution,bucket,observations,total,low,high)
        SELECT c.id,r.unit_name,r.state,86400,r.bucket::timestamptz,n,total,low,high
        FROM checks c JOIN (VALUES
          ('Loss A','%','OK','2024-02-29 00:00:00+00',2,30,10,20),
          ('Loss A','%','OK','2024-03-01 00:00:00+00',2,40,15,25),
          ('Loss A','%','WARN','2024-03-01 00:00:00+00',3,90,20,40),
          ('Loss A','%','OK','2024-02-29 12:00:00+00',2,1998,999,999),
          ('Loss A','ms','OK','2024-02-29 00:00:00+00',2,1998,999,999),
          ('Loss A','%','OK','2024-03-02 00:00:00+00',2,1998,999,999),
          ('Loss B','%','OK','2024-03-01 00:00:00+00',1,55,55,55)
        ) r(service,unit_name,state,bucket,n,total,low,high) ON r.service=c.service
        WHERE c.site='statistics' AND c.host='calendar-chart';
        INSERT INTO sample_rollups(check_id,unit,state,resolution,bucket,observations,total,low,high)
        SELECT id,'%', 'OK',300,(date_trunc('day',now() AT TIME ZONE 'UTC')-interval '1 day')
          AT TIME ZONE 'UTC',2,60,20,40 FROM checks
        WHERE site='statistics' AND host='calendar-chart-mixed' AND service='CPU';
        INSERT INTO samples(check_id,ts,value,unit)
        SELECT id,(date_trunc('day',now() AT TIME ZONE 'UTC')-interval '1 minute')
          AT TIME ZONE 'UTC',15,'%' FROM checks
        WHERE site='statistics' AND host='calendar-chart-mixed' AND service='CPU';
        COMMIT;""")
    with fetch("rrd_matrix", ["Loss A", "Loss B"], host="calendar-chart", site="statistics",
               from_="2024-02-29", through="2024-03-01") as workbook:
        manifest = ElementTree.fromstring(workbook.read("xl/workbook.xml"))
        assert [sheet.get("name") for sheet in manifest.findall(".//{*}sheet")] == [
            "Matriks", "Cakupan grafik", "Grafik"]
        rows = ElementTree.fromstring(workbook.read("xl/worksheets/sheet1.xml")).findall(".//{*}row")
        assert len(rows) == 3
        assert [r.findtext(".//{*}t") for r in rows[1:]] == [
            "2024-02-29 00:00:00", "2024-03-01 00:00:00"]
        values = {c.attrib["r"]: float(c.findtext("{*}v")) for row in rows[1:]
                  for c in row.findall("{*}c") if c.find("{*}v") is not None}
        assert values == {"B2":15, "B3":26, "C3":55}, values
        coverage = ElementTree.fromstring(workbook.read("xl/worksheets/sheet2.xml"))
        details = {r.findall(".//{*}t")[0].text: r.findall(".//{*}t")[1].text
                   for r in coverage.findall(".//{*}row")}
        assert details["Tanggal mulai (UTC)"] == "2024-02-29"
        assert details["Tanggal akhir (UTC, inklusif)"] == "2024-03-01"
        assert details["Resolusi UTC"] == "1 hari"
        chart = ElementTree.fromstring(workbook.read("xl/charts/chart1.xml"))
        assert len(chart.findall(".//{*}ser")) == 2
        assert chart.find(".//{*}dispBlanksAs").get("val") == "gap"
        formulas = [n.text for n in chart.findall(".//{*}f")]
        assert any("$B$3" in ref for ref in formulas) and any("$C$3" in ref for ref in formulas)
    with fetch("rrd_matrix", ["CPU"], host="calendar-chart-mixed", site="statistics",
               from_=yesterday, through=yesterday) as workbook:
        rows = ElementTree.fromstring(workbook.read("xl/worksheets/sheet1.xml")).findall(".//{*}row")
        assert len(rows) == 2
        assert [float(v.text) for v in rows[1].findall(".//{*}v")] == [25]
    with fetch("rrd_matrix", ["Loss A"], host="calendar-chart", site="statistics",
               from_="2024-02-01", through="2024-03-02") as workbook:
        rows = ElementTree.fromstring(workbook.read("xl/worksheets/sheet1.xml")).findall(".//{*}row")
        assert len(rows) == 32
    for args in [
        dict(from_=today, through=today), dict(from_=yesterday, through=tomorrow),
        dict(from_=yesterday), dict(from_="2024-02-30", through="2024-03-01"),
        dict(from_="2024-01-01", through="2024-02-01"),
        dict(from_="2024-02-29", through="2024-03-01", range_="24h"),
    ]:
        fetch("rrd_matrix", ["Loss A"], host="calendar-chart", site="statistics", code=400, **args)
    fetch("rrd_matrix", ["Loss A","Delay"], host="calendar-chart", site="statistics",
          from_="2024-02-29", through="2024-03-01", code=400)
    fetch("rrd_matrix", ["Missing"], host="calendar-chart", site="statistics",
          from_="2024-02-29", through="2024-03-01", code=404)
    fetch("full", host="calendar-chart", site="statistics",
          from_="2024-02-29", through="2024-03-01", code=400)
    print("PASS UTC calendar matrix, completed days, weighted archive, exact gaps and chart refs")

    sql("""BEGIN;
        INSERT INTO monitored_hosts(site,host) VALUES ('sla-calendar','probe'),('sla-calendar','empty');
        INSERT INTO checks(site,host,service,value,state,unit)
        VALUES ('sla-calendar','probe','CPU',0,'OK','%');
        INSERT INTO host_observations(host_id,revision,state,actor,observed_at)
        SELECT h.id,h.revision,state,'fixture',stamp::timestamptz
        FROM monitored_hosts h CROSS JOIN (VALUES
          ('2024-02-28 23:59:00+00','UP'),('2024-02-29 00:01:00+00','DOWN'),
          ('2024-02-29 00:05:00+00','UNKNOWN'),('2024-02-29 00:10:00+00','UNREACHABLE'),
          ('2024-03-01 23:59:30+00','UP'),('2024-03-02 00:00:00+00','DOWN')
        ) d(stamp,state) WHERE h.site='sla-calendar' AND h.host='probe';
        INSERT INTO samples(check_id,ts,value,state,unit)
        SELECT id,stamp::timestamptz,1,s.state,unit
        FROM checks CROSS JOIN (VALUES
          ('2024-02-28 23:59:00+00','OK'),('2024-02-29 00:01:00+00','CRIT'),
          ('2024-02-29 00:05:00+00','UNKNOWN'),('2024-03-01 23:59:30+00','WARN'),
          ('2024-03-02 00:00:00+00','CRIT')
        ) s(stamp,state) WHERE site='sla-calendar';
        INSERT INTO service_maintenance(check_id,revision,starts,ends)
        SELECT id,rev,a::timestamptz,b::timestamptz FROM checks CROSS JOIN (VALUES
          (1,'2024-02-28 23:58:00+00','2024-02-29 00:00:30+00'),
          (2,'2024-02-29 00:01:30+00','2024-02-29 00:03:00+00'),
          (3,'2024-02-29 00:02:00+00','2024-02-29 00:04:00+00'),
          (4,'2024-03-01 23:59:45+00','2024-03-02 00:03:00+00')
        ) m(rev,a,b) WHERE site='sla-calendar';
        INSERT INTO sample_rollups(check_id,unit,state,resolution,bucket,observations,total,low,high)
        SELECT id,'%', 'OK',86400,'2024-02-29 00:00:00+00',100,100,1,1
        FROM checks WHERE site='sla-calendar';
        COMMIT;""")

    def sla_cells(book, key):
        manifest = ElementTree.fromstring(book.read("xl/workbook.xml"))
        assert [s.get("name") for s in manifest.findall(".//{*}sheet")] == [key, "Periode SLA"]
        coverage = ElementTree.fromstring(book.read("xl/worksheets/sheet2.xml"))
        assert [float(v.text) for v in coverage.findall(".//{*}v")] == [172800]
        rows = ElementTree.fromstring(book.read("xl/worksheets/sheet1.xml")).findall(".//{*}row")
        result = {}
        for row in rows[1:]:
            labels = [n.text for n in row.findall(".//{*}t")]
            assert labels[-1] == "2024-03-02 00:00:00"
            result[labels[1]] = {c.attrib["r"][0]: float(c.findtext("{*}v"))
                                 for c in row.findall("{*}c") if c.find("{*}v") is not None}
        return result

    with fetch("host_sla", host=None, site="sla-calendar", from_="2024-02-29", through="2024-03-01") as book:
        result = sla_cells(book, "SLA host tanggal UTC")
        assert result["empty"]["G"] == 172800 and "I" not in result["empty"]
        values = result["probe"]
        assert [values[k] for k in "DEFG"] == [90,180,180,172350], values
        assert abs(values["H"] - 450 * 100 / 172800) < 1e-6
        assert abs(values["I"] - 20) < 1e-6
    with fetch("service_sla", host=None, site="sla-calendar", from_="2024-02-29", through="2024-03-01") as book:
        values = sla_cells(book, "SLA layanan tanggal UTC")["probe"]
        assert [values[k] for k in "EFGH"] == [90,180,180,172350], values
        assert [values[k] for k in "KLMN"] == [195,150,75,60], values
        assert abs(values["I"] - 270 * 100 / 172800) < 1e-6
        assert abs(values["J"] - 90 * 100 / 270) < 1e-6
    for scope in ("host_sla", "service_sla"):
        for args in [
            dict(from_=today, through=today), dict(from_=yesterday, through=tomorrow),
            dict(from_=yesterday), dict(from_="2024-02-30", through="2024-03-01"),
            dict(from_="2024-01-01", through="2024-02-01"),
            dict(from_="2024-03-01", through="2024-02-29"),
            dict(from_="2024-02-29", through="2024-03-01", range_="24h"),
        ]:
            fetch(scope, host=None, site="sla-calendar", code=400, **args)
        with fetch(scope, host="probe", site="sla-calendar", from_="2024-02-01", through="2024-03-02") as book:
            assert book.testzip() is None
        fetch(scope, host="absent", site="sla-calendar", from_="2024-02-29", through="2024-03-01", code=404)
    print("PASS UTC calendar SLA, clipped observations, maintenance union, raw gaps and validation")


def host_history_check(port, admin, sql):
    sql("""INSERT INTO monitored_hosts(site,host,last_seen) VALUES
        ('history','empty',now()),('history','probe',NULL),('history','record',NULL)""")
    host = int(sql("SELECT id FROM monitored_hosts WHERE site='history' AND host='record'"))
    sql("""INSERT INTO host_observations(host_id,revision,state,actor,observed_at)
        SELECT h.id,h.revision,s,'fixture',now()-age*interval '1 second'
        FROM monitored_hosts h CROSS JOIN (VALUES
          (7200,'UP'),(7080,'DOWN'),(7020,'UNREACHABLE'),(6960,'UNKNOWN'),(6000,'UP')
        ) AS fixture(age,s) WHERE h.site='history' AND h.host='probe'""")

    def request(method, path, body=None, expected=200):
        with closing(HTTPConnection(LOCAL, port, timeout=10)) as conn:
            conn.request(method, "/api/" + path, json.dumps(body) if body else None,
                         {"Authorization": "Bearer " + admin, "Content-Type": "application/json"})
            res = conn.getresponse()
            data = res.read()
            assert res.status == expected, (path, res.status)
            return data

    endpoint = f"hosts/{host}/observations"
    request("POST", endpoint, dict(state="STALE", revision=1), 400)
    request("POST", endpoint, dict(state="UP", revision=2), 409)
    request("POST", endpoint, dict(state="UP", revision=1), 204)
    sql(f"UPDATE monitored_hosts SET status='paused' WHERE id={host}")
    request("POST", endpoint, dict(state="DOWN", revision=1), 409)
    assert sql(f"SELECT string_agg(state,',' ORDER BY id) FROM host_observations WHERE host_id={host}") == "UP,UNKNOWN"
    path = "reports/xlsx?scope=host_sla&site=history"
    request("GET", path + "&host=absent", expected=404)
    with zipfile.ZipFile(io.BytesIO(request("GET", path))) as book:
        assert book.testzip() is None
        sheet = ElementTree.fromstring(book.read("xl/worksheets/sheet1.xml"))
        rows = sheet.findall(".//{*}row")[1:]
        assert len(rows) == 3
        result = {}
        for row in rows:
            name = row.findall(".//{*}t")[1].text
            result[name] = {c.attrib["r"][0]: float(c.findtext("{*}v"))
                            for c in row.findall("{*}c") if c.find("{*}v") is not None}
        assert result["empty"]["G"] == 86400 and "I" not in result["empty"]
        observed = result["probe"]
        assert [observed[k] for k in "DEFG"] == [300, 60, 60, 85980]
        assert abs(observed["H"] - 420 * 100 / 86400) < 1e-6
        assert abs(observed["I"] - 300 * 100 / 420) < 1e-6
    for preset, seconds, title in (("5m", 300, "5 menit"), ("15m", 900, "15 menit"),
                                   ("30m", 1800, "30 menit"), ("1h", 3600, "1 jam"),
                                   ("5h", 18000, "5 jam"), ("12h", 43200, "12 jam"),
                                   ("24h", 86400, "24 jam")):
        with zipfile.ZipFile(io.BytesIO(request("GET", path + "&host=probe&range=" + preset))) as book:
            workbook = ElementTree.fromstring(book.read("xl/workbook.xml"))
            assert workbook.find(".//{*}sheet").attrib["name"] == "SLA host " + title
            row = ElementTree.fromstring(book.read("xl/worksheets/sheet1.xml")).findall(".//{*}row")[1]
            values = {c.attrib["r"][0]: float(c.findtext("{*}v"))
                      for c in row.findall("{*}c") if c.find("{*}v") is not None}
            assert abs(sum(values[k] for k in "DEFG") - seconds) < 1e-6
            if seconds <= 3600:
                assert values["G"] == seconds and "I" not in values
    request("GET", path + "&range=7d", expected=400)
    print("PASS host SLA observations, pause, stale revision, no heartbeat inference and XLSX durations")


def dashboard_baseline(port, token, admin, sql, server):
    """Synthetic distribution only. Stale data does not imply a host is down."""
    from time import perf_counter
    sql("""BEGIN;
        INSERT INTO monitored_hosts(site,host)
        SELECT 'fixture','node-'||n FROM generate_series(1,68) AS n;
        INSERT INTO checks(site,host,service,value,state,seen)
        SELECT 'fixture','node-'||h,'service-'||n,n,
          CASE WHEN n<=1339 THEN 'OK' WHEN n<=1407 THEN 'WARN'
               WHEN n<=1505 THEN 'CRIT' ELSE 'UNKNOWN' END,
          CASE WHEN h<=24 THEN now() ELSE now()-interval '10 minutes' END
        FROM (SELECT n,1+(n-1)%68 AS h FROM generate_series(1,1515) AS n) AS fixture;
        COMMIT;""")
    scoped_workbooks(port, admin, sql)
    inventory_check(port, token, admin, sql)
    expected = dict(OK=1339, WARN=68, CRIT=98, UNKNOWN=10)
    for query, count in [("", 1515), ("PROBLEM", 176), *expected.items()]:
        timings = []
        for _ in range(20):
            start = perf_counter()
            with closing(HTTPConnection(LOCAL, port, timeout=8)) as conn:
                conn.request("GET", "/api/dashboard?site=fixture&status=" + query,
                             headers={"Authorization": "Bearer " + admin})
                response = conn.getresponse()
                if response.status != 200:
                    raise RuntimeError(f"dashboard returned {response.status}")
                data = json.load(response)
            timings.append(1000 * (perf_counter() - start))
            if (data["hosts"], data["stale"], data["services"], data["states"],
                data["matches"], len(data["rows"])) != (68, 44, 1515, expected, count, min(50, count)):
                raise RuntimeError(f"unexpected dashboard totals for {query}")
        print(f"PASS dashboard {query or 'ALL'} n=20 p95={sorted(timings)[18]:.2f}ms")
    def page(query):
        with closing(HTTPConnection(LOCAL, port, timeout=8)) as conn:
            conn.request("GET", "/api/dashboard?" + query, headers={"Authorization": "Bearer " + admin})
            res = conn.getresponse()
            assert res.status == 200
            return json.load(res)

    first = page("site=fixture&status=CRIT")
    second = page("site=fixture&status=CRIT&page=1")
    rows = first["rows"] + second["rows"]
    assert len(rows) == len({r["id"] for r in rows}) == 98
    assert all(r["state"] == "CRIT" and "downtime_revision" in r and "age" in r for r in rows)
    assert [r["id"] for r in first["rows"]] == [r["id"] for r in page("status=CRIT")["rows"]]
    assert page("site=fixture&q=SERVICE-1515")["matches"] == 1
    assert page("site=absent")["states"] == {}
    assert page("page=100")["matches"] == 1515 and page("page=100")["rows"] == []
    bulk_check(port, admin, sql)
    acknowledged = page("status=ACK")
    assert acknowledged["matches"] == 1 and acknowledged["rows"][0]["ack"] == "lab"
    setup_check(port, admin, sql)
    poll_window_check(sql)
    hourly_check(sql)
    workbook_sla_check(port, admin, sql)
    comparison_workbooks(port, admin, sql)
    period_comparison(port, admin, sql)
    host_history_check(port, admin, sql)
    sql("""BEGIN;
        INSERT INTO monitored_hosts(site,host)
        SELECT 'noclab',name FROM unnest(ARRAY['router-01','PC-02','PDA-03','switch-4','office']) name;
        INSERT INTO checks(site,host,service,value,state,seen) VALUES
          ('noclab','router-01','CPU',99,'CRIT',now()),
          ('noclab','PC-02','Health_Battery',0,'UNKNOWN',now()-interval '8 minutes'),
          ('noclab','PDA-03','Storage_Health',1,'WARN',now()),
          ('noclab','switch-4','CPU',0,'UNKNOWN',now()-interval '5 minutes'),
          ('noclab','office','CPU',0,'OK',now());
        INSERT INTO samples(check_id,ts,value,state)
          SELECT id,now()-interval '8 minutes',0,'CRIT' FROM checks WHERE site='noclab' AND host='PC-02';
        COMMIT;""")
    active = page("site=noclab&noc=true")
    assert active["health"] == dict(infra=2, endpoints=2, unclassified=1, infra_critical=1,
                                    infra_stale=1, hardware_critical=1, hardware_warning=1)
    filtered = page("site=noclab&noc=true&q=PC-02")
    assert filtered["health"] == active["health"] and filtered["matches"] == 1
    card = filtered["rows"][0]
    assert card["host_id"] == int(sql("SELECT id FROM monitored_hosts WHERE site='noclab' AND host='PC-02'"))
    assert "contacts" not in card
    assert card["device_class"] == "ENDPOINT" and card["hardware_critical"] and card["stale"]
    source = card["hardware_source"]
    assert source["id"] == card["id"] and source["historical"] and source["state"] == "CRIT"
    assert source["service"] == "Health_Battery" and card["state"] == "UNKNOWN"
    sql("""INSERT INTO checks(site,host,service,value,state,seen) VALUES
           ('noclab','PC-02','Memory',10,'OK',now()),
           ('noclab','PC-02','Storage_Health_Test',20,'WARN',now())""")
    view = "site=noclab&noc=true&q=PC-02%20Memory"
    mixed, = page(view)["rows"]
    assert not mixed["stale"] and mixed["state"] == "OK" and mixed["id"] != source["id"]
    assert mixed["hardware_source"] == source
    sql("UPDATE samples SET ts=now()-interval '25 hours' WHERE check_id=" + str(card["id"]))
    updated, = page(view)["rows"]
    evidence = updated["hardware_source"]
    assert evidence["service"] == "Storage_Health_Test" and evidence["state"] == "WARN"
    assert not evidence["historical"] and not updated["hardware_critical"]
    print("PASS active NOC host with stale battery, filtered focus and historical alarm expiry")
    assert page("site=noclab&noc=true")["health"]["hardware_critical"] == 0
    assert page("site=absent&noc=true")["health"]["infra"] == 0
    # Uncommitted queue rows cannot be seen by any relay. No external targets.
    schedule = sql("""BEGIN;
        SELECT contact_slot('2026-12-18 13:00+00','WIB','08:00',true)='2026-12-21 01:00+00',
               contact_slot('2026-12-18 13:00+00','WITA','08:00',true)='2026-12-21 00:00+00',
               contact_slot('2026-12-18 13:00+00','WIT','08:00',true)='2026-12-20 23:00+00';
        INSERT INTO delivery_channels(singleton,enabled) VALUES(true,ARRAY['email'])
          ON CONFLICT(singleton) DO UPDATE SET enabled=excluded.enabled;
        INSERT INTO contact_policy(person,zone,daily_at,weekdays,delay_minutes,cooldown_minutes)
          VALUES ('pic','WIB','08:00',true,0,0),('it_ops','WITA',NULL,false,0,10),
                 ('supervisor','WIT',NULL,false,30,0);
        INSERT INTO host_cardbook(host_id,revision,contacts)
          SELECT id,1,'{"pic":{"email":"a@example.invalid"},"it_ops":{"email":"b@example.invalid"},
                       "supervisor":{"email":"c@example.invalid"}}'
          FROM monitored_hosts WHERE site='noclab' AND host='office';
        INSERT INTO notifications(check_id,state,ts)
          SELECT id,'CRIT','2026-12-18 13:00+00' FROM checks WHERE site='noclab' AND host='office';
        INSERT INTO notifications(check_id,state,ts)
          SELECT id,'CRIT','2026-12-18 13:01+00' FROM checks WHERE site='noclab' AND host='office';
        SELECT count(*) FILTER(WHERE person='pic' AND digest_at='2026-12-21 01:00+00'),
               count(*) FILTER(WHERE person='it_ops'),
               count(*) FILTER(WHERE person='supervisor' AND escalation AND due=n.ts+interval '30 minutes')
          FROM contact_queue q JOIN notifications n ON q.notification=n.id
          JOIN monitored_hosts h ON q.host_id=h.id WHERE h.site='noclab';
        ROLLBACK;""")
    assert schedule.splitlines() == ["t|t|t", "1|1|2"], schedule
    print("PASS WIB/WITA/WIT weekends, digest, cooldown and delayed role with rollback")
    # Exercise the actual queue trigger and message builder with no committed jobs.
    routed = sql("""BEGIN;
        SET LOCAL TIME ZONE 'UTC';
        SELECT contact_slot('2026-12-18 00:00+00','WITA','08:00',true)='2026-12-18 00:00+00',
               contact_slot('2026-12-18 00:00:00.001+00','WITA','08:00',true)='2026-12-21 00:00+00';
        UPDATE checks SET state='CRIT',ack='' WHERE site='noclab' AND host='office';
        INSERT INTO delivery_channels(singleton,enabled)
          VALUES(true,ARRAY['whatsapp','telegram_chat_id','email'])
          ON CONFLICT(singleton) DO UPDATE SET enabled=excluded.enabled;
        INSERT INTO contact_policy(person,delay_minutes) VALUES ('pic',0),('supervisor',30);
        INSERT INTO host_cardbook(host_id,contacts)
          SELECT id,'{"pic":{"whatsapp":"+000001","email":"lab@example.invalid"},
               "supervisor":{"whatsapp":"000001","email":"lab@example.invalid","telegram_chat_id":"-000002"}}'
          FROM monitored_hosts WHERE site='noclab' AND host='office';
        CREATE TEMP VIEW routed AS
          SELECT q.channel,q.person,q.escalation,q.notification,contact_message(q) AS message
          FROM contact_queue q JOIN monitored_hosts h ON q.host_id=h.id
          WHERE h.site='noclab' AND h.host='office';
        INSERT INTO notifications(check_id,state)
          SELECT id,'CRIT' FROM checks WHERE site='noclab' AND host='office';
        SELECT count(*),count(DISTINCT notification),
               count(*) FILTER(WHERE channel IN ('whatsapp','email') AND person='pic' AND NOT escalation),
               count(*) FILTER(WHERE channel='telegram_chat_id' AND person='supervisor'
                 AND escalation AND message='CRIT noclab office CPU') FROM routed;
        UPDATE checks SET ack='lab' WHERE site='noclab' AND host='office';
        SELECT count(*),count(message) FROM routed WHERE escalation;
        UPDATE checks SET ack='' WHERE site='noclab' AND host='office';
        INSERT INTO notifications(check_id,state)
          SELECT id,'CRIT' FROM checks WHERE site='noclab' AND host='office';
        SELECT count(*),count(message),max(notification) FILTER(WHERE message IS NOT NULL)=max(notification)
          FROM routed WHERE escalation;
        UPDATE checks SET state='OK' WHERE site='noclab' AND host='office';
        SELECT count(*),count(message) FROM routed WHERE escalation;
        ROLLBACK;""")
    assert routed.splitlines() == ["t|t", "3|1|2|1", "1|0", "2|1|t", "2|0"], routed
    print("PASS contact deduplication, slot boundary, ACK, superseded escalation and recovery")
    print("PASS NOC classification, scoped totals and stale hardware expiry")
    print("PASS dashboard pagination, state filters, empty scope and ACK")


def custom_agent_lab():
    payload = (
        '<<<check_mk>>>\nVersion: Lab\nAgentOS: linux\nHostname: PC-99\n'
        '<<<uptime>>>\n1234\n<<<local:sep(0)>>>\n'
        '0 "Info_CPU" load=12%;80;90|temp=30 CPU data\n'
        '1 "Health_Battery" - Battery warning\n'
        f'<<<local:cached({int(time.time())},3600):sep(0)>>>\n'
        '2 "Health_Storage (SSD)" health=5%|temp=47 <b>synthetic</b>\n'
    )

    class Agent(socketserver.BaseRequestHandler):
        def handle(self):
            self.request.sendall(self.server.payload.encode())

    def exercise(port, token, admin, sql, server):
        def api(path, body=None, code=200):
            with closing(HTTPConnection(LOCAL, port, timeout=12)) as conn:
                conn.request("GET" if body is None else "POST", "/api/" + path,
                             None if body is None else json.dumps(body),
                             {"Authorization": "Bearer " + admin, "Content-Type": "application/json"})
                response = conn.getresponse()
                assert response.status == code, (path, response.status, response.read())
                if code == 200:
                    return json.load(response)

        config = dict(site="fixture", host="PC-99", alias="", status="enabled", mode="pull")
        api("hosts", dict(config, mode="hybrid"), 422)
        endpoint = f"127.0.0.1:{listener.server_address[1]}"
        api("hosts", dict(config, pull_endpoint="127.0.0.1:0"), 400)
        api("hosts", dict(config, pull_endpoint="invalid"), 400)
        api("hosts", dict(config, pull_endpoint=endpoint.replace("127.0.0.1", "127.0.0.2")), 422)
        host = api("hosts", dict(config, pull_endpoint=endpoint))
        assert host["pull_endpoint"] == endpoint
        path = "hosts/" + str(host["id"])
        assert api(path)["host"]["pull_endpoint"] == endpoint
        update = dict(config, id=host["id"], revision=host["revision"], alias="Endpoint fixture")
        api("hosts", dict(update, pull_endpoint=endpoint.replace("127.0.0.1", "127.0.0.2")), 422)
        assert api(path)["host"]["revision"] == host["revision"]
        host = api("hosts", update)
        assert host["pull_endpoint"] == endpoint
        api(path + "/poll", {}, 204)
        result = api(path)
        assert result["cmkagent"]
        assert result["host"]["pull_endpoint"] == endpoint
        checks = result["services"]
        assert {c["name"] for c in checks} == {"Info_CPU", "Health_Battery", "Health_Storage (SSD)"}
        assert all(c["decision"] == "new" for c in checks)
        assert api("dashboard?site=fixture")["matches"] == 0
        battery = next(c for c in checks if c["name"] == "Health_Battery")
        accept = path + "/accept-all"
        def selection(items):
            return dict(revision=host["revision"], ids=[c["id"] for c in items],
                        seen=[c["seen"] for c in items])
        api(accept, selection([battery, battery]), 400)
        api(accept, selection([battery]), 409)
        assert all(c["decision"] == "new" for c in api(path)["services"])
        print("PASS Accept All rejects incomplete selection without partial activation")
        api(path + "/services/" + str(battery["id"]),
            dict(decision="ignored", previous="new", misses=0, seen=battery["seen"]), 204)
        api(accept, selection(checks), 409)
        assert api("dashboard?site=fixture")["matches"] == 0
        pending = [c for c in checks if c != battery]
        api(accept, selection(pending), 204)
        api(accept, selection(pending), 409)
        api(path + "/poll", {}, 204)
        statuses = api("dashboard?site=fixture")
        assert statuses["matches"] == 2 and statuses["states"] == {"OK": 1, "CRIT": 1}
        disk = next(c for c in pending if c["name"].startswith("Health_Storage"))
        detail = api("checks/" + str(disk["id"]))["check"]
        assert detail["value"] == 5 and detail["unit"] == "%"
        assert detail["agent_output"] == "<b>synthetic</b>"
        assert detail["agent_perfdata"] == "health=5%|temp=47"
        last = api(path)["services"]
        for invalid in [payload.replace("PC-99", "PC-98"), payload[:-1], ""]:
            listener.payload = invalid
            api(path + "/poll", {}, 502)
            assert api(path)["services"] == last
        listener.payload = payload.split("<<<local:cached")[0]
        api(path + "/poll", {}, 204)
        api(path + "/poll", {}, 204)
        current = {c["name"]: c for c in api(path)["services"]}
        assert current["Health_Storage (SSD)"]["lifecycle"] == "vanished"
        assert current["Health_Battery"]["decision"] == "ignored"
        # A returning service must retain its identity and decision on both rescans.
        listener.payload = payload
        original_ids = {c["name"]: c["id"] for c in checks}
        for _ in range(2):
            api(path + "/poll", {}, 204)
            restored = api(path)["services"]
            assert len(restored) == len(original_ids)
            assert {c["name"]: c["id"] for c in restored} == original_ids
            for c in restored:
                assert c["misses"] == 0
                assert c["lifecycle"] == ("ignored" if c["id"] == battery["id"] else "active")
        assert api("dashboard?site=fixture")["matches"] == 2

        # Two editors start with the same pair. Roll back the entire group on conflict.
        # The second editor leaves a service override. Keep it on disk regardless of API order.
        pending.sort(key=lambda c: c["name"] != "Info_CPU")
        targets = ["checks/" + str(c["id"]) for c in pending]
        def revisions():
            return [api(t)["check"]["rule_revision"] for t in targets]

        base = revisions()
        changes = [dict(id=c["id"], rule=dict(unit=c["unit"], revision=r, warn=70, crit=90))
                   for c, r in zip(pending, base)]
        group = targets[0] + "/rule"
        invalid = dict(changes[1], rule=dict(changes[1]["rule"], crit=70))
        api(group, dict(preview=[changes[0], invalid]), 400)
        api(group, dict(preview=changes, changes=changes), 422)
        snapshot = [api(t)["check"] for t in targets]
        impact = api(group, dict(preview=changes))
        assert len(impact) == 2 and all(r["pending"] == "OK" for r in impact), impact
        assert {r["current"] for r in impact} == {"OK", "CRIT"}
        inverted = [dict(c, rule=dict(c["rule"], warn=12, crit=5)) for c in changes]
        assert {r["service"]: r["pending"] for r in api(group, dict(preview=inverted))} == {
            "Info_CPU": "WARN", "Health_Storage (SSD)": "CRIT"}
        assert [api(t)["check"] for t in targets] == snapshot
        api(group, dict(changes=[changes[0], invalid]), 400)
        assert revisions() == base
        api(targets[1] + "/rule", changes[1]["rule"], 204)
        api(group, dict(preview=changes), 409)
        api(group, dict(changes=changes), 409)
        assert revisions() == [base[0], base[1] + 1]
        changes[1]["rule"]["revision"] += 1
        api(group, dict(changes=changes), 204)
        assert revisions() == [base[0] + 1, base[1] + 2]
        activation, = api(group)
        assert activation["available"] and len(activation["items"]) == 2
        assert activation["actor"] and activation["restored_from"] is None
        restore = dict(restore=activation["activation"])
        api(group, dict(restore=0), 404)
        api(group, dict(restore=restore["restore"], changes=changes), 422)
        api(group, restore, 204)
        assert revisions() == [base[0] + 2, base[1] + 3]
        assert api(targets[0])["check"]["rule_warn"] is None
        assert api(targets[1])["check"]["rule_warn"] == 70
        undo, original = api(group)
        assert undo["restored_from"] == activation["activation"]
        assert undo["available"] and not original["available"]
        api(group, restore, 409)
        # A newer change on just the second target invalidates the entire undo.
        api(targets[1] + "/rule", dict(changes[1]["rule"], revision=revisions()[1], warn=60), 204)
        api(group, dict(restore=undo["activation"]), 409)
        assert revisions() == [base[0] + 2, base[1] + 4]
        assert len(api(group)) == 2 and not api(group)[0]["available"]
        print("PASS rule history, atomic group restore and conflicting second editor")
        print("PASS repeated discovery recovery and two-editor atomic rule activation")
        print("PASS cmkagent-rust add, rescan, guarded Accept All, ignored checks and vanished services")

        # A Windows model suffix and unsupported first reading must not hide disk health.
        perf = "spin=5400rpm|health=5%;20;10|temp=34C"
        windows = payload.replace("AgentOS: linux", "AgentOS: windows").replace(
            '2 "Health_Storage (SSD)" health=5%|temp=47 <b>synthetic</b>',
            '0 "Health_Storage (SSD)" health=5% baseline\n'
            f'0 "Storage_Health_NVMe_01" {perf} synthetic model')
        listener.payload = windows
        api(path + "/poll", {}, 204)
        extra, = [c for c in api(path)["services"] if c["decision"] == "new"]
        assert extra["name"] == "Storage_Health_NVMe_01" and extra["unit"] == "%"
        api(accept, selection([extra]), 204)
        target = "checks/" + str(extra["id"])
        current = api(target)["check"]
        assert current["value"] == 5 and current["agent_perfdata"] == perf
        rule = dict(unit="%", revision=current["rule_revision"], warn=20, crit=10)
        preview, = api(target + "/rule", dict(preview=[dict(id=extra["id"], rule=rule)]))
        assert preview["pending"] == "CRIT" and preview["current"] == "OK"
        api(target + "/rule", dict(changes=[dict(id=extra["id"], rule=rule)]), 204)
        for _ in range(2):
            api(path + "/poll", {}, 204)
            assert api(target)["check"]["state"] == "CRIT"
            rows = api(path)["services"]
            assert len(rows) == 4 and {c["id"] for c in rows} == set(original_ids.values()) | {extra["id"]}
            assert next(c for c in rows if c["id"] == battery["id"])["decision"] == "ignored"
        noc = api("dashboard?site=fixture&noc=true")
        assert noc["health"]["hardware_critical"] == 1 and noc["rows"][0]["hardware_critical"]
        api(path + "/services/" + str(extra["id"]),
            dict(decision="ignored", previous="active", misses=0, seen=api(target)["check"]["seen"]), 204)
        assert api("dashboard?site=fixture&noc=true")["health"]["hardware_critical"] == 0
        print("PASS Windows disk discovery, secondary perfdata, rule preview, NOC alert and ignore")

        shifts = "1-7/07:30/11:30+1-7/13:30/16:00"

        def activate_local(revision, version):
            selected = [dict(id=host["id"], revision=revision)]
            limits = {"hw.local.Info_CPU": "%/10/20", "hw.local.Health_Battery": "%/1/2",
                      "hw.local.Storage_Health_NVMe_01": "%/70/90", "hw.metric.Info_CPU": "%/1/2",
                      "hw.local.Power Supply (1)": "%/10/20", "hw.service_hours": "1-6/08:00/17:00"}
            overrides = {"hw.service_hours": shifts}
            if version > 0:
                limits["hw.service_excluded_dates"] = "2026-12-20"
            if version == 2:
                overrides["hw.service_excluded_dates"] = "none"
            draft = dict(site="fixture", targets=selected,
                         folders=[dict(name="lab", tags={}, attributes=limits)],
                         overrides=dict(name="", tags={}, attributes=overrides))
            if version == 0:
                invalid_dates = ("2026-02-29", "2026-04-31", "0000-12-20", "2026-1-01",
                                 "2026-12-20+2026-12-20", "2026-12-20+",
                                 "+".join(f"2026-12-{day:02d}" for day in range(1, 14)))
                for invalid in invalid_dates:
                    bad = dict(draft["overrides"], attributes={"hw.service_excluded_dates": invalid})
                    api("folder-preview", dict(draft, overrides=bad), 400)
                leap = dict(draft["overrides"], attributes={"hw.service_excluded_dates": "2028-02-29"})
                api("folder-preview", dict(draft, overrides=leap))
                for invalid in ("1-5/08:00/13:15+5-7/13:00/17:00",
                                "1-1/08:00/09:00+2-2/08:00/09:00+3-3/08:00/09:00+4-4/08:00/09:00+5-5/08:00/09:00",
                                shifts + "+"):
                    invalid_override = dict(name="", tags={}, attributes={"hw.service_hours": invalid})
                    api("folder-preview", dict(draft, overrides=invalid_override), 400)
                adjacent = dict(name="", tags={},
                                attributes={"hw.service_hours": "1-5/08:00/12:00+1-5/12:00/17:00"})
                api("folder-preview", dict(draft, overrides=adjacent))
            request = dict(site="fixture", targets=selected, save=draft, revision=version)
            saved = api("folder-drafts", request)
            api("folder-drafts", dict(request, revision=saved["revision"], activate=True))

        activate_local(host["revision"], 0)
        check_cpu = int(original_ids["Info_CPU"])
        calendar = api("checks/" + str(check_cpu))["sla"]["office_schedule"]
        assert calendar == dict(
            windows=[dict(first_day=1, last_day=7, opens=450, closes=690),
                     dict(first_day=1, last_day=7, opens=810, closes=960)],
            label="Hari ISO 1–7 07:30–11:30 + Hari ISO 1–7 13:30–16:00",
            source="host"), calendar
        fixed = (Path(__file__).resolve().parents[1] / "src/detail.sql").read_text().replace(
            "now()", "timestamptz '2026-12-20 09:05:00+00'")
        sunday = json.loads(sql(f"""BEGIN; SET LOCAL TIME ZONE 'America/New_York';
            INSERT INTO samples(check_id,ts,value,state,unit) VALUES
                ({check_cpu}, timestamptz '2026-12-20 01:00:00+00', 12, 'OK', '%'),
                ({check_cpu}, timestamptz '2026-12-20 05:00:00+00', 99, 'CRIT', '%');
            PREPARE custom_calendar(bigint) AS {fixed};
            EXECUTE custom_calendar({check_cpu}); ROLLBACK;"""))["sla"]
        assert sunday["office_schedule"] == calendar
        assert all(p["window_seconds"] == 23400 for p in sunday["office_hours"].values()), sunday["office_hours"]
        assert sunday["down_seconds"] == 180
        assert sunday["office_hours"]["WIB"]["down_seconds"] == 0
        assert sunday["office_hours"]["WIB"]["up_seconds"] == 180
        assert sunday["office_hours"]["WIT"]["down_seconds"] == 180
        assert all(p["window_seconds"] == p["up_seconds"] + p["down_seconds"]
                   + p["unknown_state_seconds"] + p["gap_seconds"] for p in sunday["office_hours"].values())
        def check_calendar_workbook_label(label):
            with closing(HTTPConnection(LOCAL, port, timeout=12)) as conn:
                conn.request("GET", f"/api/checks/{check_cpu}/xlsx?days=1",
                             headers={"Authorization": "Bearer " + admin})
                response = conn.getresponse()
                assert response.status == 200
                with zipfile.ZipFile(io.BytesIO(response.read())) as workbook:
                    assert any(label.encode() in workbook.read(name)
                               for name in workbook.namelist() if name.endswith(".xml"))

        check_calendar_workbook_label(calendar["label"])
        print("PASS split-shift service calendar, conflict validation, zone coverage and workbook label")
        def poll_cpu(source):
            listener.payload = source
            api(path + "/poll", {}, 204)
            services = {c["name"]: c for c in api(path)["services"]}
            assert services["Health_Battery"]["state"] == "WARN"
            assert services["Health_Battery"]["decision"] == "ignored"
            assert services["Storage_Health_NVMe_01"]["state"] == "CRIT"
            return services["Info_CPU"]["state"]

        assert poll_cpu(windows) == "WARN"
        assert poll_cpu(windows.replace("load=12%", "load=12ms")) == "OK"
        assert poll_cpu(windows.replace('0 "Info_CPU"', '3 "Info_CPU"')) == "UNKNOWN"
        print("PASS local check folder limits, service precedence, unit mismatch, state-only and UNKNOWN")
        # Exact display-name matching; new services retain their discovery decisions.
        listener.payload = (windows + '0 "Power Supply (1)" load=12% synthetic\n'
                            '0 "power supply (1)" load=12% synthetic\n')
        api(path + "/poll", {}, 204)
        named = {c["name"]: c for c in api(path)["services"]}
        assert named["Power Supply (1)"]["state"] == "WARN", named["Power Supply (1)"]
        assert named["power supply (1)"]["state"] == "OK", named["power supply (1)"]
        assert named["Power Supply (1)"]["decision"] == named["power supply (1)"]["decision"] == "new"
        print("PASS exact local check display-name folder threshold and case isolation")

        # A synthetic registry entry tests revision continuity only, after all network probes.
        hid = int(host["id"])
        sql(f"""INSERT INTO agent_registrations
            (host_id,site,host,host_revision,agent_uuid,ca_pin,certificate_der)
            SELECT id,site,host,revision,gen_random_uuid(),sha256('fixture'::bytea),'fixture'::bytea
            FROM monitored_hosts WHERE id={hid}""")
        revision = int(sql(f"SELECT revision FROM monitored_hosts WHERE id={hid}"))
        activate_local(revision, 1)
        registered = f"SELECT host_revision FROM agent_registrations WHERE host_id={hid}"
        assert int(sql(registered)) == revision + 1
        holiday = json.loads(sql(f"""BEGIN; SET LOCAL TIME ZONE 'America/New_York';
            SET LOCAL DateStyle TO 'German, DMY';
            INSERT INTO samples(check_id,ts,value,state,unit) VALUES
                ({check_cpu}, timestamptz '2026-12-20 01:00:00+00', 12, 'OK', '%');
            PREPARE holiday_calendar(bigint) AS {fixed};
            EXECUTE holiday_calendar({check_cpu}); ROLLBACK;"""))["sla"]
        schedule = holiday["office_schedule"]
        assert schedule["excluded_dates"] == ["2026-12-20"]
        assert schedule["excluded_dates_source"] == "/lab"
        assert holiday["up_seconds"] == 180, holiday
        assert all(p["window_seconds"] == 0 and p["availability_pct"] is None
                   for p in holiday["office_hours"].values()), holiday["office_hours"]
        boundary = fixed.replace("2026-12-20 09:05:00+00", "2026-12-20 00:30:00+00")
        zones = json.loads(sql(f"""BEGIN; SET LOCAL DateStyle TO 'German, DMY';
            PREPARE boundary_calendar(bigint) AS {boundary};
            EXECUTE boundary_calendar({check_cpu}); ROLLBACK;"""))["sla"]["office_hours"]
        assert {zone: p["window_seconds"] for zone, p in zones.items()} == {
            "WIB": 23400, "WITA": 19800, "WIT": 16200}, zones
        check_calendar_workbook_label("Libur: 2026-12-20")
        sql(f"UPDATE monitored_hosts SET revision=revision+1 WHERE id={hid}")
        activate_local(revision + 2, 2)
        assert int(sql(registered)) == revision + 1
        cleared = json.loads(sql(f"PREPARE cleared_calendar(bigint) AS {fixed}; "
                                 f"EXECUTE cleared_calendar({check_cpu});"))["sla"]
        assert cleared["office_schedule"]["excluded_dates"] == []
        assert cleared["office_schedule"]["excluded_dates_source"] == "host"
        assert all(p["window_seconds"] == 23400 for p in cleared["office_hours"].values())
        print("PASS configured local holiday exclusion, host reset, unchanged 24h SLA and XLSX label")
        print("PASS folder activation advances current registration only, stale binding stays stale")

    with socketserver.TCPServer((LOCAL, 0), Agent) as listener:
        listener.payload = payload
        worker = threading.Thread(target=listener.serve_forever, daemon=True)
        worker.start()
        try:
            with tempfile.TemporaryDirectory() as folder:
                run(Path(folder), exercise, local_agent_port=listener.server_address[1])
        finally:
            listener.shutdown()
            worker.join()


def folder_replica_race(first, second, sql):
    """Both replicas must enter the activation before the gate releases either."""
    from concurrent.futures import ThreadPoolExecutor

    site = "folder-replica-lab"

    def request(endpoint, path, body=None):
        port, admin = endpoint
        with closing(HTTPConnection(LOCAL, port, timeout=18)) as conn:
            conn.request("GET" if body is None else "POST", "/api/" + path,
                         None if body is None else json.dumps(body),
                         {"Authorization": "Bearer " + admin, "Content-Type": "application/json"})
            res = conn.getresponse()
            data = res.read()
            return res.status, json.loads(data) if res.status == 200 else None

    def stage(endpoint, host, zone):
        code, row = request(endpoint, "hosts",
                            dict(site=site, host=host, alias="", mode="push", status="paused"))
        assert code == 200, code
        targets = [dict(id=row["id"], revision=row["revision"])]
        draft = dict(site=site, targets=targets,
                     folders=[dict(name="shared", tags=dict(zone=zone), attributes={})],
                     overrides=dict(name="", tags={}, attributes={}))
        payload = dict(site=site, targets=targets, save=draft, revision=0)
        code, saved = request(endpoint, "folder-drafts", payload)
        assert code == 200, code
        return dict(payload, revision=saved["revision"], activate=True)

    staged = [stage(first, "alpha", "east"), stage(second, "beta", "west")]
    # Holding the drafts table stalls the first activation after its site lock.
    # Release the gate only when PostgreSQL sees the other replica queued on
    # that same site lock. A missing lock or non-overlapping race fails the test.
    gate = """BEGIN;
        LOCK TABLE folder_drafts IN EXCLUSIVE MODE;
        DO $gate$
        DECLARE deadline timestamptz := clock_timestamp() + interval '10 seconds';
        BEGIN
            LOOP
                EXIT WHEN EXISTS (
                    SELECT FROM pg_locks WHERE locktype='relation' AND NOT granted
                    AND relation='folder_drafts'::regclass
                ) AND EXISTS (
                    SELECT FROM pg_locks WHERE locktype='advisory' AND NOT granted
                    AND classid=78462047::oid
                );
                IF clock_timestamp() >= deadline THEN
                    RAISE EXCEPTION 'folder activation did not overlap across replicas';
                END IF;
                PERFORM pg_sleep(0.03);
            END LOOP;
        END $gate$;
        COMMIT;"""

    with ThreadPoolExecutor(max_workers=3) as pool:
        hold = pool.submit(sql, gate)
        deadline = time.monotonic() + 5
        while sql("""SELECT EXISTS (
            SELECT FROM pg_locks WHERE locktype='relation' AND granted
            AND relation='folder_drafts'::regclass AND mode='ExclusiveLock')""") != "t":
            if hold.done():
                hold.result()
                raise AssertionError("folder activation gate exited early")
            assert time.monotonic() < deadline, "folder activation gate did not acquire the lock"
            time.sleep(0.03)
        replies = [pool.submit(request, endpoint, "folder-drafts", body)
                   for endpoint, body in zip((first, second), staged)]
        hold.result(timeout=15)
        outcomes = [reply.result(timeout=18) for reply in replies]
    assert sorted(code for code, _ in outcomes) == [200, 409], outcomes
    winner = next(index for index, (code, _) in enumerate(outcomes) if code == 200)
    loser = 1 - winner
    endpoints = (first, second)
    code, unchanged = request(endpoints[loser], "folder-drafts",
                              dict(site=site, targets=staged[loser]["targets"]))
    assert code == 200 and unchanged["history"] == [], (code, unchanged)
    assert unchanged["revision"] == staged[loser]["revision"], unchanged
    assert sql("SELECT count(*) FROM folder_activations WHERE site='folder-replica-lab'") == "1"
    for endpoint in endpoints:
        code, tree = request(endpoint, "folder-active?site=" + site)
        assert code == 200 and tree == {
            "rows": [dict(path="/shared", hosts=1, direct=1, conflicting=False)],
            "unassigned": 1,
        }, (code, tree)
    print("PASS overlapping folder activations on two Rust replicas, one commit and one conflict")


if __name__ == "__main__":
    from delivery_lab import delivery_lab
    delivery_lab()
    custom_agent_lab()
    with tempfile.TemporaryDirectory() as folder:
        run(Path(folder), replica_exercise=folder_replica_race)
    for name, commit, revision in BASELINES:
        with tempfile.TemporaryDirectory() as directory:
            run(Path(directory),
                lambda port, token, admin, sql, server, rev=revision:
                    verify(port, token, admin, sql, server, rev),
                prepare=lambda sql, base=commit, rev=revision: seed(sql, base, rev),
                starts=2, verify_restore=verify_restore if revision == 15 else None)
        print(f"PASS upgrade baseline {name}")
    with tempfile.TemporaryDirectory() as folder:
        run(Path(folder), dashboard_baseline, restore_candidate=True)

