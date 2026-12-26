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
SELECT jsonb_build_object('activation',folder_activation_id,'changed',count(*))
FROM applied GROUP BY folder_activation_id
