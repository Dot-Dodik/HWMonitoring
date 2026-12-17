-- Revision 27. Keep historical intervals when the live slot is reused.
CREATE TABLE service_maintenance (
 check_id bigint NOT NULL REFERENCES checks ON DELETE CASCADE,
 revision bigint NOT NULL,
 starts timestamptz NOT NULL,
 ends timestamptz NOT NULL,
 PRIMARY KEY(check_id,revision),
 CHECK (ends >= starts)
);
CREATE INDEX service_maintenance_recent ON service_maintenance(check_id,ends);

-- The live slot is the only structured interval available before this migration.
INSERT INTO service_maintenance(check_id,revision,starts,ends)
SELECT id,downtime_revision,to_timestamp(downtime_start),to_timestamp(downtime_end)
FROM checks WHERE downtime_end>downtime_start;

CREATE FUNCTION record_service_maintenance() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF OLD.downtime_end>OLD.downtime_start THEN
   UPDATE service_maintenance SET ends=least(ends,greatest(starts,now()))
   WHERE check_id=OLD.id AND revision=OLD.downtime_revision;
 END IF;
 IF NEW.downtime_end>NEW.downtime_start THEN
   INSERT INTO service_maintenance(check_id,revision,starts,ends)
   VALUES(NEW.id,NEW.downtime_revision,to_timestamp(NEW.downtime_start),to_timestamp(NEW.downtime_end));
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER record_service_maintenance AFTER UPDATE OF downtime_revision ON checks
FOR EACH ROW WHEN (OLD.downtime_revision IS DISTINCT FROM NEW.downtime_revision)
EXECUTE FUNCTION record_service_maintenance();