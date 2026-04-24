# vihi-ai-service

ConnectRPC API and worker runtime for asynchronous Gemini-based post media pre-analysis.

## Responsibilities

- issue presigned upload URLs for video analysis input
- create and track generic post media analysis jobs
- publish CloudEvents (type `ai.analysis.submitted`) to `vihi.ai.analysis.events.v1`
- expose polling/list APIs for job status and results
- process normal-post and gig-post media jobs from the same codebase/image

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
- `ai.v1.AIService/InitiatePostMediaAnalysisUpload`
- `ai.v1.AIService/SubmitPostMediaAnalysis`
- `ai.v1.AIService/GetPostMediaAnalysisJob`
- `ai.v1.AIService/ListMyPostMediaAnalysisJobs`
- Health:
  - `GET /health`
  - `GET /ready`

## Notes

- Authentication relies on gateway headers (`X-User-ID`, `X-Authenticated=true`).
- Object ownership is enforced by key prefix: `ai/post-media/{normal-post|gig-post}/{user_id}/...`.
- Kubernetes keeps runtime split with separate `ai-service` and `ai-worker` deployments using the same image.
