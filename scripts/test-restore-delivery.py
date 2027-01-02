"""Verify activation of delivery workers in a restored disposable database.

Never use real destinations: the only network endpoints are newly bound
loopback HTTP/SMTP simulators. The source remains disabled and untouched.
"""
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hashlib
import json
import os
from pathlib import Path
import socketserver
import subprocess as sp
import sys
import tempfile
import threading
import time

from benchmark import LOCAL, launch, run
from benchmark_storage import binary_digest

SEED = """
BEGIN;
INSERT INTO monitored_hosts(site,host) VALUES ('restore-delivery','fixture');
INSERT INTO checks(site,host,service,value,state)
    VALUES ('restore-delivery','fixture','CPU',21,'OK');
INSERT INTO host_cardbook(host_id,revision,contacts)
    SELECT id,1,'{"pic":{"email":"recipient@example.invalid","whatsapp":"6200000000000","telegram_chat_id":"-12345"}}'
    FROM monitored_hosts WHERE site='restore-delivery';
INSERT INTO notifications(check_id,state)
    SELECT id,s FROM checks CROSS JOIN (VALUES ('CRIT'),('WARN'),('OK'),('UNKNOWN')) states(s)
    WHERE site='restore-delivery';
INSERT INTO contact_queue(notification,host_id,revision,channel,person,attempts,due,delivered)
    SELECT n.id,h.id,1,channel,'pic',
        CASE n.state WHEN 'CRIT' THEN 2 WHEN 'WARN' THEN 1 WHEN 'OK' THEN 5 ELSE 0 END,
        CASE n.state WHEN 'CRIT' THEN now()-interval '5 minutes'
                     WHEN 'UNKNOWN' THEN now()+interval '1 hour' END,
        CASE WHEN n.state='WARN' THEN now()-interval '10 minutes' END
    FROM notifications n JOIN checks c ON c.id=n.check_id
    JOIN monitored_hosts h USING(site,host)
    CROSS JOIN (VALUES ('email'),('whatsapp'),('telegram_chat_id')) channels(channel)
    WHERE h.site='restore-delivery';
INSERT INTO webhook_queue(notification,channel,attempts,due,delivered,response)
    SELECT q.notification,'restore-probe',q.attempts,q.due,q.delivered,
        CASE WHEN q.delivered IS NOT NULL THEN 204 WHEN q.due IS NULL THEN 503 END
    FROM contact_queue q WHERE q.channel='email';
COMMIT;
"""


def query(env, statement):
    return sp.check_output(["psql", "-XqAt", "-v", "ON_ERROR_STOP=1", "-c", statement],
                           env=env, text=True, timeout=20).strip()


def queue_snapshot(sql, immutable=False):
    # Include actual timestamp and id fields; never log raw row data.
    where = "WHERE n.state<>'CRIT'" if immutable else ""
    return tuple(sql(f"""SELECT encode(sha256(convert_to(string_agg(to_jsonb(q)::text,chr(10)
        ORDER BY q.notification,q.channel),'UTF8')),'hex') FROM {table} q
        JOIN notifications n ON n.id=q.notification {where}""")
                 for table in ("contact_queue", "webhook_queue"))


def queue_counts(sql):
    return tuple(sql(f"""SELECT count(*),count(*) FILTER(WHERE due<=now()),
        count(*) FILTER(WHERE delivered IS NOT NULL),
        count(*) FILTER(WHERE due IS NULL AND delivered IS NULL),
        count(*) FILTER(WHERE due>now()) FROM {table}""")
                 for table in ("contact_queue", "webhook_queue"))


def channels_disabled(sql):
    return sql("""SELECT (SELECT channel IS NULL FROM webhook_config)
       AND (SELECT cardinality(enabled)=0 FROM delivery_channels)""") == "t"


def exercise(folder, env, _port, _agent, _admin, sql, server, *, ack_loss=None):
    assert ack_loss in (None, "webhook", "smtp")
    webhook_loss = ack_loss == "webhook"
    smtp_loss = ack_loss == "smtp"
    assert env["PGHOST"] == LOCAL and env["PGDATABASE"] == "postgres"
    assert channels_disabled(sql)
    server_sha = binary_digest(server)
    sql(SEED)
    before = queue_snapshot(sql)
    immutable = queue_snapshot(sql, immutable=True)
    assert all(len(s) == 64 for s in before + immutable)
    assert queue_counts(sql) == ("12|3|3|3|3", "4|1|1|1|1")
    pending = dict(line.split("|", 1) for line in sql("""SELECT q.channel,q.id FROM contact_queue q
        JOIN notifications n ON n.id=q.notification WHERE n.state='CRIT'""").splitlines())
    notification = sql("SELECT id FROM notifications WHERE state='CRIT'")
    assert set(pending) == {"email", "whatsapp", "telegram_chat_id"}
    assert notification.isdigit() and all(x.isdigit() for x in pending.values())
    archive = folder / "delivery.dump"
    sp.run(["pg_dump", "-Fc", "-f", archive], env=env, check=True, timeout=30)
    with archive.open("rb") as f:
        archive_sha = hashlib.file_digest(f, "sha256").hexdigest()
    sql("CREATE DATABASE candidate_restore TEMPLATE template0")
    restored_env = dict(env, PGDATABASE="candidate_restore")
    sp.run(["pg_restore", "--single-transaction", "--exit-on-error",
            "-d", "candidate_restore", archive], env=restored_env, check=True, timeout=30)

    def restored(statement):
        return query(restored_env, statement)

    assert queue_snapshot(restored) == before
    calls = []
    calls_lock = threading.Lock()
    committed = threading.Event()
    close_first = threading.Event()
    effects = {}
    event_times = []
    smtp_times = []
    fault = {}

    class Receiver(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            length = int(self.headers["Content-Length"])
            if not 0 < length < 16_384:
                self.send_error(400)
                return
            payload = json.loads(self.rfile.read(length))
            key = self.headers.get("Idempotency-Key")
            with calls_lock:
                identity = (self.path, key)
                first = identity not in effects
                if first:
                    effects[identity] = payload
                else:
                    assert effects[identity] == payload
                calls.append((self.path, key, payload))
                if self.path == "/events":
                    event_times.append(time.time())
                    if webhook_loss and first:
                        fault["accepted_monotonic"] = time.monotonic()
            if webhook_loss and self.path == "/events" and first:
                # Model one provider effect accepted before the sender receives an ACK.
                # A killed sender never gets the response; the second identical key
                # is accepted by this idempotent simulator without a second effect.
                committed.set()
                assert close_first.wait(10), "lab sender was not stopped"
                return
            self.send_response(204)
            self.end_headers()

    class MailReceiver(socketserver.StreamRequestHandler):
        def handle(self):
            self.connection.settimeout(5)
            self.wfile.write(b"220 localhost ready\r\n")
            recipient = None
            for line in self.rfile:
                if line.upper().startswith(b"RCPT TO:"):
                    recipient = line.strip()
                if line.upper().startswith(b"QUIT"):
                    self.wfile.write(b"221 Bye\r\n")
                    break
                if line.upper().startswith(b"DATA"):
                    self.wfile.write(b"354 Continue\r\n")
                    body = []
                    for part in self.rfile:
                        if part == b".\r\n":
                            break
                        body.append(part)
                        assert len(body) < 100
                    with calls_lock:
                        calls.append(("smtp", recipient, b"".join(body)))
                        smtp_times.append(time.time())
                        first = len(smtp_times) == 1
                        if smtp_loss and first:
                            fault["accepted_monotonic"] = time.monotonic()
                    if smtp_loss and first:
                        # SMTP has no provider idempotency guarantee. A receiver can
                        # accept DATA but lose its final 250 response; both accepts
                        # are counted as effects in this lab fixture.
                        committed.set()
                        assert close_first.wait(10), "lab sender was not stopped"
                        return
                self.wfile.write(b"250 OK\r\n")

    def count_calls():
        with calls_lock:
            return len(calls)

    def disabled(_p, _a, _ad, _q, copy_server):
        assert binary_digest(copy_server) == server_sha
        assert channels_disabled(restored)
        time.sleep(1.5)  # worker tick is 1 second; no channel may claim work.
        assert count_calls() == 0 and queue_snapshot(restored) == before

    expected_calls = 5 if ack_loss else 4
    expected_attempt = 4 if webhook_loss else 3
    target_times = smtp_times if smtp_loss else event_times

    def crash_after_accept(_p, _a, _ad, _q, copy_server):
        assert binary_digest(copy_server) == server_sha
        assert committed.wait(5), "delivery did not reach the local simulator"
        # Finish the other three deliveries before killing the sender. The target
        # has not received its response and is still in its original 30s lease.
        deadline = fault["accepted_monotonic"] + 5
        leased_counts = ("12|0|5|3|4", "4|0|2|1|1") if smtp_loss else ("12|0|6|3|3", "4|0|1|1|2")
        while queue_counts(restored) != leased_counts:
            assert copy_server.poll() is None and time.monotonic() < deadline
            time.sleep(.1)
        table = "contact_queue" if smtp_loss else "webhook_queue"
        channel = "AND q.channel='email'" if smtp_loss else ""
        attempts, due, delivered = restored(f"""SELECT q.attempts,extract(epoch FROM q.due),
            q.delivered IS NOT NULL FROM {table} q JOIN notifications n ON n.id=q.notification
            WHERE n.state='CRIT' {channel}""").split("|")
        assert attempts == "3" and delivered == "f"
        fault["lease"] = float(due)
        assert 20 < fault["lease"]-time.time() <= 30
        assert count_calls() == 4
        assert time.monotonic() < deadline
        before_kill = queue_snapshot(restored)
        copy_server.kill()
        assert copy_server.wait(timeout=5) == -9
        assert queue_snapshot(restored) == before_kill
        fault["leased_snapshot"] = before_kill
        close_first.set()

    def activated(_p, _a, _ad, _q, copy_server):
        assert binary_digest(copy_server) == server_sha
        if ack_loss:
            assert time.time() < fault["lease"]
            assert queue_snapshot(restored) == fault["leased_snapshot"]
            assert count_calls() == 4
        deadline = time.monotonic() + (45 if ack_loss else 20)
        while time.monotonic() < deadline and queue_counts(restored) != ("12|0|6|3|3", "4|0|2|1|1"):
            assert copy_server.poll() is None
            time.sleep(.1)
        assert queue_counts(restored) == ("12|0|6|3|3", "4|0|2|1|1")
        assert queue_snapshot(restored, immutable=True) == immutable
        email_attempt = 4 if smtp_loss else 3
        assert restored(f"""SELECT count(*) FROM contact_queue q JOIN notifications n ON n.id=q.notification
            WHERE n.state='CRIT' AND q.attempts=CASE WHEN q.channel='email' THEN {email_attempt} ELSE 3 END
            AND q.due IS NULL AND q.delivered IS NOT NULL""") == "3"
        assert restored(f"""SELECT count(*) FROM webhook_queue q JOIN notifications n ON n.id=q.notification
            WHERE n.state='CRIT' AND q.attempts={expected_attempt} AND q.due IS NULL AND q.delivered IS NOT NULL
            AND q.response=204""") == "1"
        assert count_calls() == expected_calls
        if ack_loss:
            assert len(target_times) == 2 and target_times[1] >= fault["lease"]

    started = time.monotonic()
    with ThreadingHTTPServer((LOCAL, 0), Receiver) as http, socketserver.TCPServer((LOCAL, 0), MailReceiver) as smtp:
        workers = [threading.Thread(target=mock.serve_forever, daemon=True) for mock in (http, smtp)]
        for worker in workers:
            worker.start()
        try:
            # Restore never enables a delivery URL implicitly. Only this
            # explicit, local activation points workers at disposable mocks.
            launch(restored_env, restored, disabled)
            ports = (http.server_port, smtp.server_address[1], http.server_port)
            if ack_loss:
                launch(restored_env, restored, crash_after_accept, relay_ports=ports)
            launch(restored_env, restored, activated, relay_ports=ports)
            after = queue_snapshot(restored)
            assert after != before

            def no_resend(_p, _a, _ad, _q, copy_server):
                assert binary_digest(copy_server) == server_sha
                time.sleep(2.5)
                assert count_calls() == expected_calls and queue_snapshot(restored) == after

            launch(restored_env, restored, no_resend, relay_ports=ports)
        finally:
            close_first.set()
            http.shutdown()
            smtp.shutdown()
            for worker in workers:
                worker.join(timeout=5)
                assert not worker.is_alive()

    assert Counter(x[0] for x in calls) == Counter(
        {"/events": 2 if webhook_loss else 1, "/wa": 1, "/tg": 1, "smtp": 2 if smtp_loss else 1})
    assert len(effects) == 3  # One simulated effect per distinct HTTP path/key.
    if ack_loss:
        first, second = (x for x in calls if x[0] == ("smtp" if smtp_loss else "/events"))
        assert first == second
    for path, key, payload in calls:
        if path == "/events":
            assert key == f"restore-probe-{notification}"
            assert payload["id"] == int(notification) and payload["state"] == "CRIT"
            assert payload["site"] == "restore-delivery" and payload["host"] == "fixture" and payload["service"] == "CPU"
        elif path == "/wa":
            assert key == f"contact-{pending['whatsapp']}"
            assert payload == {"phone": "6200000000000", "message": "CRIT restore-delivery fixture CPU"}
        elif path == "/tg":
            assert key == f"contact-{pending['telegram_chat_id']}"
            assert payload == {"chat_id": "-12345", "text": "CRIT restore-delivery fixture CPU"}
        elif path == "smtp":
            assert key is not None and b"recipient@example.invalid" in key
            assert f"Subject: HWMonitoring #{pending['email']}".encode() in payload
            assert b"CRIT restore-delivery fixture CPU" in payload
    assert queue_snapshot(sql) == before and channels_disabled(sql)
    assert binary_digest(server) == server_sha
    with archive.open("rb") as f:
        assert hashlib.file_digest(f, "sha256").hexdigest() == archive_sha
    profile = ("restore-delivery-smtp-ack-loss" if smtp_loss else
               "restore-delivery-ack-loss" if webhook_loss else "restore-delivery-explicit-loopback-activation")
    print(json.dumps(dict(profile=profile,
        sender_killed_after_provider_accept=bool(ack_loss), natural_lease_preserved=bool(ack_loss),
        webhook_requests=2 if webhook_loss else 1, simulated_webhook_effects=1,
        smtp_requests=2 if smtp_loss else 1, simulated_smtp_acceptances=2 if smtp_loss else 1,
        smtp_duplicate_acceptance_expected=smtp_loss,
        retry_after_natural_lease=bool(ack_loss), archive_unchanged=True,
        lease_seconds=30 if ack_loss else None,
        retry_after_accept_seconds=round(target_times[1]-target_times[0], 3) if ack_loss else None,
        archived_contact_rows=12, archived_webhook_rows=4,
        disabled_copy_no_calls=True, explicit_pending_delivered=4,
        previously_delivered_unchanged=4, terminal_failed_unchanged=4,
        future_due_unchanged=4, pending_attempts_preserved=True,
        stable_http_idempotency_keys=True, exact_mail_and_http_payloads=True,
        restart_no_resend=True, source_queues_unchanged=True, source_disabled=True,
        archive_sha256=archive_sha, server_binary_sha256=server_sha,
        activation_and_restart_seconds=round(time.monotonic()-started, 3),
        external_delivery=False, provider_exactly_once_claim=False,
        full_vm_restore=False, endurance_24h=False)), flush=True)


if __name__ == "__main__":
    assert sys.argv[1:] in ([], ["--ack-loss"], ["--smtp-ack-loss"])
    ack_loss = {"--ack-loss": "webhook", "--smtp-ack-loss": "smtp"}.get(sys.argv[1] if len(sys.argv) > 1 else "")
    if ack_loss:
        assert os.environ.get("GITHUB_ACTIONS") == "true"
        assert os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted"

    def profile(*args):
        return exercise(*args, ack_loss=ack_loss)

    with tempfile.TemporaryDirectory() as directory:
        run(Path(directory), exercise_with_env=profile)
