-- Migration 49. Only explicit Admin authorization sets this route.
-- Migration 48 endpoint metadata is never promoted automatically.
ALTER TABLE monitored_hosts ADD COLUMN dynamic_pull_endpoint text
 CHECK (dynamic_pull_endpoint IS NULL OR
   (mode='pull' AND pull_endpoint IS NOT NULL AND dynamic_pull_endpoint=pull_endpoint));
CREATE OR REPLACE FUNCTION clear_non_pull_endpoint() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF NEW.mode <> 'pull' THEN
   NEW.pull_endpoint := NULL;
   NEW.dynamic_pull_endpoint := NULL;
 END IF;
 RETURN NEW;
END $$;
