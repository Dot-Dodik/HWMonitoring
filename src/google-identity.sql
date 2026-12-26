-- Migration 34. An explicit allowlist for verified Google identities.
CREATE TABLE google_oidc_identities (
 issuer text COLLATE "C" NOT NULL CHECK(issuer='https://accounts.google.com'),
 subject text COLLATE "C" NOT NULL CHECK(subject ~ '^[!-~]{1,255}$'),
 role text NOT NULL CHECK(role IN ('viewer','operator')),
 enabled boolean NOT NULL DEFAULT true,
 PRIMARY KEY (issuer,subject)
);

-- A caller must verify the ID token and canonicalize Google's issuer first.
-- Session creation must recheck the policy revision and identity in its transaction.
CREATE FUNCTION google_oidc_role(p_issuer text,p_subject text,p_policy_revision bigint)
 RETURNS text LANGUAGE sql STABLE AS $$
 SELECT i.role
 FROM google_oidc_identities i
 JOIN authentication_policy p ON p.singleton AND p.google_oidc_enabled
 WHERE i.issuer=p_issuer AND i.subject=p_subject AND i.enabled
   AND p.revision=p_policy_revision
$$;
REVOKE ALL ON FUNCTION google_oidc_role(text,text,bigint) FROM PUBLIC;
