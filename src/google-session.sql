-- Migration 35. Browser handoffs and bearer sessions store only token digests.
CREATE TABLE google_oidc_grants (
 digest bytea PRIMARY KEY CHECK(octet_length(digest)=32),
 browser_digest bytea NOT NULL CHECK(octet_length(browser_digest)=32),
 issuer text COLLATE "C" NOT NULL,
 subject text COLLATE "C" NOT NULL,
 policy_revision bigint NOT NULL CHECK(policy_revision>0),
 expires_at timestamptz NOT NULL DEFAULT clock_timestamp()+interval '1 minute',
 FOREIGN KEY (issuer,subject) REFERENCES google_oidc_identities(issuer,subject) ON DELETE CASCADE
);
CREATE INDEX google_oidc_grant_expiry ON google_oidc_grants(expires_at);

CREATE TABLE google_oidc_sessions (
 digest bytea PRIMARY KEY CHECK(octet_length(digest)=32),
 issuer text COLLATE "C" NOT NULL,
 subject text COLLATE "C" NOT NULL,
 policy_revision bigint NOT NULL CHECK(policy_revision>0),
 expires_at timestamptz NOT NULL DEFAULT clock_timestamp()+interval '30 minutes',
 FOREIGN KEY (issuer,subject) REFERENCES google_oidc_identities(issuer,subject) ON DELETE CASCADE
);
CREATE INDEX google_oidc_session_expiry ON google_oidc_sessions(expires_at);

-- Call only with an identity returned by Google ID token verification.
CREATE FUNCTION stage_google_grant(p_digest bytea,p_browser bytea,p_issuer text,p_subject text,p_revision bigint)
 RETURNS boolean LANGUAGE plpgsql AS $grant$
BEGIN
 PERFORM 1 FROM authentication_policy p
 JOIN google_oidc_identities i ON (i.issuer,i.subject)=(p_issuer,p_subject)
 WHERE p.singleton AND p.google_oidc_enabled AND NOT p.totp_enabled
   AND p.revision=p_revision AND i.enabled FOR SHARE OF p,i;
 IF NOT FOUND THEN RETURN false; END IF;
 INSERT INTO google_oidc_grants(digest,browser_digest,issuer,subject,policy_revision)
 VALUES(p_digest,p_browser,p_issuer,p_subject,p_revision)
 ON CONFLICT DO NOTHING;
 RETURN FOUND;
END $grant$;

CREATE FUNCTION consume_google_grant(p_digest bytea,p_browser bytea,p_session bytea)
 RETURNS boolean LANGUAGE plpgsql AS $consume$
DECLARE claimed google_oidc_grants%ROWTYPE;
BEGIN
 PERFORM 1 FROM google_oidc_grants g
 JOIN authentication_policy p ON p.singleton AND p.revision=g.policy_revision
 JOIN google_oidc_identities i USING (issuer,subject)
 WHERE g.digest=p_digest AND g.browser_digest=p_browser AND g.expires_at>clock_timestamp()
   AND p.google_oidc_enabled AND NOT p.totp_enabled AND i.enabled FOR SHARE OF p,i;
 IF NOT FOUND THEN RETURN false; END IF;
 DELETE FROM google_oidc_grants g
 WHERE g.digest=p_digest AND g.browser_digest=p_browser AND g.expires_at>clock_timestamp()
 RETURNING g.* INTO claimed;
 IF NOT FOUND THEN RETURN false; END IF;
 INSERT INTO google_oidc_sessions(digest,issuer,subject,policy_revision)
 VALUES(p_session,claimed.issuer,claimed.subject,claimed.policy_revision);
 RETURN true;
END $consume$;

CREATE FUNCTION google_session_identity(p_digest bytea)
 RETURNS TABLE(subject text,role text) LANGUAGE sql STABLE AS $session$
 SELECT i.subject,i.role FROM google_oidc_sessions s
 JOIN authentication_policy p ON p.singleton AND p.revision=s.policy_revision
 JOIN google_oidc_identities i USING (issuer,subject)
 WHERE s.digest=p_digest AND s.expires_at>now()
   AND p.google_oidc_enabled AND NOT p.totp_enabled AND i.enabled
$session$;
REVOKE ALL ON FUNCTION stage_google_grant(bytea,bytea,text,text,bigint) FROM PUBLIC;
REVOKE ALL ON FUNCTION consume_google_grant(bytea,bytea,bytea) FROM PUBLIC;
REVOKE ALL ON FUNCTION google_session_identity(bytea) FROM PUBLIC;
