-- Migration 30. Retain revoked identity rows for lab recovery decisions.
ALTER TABLE agent_registrations
 ADD COLUMN revoked_at timestamptz,
 ADD COLUMN revoked_by text,
 ADD CONSTRAINT agent_revocation_pair CHECK(
   (revoked_at IS NULL AND revoked_by IS NULL) OR
   (revoked_at IS NOT NULL AND revoked_by IS NOT NULL AND length(revoked_by) BETWEEN 1 AND 160)
 );

CREATE OR REPLACE FUNCTION rotate_agent_leaf(p_site text,p_uuid uuid,p_ca_pin bytea,
 p_previous bytea,p_certificate bytea) RETURNS boolean LANGUAGE plpgsql AS $$
DECLARE
 target_id bigint;
 target_revision bigint;
 replacement_pin bytea;
BEGIN
 IF p_uuid IS NULL OR p_ca_pin IS NULL OR octet_length(p_ca_pin)<>32 OR
    p_previous IS NULL OR octet_length(p_previous)<>32 OR
    p_certificate IS NULL OR octet_length(p_certificate) NOT BETWEEN 1 AND 8192
 THEN RETURN false; END IF;
 replacement_pin := sha256(p_certificate);
 IF replacement_pin=p_previous OR EXISTS (
   SELECT 1 FROM agent_retired_leaves WHERE previous_pin=replacement_pin
 ) THEN RETURN false; END IF;

 -- Same lock order as enrollment. UPDATE rechecks the old pin after waiting.
 SELECT h.id,h.revision INTO target_id,target_revision
 FROM monitored_hosts h JOIN agent_registrations r ON r.host_id=h.id
 WHERE h.site=p_site AND h.status='enabled' AND h.mode IN ('pull','hybrid')
   AND (r.site,r.host,r.host_revision)=(h.site,h.host,h.revision)
   AND r.agent_uuid=p_uuid AND r.ca_pin=p_ca_pin AND r.leaf_pin=p_previous
   AND r.revoked_at IS NULL
 FOR UPDATE OF h;
 IF NOT FOUND THEN RETURN false; END IF;
 IF EXISTS (
   SELECT 1 FROM agent_retired_leaves WHERE previous_pin=replacement_pin
 ) THEN RETURN false; END IF;

 UPDATE agent_registrations SET certificate_der=p_certificate
 WHERE host_id=target_id AND host_revision=target_revision
   AND site=p_site AND agent_uuid=p_uuid AND ca_pin=p_ca_pin AND leaf_pin=p_previous
   AND revoked_at IS NULL;
 IF NOT FOUND THEN RETURN false; END IF;
 INSERT INTO agent_retired_leaves(previous_pin,site,agent_uuid,ca_pin,next_pin)
 VALUES(p_previous,p_site,p_uuid,p_ca_pin,replacement_pin);
 RETURN true;
END $$;
REVOKE ALL ON FUNCTION rotate_agent_leaf(text,uuid,bytea,bytea,bytea) FROM PUBLIC;
