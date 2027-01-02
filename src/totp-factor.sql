-- Migration 36. Active TOTP factors and one-time recovery codes.
CREATE TABLE totp_factors (
 provider text COLLATE "C" NOT NULL CHECK(provider IN ('local','ldap','google')),
 subject text COLLATE "C" NOT NULL CHECK(subject ~ '^[!-~]{1,255}$'),
 generation bytea NOT NULL UNIQUE CHECK(octet_length(generation)=32),
 sealed bytea NOT NULL CHECK(octet_length(sealed)=48),
 last_step bigint CHECK(last_step>=0),
 CHECK(provider<>'local' OR subject='hwadmin'),
 PRIMARY KEY(provider,subject)
);

CREATE TABLE totp_recovery_codes (
 generation bytea NOT NULL REFERENCES totp_factors(generation) ON DELETE CASCADE,
 digest bytea NOT NULL CHECK(octet_length(digest)=32),
 PRIMARY KEY(generation,digest)
);

-- The application verifies the factor against the decrypted secret first.
CREATE FUNCTION consume_totp_step(p_provider text,p_subject text,p_generation bytea,p_step bigint,p_revision bigint)
 RETURNS boolean LANGUAGE plpgsql AS $step$
DECLARE current_step bigint;
BEGIN
 PERFORM 1 FROM authentication_policy
 WHERE singleton AND totp_enabled AND revision=p_revision FOR SHARE;
 IF NOT FOUND THEN RETURN false; END IF;
 current_step := floor(extract(epoch FROM clock_timestamp())/30)::bigint;
 UPDATE totp_factors f SET last_step=p_step
 WHERE f.provider=p_provider AND f.subject=p_subject AND f.generation=p_generation
   AND p_step BETWEEN greatest(current_step-1,0) AND current_step
   AND (f.last_step IS NULL OR f.last_step<p_step);
 RETURN FOUND;
END $step$;

CREATE FUNCTION consume_totp_recovery(p_provider text,p_subject text,p_generation bytea,p_digest bytea,p_revision bigint)
 RETURNS boolean LANGUAGE plpgsql AS $recovery$
BEGIN
 PERFORM 1 FROM authentication_policy
 WHERE singleton AND totp_enabled AND revision=p_revision FOR SHARE;
 IF NOT FOUND THEN RETURN false; END IF;
 DELETE FROM totp_recovery_codes c USING totp_factors f
 WHERE c.generation=f.generation AND c.digest=p_digest AND f.generation=p_generation
   AND f.provider=p_provider AND f.subject=p_subject;
 RETURN FOUND;
END $recovery$;
REVOKE ALL ON FUNCTION consume_totp_step(text,text,bytea,bigint,bigint) FROM PUBLIC;
REVOKE ALL ON FUNCTION consume_totp_recovery(text,text,bytea,bytea,bigint) FROM PUBLIC;
