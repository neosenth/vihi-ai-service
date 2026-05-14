CREATE TABLE IF NOT EXISTS ai_analysis_jobs (
    id UUID PRIMARY KEY,
    job_type TEXT NOT NULL,
    user_id TEXT NOT NULL,
    status TEXT NOT NULL,
    s3_bucket TEXT NOT NULL,
    s3_key TEXT NOT NULL,
    upload_session_id TEXT,
    client_request_id TEXT,
    deduplicated BOOLEAN NOT NULL DEFAULT FALSE,
    force_rerun BOOLEAN NOT NULL DEFAULT FALSE,
    location_latitude DOUBLE PRECISION,
    location_longitude DOUBLE PRECISION,
    error_message TEXT,
    result_json JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    started_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    CONSTRAINT ai_analysis_jobs_job_type_chk CHECK (job_type IN ('normal_post', 'gig_post', 'selfie_liveness')),
    CONSTRAINT ai_analysis_jobs_status_chk CHECK (status IN ('queued', 'processing', 'succeeded', 'failed', 'cancelled'))
);

CREATE INDEX IF NOT EXISTS idx_ai_jobs_user_created
ON ai_analysis_jobs(user_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_ai_jobs_status_created
ON ai_analysis_jobs(status, created_at ASC);

CREATE INDEX IF NOT EXISTS idx_ai_jobs_type_status_created
ON ai_analysis_jobs(job_type, status, created_at ASC);

CREATE INDEX IF NOT EXISTS idx_ai_jobs_s3
ON ai_analysis_jobs(user_id, job_type, s3_bucket, s3_key, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_ai_jobs_client_request
ON ai_analysis_jobs(user_id, job_type, client_request_id, created_at DESC)
WHERE client_request_id IS NOT NULL AND client_request_id <> '';
