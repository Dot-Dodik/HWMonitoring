-- Active tree is a read-only projection of current host bindings, not draft paths.
-- Aggregate per activation before expanding its (at most eight) folder layers.
WITH active AS (
    SELECT a.id, a.draft->'folders' AS folders, count(*) AS hosts
    FROM monitored_hosts h JOIN folder_activations a
        ON a.id=h.folder_activation_id AND a.site=h.site
    WHERE h.site=$1
    GROUP BY a.id
), layers AS (
    SELECT hosts, jsonb_array_length(folders) AS depth_count, f.n, f.layer,
        '/' || string_agg(f.layer->>'name', '/') OVER (
            PARTITION BY active.id ORDER BY f.n
            ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS path
    FROM active CROSS JOIN LATERAL
        jsonb_array_elements(folders) WITH ORDINALITY AS f(layer,n)
), page AS (
    SELECT path, sum(hosts)::bigint AS hosts,
        coalesce(sum(hosts) FILTER (WHERE n=depth_count),0)::bigint AS direct,
        count(DISTINCT layer)>1 AS conflicting
    FROM layers
    WHERE path COLLATE "C" > $2
    GROUP BY path
    ORDER BY path COLLATE "C"
    LIMIT 101
)
SELECT jsonb_build_object(
    'rows', coalesce((SELECT jsonb_agg(to_jsonb(page) ORDER BY path COLLATE "C") FROM page),'[]'::jsonb),
    'unassigned', (SELECT count(*) FROM monitored_hosts WHERE site=$1 AND folder_activation_id IS NULL)
)
