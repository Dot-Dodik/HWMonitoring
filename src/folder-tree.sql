-- Draft paths are derived from ordered layers. No active host is modified.
CREATE VIEW folder_branches AS
SELECT actor, site, host_ids, host_versions, revision, draft,
       ARRAY(SELECT layer->>'name' FROM jsonb_array_elements(draft->'folders')
             WITH ORDINALITY AS f(layer, n) ORDER BY n) AS path
FROM folder_drafts;

CREATE FUNCTION edit_folder_tree(owner_id text, selected_site text, src text[],
                                 dest text[], expected jsonb)
RETURNS jsonb LANGUAGE plpgsql AS $$
DECLARE
    snapshot jsonb;
    parents jsonb := '[]';
    variants integer;
    changed integer;
BEGIN
    IF expected IS NOT NULL THEN
        -- Serialize the short commit with inserts as well as edits. Preview is lock-free.
        LOCK TABLE folder_drafts IN SHARE ROW EXCLUSIVE MODE;
    END IF;
    SELECT coalesce(jsonb_agg(jsonb_build_object('ids', host_ids, 'revision', revision,
        'path', path) ORDER BY host_ids), '[]') INTO snapshot
    FROM folder_branches WHERE actor = owner_id AND site = selected_site;
    IF expected IS NULL THEN
        RETURN snapshot;
    END IF;
    IF expected <> snapshot OR EXISTS (
        SELECT FROM folder_branches WHERE actor = owner_id AND site = selected_site
        AND (path[1:cardinality(dest)] = dest OR
            (path[1:cardinality(src)] = src AND
             cardinality(path) - cardinality(src) + cardinality(dest) > 8))
    ) THEN RETURN NULL; END IF;

    -- Refuse ambiguous inheritance if two drafts disagree on the new parent.
    IF cardinality(dest) > 1 THEN
        SELECT count(DISTINCT prefix), (array_agg(prefix))[1] INTO variants, parents
        FROM (
            SELECT (SELECT jsonb_agg(layer ORDER BY n)
                    FROM jsonb_array_elements(draft->'folders') WITH ORDINALITY f(layer,n)
                    WHERE n < cardinality(dest)) AS prefix
            FROM folder_branches WHERE actor = owner_id AND site = selected_site
              AND path[1:cardinality(dest)-1] = dest[1:cardinality(dest)-1]
        ) p;
        IF variants <> 1 THEN RETURN NULL; END IF;
    END IF;

    UPDATE folder_drafts d SET revision = d.revision + 1,
        draft = jsonb_set(d.draft, '{folders}', parents || (
            SELECT jsonb_agg(CASE WHEN n = cardinality(src)
                THEN jsonb_set(layer, '{name}', to_jsonb(dest[cardinality(dest)]))
                ELSE layer END ORDER BY n)
            FROM jsonb_array_elements(d.draft->'folders') WITH ORDINALITY f(layer,n)
            WHERE n >= cardinality(src)))
    FROM folder_branches b
    WHERE d.actor = owner_id AND d.site = selected_site
      AND b.actor = d.actor AND b.site = d.site AND b.host_ids = d.host_ids
      AND b.path[1:cardinality(src)] = src;
    GET DIAGNOSTICS changed = ROW_COUNT;
    IF changed = 0 THEN RETURN NULL; END IF;
    RETURN jsonb_build_object('changed', changed);
END;
$$;
REVOKE ALL ON FUNCTION edit_folder_tree(text,text,text[],text[],jsonb) FROM PUBLIC;
