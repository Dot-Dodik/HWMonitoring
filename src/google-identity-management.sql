-- Migration 41. Authorize and revoke Google sessions by the allowlist entry revision.
ALTER TABLE google_oidc_identities ADD COLUMN revision bigint NOT NULL DEFAULT 1 CHECK(revision>0);
ALTER TABLE google_oidc_grants ADD COLUMN identity_revision bigint NOT NULL DEFAULT 1 CHECK(identity_revision>0);
ALTER TABLE google_oidc_sessions ADD COLUMN identity_revision bigint NOT NULL DEFAULT 1 CHECK(identity_revision>0);

CREATE OR REPLACE FUNCTION stage_google_grant(p_digest bytea,p_browser bytea,p_issuer text,p_subject text,p_revision bigint)
 RETURNS boolean LANGUAGE plpgsql AS $grant$
DECLARE entry_revision bigint;
BEGIN
 SELECT i.revision INTO entry_revision FROM authentication_policy p
 JOIN google_oidc_identities i ON (i.issuer,i.subject)=(p_issuer,p_subject)
 WHERE p.singleton AND p.google_oidc_enabled
   AND p.revision=p_revision AND i.enabled FOR SHARE OF p,i;
 IF NOT FOUND THEN RETURN false; END IF;
 INSERT INTO google_oidc_grants(digest,browser_digest,issuer,subject,policy_revision,identity_revision)
 VALUES(p_digest,p_browser,p_issuer,p_subject,p_revision,entry_revision)
 ON CONFLICT DO NOTHING;
 RETURN FOUND;
END $grant$;

CREATE OR REPLACE FUNCTION consume_google_grant(p_digest bytea,p_browser bytea,p_session bytea,
 p_generation bytea DEFAULT NULL,p_step bigint DEFAULT NULL,p_recovery bytea DEFAULT NULL)
 RETURNS boolean LANGUAGE plpgsql AS $consume$
DECLARE required boolean;
 accepted boolean;
 issuer_name text;
 principal text;
 policy bigint;
 entry_revision bigint;
BEGIN
 SELECT g.issuer,g.subject,g.policy_revision,p.totp_enabled,g.identity_revision
 INTO issuer_name,principal,policy,required,entry_revision
 FROM google_oidc_grants g
 JOIN authentication_policy p ON p.singleton AND p.revision=g.policy_revision
 JOIN google_oidc_identities i USING (issuer,subject)
 WHERE g.digest=p_digest AND g.browser_digest=p_browser AND g.expires_at>clock_timestamp()
   AND p.google_oidc_enabled AND i.enabled AND i.revision=g.identity_revision FOR UPDATE OF g FOR SHARE OF p,i;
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
 INSERT INTO google_oidc_sessions(digest,issuer,subject,policy_revision,totp_verified,identity_revision)
 VALUES(p_session,issuer_name,principal,policy,required,entry_revision);
 RETURN true;
END $consume$;

CREATE OR REPLACE FUNCTION google_session_identity(p_digest bytea)
 RETURNS TABLE(subject text,role text) LANGUAGE sql STABLE AS $session$
 SELECT i.subject,i.role FROM google_oidc_sessions s
 JOIN authentication_policy p ON p.singleton AND p.revision=s.policy_revision
 JOIN google_oidc_identities i USING (issuer,subject)
 WHERE s.digest=p_digest AND s.expires_at>now()
   AND p.google_oidc_enabled AND (NOT p.totp_enabled OR s.totp_verified) AND i.enabled AND i.revision=s.identity_revision
$session$;
REVOKE ALL ON FUNCTION consume_google_grant(bytea,bytea,bytea,bytea,bigint,bytea) FROM PUBLIC;

CREATE FUNCTION save_google_identity(p_session bytea,p_username text,p_provider text,p_actor text,
 p_policy_revision bigint,p_target text,p_expected bigint,p_role text,p_enabled boolean,
 p_generation bytea,p_step bigint,p_recovery bytea)
 RETURNS bigint LANGUAGE plpgsql AS $save$
DECLARE required boolean;
 accepted boolean;
 entry google_oidc_identities%ROWTYPE;
 result bigint;
BEGIN
 SELECT totp_enabled INTO required FROM authentication_policy
 WHERE singleton AND revision=p_policy_revision FOR UPDATE;
 IF NOT FOUND THEN RETURN NULL; END IF;
 PERFORM 1 FROM directory_sessions
 WHERE digest=p_session AND username=p_username AND policy_revision=p_policy_revision
   AND expires>clock_timestamp() FOR SHARE;
 IF NOT FOUND THEN RETURN NULL; END IF;
 IF NOT ((p_provider='local' AND p_username='local/hwadmin' AND p_actor='hwadmin')
   OR (p_provider='ldap' AND p_username=p_actor)) THEN RETURN NULL; END IF;
 SELECT * INTO entry FROM google_oidc_identities
 WHERE issuer='https://accounts.google.com' AND subject=p_target FOR UPDATE;
 IF entry.revision IS DISTINCT FROM p_expected THEN RETURN NULL; END IF;
 IF required THEN
   IF p_generation IS NULL OR (p_step IS NULL)=(p_recovery IS NULL) THEN RETURN NULL; END IF;
   IF p_step IS NOT NULL THEN
     accepted := consume_totp_step(p_provider,p_actor,p_generation,p_step,p_policy_revision);
   ELSE
     accepted := consume_totp_recovery(p_provider,p_actor,p_generation,p_recovery,p_policy_revision);
   END IF;
   IF NOT accepted THEN RETURN NULL; END IF;
   DELETE FROM totp_login_limits WHERE provider=p_provider AND subject=p_actor;
 END IF;
 IF entry.revision IS NULL THEN
   INSERT INTO google_oidc_identities(issuer,subject,role,enabled)
   VALUES('https://accounts.google.com',p_target,p_role,p_enabled) RETURNING revision INTO result;
   RETURN result;
 END IF;
 IF entry.role=p_role AND entry.enabled=p_enabled THEN RETURN entry.revision; END IF;
 UPDATE google_oidc_identities SET role=p_role,enabled=p_enabled,revision=revision+1
 WHERE issuer='https://accounts.google.com' AND subject=p_target RETURNING revision INTO result;
 RETURN result;
END $save$;
REVOKE ALL ON FUNCTION save_google_identity(bytea,text,text,text,bigint,text,bigint,text,boolean,bytea,bigint,bytea) FROM PUBLIC;
