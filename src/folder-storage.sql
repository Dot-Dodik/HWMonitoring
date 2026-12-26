-- Lock in stable order so host edits cannot invalidate a save midway.
WITH locked AS MATERIALIZED (
    SELECT id, revision FROM monitored_hosts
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
SELECT jsonb_build_object('revision', revision, 'draft', draft) FROM result
