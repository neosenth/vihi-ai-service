DROP INDEX IF EXISTS idx_ai_jobs_post_archive_status;
DROP INDEX IF EXISTS idx_ai_jobs_post_client_archive;

ALTER TABLE ai_analysis_jobs
    DROP CONSTRAINT IF EXISTS ai_analysis_jobs_archive_status_chk;

ALTER TABLE ai_analysis_jobs
    DROP COLUMN IF EXISTS content_type,
    DROP COLUMN IF EXISTS media_size_bytes,
    DROP COLUMN IF EXISTS media_sha256,
    DROP COLUMN IF EXISTS archive_error_message,
    DROP COLUMN IF EXISTS archive_status;

UPDATE ai_analysis_jobs
SET s3_bucket = ''
WHERE s3_bucket IS NULL;

UPDATE ai_analysis_jobs
SET s3_key = ''
WHERE s3_key IS NULL;

ALTER TABLE ai_analysis_jobs
    ALTER COLUMN s3_bucket SET NOT NULL,
    ALTER COLUMN s3_key SET NOT NULL;
