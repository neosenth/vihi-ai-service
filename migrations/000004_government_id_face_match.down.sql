DROP INDEX IF EXISTS idx_ai_jobs_government_id_face_match_attempt_created;

ALTER TABLE ai_analysis_jobs
    DROP CONSTRAINT IF EXISTS ai_analysis_jobs_job_type_chk;

ALTER TABLE ai_analysis_jobs
    ADD CONSTRAINT ai_analysis_jobs_job_type_chk
    CHECK (job_type IN ('normal_post', 'gig_post', 'selfie_liveness'));

ALTER TABLE ai_analysis_jobs
    DROP COLUMN IF EXISTS face_match_provider_response_summary,
    DROP COLUMN IF EXISTS face_match_failure_reasons,
    DROP COLUMN IF EXISTS face_match_failure_code,
    DROP COLUMN IF EXISTS face_match_quality_filter,
    DROP COLUMN IF EXISTS face_match_aadhaar_face_confidence,
    DROP COLUMN IF EXISTS face_match_selfie_face_confidence,
    DROP COLUMN IF EXISTS face_match_aadhaar_face_count,
    DROP COLUMN IF EXISTS face_match_selfie_face_count,
    DROP COLUMN IF EXISTS face_match_similarity,
    DROP COLUMN IF EXISTS face_match_metadata_json,
    DROP COLUMN IF EXISTS face_match_min_similarity,
    DROP COLUMN IF EXISTS face_match_provider,
    DROP COLUMN IF EXISTS face_match_aadhaar_portrait_s3_key,
    DROP COLUMN IF EXISTS face_match_aadhaar_portrait_s3_bucket,
    DROP COLUMN IF EXISTS face_match_selfie_s3_key,
    DROP COLUMN IF EXISTS face_match_selfie_s3_bucket,
    DROP COLUMN IF EXISTS face_match_aadhaar_portrait_artifact_id,
    DROP COLUMN IF EXISTS face_match_selfie_artifact_id;
