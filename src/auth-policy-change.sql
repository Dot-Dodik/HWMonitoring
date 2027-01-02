-- Migration 40. Apply a reauthenticated policy change against the current revision.
-- Only the application calls this function after verifying the current password.
CREATE FUNCTION change_authentication_policy(p_session bytea,p_username text,p_provider text,p_subject text,
 p_revision bigint,p_google boolean,p_totp boolean,p_generation bytea,p_step bigint,p_recovery bytea)
 RETURNS bigint LANGUAGE plpgsql AS $policy$
DECLARE current_policy authentication_policy%ROWTYPE;
 accepted boolean;
BEGIN
 SELECT * INTO current_policy FROM authentication_policy
 WHERE singleton AND revision=p_revision FOR UPDATE;
 IF NOT FOUND THEN RETURN NULL; END IF;
 PERFORM 1 FROM directory_sessions
 WHERE digest=p_session AND username=p_username AND policy_revision=p_revision
   AND expires>clock_timestamp() FOR SHARE;
 IF NOT FOUND THEN RETURN NULL; END IF;
 IF NOT ((p_provider='local' AND p_username='local/hwadmin' AND p_subject='hwadmin')
   OR (p_provider='ldap' AND p_username=p_subject)) THEN RETURN NULL; END IF;
 IF p_totp AND NOT EXISTS (
   SELECT 1 FROM totp_factors WHERE provider='local' AND subject='hwadmin'
 ) THEN RETURN NULL; END IF;
 IF current_policy.totp_enabled THEN
   IF p_generation IS NULL OR (p_step IS NULL)=(p_recovery IS NULL) THEN RETURN NULL; END IF;
   IF p_step IS NOT NULL THEN
     accepted := consume_totp_step(p_provider,p_subject,p_generation,p_step,p_revision);
   ELSE
     accepted := consume_totp_recovery(p_provider,p_subject,p_generation,p_recovery,p_revision);
   END IF;
   IF NOT accepted THEN RETURN NULL; END IF;
   DELETE FROM totp_login_limits WHERE provider=p_provider AND subject=p_subject;
 END IF;
 IF current_policy.google_oidc_enabled=p_google AND current_policy.totp_enabled=p_totp
 THEN RETURN p_revision; END IF;
 UPDATE authentication_policy
 SET google_oidc_enabled=p_google,totp_enabled=p_totp,revision=revision+1
 WHERE singleton RETURNING revision INTO p_revision;
 RETURN p_revision;
END $policy$;
REVOKE ALL ON FUNCTION change_authentication_policy(bytea,text,text,text,bigint,boolean,boolean,bytea,bigint,bytea) FROM PUBLIC;
