UPDATE ai_analysis_gigs
SET
    status = 'failed',
    error_message = 'stored AI analysis result failed canonical validation',
    result_json = NULL,
    completed_at = COALESCE(completed_at, NOW()),
    updated_at = NOW()
WHERE status = 'succeeded'
  AND (
    result_json IS NULL
    OR jsonb_typeof(result_json) <> 'object'
    OR (
      SELECT COUNT(*)
      FROM jsonb_object_keys(result_json)
    ) <> 9
    OR NOT (
      result_json ? 'category'
      AND result_json ? 'title'
      AND result_json ? 'description'
      AND result_json ? 'estimated_price'
      AND result_json ? 'currency'
      AND result_json ? 'hashtags'
      AND result_json ? 'gig_type'
      AND result_json ? 'estimated_duration'
      AND result_json ? 'urgency'
    )
    OR jsonb_typeof(result_json->'category') <> 'string'
    OR btrim(result_json->>'category') = ''
    OR jsonb_typeof(result_json->'title') <> 'string'
    OR btrim(result_json->>'title') = ''
    OR jsonb_typeof(result_json->'description') <> 'string'
    OR btrim(result_json->>'description') = ''
    OR jsonb_typeof(result_json->'estimated_price') <> 'number'
    OR (result_json->>'estimated_price') !~ '^[0-9]+$'
    OR (result_json->>'estimated_price')::bigint <= 0
    OR jsonb_typeof(result_json->'currency') <> 'string'
    OR (result_json->>'currency') !~ '^[A-Z]{3}$'
    OR jsonb_typeof(result_json->'hashtags') <> 'array'
    OR EXISTS (
      SELECT 1
      FROM jsonb_array_elements(result_json->'hashtags') AS tag
      WHERE jsonb_typeof(tag) <> 'string'
         OR btrim(tag #>> '{}') = ''
    )
    OR jsonb_typeof(result_json->'gig_type') <> 'string'
    OR result_json->>'gig_type' NOT IN ('onsite', 'remote', 'hybrid')
    OR jsonb_typeof(result_json->'estimated_duration') <> 'string'
    OR btrim(result_json->>'estimated_duration') = ''
    OR jsonb_typeof(result_json->'urgency') <> 'string'
    OR result_json->>'urgency' NOT IN ('urgent', 'high_priority', 'regular')
  );
