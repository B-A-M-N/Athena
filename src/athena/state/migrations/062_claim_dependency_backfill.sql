-- Backfill normalized dependencies from pre-relation legacy claim rows.
-- The JSON envelope remains the durable read projection for legacy claims,
-- but invalidation matching must not repeatedly scan and decode every claim.
INSERT OR IGNORE INTO claim_dependencies(claim_id, kind, reference, revision, digest)
SELECT c.id, 'workspace_path', je.value, NULL, NULL
FROM claims AS c
JOIN json_each(COALESCE(c.depends_on_paths, '[]')) AS je
WHERE COALESCE(c.depends_on_paths, '[]') <> '[]'
  AND json_type(je.value) NOT IN ('object', 'array');

INSERT OR IGNORE INTO claim_dependencies(claim_id, kind, reference, revision, digest)
SELECT c.id,
       COALESCE(json_extract(je.value, '$.kind'), 'workspace_path'),
       COALESCE(json_extract(je.value, '$.reference'), ''),
       json_extract(je.value, '$.revision'),
       json_extract(je.value, '$.digest')
FROM claims AS c
JOIN json_each(COALESCE(c.depends_on_paths, '[]')) AS je
WHERE COALESCE(c.depends_on_paths, '[]') <> '[]'
  AND json_type(je.value) = 'object';
