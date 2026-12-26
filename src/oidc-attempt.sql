-- Migration 33. Opaque, short-lived OIDC attempts. Tokens and secrets stay encrypted.
CREATE TABLE oidc_login_attempts (
 state_digest bytea PRIMARY KEY CHECK(octet_length(state_digest)=32),
 browser_digest bytea NOT NULL CHECK(octet_length(browser_digest)=32),
 sealed bytea NOT NULL CHECK(octet_length(sealed)=114),
 policy_revision bigint NOT NULL CHECK(policy_revision>0),
 created_at timestamptz NOT NULL,
 expires_at timestamptz NOT NULL,
 CHECK(expires_at>created_at AND expires_at<=created_at+interval '5 minutes')
);
CREATE INDEX oidc_login_attempts_expiry ON oidc_login_attempts(expires_at);

CREATE FUNCTION stage_oidc_attempt(p_state bytea,p_browser bytea,p_sealed bytea,p_ttl integer)
 RETURNS boolean LANGUAGE plpgsql AS $$
DECLARE
 current_revision bigint;
 issued timestamptz;
BEGIN
 IF p_state IS NULL OR octet_length(p_state)<>32 OR p_browser IS NULL
    OR octet_length(p_browser)<>32 OR p_sealed IS NULL OR octet_length(p_sealed)<>114
    OR p_ttl IS NULL OR p_ttl NOT BETWEEN 1 AND 300 THEN RETURN false; END IF;
 SELECT revision INTO current_revision FROM authentication_policy
 WHERE singleton AND google_oidc_enabled FOR SHARE;
 IF NOT FOUND THEN RETURN false; END IF;
 issued := clock_timestamp();
 INSERT INTO oidc_login_attempts VALUES (
   p_state,p_browser,p_sealed,current_revision,issued,issued+make_interval(secs=>p_ttl)
 ) ON CONFLICT DO NOTHING;
 RETURN FOUND;
END $$;

CREATE FUNCTION consume_oidc_attempt(p_state bytea,p_browser bytea)
 RETURNS TABLE (sealed bytea,policy_revision bigint) LANGUAGE plpgsql AS $$
DECLARE current_revision bigint;
BEGIN
 SELECT revision INTO current_revision FROM authentication_policy
 WHERE singleton AND google_oidc_enabled FOR SHARE;
 IF NOT FOUND THEN RETURN; END IF;
 RETURN QUERY DELETE FROM oidc_login_attempts x
 WHERE x.state_digest=p_state AND x.browser_digest=p_browser
   AND x.expires_at>clock_timestamp() AND x.policy_revision=current_revision
 RETURNING x.sealed,x.policy_revision;
END $$;
REVOKE ALL ON FUNCTION stage_oidc_attempt(bytea,bytea,bytea,integer) FROM PUBLIC;
REVOKE ALL ON FUNCTION consume_oidc_attempt(bytea,bytea) FROM PUBLIC;
