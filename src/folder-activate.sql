-- Serialize activations for a site before reading the active tree. This
-- volatile function reads a fresh snapshot after obtaining the lock.
CREATE FUNCTION apply_folder_draft(text,text,bigint[],bigint[],jsonb,bigint)
RETURNS jsonb LANGUAGE plpgsql VOLATILE AS $$
DECLARE
    has_conflict boolean;
    result jsonb;
BEGIN
    PERFORM pg_advisory_xact_lock(78462047, hashtext($2));

    WITH current_activations AS (
        SELECT DISTINCT a.id, a.draft->'folders' AS folders
        FROM monitored_hosts h JOIN folder_activations a
            ON a.id = h.folder_activation_id AND a.site = h.site
        WHERE h.site = $2 AND NOT (h.id = ANY($3))
    ), current_layers AS (
        SELECT layer, array_agg(layer->>'name') OVER (PARTITION BY id ORDER BY n) AS path
        FROM current_activations CROSS JOIN LATERAL
            jsonb_array_elements(folders) WITH ORDINALITY AS f(layer,n)
    ), proposed_layers AS (
        SELECT layer, array_agg(layer->>'name') OVER (ORDER BY n) AS path
        FROM jsonb_array_elements($5->'draft'->'folders') WITH ORDINALITY AS f(layer,n)
    )
    SELECT EXISTS (
        SELECT FROM proposed_layers proposed JOIN current_layers active USING (path)
        WHERE proposed.layer <> active.layer
    ) INTO has_conflict;
    IF has_conflict THEN
        RETURN NULL;
    END IF;

    -- Lock all selected hosts before the draft, in the same order as a draft save.
    WITH locked AS MATERIALIZED (
        SELECT id, revision FROM monitored_hosts
        WHERE site = $2 AND id = ANY($3::bigint[]) ORDER BY id FOR UPDATE
    ), valid AS (
        SELECT array_agg(revision ORDER BY id) = $4::bigint[] AS ok FROM locked
    ), approved AS MATERIALIZED (
        SELECT d.* FROM folder_drafts d CROSS JOIN valid
        WHERE valid.ok AND actor = $1 AND site = $2 AND host_ids = $3
          AND host_versions = $4 AND revision = $6::bigint
          AND (draft - 'targets') = (($5::jsonb->'draft') - 'targets')
        FOR UPDATE OF d
    ), recorded AS (
        INSERT INTO folder_activations(actor,site,host_ids,host_versions,draft_revision,draft,resolved)
        SELECT actor,site,host_ids,host_versions,revision,draft,$5->'resolved' FROM approved
        RETURNING id,host_ids
    ), applied AS (
        UPDATE monitored_hosts h SET folder_activation_id = r.id,
            folder_thresholds = NULLIF($5->'resolved'->'thresholds', '{}'::jsonb),
            revision = h.revision + 1
        FROM recorded r WHERE h.id = ANY(r.host_ids) AND h.site = $2
        RETURNING h.id, h.folder_activation_id, h.site, h.host, h.revision
    ), carried AS (
        -- Only advance an existing, current identity across this metadata-only edit.
        UPDATE agent_registrations r SET host_revision = a.revision
        FROM applied a WHERE r.host_id = a.id AND r.site = a.site AND r.host = a.host
          AND r.host_revision = a.revision - 1 AND r.revoked_at IS NULL
    )
    SELECT jsonb_build_object('activation',folder_activation_id,'changed',count(*)) INTO result
    FROM applied GROUP BY folder_activation_id;
    RETURN result;
END;
$$;
REVOKE ALL ON FUNCTION apply_folder_draft(text,text,bigint[],bigint[],jsonb,bigint) FROM PUBLIC;
