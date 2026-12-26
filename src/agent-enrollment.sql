-- Migration 28. Internal registry, not reachable through an HTTP endpoint.
-- The caller must authenticate the enrollment operator and verify the CSR,
-- site CA and issued certificate before calling consume_agent_enrollment().
CREATE TABLE agent_enrollments(
 host_id bigint PRIMARY KEY REFERENCES monitored_hosts(id) ON DELETE CASCADE,
 site text NOT NULL, host text NOT NULL, host_revision bigint NOT NULL,
 ca_pin bytea NOT NULL CHECK(octet_length(ca_pin)=32),
 token_digest bytea NOT NULL UNIQUE CHECK(octet_length(token_digest)=32),
 created_at timestamptz NOT NULL,
 expires_at timestamptz NOT NULL,
 CHECK(expires_at>created_at AND expires_at<=created_at+interval '15 minutes'));

CREATE TABLE agent_registrations(
 host_id bigint PRIMARY KEY REFERENCES monitored_hosts(id) ON DELETE CASCADE,
 site text NOT NULL, host text NOT NULL, host_revision bigint NOT NULL,
 agent_uuid uuid NOT NULL UNIQUE CHECK(agent_uuid::text ~
  '^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$'),
 ca_pin bytea NOT NULL CHECK(octet_length(ca_pin)=32),
 certificate_der bytea NOT NULL CHECK(octet_length(certificate_der) BETWEEN 1 AND 8192),
 leaf_pin bytea GENERATED ALWAYS AS (sha256(certificate_der)) STORED UNIQUE,
 registered_at timestamptz NOT NULL DEFAULT clock_timestamp());

-- Two CSPRNG UUIDs supply 244 random bits. Only the digest is persisted.
-- Return the token once; a replacement invalidates the previous token.
CREATE FUNCTION stage_agent_enrollment(p_site text,p_host text,p_revision bigint,
 p_ca_pin bytea,p_ttl integer) RETURNS text LANGUAGE plpgsql AS $$
DECLARE
 target_id bigint;
 material text;
 issued timestamptz;
BEGIN
 IF p_ttl IS NULL OR p_ttl NOT BETWEEN 1 AND 900 OR
    p_ca_pin IS NULL OR octet_length(p_ca_pin)<>32 THEN RETURN NULL; END IF;
 SELECT id INTO target_id FROM monitored_hosts
 WHERE site=p_site AND host=p_host AND revision=p_revision
 AND status='enabled' AND mode IN ('pull','hybrid') FOR UPDATE;
 IF NOT FOUND OR EXISTS(SELECT 1 FROM agent_registrations WHERE host_id=target_id)
 THEN RETURN NULL; END IF;
 material := 'e.' || replace(gen_random_uuid()::text || gen_random_uuid()::text,'-','');
 issued := clock_timestamp();
 INSERT INTO agent_enrollments(host_id,site,host,host_revision,ca_pin,token_digest,created_at,expires_at)
 VALUES(target_id,p_site,p_host,p_revision,p_ca_pin,sha256(convert_to(material,'UTF8')),
        issued,issued+make_interval(secs=>p_ttl))
 ON CONFLICT(host_id) DO UPDATE SET site=excluded.site,host=excluded.host,
 host_revision=excluded.host_revision,ca_pin=excluded.ca_pin,token_digest=excluded.token_digest,
 created_at=excluded.created_at,expires_at=excluded.expires_at;
 RETURN material;
END $$;

-- All calls for one host take the host lock first. The UUID uniqueness
-- constraint also serializes a cross-host UUID race. A failed insert never
-- spends the token; a committed insert and token deletion are inseparable.
CREATE FUNCTION consume_agent_enrollment(p_site text,p_host text,p_digest bytea,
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
REVOKE ALL ON FUNCTION stage_agent_enrollment(text,text,bigint,bytea,integer) FROM PUBLIC;
REVOKE ALL ON FUNCTION consume_agent_enrollment(text,text,bytea,uuid,bytea,bytea) FROM PUBLIC;
