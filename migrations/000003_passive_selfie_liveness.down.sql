DROP INDEX IF EXISTS idx_ai_jobs_selfie_liveness_mode_created;

ALTER TABLE ai_analysis_jobs
    DROP COLUMN IF EXISTS capture_profile_version,
    DROP COLUMN IF EXISTS liveness_mode;
