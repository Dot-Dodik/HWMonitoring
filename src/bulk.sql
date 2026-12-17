-- Revision 20. A single pending or active maintenance interval per service.
ALTER TABLE checks ADD COLUMN IF NOT EXISTS downtime_start bigint NOT NULL DEFAULT 0;
ALTER TABLE checks ADD COLUMN IF NOT EXISTS downtime_end bigint NOT NULL DEFAULT 0;

ALTER TABLE checks ADD COLUMN IF NOT EXISTS downtime_revision bigint NOT NULL DEFAULT 0;

CREATE TABLE IF NOT EXISTS bulk_actions(
 actor text NOT NULL, request_id text NOT NULL, created timestamptz NOT NULL DEFAULT now(),
 payload jsonb NOT NULL, outcome jsonb NOT NULL DEFAULT '[]',
 PRIMARY KEY(actor,request_id));
CREATE INDEX IF NOT EXISTS bulk_recent ON bulk_actions(created DESC);

-- Preserve monitoring, history and SLA. Only new notification transitions are muted.
CREATE OR REPLACE FUNCTION notify_transition() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF NEW.downtime_start <= extract(epoch FROM now())
    AND extract(epoch FROM now()) < NEW.downtime_end THEN
   RETURN NEW;
 END IF;
 IF NEW.decision='active' AND
    ((TG_OP='INSERT' AND NEW.state<>'OK') OR
     (TG_OP='UPDATE' AND (OLD.state IS DISTINCT FROM NEW.state OR (OLD.decision<>'active' AND NEW.state<>'OK')))) THEN
   INSERT INTO notifications(check_id,state,previous)
   VALUES(NEW.id,NEW.state,CASE WHEN TG_OP='UPDATE' THEN OLD.state END);
 END IF;
 RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION apply_bulk(who text, body jsonb) RETURNS jsonb LANGUAGE plpgsql AS $$
DECLARE
 key_id text := body->>'request_id';
 operation text := body->>'action';
 reason text := body->>'note';
 epoch_now bigint := floor(extract(epoch FROM now()))::bigint;
 starts bigint := coalesce(nullif((body->>'start')::bigint,0),epoch_now);
 minutes integer := (body->>'minutes')::integer;
 item jsonb;
 target checks%ROWTYPE;
 result text;
 results jsonb := '[]';
 old_request bulk_actions%ROWTYPE;
BEGIN
 INSERT INTO bulk_actions(actor,request_id,payload) VALUES(who,key_id,body)
 ON CONFLICT DO NOTHING;
 IF NOT FOUND THEN
   SELECT * INTO STRICT old_request FROM bulk_actions WHERE actor=who AND request_id=key_id;
   IF old_request.payload <> body THEN RETURN NULL; END IF;
   RETURN old_request.outcome;
 END IF;
 IF operation='downtime' AND (starts < epoch_now OR starts > epoch_now+31536000) THEN
   DELETE FROM bulk_actions WHERE actor=who AND request_id=key_id;
   RETURN NULL;
 END IF;
 -- Always lock in ID order, even for overlapping selections.
 FOR item IN SELECT value FROM jsonb_array_elements(body->'targets') ORDER BY (value->>'id')::bigint LOOP
   SELECT c.* INTO target FROM checks c JOIN monitored_hosts h USING(site,host)
   WHERE c.id=(item->>'id')::bigint AND c.decision='active' AND h.status='enabled'
   FOR UPDATE OF c;
   result := 'applied';
   IF NOT FOUND THEN result := 'unavailable';
   ELSIF to_jsonb(target.changed) IS DISTINCT FROM item->'changed' THEN result := 'stale';
   ELSIF operation<>'ack' AND target.downtime_revision IS DISTINCT FROM (item->>'revision')::bigint THEN result := 'stale';
   ELSIF operation='ack' THEN
     IF target.state='OK' THEN result := 'ok';
     ELSIF target.ack<>'' THEN result := 'acknowledged';
     ELSE UPDATE checks SET ack=reason WHERE id=target.id;
     END IF;
   ELSIF operation='downtime' THEN
     IF target.downtime_end>epoch_now THEN result := 'overlap';
     ELSE
       UPDATE checks SET downtime_revision=downtime_revision+1,downtime_start=starts,downtime_end=starts+minutes*60 WHERE id=target.id;
       INSERT INTO events(check_id,state,note) VALUES(target.id,target.state,
         'Downtime '||to_timestamp(starts)||' - '||to_timestamp(starts+minutes*60)||' · '||reason);
     END IF;
   ELSIF operation='cancel' THEN
     IF target.downtime_end<=epoch_now
     THEN result := 'stale';
     ELSE
       UPDATE checks SET downtime_revision=downtime_revision+1,downtime_start=0,downtime_end=0 WHERE id=target.id;
       INSERT INTO events(check_id,state,note) VALUES(target.id,target.state,'Cancel downtime · '||reason);
     END IF;
   ELSE RAISE EXCEPTION 'invalid action';
   END IF;
   results := results || jsonb_build_array(jsonb_build_object('id',item->'id','result',result));
 END LOOP;
 UPDATE bulk_actions SET outcome=results WHERE actor=who AND request_id=key_id;
 RETURN results;
END $$;
