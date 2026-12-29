-- Migration 48. Record an IPv4 endpoint checked against PULL_TARGETS by the Admin API.
-- This value is configuration metadata. It does not authorize a network connection.
ALTER TABLE monitored_hosts ADD COLUMN pull_endpoint text
 CHECK (pull_endpoint IS NULL OR (mode='pull' AND length(pull_endpoint) BETWEEN 9 AND 21));

-- Group changes and history restoration also go through monitored_hosts.
-- Never keep a recorded endpoint on a non-Pull host.
CREATE FUNCTION clear_non_pull_endpoint() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF NEW.mode <> 'pull' THEN
   NEW.pull_endpoint := NULL;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER clear_non_pull_endpoint BEFORE UPDATE OF mode,pull_endpoint ON monitored_hosts
 FOR EACH ROW EXECUTE FUNCTION clear_non_pull_endpoint();
