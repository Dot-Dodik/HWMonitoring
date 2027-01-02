-- Migration 39. Google bearer sessions can be issued with atomic TOTP proof.
ALTER TABLE google_oidc_sessions ADD COLUMN totp_verified boolean NOT NULL DEFAULT false;

CREATE OR REPLACE FUNCTION stage_google_grant(p_digest bytea,p_browser bytea,p_issuer text,p_subject text,p_revision bigint)
 RETURNS boolean LANGUAGE plpgsql AS $grant$
BEGIN
 PERFORM 1 FROM authentication_policy p
 JOIN google_oidc_identities i ON (i.issuer,i.subject)=(p_issuer,p_subject)
 WHERE p.singleton AND p.google_oidc_enabled
   AND p.revision=p_revision AND i.enabled FOR SHARE OF p,i;
 IF NOT FOUND THEN RETURN false; END IF;
 INSERT INTO google_oidc_grants(digest,browser_digest,issuer,subject,policy_revision)
 VALUES(p_digest,p_browser,p_issuer,p_subject,p_revision)
 ON CONFLICT DO NOTHING;
 RETURN FOUND;
END $grant$;

DROP FUNCTION consume_google_grant(bytea,bytea,bytea);
CREATE FUNCTION consume_google_grant(p_digest bytea,p_browser bytea,p_session bytea,
 p_generation bytea DEFAULT NULL,p_step bigint DEFAULT NULL,p_recovery bytea DEFAULT NULL)
 RETURNS boolean LANGUAGE plpgsql AS $consume$
DECLARE required boolean;
 accepted boolean;
 issuer_name text;
 principal text;
 policy bigint;
BEGIN
 SELECT g.issuer,g.subject,g.policy_revision,p.totp_enabled INTO issuer_name,principal,policy,required
 FROM google_oidc_grants g
 JOIN authentication_policy p ON p.singleton AND p.revision=g.policy_revision
 JOIN google_oidc_identities i USING (issuer,subject)
 WHERE g.digest=p_digest AND g.browser_digest=p_browser AND g.expires_at>clock_timestamp()
   AND p.google_oidc_enabled AND i.enabled FOR UPDATE OF g FOR SHARE OF p,i;
 IF NOT FOUND THEN RETURN false; END IF;
 IF required THEN
   IF p_generation IS NULL OR (p_step IS NULL)=(p_recovery IS NULL) THEN RETURN false; END IF;
   IF p_step IS NOT NULL THEN
     accepted := consume_totp_step('google',principal,p_generation,p_step,policy);
   ELSE
     accepted := consume_totp_recovery('google',principal,p_generation,p_recovery,policy);
   END IF;
   IF NOT accepted THEN RETURN false; END IF;
   DELETE FROM totp_login_limits WHERE provider='google' AND subject=principal;
 END IF;
 DELETE FROM google_oidc_grants WHERE digest=p_digest;
 INSERT INTO google_oidc_sessions(digest,issuer,subject,policy_revision,totp_verified)
 VALUES(p_session,issuer_name,principal,policy,required);
 RETURN true;
END $consume$;

CREATE OR REPLACE FUNCTION google_session_identity(p_digest bytea)
 RETURNS TABLE(subject text,role text) LANGUAGE sql STABLE AS $session$
 SELECT i.subject,i.role FROM google_oidc_sessions s
 JOIN authentication_policy p ON p.singleton AND p.revision=s.policy_revision
 JOIN google_oidc_identities i USING (issuer,subject)
 WHERE s.digest=p_digest AND s.expires_at>now()
   AND p.google_oidc_enabled AND (NOT p.totp_enabled OR s.totp_verified) AND i.enabled
$session$;
REVOKE ALL ON FUNCTION consume_google_grant(bytea,bytea,bytea,bytea,bigint,bytea) FROM PUBLIC;
