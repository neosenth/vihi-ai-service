ALTER TABLE ai_analysis_jobs
    ADD COLUMN IF NOT EXISTS attempt_id TEXT,
    ADD COLUMN IF NOT EXISTS video_sha256 TEXT,
    ADD COLUMN IF NOT EXISTS challenge_sequence JSONB,
    ADD COLUMN IF NOT EXISTS challenge_nonce TEXT,
    ADD COLUMN IF NOT EXISTS challenge_expires_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS prompt_timing_windows JSONB,
    ADD COLUMN IF NOT EXISTS ml_kit_telemetry_json JSONB,
    ADD COLUMN IF NOT EXISTS client_capture_started_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS client_capture_completed_at TIMESTAMPTZ;

ALTER TABLE ai_analysis_jobs
    DROP CONSTRAINT IF EXISTS ai_analysis_jobs_job_type_chk;

ALTER TABLE ai_analysis_jobs
    ADD CONSTRAINT ai_analysis_jobs_job_type_chk
    CHECK (job_type IN ('normal_post', 'gig_post', 'selfie_liveness'));

CREATE INDEX IF NOT EXISTS idx_ai_jobs_attempt_created
ON ai_analysis_jobs(attempt_id, created_at DESC)
WHERE attempt_id IS NOT NULL AND attempt_id <> '';

