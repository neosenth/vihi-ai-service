# vihi-ai-service

ConnectRPC API for asynchronous Gemini-based video task analysis.

## Responsibilities

- issue presigned upload URLs for video analysis input
- create and track analysis jobs
- publish CloudEvents (type `ai.analysis.submitted`) to `vihi.ai.analysis.events.v1`
- expose polling/list APIs for job status and results

## Local Run

1. Copy env and fill secrets:
   - `cp env.example .env`
2. Run migrations:
   - `make migrate-up`
3. Start service:
   - `make run`

## Key Endpoints

- ConnectRPC:
- `ai.v1.AIService/InitiateJobPostVideoAnalysisUpload`
- `ai.v1.AIService/SubmitJobPostVideoAnalysis`
- `ai.v1.AIService/GetJobPostVideoAnalysisJob`
- `ai.v1.AIService/ListMyJobPostVideoAnalysisJobs`
- Health:
  - `GET /health`
  - `GET /ready`

## Notes

- Authentication relies on gateway headers (`X-User-ID`, `X-Authenticated=true`).
- Object ownership is enforced by key prefix: `ai/job-post/{user_id}/...`.
