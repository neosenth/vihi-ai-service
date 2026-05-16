ALTER TABLE ai_analysis_jobs
    DROP COLUMN IF EXISTS prompt_timing_windows,
    DROP COLUMN IF EXISTS challenge_expires_at,
    DROP COLUMN IF EXISTS challenge_nonce,
    DROP COLUMN IF EXISTS challenge_sequence,
    ADD COLUMN IF NOT EXISTS liveness_mode TEXT,
    ADD COLUMN IF NOT EXISTS capture_profile_version TEXT;

CREATE INDEX IF NOT EXISTS idx_ai_jobs_selfie_liveness_mode_created
ON ai_analysis_jobs(job_type, liveness_mode, created_at DESC)
WHERE job_type = 'selfie_liveness';
