-- Lock in stable order so host edits cannot invalidate a save midway.
WITH locked AS MATERIALIZED (
    SELECT id, revision, folder_activation_id FROM monitored_hosts
    WHERE site = $2 AND id = ANY($3::bigint[])
    ORDER BY id FOR SHARE
), valid AS (
    SELECT array_agg(revision ORDER BY id) = $4::bigint[] AS ok FROM locked
), created AS (
    INSERT INTO folder_drafts(actor, site, host_ids, host_versions, draft)
    SELECT $1, $2, $3, $4, $5::jsonb FROM valid
    WHERE ok AND $6::bigint = 0
    ON CONFLICT DO NOTHING RETURNING revision, draft
), edited AS (
    UPDATE folder_drafts SET revision = revision + 1, draft = $5, host_versions = $4
    WHERE actor = $1 AND site = $2 AND host_ids = $3
      AND revision = $6 AND (SELECT ok FROM valid)
    RETURNING revision, draft
), result AS (
    SELECT * FROM created UNION ALL SELECT * FROM edited
    UNION ALL
    SELECT coalesce(d.revision, 0), d.draft FROM valid
    LEFT JOIN folder_drafts d ON d.actor = $1 AND d.site = $2 AND d.host_ids = $3
    WHERE ok AND $6 IS NULL
)
SELECT jsonb_build_object('revision', revision, 'draft', draft) ||
    CASE WHEN $6 IS NULL THEN jsonb_build_object('history', (
        SELECT coalesce(jsonb_agg(to_jsonb(entry) ORDER BY entry.id DESC), '[]'::jsonb)
        FROM (
            SELECT a.id, a.activated_at, a.draft, a.resolved,
                   (SELECT bool_and(folder_activation_id IS NOT DISTINCT FROM a.id)
                    FROM locked) AS active
            FROM folder_activations a
            WHERE a.actor = $1 AND a.site = $2 AND a.host_ids = $3
            ORDER BY a.id DESC LIMIT 10
        ) entry
    )) ELSE '{}'::jsonb END
FROM result
