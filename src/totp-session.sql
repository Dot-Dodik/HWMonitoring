-- Migration 38. Policy-bound local and LDAP sessions with atomic second-factor proof.
ALTER TABLE directory_sessions ADD COLUMN policy_revision bigint NOT NULL DEFAULT 1 CHECK(policy_revision>0);

CREATE TABLE totp_login_limits (
 provider text COLLATE "C" NOT NULL,
 subject text COLLATE "C" NOT NULL,
 window_start timestamptz NOT NULL,
 attempts integer NOT NULL CHECK(attempts BETWEEN 1 AND 5),
 PRIMARY KEY(provider,subject),
 FOREIGN KEY(provider,subject) REFERENCES totp_factors(provider,subject) ON DELETE CASCADE
);

CREATE FUNCTION reserve_totp_attempt(p_provider text,p_subject text,p_revision bigint)
 RETURNS boolean LANGUAGE plpgsql AS $reserve$
DECLARE started timestamptz;
BEGIN
 PERFORM 1 FROM authentication_policy
 WHERE singleton AND totp_enabled AND revision=p_revision FOR SHARE;
 IF NOT FOUND THEN RETURN false; END IF;
 started := clock_timestamp();
 INSERT INTO totp_login_limits AS l(provider,subject,window_start,attempts)
 VALUES(p_provider,p_subject,started,1)
 ON CONFLICT(provider,subject) DO UPDATE
 SET attempts=CASE WHEN l.window_start<=started-interval '5 minutes' THEN 1 ELSE l.attempts+1 END,
     window_start=CASE WHEN l.window_start<=started-interval '5 minutes' THEN started ELSE l.window_start END
 WHERE l.window_start<=started-interval '5 minutes' OR l.attempts<5;
 RETURN FOUND;
END $reserve$;

CREATE FUNCTION open_directory_session(p_digest bytea,p_username text,p_provider text,p_subject text,
 p_generation bytea,p_step bigint,p_recovery bytea,p_revision bigint)
 RETURNS boolean LANGUAGE plpgsql AS $open$
DECLARE required boolean;
 accepted boolean;
BEGIN
 IF NOT ((p_provider='local' AND p_username='local/hwadmin' AND p_subject='hwadmin')
   OR (p_provider='ldap' AND p_username=p_subject)) THEN RETURN false; END IF;
 SELECT totp_enabled INTO required FROM authentication_policy
 WHERE singleton AND revision=p_revision FOR SHARE;
 IF NOT FOUND THEN RETURN false; END IF;
 IF required THEN
   IF p_generation IS NULL OR (p_step IS NULL)=(p_recovery IS NULL) THEN RETURN false; END IF;
   IF p_step IS NOT NULL THEN
     accepted := consume_totp_step(p_provider,p_subject,p_generation,p_step,p_revision);
   ELSE
     accepted := consume_totp_recovery(p_provider,p_subject,p_generation,p_recovery,p_revision);
   END IF;
   IF NOT accepted THEN RETURN false; END IF;
   DELETE FROM totp_login_limits WHERE provider=p_provider AND subject=p_subject;
 END IF;
 INSERT INTO directory_sessions(digest,username,policy_revision) VALUES(p_digest,p_username,p_revision);
 RETURN true;
END $open$;
REVOKE ALL ON FUNCTION reserve_totp_attempt(text,text,bigint) FROM PUBLIC;
REVOKE ALL ON FUNCTION open_directory_session(bytea,text,text,text,bytea,bigint,bytea,bigint) FROM PUBLIC;
