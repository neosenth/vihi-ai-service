# vihi-ai-service

ConnectRPC API and worker runtime for Gemini-based media analysis.

## Responsibilities

- accept 1 FPS post preview uploads directly through ConnectRPC
- run inline Gemini post analysis and backend R2 archival in parallel
- create and track post media analysis jobs
- expose polling/list APIs for job status and results
- process internal analysis jobs from the same codebase/image

## Local Run

1. Copy env and fill secrets:
   - `cp env.example .env`
2. Run migrations:
   - `make migrate-up`
3. Start service:
   - `make run`
4. Start worker runtime:
   - `python -m app.worker`

## Key Endpoints

- ConnectRPC:
- `ai.v1.AIService/AnalyzePostMediaPreview`
- `ai.v1.AIService/GetPostMediaAnalysisJob`
- `ai.v1.AIService/ListMyPostMediaAnalysisJobs`
- Health:
  - `GET /health`
  - `GET /ready`

## Notes

- Authentication relies on gateway headers (`X-User-ID`, `X-Authenticated=true`).
- Inline post preview analysis is capped by `AI_INLINE_ANALYSIS_MAX_IN_FLIGHT_PER_POD` before the service reads large request bodies.
- Archived previews are stored under `ai/post-media/{normal-post|service-post}/{user_id}/{job_id}/source/preview{ext}`.
- Kubernetes keeps runtime split with separate `ai-service` and `ai-worker` deployments using the same image.
