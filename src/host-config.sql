-- Migration 21. Save only settings, never sensor data, endpoints or agent credentials.
CREATE TABLE host_config_history(
 host_id bigint NOT NULL REFERENCES monitored_hosts(id) ON DELETE CASCADE,
 revision bigint NOT NULL, alias text NOT NULL, mode text NOT NULL, status text NOT NULL,
 replaced_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(host_id,revision)
);

CREATE FUNCTION remember_host_config() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 INSERT INTO host_config_history(host_id,revision,alias,mode,status)
 VALUES(OLD.id,OLD.revision,OLD.alias,OLD.mode,OLD.status);
 DELETE FROM host_config_history WHERE host_id=OLD.id AND revision <= (
   SELECT revision FROM host_config_history WHERE host_id=OLD.id
   ORDER BY revision DESC OFFSET 20 LIMIT 1);
 RETURN NEW;
END $$;
CREATE TRIGGER save_host_config AFTER UPDATE OF alias,mode,status ON monitored_hosts
 FOR EACH ROW WHEN (OLD.revision IS DISTINCT FROM NEW.revision)
 EXECUTE FUNCTION remember_host_config();

-- Lock in a consistent order. A missing or outdated target prevents all writes.
CREATE FUNCTION apply_host_configs(changes jsonb) RETURNS jsonb LANGUAGE sql AS $$
 WITH requested AS (
   SELECT * FROM jsonb_to_recordset(changes) AS r(
     id bigint,revision bigint,site text,host text,alias text,mode text,status text)
 ), locked AS MATERIALIZED (
   SELECT h.id FROM monitored_hosts h JOIN requested r
     ON (h.id,h.site,h.host,h.revision)=(r.id,r.site,r.host,r.revision)
   ORDER BY h.id FOR UPDATE OF h
 ), updated AS (
   UPDATE monitored_hosts h SET alias=r.alias,mode=r.mode,status=r.status,revision=h.revision+1
   FROM requested r JOIN locked l ON l.id=r.id
   WHERE h.id=r.id AND (SELECT count(*) FROM locked)=jsonb_array_length(changes)
   RETURNING h.id,h.revision
 )
 SELECT jsonb_agg(updated ORDER BY id) FROM updated
$$;
