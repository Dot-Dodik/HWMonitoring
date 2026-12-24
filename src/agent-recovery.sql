-- Migration 31. Recovery archives the revoked identity and stages a new token.
CREATE TABLE agent_revocation_archive(
 agent_uuid uuid PRIMARY KEY,
 site text NOT NULL,
 host text NOT NULL,
 ca_pin bytea NOT NULL CHECK(octet_length(ca_pin)=32),
 leaf_pin bytea NOT NULL UNIQUE CHECK(octet_length(leaf_pin)=32),
 revoked_at timestamptz NOT NULL,
 revoked_by text NOT NULL,
 recovered_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 recovered_by text NOT NULL CHECK(length(recovered_by) BETWEEN 1 AND 160)
);

CREATE FUNCTION recover_agent_enrollment(p_id bigint,p_site text,p_revision bigint,
 p_ca bytea,p_leaf bytea,p_ttl integer,p_actor text) RETURNS text LANGUAGE plpgsql AS $$
DECLARE
 target_host text;
 prior agent_registrations%ROWTYPE;
 token text;
BEGIN
 IF p_ttl IS NULL OR p_ttl NOT BETWEEN 1 AND 900
    OR p_actor IS NULL OR length(p_actor) NOT BETWEEN 1 AND 160
    OR p_ca IS NULL OR octet_length(p_ca)<>32
    OR p_leaf IS NULL OR octet_length(p_leaf)<>32 THEN RETURN NULL; END IF;
 SELECT host INTO target_host FROM monitored_hosts
 WHERE id=p_id AND site=p_site AND revision=p_revision
   AND status='enabled' AND mode IN ('pull','hybrid') FOR UPDATE;
 IF NOT FOUND THEN RETURN NULL; END IF;
 SELECT * INTO prior FROM agent_registrations
 WHERE host_id=p_id AND site=p_site AND host=target_host AND ca_pin=p_ca
   AND leaf_pin=p_leaf AND revoked_at IS NOT NULL;
 IF NOT FOUND THEN RETURN NULL; END IF;

 PERFORM pg_advisory_xact_lock(hashtextextended(prior.agent_uuid::text,713921));
 INSERT INTO agent_revocation_archive(agent_uuid,site,host,ca_pin,leaf_pin,
   revoked_at,revoked_by,recovered_by)
 VALUES(prior.agent_uuid,prior.site,prior.host,prior.ca_pin,prior.leaf_pin,
   prior.revoked_at,prior.revoked_by,p_actor);
 DELETE FROM agent_registrations WHERE host_id=p_id;
 token := stage_agent_enrollment(p_site,target_host,p_revision,p_ca,p_ttl);
 IF token IS NULL THEN RAISE EXCEPTION 'agent recovery could not stage new enrollment'; END IF;
 RETURN token;
END $$;

CREATE OR REPLACE FUNCTION consume_agent_enrollment(p_site text,p_host text,p_digest bytea,
 p_uuid uuid,p_ca_pin bytea,p_certificate bytea) RETURNS boolean LANGUAGE plpgsql AS $$
DECLARE
 target_id bigint;
 target_revision bigint;
BEGIN
 IF p_digest IS NULL OR octet_length(p_digest)<>32 OR
    p_ca_pin IS NULL OR octet_length(p_ca_pin)<>32 OR
    p_uuid IS NULL OR p_uuid::text !~
    '^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$' OR
    p_certificate IS NULL OR octet_length(p_certificate) NOT BETWEEN 1 AND 8192
 THEN RETURN false; END IF;
 SELECT id,revision INTO target_id,target_revision FROM monitored_hosts
 WHERE site=p_site AND host=p_host AND status='enabled' AND mode IN ('pull','hybrid') FOR UPDATE;
 IF NOT FOUND THEN RETURN false; END IF;
 PERFORM 1 FROM agent_enrollments
 WHERE host_id=target_id AND site=p_site AND host=p_host AND host_revision=target_revision
 AND token_digest=p_digest AND ca_pin=p_ca_pin AND expires_at>clock_timestamp() FOR UPDATE;
 IF NOT FOUND THEN RETURN false; END IF;
 -- Serialize UUID reuse with recovery after the host and token locks.
 PERFORM pg_advisory_xact_lock(hashtextextended(p_uuid::text,713921));
 IF EXISTS (
   SELECT 1 FROM agent_revocation_archive
   WHERE agent_uuid=p_uuid OR leaf_pin=sha256(p_certificate)
 ) THEN RETURN false; END IF;
 INSERT INTO agent_registrations(host_id,site,host,host_revision,agent_uuid,ca_pin,certificate_der)
 VALUES(target_id,p_site,p_host,target_revision,p_uuid,p_ca_pin,p_certificate)
 ON CONFLICT DO NOTHING;
 IF NOT FOUND THEN RETURN false; END IF;
 -- A cross-host unique-index wait may have outlasted the TTL. Roll back
 -- the new identity if the token has expired by the time it is spent.
 DELETE FROM agent_enrollments WHERE host_id=target_id AND expires_at>clock_timestamp();
 IF NOT FOUND THEN
   DELETE FROM agent_registrations WHERE host_id=target_id AND agent_uuid=p_uuid;
   RETURN false;
 END IF;
 RETURN true;
END $$;
REVOKE ALL ON FUNCTION recover_agent_enrollment(bigint,text,bigint,bytea,bytea,integer,text) FROM PUBLIC;
REVOKE ALL ON FUNCTION consume_agent_enrollment(text,text,bytea,uuid,bytea,bytea) FROM PUBLIC;
