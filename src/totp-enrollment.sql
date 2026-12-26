-- Migration 37. Enrollment is provisional until the same session proves possession.
CREATE TABLE totp_enrollment_requests (
 provider text COLLATE "C" NOT NULL CHECK(provider IN ('local','ldap','google')),
 subject text COLLATE "C" NOT NULL CHECK(subject ~ '^[!-~]{1,255}$'),
 generation bytea NOT NULL CHECK(octet_length(generation)=32),
 session_digest bytea NOT NULL CHECK(octet_length(session_digest)=32),
 sealed bytea NOT NULL CHECK(octet_length(sealed)=48),
 policy_revision bigint NOT NULL CHECK(policy_revision>0),
 expires_at timestamptz NOT NULL,
 CHECK(provider<>'local' OR subject='hwadmin'),
 PRIMARY KEY(provider,subject)
);
CREATE INDEX totp_enrollment_expiry ON totp_enrollment_requests(expires_at);

CREATE FUNCTION stage_totp_enrollment(p_provider text,p_subject text,p_generation bytea,p_session bytea,p_sealed bytea)
 RETURNS boolean LANGUAGE plpgsql AS $stage$
DECLARE current_revision bigint;
BEGIN
 SELECT revision INTO current_revision FROM authentication_policy
 WHERE singleton AND NOT totp_enabled FOR SHARE;
 IF NOT FOUND THEN RETURN false; END IF;
 IF EXISTS (SELECT 1 FROM totp_factors WHERE provider=p_provider AND subject=p_subject)
 THEN RETURN false; END IF;
 INSERT INTO totp_enrollment_requests VALUES
   (p_provider,p_subject,p_generation,p_session,p_sealed,current_revision,clock_timestamp()+interval '10 minutes')
 ON CONFLICT (provider,subject) DO UPDATE SET generation=excluded.generation,
   session_digest=excluded.session_digest,sealed=excluded.sealed,
   policy_revision=excluded.policy_revision,expires_at=excluded.expires_at;
 RETURN FOUND;
END $stage$;

CREATE FUNCTION confirm_totp_enrollment(p_provider text,p_subject text,p_generation bytea,p_session bytea,p_step bigint,p_codes bytea[])
 RETURNS boolean LANGUAGE plpgsql AS $confirm$
DECLARE current_revision bigint;
 current_step bigint;
 material bytea;
BEGIN
 IF p_codes IS NULL OR cardinality(p_codes)<>8 THEN RETURN false; END IF;
 SELECT revision INTO current_revision FROM authentication_policy
 WHERE singleton AND NOT totp_enabled FOR SHARE;
 IF NOT FOUND THEN RETURN false; END IF;
 current_step := floor(extract(epoch FROM clock_timestamp())/30)::bigint;
 IF p_step IS NULL OR p_step NOT BETWEEN greatest(current_step-1,0) AND current_step
 THEN RETURN false; END IF;
 DELETE FROM totp_enrollment_requests r
 WHERE r.provider=p_provider AND r.subject=p_subject AND r.generation=p_generation
   AND r.session_digest=p_session AND r.policy_revision=current_revision
   AND r.expires_at>clock_timestamp()
 RETURNING r.sealed INTO material;
 IF NOT FOUND THEN RETURN false; END IF;
 INSERT INTO totp_factors VALUES(p_provider,p_subject,p_generation,material,p_step)
 ON CONFLICT DO NOTHING;
 IF NOT FOUND THEN RETURN false; END IF;
 INSERT INTO totp_recovery_codes(generation,digest) SELECT p_generation,unnest(p_codes);
 RETURN true;
END $confirm$;
REVOKE ALL ON FUNCTION stage_totp_enrollment(text,text,bytea,bytea,bytea) FROM PUBLIC;
REVOKE ALL ON FUNCTION confirm_totp_enrollment(text,text,bytea,bytea,bigint,bytea[]) FROM PUBLIC;
