-- Migration 32. Separate policy state for the candidate login providers.
CREATE TABLE authentication_policy(
 singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton),
 revision bigint NOT NULL DEFAULT 1 CHECK(revision>0),
 google_oidc_enabled boolean NOT NULL DEFAULT false,
 totp_enabled boolean NOT NULL DEFAULT false
);
INSERT INTO authentication_policy DEFAULT VALUES;
