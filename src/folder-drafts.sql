CREATE TABLE folder_drafts (
    actor text NOT NULL,
    site text NOT NULL,
    host_ids bigint[] NOT NULL,
    host_versions bigint[] NOT NULL,
    revision bigint NOT NULL DEFAULT 1,
    draft jsonb NOT NULL,
    PRIMARY KEY (actor, site, host_ids)
);
