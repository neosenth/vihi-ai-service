ALTER TABLE ai_analysis_jobs
    ADD COLUMN IF NOT EXISTS face_match_selfie_artifact_id TEXT,
    ADD COLUMN IF NOT EXISTS face_match_aadhaar_portrait_artifact_id TEXT,
    ADD COLUMN IF NOT EXISTS face_match_selfie_s3_bucket TEXT,
    ADD COLUMN IF NOT EXISTS face_match_selfie_s3_key TEXT,
    ADD COLUMN IF NOT EXISTS face_match_aadhaar_portrait_s3_bucket TEXT,
    ADD COLUMN IF NOT EXISTS face_match_aadhaar_portrait_s3_key TEXT,
    ADD COLUMN IF NOT EXISTS face_match_provider TEXT,
    ADD COLUMN IF NOT EXISTS face_match_min_similarity DOUBLE PRECISION,
    ADD COLUMN IF NOT EXISTS face_match_metadata_json JSONB,
    ADD COLUMN IF NOT EXISTS face_match_similarity DOUBLE PRECISION,
    ADD COLUMN IF NOT EXISTS face_match_selfie_face_count INTEGER,
    ADD COLUMN IF NOT EXISTS face_match_aadhaar_face_count INTEGER,
    ADD COLUMN IF NOT EXISTS face_match_selfie_face_confidence DOUBLE PRECISION,
    ADD COLUMN IF NOT EXISTS face_match_aadhaar_face_confidence DOUBLE PRECISION,
    ADD COLUMN IF NOT EXISTS face_match_quality_filter TEXT,
    ADD COLUMN IF NOT EXISTS face_match_failure_code TEXT,
    ADD COLUMN IF NOT EXISTS face_match_failure_reasons JSONB,
    ADD COLUMN IF NOT EXISTS face_match_provider_response_summary JSONB;

ALTER TABLE ai_analysis_jobs
    DROP CONSTRAINT IF EXISTS ai_analysis_jobs_job_type_chk;

ALTER TABLE ai_analysis_jobs
    ADD CONSTRAINT ai_analysis_jobs_job_type_chk
    CHECK (job_type IN ('normal_post', 'gig_post', 'selfie_liveness', 'government_id_face_match'));

CREATE INDEX IF NOT EXISTS idx_ai_jobs_government_id_face_match_attempt_created
ON ai_analysis_jobs(attempt_id, created_at DESC)
WHERE job_type = 'government_id_face_match' AND attempt_id IS NOT NULL AND attempt_id <> '';
