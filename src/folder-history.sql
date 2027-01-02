CREATE TABLE folder_activations (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    actor text NOT NULL,
    site text NOT NULL,
    host_ids bigint[] NOT NULL,
    host_versions bigint[] NOT NULL,
    draft_revision bigint NOT NULL,
    draft jsonb NOT NULL,
    resolved jsonb NOT NULL,
    activated_at timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE monitored_hosts ADD COLUMN folder_activation_id bigint REFERENCES folder_activations(id);
