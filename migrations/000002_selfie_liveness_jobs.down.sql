DROP INDEX IF EXISTS idx_ai_jobs_attempt_created;

ALTER TABLE ai_analysis_jobs
    DROP CONSTRAINT IF EXISTS ai_analysis_jobs_job_type_chk;

ALTER TABLE ai_analysis_jobs
    ADD CONSTRAINT ai_analysis_jobs_job_type_chk
    CHECK (job_type IN ('normal_post', 'gig_post'));

ALTER TABLE ai_analysis_jobs
    DROP COLUMN IF EXISTS client_capture_completed_at,
    DROP COLUMN IF EXISTS client_capture_started_at,
    DROP COLUMN IF EXISTS ml_kit_telemetry_json,
    DROP COLUMN IF EXISTS prompt_timing_windows,
    DROP COLUMN IF EXISTS challenge_expires_at,
    DROP COLUMN IF EXISTS challenge_nonce,
    DROP COLUMN IF EXISTS challenge_sequence,
    DROP COLUMN IF EXISTS video_sha256,
    DROP COLUMN IF EXISTS attempt_id;

