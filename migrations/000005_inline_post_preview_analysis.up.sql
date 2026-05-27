ALTER TABLE ai_analysis_jobs
    ALTER COLUMN s3_bucket DROP NOT NULL,
    ALTER COLUMN s3_key DROP NOT NULL,
    ADD COLUMN IF NOT EXISTS archive_status TEXT NOT NULL DEFAULT 'stored',
    ADD COLUMN IF NOT EXISTS archive_error_message TEXT NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS media_sha256 TEXT NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS media_size_bytes BIGINT NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS content_type TEXT NOT NULL DEFAULT '';

ALTER TABLE ai_analysis_jobs
    ADD CONSTRAINT ai_analysis_jobs_archive_status_chk
    CHECK (archive_status IN ('pending', 'stored', 'failed'));

CREATE INDEX IF NOT EXISTS idx_ai_jobs_post_client_archive
ON ai_analysis_jobs(user_id, job_type, client_request_id, archive_status, created_at DESC)
WHERE job_type IN ('normal_post', 'gig_post')
  AND client_request_id IS NOT NULL
  AND client_request_id <> '';

CREATE INDEX IF NOT EXISTS idx_ai_jobs_post_archive_status
ON ai_analysis_jobs(archive_status, created_at ASC)
WHERE job_type IN ('normal_post', 'gig_post');
