CREATE TABLE IF NOT EXISTS checks(
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 site text NOT NULL, host text NOT NULL, service text NOT NULL,
 value double precision NOT NULL, state text NOT NULL,
 seen timestamptz NOT NULL DEFAULT now(), changed timestamptz NOT NULL DEFAULT now(),
 ack text NOT NULL DEFAULT '', UNIQUE(site,host,service));
CREATE INDEX IF NOT EXISTS checks_seen ON checks(seen);
CREATE TABLE IF NOT EXISTS samples(
 check_id bigint REFERENCES checks, ts timestamptz NOT NULL DEFAULT now(), value double precision NOT NULL);
CREATE INDEX IF NOT EXISTS samples_recent ON samples(check_id,ts DESC);
CREATE INDEX IF NOT EXISTS samples_ts ON samples USING brin(ts);
CREATE TABLE IF NOT EXISTS events(
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,check_id bigint REFERENCES checks,
 ts timestamptz NOT NULL DEFAULT now(),state text NOT NULL,note text NOT NULL);
CREATE INDEX IF NOT EXISTS events_recent ON events(check_id,id DESC);
CREATE OR REPLACE FUNCTION log_check() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF TG_OP='INSERT' OR NEW.state IS DISTINCT FROM OLD.state OR NEW.ack IS DISTINCT FROM OLD.ack THEN
 INSERT INTO events(check_id,state,note) VALUES(NEW.id,NEW.state,CASE WHEN TG_OP='INSERT' THEN 'Discovered' WHEN NEW.state IS DISTINCT FROM OLD.state THEN 'State changed' WHEN NEW.ack='' THEN 'ACK removed' ELSE NEW.ack END);
 END IF;
 RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS check_event ON checks;
CREATE TRIGGER check_event AFTER INSERT OR UPDATE ON checks FOR EACH ROW EXECUTE FUNCTION log_check();

-- v0.2.0: backfill existing installations without losing check IDs or ACKs.
CREATE TABLE IF NOT EXISTS monitored_hosts(
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 site text NOT NULL, host text NOT NULL, alias text NOT NULL DEFAULT '',
 mode text NOT NULL DEFAULT 'push' CHECK(mode IN ('push','pull')),
 status text NOT NULL DEFAULT 'enabled' CHECK(status IN ('enabled','paused','archived')),
 revision bigint NOT NULL DEFAULT 1, last_seen timestamptz,
 UNIQUE(site,host));
INSERT INTO monitored_hosts(site,host,last_seen)
 SELECT site,host,max(seen) FROM checks GROUP BY site,host
 ON CONFLICT (site,host) DO NOTHING;

ALTER TABLE checks ADD COLUMN IF NOT EXISTS decision text NOT NULL DEFAULT 'active'
 CHECK(decision IN ('new','active','ignored'));
ALTER TABLE checks ADD COLUMN IF NOT EXISTS misses integer NOT NULL DEFAULT 0;
CREATE INDEX IF NOT EXISTS host_mode ON monitored_hosts(mode,status);

-- v0.3.0. Preserve legacy percentage samples and represent unavailable sensors.
ALTER TABLE checks ADD COLUMN IF NOT EXISTS unit text NOT NULL DEFAULT '%';
ALTER TABLE checks ALTER COLUMN value DROP NOT NULL;
ALTER TABLE samples ADD COLUMN IF NOT EXISTS unit text NOT NULL DEFAULT '%';

-- v0.4.0. Preserve existing push and pull hosts during upgrade.
DO $$
BEGIN
 IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid='monitored_hosts'::regclass AND conname='host_transport_mode') THEN
   ALTER TABLE monitored_hosts DROP CONSTRAINT IF EXISTS monitored_hosts_mode_check;
   ALTER TABLE monitored_hosts ADD CONSTRAINT host_transport_mode CHECK(mode IN ('push','pull','hybrid'));
 END IF;
END $$;
ALTER TABLE samples ADD COLUMN IF NOT EXISTS sample_ms bigint;
CREATE UNIQUE INDEX IF NOT EXISTS samples_once ON samples(check_id,sample_ms) WHERE sample_ms IS NOT NULL;

-- v0.5.0. Overrides apply to a single check and its original unit.
ALTER TABLE checks ADD COLUMN IF NOT EXISTS rule_warn double precision;
ALTER TABLE checks ADD COLUMN IF NOT EXISTS rule_crit double precision;
ALTER TABLE checks ADD COLUMN IF NOT EXISTS rule_unit text;
ALTER TABLE checks ADD COLUMN IF NOT EXISTS rule_revision bigint NOT NULL DEFAULT 0;

CREATE OR REPLACE FUNCTION evaluate_rule(v float8, fallback text, w float8, k float8)
RETURNS text LANGUAGE sql IMMUTABLE AS $$
 SELECT CASE WHEN v IS NULL THEN 'UNKNOWN'
   WHEN w IS NULL OR k IS NULL THEN fallback
   WHEN (w<k AND v>=k) OR (w>k AND v<=k) THEN 'CRIT'
   WHEN (w<k AND v>=w) OR (w>k AND v<=w) THEN 'WARN'
   ELSE 'OK' END
$$;

CREATE TABLE IF NOT EXISTS notifications(
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 check_id bigint NOT NULL REFERENCES checks,
 ts timestamptz NOT NULL DEFAULT now(),
 state text NOT NULL, previous text,
 read_at timestamptz);
CREATE INDEX IF NOT EXISTS notifications_unread ON notifications(id DESC) WHERE read_at IS NULL;
CREATE INDEX IF NOT EXISTS notifications_ts ON notifications(ts);
CREATE OR REPLACE FUNCTION notify_transition() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF NEW.decision='active' AND
    ((TG_OP='INSERT' AND NEW.state<>'OK') OR
     (TG_OP='UPDATE' AND (OLD.state IS DISTINCT FROM NEW.state OR (OLD.decision<>'active' AND NEW.state<>'OK')))) THEN
   INSERT INTO notifications(check_id,state,previous)
   VALUES(NEW.id,NEW.state,CASE WHEN TG_OP='UPDATE' THEN OLD.state END);
 END IF;
 RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS check_notification ON checks;
CREATE TRIGGER check_notification AFTER INSERT OR UPDATE ON checks FOR EACH ROW EXECUTE FUNCTION notify_transition();

-- v0.7.0. Claims are shared by schedulers using the same database.
ALTER TABLE monitored_hosts ADD COLUMN IF NOT EXISTS next_poll timestamptz NOT NULL DEFAULT now()+interval '60 seconds';
CREATE INDEX IF NOT EXISTS due_pull ON monitored_hosts(next_poll,id) WHERE status='enabled' AND mode IN ('pull','hybrid');
CREATE TABLE IF NOT EXISTS poll_workers(
 name text PRIMARY KEY, sites text[] NOT NULL, heartbeat timestamptz NOT NULL,
 succeeded bigint NOT NULL DEFAULT 0, failed bigint NOT NULL DEFAULT 0);

-- v0.8.0. Historical measurements before this migration lack an evaluated state.
ALTER TABLE samples ADD COLUMN IF NOT EXISTS state text;

CREATE INDEX IF NOT EXISTS active_stale ON checks(seen)
 WHERE decision='active' AND state<>'UNKNOWN';
CREATE INDEX IF NOT EXISTS notification_page ON notifications((read_at IS NULL) DESC,id DESC);

CREATE TABLE IF NOT EXISTS directory_sessions(
 digest bytea PRIMARY KEY, username text NOT NULL,
 expires timestamptz NOT NULL DEFAULT now()+interval '30 minutes');
CREATE INDEX IF NOT EXISTS directory_expiry ON directory_sessions(expires);
CREATE TABLE IF NOT EXISTS access_audit(
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 ts timestamptz NOT NULL DEFAULT now(), actor text NOT NULL, role text NOT NULL,
 action text NOT NULL, status integer);
CREATE INDEX IF NOT EXISTS audit_expiry ON access_audit(ts);

-- v1.3. A channel is enabled explicitly by the API replicas on startup.
CREATE TABLE IF NOT EXISTS webhook_config(
 singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton), channel text);
CREATE TABLE IF NOT EXISTS webhook_queue(
 notification bigint PRIMARY KEY REFERENCES notifications ON DELETE CASCADE,
 channel text NOT NULL, attempts integer NOT NULL DEFAULT 0,
 due timestamptz DEFAULT now(), delivered timestamptz, response integer);
CREATE INDEX IF NOT EXISTS webhook_pending ON webhook_queue(channel,due,notification)
 WHERE due IS NOT NULL;
CREATE OR REPLACE FUNCTION queue_webhook() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 INSERT INTO webhook_queue(notification,channel)
 SELECT NEW.id,channel FROM webhook_config WHERE channel IS NOT NULL;
 RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS queue_delivery ON notifications;
CREATE TRIGGER queue_delivery AFTER INSERT ON notifications FOR EACH ROW EXECUTE FUNCTION queue_webhook();

CREATE TABLE IF NOT EXISTS host_cardbook(
 host_id bigint PRIMARY KEY REFERENCES monitored_hosts(id) ON DELETE CASCADE,
 revision bigint NOT NULL DEFAULT 1,
 contacts jsonb NOT NULL CHECK(jsonb_typeof(contacts)='object'));

CREATE TABLE IF NOT EXISTS delivery_channels(
 singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton), enabled text[] NOT NULL);
CREATE TABLE IF NOT EXISTS contact_queue(
 id bigserial PRIMARY KEY, notification bigint NOT NULL REFERENCES notifications ON DELETE CASCADE,
 host_id bigint NOT NULL REFERENCES host_cardbook ON DELETE CASCADE,
 revision bigint NOT NULL, channel text NOT NULL, person text NOT NULL,
 attempts integer NOT NULL DEFAULT 0, due timestamptz DEFAULT now(), delivered timestamptz,
 UNIQUE(notification,channel,person));
CREATE INDEX IF NOT EXISTS contact_due ON contact_queue(channel,due,id) WHERE due IS NOT NULL;

-- v2.4. Empty policies retain immediate delivery for all roles.
CREATE TABLE IF NOT EXISTS contact_policy(
 person text PRIMARY KEY CHECK(person IN ('pic','it_ops','supervisor')),
 zone text NOT NULL DEFAULT 'WIB' CHECK(zone IN ('WIB','WITA','WIT')),
 daily_at time CHECK(daily_at < time '24:00'),
 weekdays boolean NOT NULL DEFAULT false CHECK(NOT weekdays OR daily_at IS NOT NULL),
 delay_minutes integer NOT NULL DEFAULT 0 CHECK(delay_minutes BETWEEN 0 AND 10080),
 cooldown_minutes integer NOT NULL DEFAULT 0 CHECK(cooldown_minutes BETWEEN 0 AND 1440),
 CHECK(cooldown_minutes=0 OR (daily_at IS NULL AND delay_minutes=0)));

CREATE OR REPLACE FUNCTION contact_slot(ready timestamptz, zone_name text, send_at time, workdays boolean)
RETURNS timestamptz LANGUAGE plpgsql STABLE AS $$
DECLARE
 tz text := CASE zone_name WHEN 'WIT' THEN 'Asia/Jayapura'
             WHEN 'WITA' THEN 'Asia/Makassar' ELSE 'Asia/Jakarta' END;
 slot timestamp;
BEGIN
 IF send_at IS NULL THEN RETURN ready; END IF;
 slot := (ready AT TIME ZONE tz)::date + send_at;
 IF slot < (ready AT TIME ZONE tz) THEN slot := slot + interval '1 day'; END IF;
 WHILE workdays AND extract(isodow FROM slot)>5 LOOP
   slot := slot + interval '1 day';
 END LOOP;
 RETURN slot AT TIME ZONE tz;
END $$;

ALTER TABLE contact_queue ADD COLUMN IF NOT EXISTS digest_at timestamptz;
ALTER TABLE contact_queue ADD COLUMN IF NOT EXISTS escalation boolean NOT NULL DEFAULT false;
ALTER TABLE contact_queue ADD COLUMN IF NOT EXISTS items jsonb;
CREATE UNIQUE INDEX IF NOT EXISTS contact_digest
 ON contact_queue(host_id,revision,channel,person,digest_at,escalation)
 WHERE digest_at IS NOT NULL AND attempts=0;
CREATE INDEX IF NOT EXISTS notification_check_id ON notifications(check_id,id DESC);

CREATE OR REPLACE FUNCTION queue_contacts() RETURNS trigger LANGUAGE plpgsql SET jit=off AS $$
DECLARE
 book host_cardbook%ROWTYPE;
 channels_enabled text[];
BEGIN
 SELECT enabled INTO channels_enabled FROM delivery_channels WHERE singleton;
 IF coalesce(cardinality(channels_enabled),0)=0 THEN RETURN NEW; END IF;
 SELECT b.* INTO book FROM checks c JOIN monitored_hosts h USING(site,host)
 JOIN host_cardbook b ON b.host_id=h.id
 WHERE c.id=NEW.check_id AND h.status='enabled';
 IF NOT FOUND OR book.contacts='{}'::jsonb THEN RETURN NEW; END IF;

 -- Choose the earliest eligible role when several roles share a destination.
 WITH targets AS (
   SELECT book.host_id AS host_id,book.revision AS revision,k,p.key AS person,
     CASE WHEN k='whatsapp' THEN ltrim(p.value->>k,'+') ELSE p.value->>k END AS dest,
     coalesce(r.delay_minutes,0)>0 AS delayed, r.daily_at IS NOT NULL AS daily,
     contact_slot(NEW.ts+make_interval(mins=>coalesce(r.delay_minutes,0)),
                  r.zone,r.daily_at,r.weekdays) AS slot,
     coalesce(r.cooldown_minutes,0) AS cooldown
   FROM unnest(channels_enabled) AS channels(k)
   CROSS JOIN jsonb_each(book.contacts) p
   LEFT JOIN contact_policy r ON r.person=p.key
   WHERE p.value->>k <> ''
     AND (NEW.state<>'OK' OR coalesce(r.delay_minutes,0)=0)
 ), chosen AS (
   SELECT DISTINCT ON (k,dest) * FROM targets ORDER BY k,dest,slot,delayed,person
 )
 INSERT INTO contact_queue(notification,host_id,revision,channel,person,due,digest_at,escalation,items)
 SELECT NEW.id,t.host_id,t.revision,t.k,t.person,t.slot,CASE WHEN daily THEN slot END,delayed,
        CASE WHEN daily THEN jsonb_build_object(NEW.check_id::text,NEW.id) END
 FROM chosen t
 WHERE t.cooldown=0 OR NEW.state='OK' OR NOT EXISTS (
   SELECT 1 FROM notifications n JOIN contact_queue q ON q.notification=n.id
   WHERE n.check_id=NEW.check_id AND n.state=NEW.state AND n.ts>NEW.ts-make_interval(mins=>t.cooldown)
     AND q.host_id=t.host_id AND q.revision=t.revision AND q.channel=t.k AND q.person=t.person
     AND (q.due IS NOT NULL OR q.delivered IS NOT NULL))
 ON CONFLICT(host_id,revision,channel,person,digest_at,escalation)
 WHERE digest_at IS NOT NULL AND attempts=0
 DO UPDATE SET items=contact_queue.items || excluded.items;
 RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS notify_contacts ON notifications;
CREATE TRIGGER notify_contacts AFTER INSERT ON notifications FOR EACH ROW EXECUTE FUNCTION queue_contacts();

-- Each digest retains only the last transition per check. Recheck delayed incidents
-- on every lease, including a retry after a server restart.
CREATE OR REPLACE FUNCTION contact_message(job contact_queue) RETURNS text LANGUAGE sql STABLE AS $$
 WITH lines AS (
   SELECT c.id,concat_ws(' ',n.state,c.site,c.host,c.service) AS line
   FROM jsonb_each_text(coalesce(job.items,jsonb_build_object('single',job.notification))) item
   JOIN notifications n ON n.id=item.value::bigint JOIN checks c ON c.id=n.check_id
   WHERE NOT job.escalation OR
     (c.decision='active' AND c.ack='' AND c.state=n.state AND c.state<>'OK'
      AND NOT EXISTS (SELECT 1 FROM notifications newer WHERE newer.check_id=c.id AND newer.id>n.id))
 ), ranked AS (
   SELECT line,row_number() OVER (ORDER BY id) AS pos FROM lines
 )
 SELECT CASE WHEN count(*)=0 THEN NULL
   WHEN job.digest_at IS NULL THEN max(line)
   ELSE 'Ringkasan (' || count(*) || '): ' ||
     string_agg(left(line,300), ' | ' ORDER BY pos) FILTER (WHERE pos<=12) ||
     CASE WHEN count(*)>12 THEN ' | +' || (count(*)-12) || ' lainnya' ELSE '' END END
 FROM ranked
$$;
