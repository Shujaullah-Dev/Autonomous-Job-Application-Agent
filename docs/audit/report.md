# Audit report: failures, fixes, and live browser testing

Date: 27 November 2026
Scope: the FastAPI backend (`backend/`) and the React frontend (`frontend/`) of Job Agent.
Trigger: two reported failures — `503 Service Unavailable` on `GET /api/v1/candidates/me` while
`/api/v1/jobs` answered `200`, and two failing "Frontend checks" runs on GitHub.

Nothing in this work was committed. Every change is in the working tree for review.

## 1. Reported failures

### 1.1 `503` on `/api/v1/candidates/me`

**Symptom.** Signed-in pages loaded jobs but the candidate request failed with `503 Service
Unavailable`, so the dashboard, profile, and every per-candidate screen stayed empty.

**Root cause.** The backend read its Supabase identity settings from `backend/.env`/process
environment. `frontend/.env` pointed at a real Supabase project
(`https://oavpbunsktsoztgkkyks.supabase.co`), but the backend had no `SUPABASE_URL`,
`SUPABASE_JWT_ISSUER`, or `SUPABASE_JWT_AUDIENCE`, so `identity_configured` was `False`. The
dependency that verifies the bearer token answerered `503` ("identity verification is not
configured") instead of `401`, which is why the frontend showed a service error rather than a
signed-out state.

**Fix.** Added the Supabase identity block to the root `.env` (values copied from the frontend
environment, no secrets printed):

```
SUPABASE_URL=https://oavpbunsktsoztgkkyks.supabase.co
SUPABASE_JWT_ISSUER=https://oavpbunsktsoztgkkyks.supabase.co/auth/v1
SUPABASE_JWT_AUDIENCE=authenticated
```

The project JWKS endpoint returns one ES256 key, so verification succeeds. On the API restarted
with only the repository configuration, `/candidates/me` now answers `401` ("Sign in to
continue") without a token — where it used to answer `503` — and an invalid token is also
`401`. With a valid token the same route returned `200` during the live run.

### 1.2 Failing "Frontend checks"

**Symptom.** `Frontend checks / frontend (push)` and `(pull_request)` failed while Backend CI and
Container CI passed.

**Root cause.** The step that failed is `prettier --check` over `frontend/src`. With the
repository's LF line endings, exactly one file was unformatted: `frontend/src/pages/Profile.tsx`.
(The Windows working tree is CRLF, so a local check reported all 40 files; CI, with LF, reported
the one real offender.)

**Fix.** Formatted `Profile.tsx`, and added `"endOfLine": "auto"` to `frontend/.prettierrc.json`
so a local `format:check` on Windows reports the same result as CI. `npm run format:check` now
passes locally.

### 1.3 Fallout: three backend tests became environment-dependent

Configuring identity made three tests in `backend/tests/test_release_readiness_api.py` fail,
because they assert the "identity not configured" behaviour against the real settings. They now
monkeypatch `settings.supabase_url`, `settings.supabase_jwks_url`, and
`settings.supabase_jwt_secret` to empty strings, so they test that behaviour regardless of the
developer's `.env`.

## 2. Further defects found during the audit and fixed

| # | Area | Defect | Fix |
|---|------|--------|-----|
| 2.1 | Ranking (backend) | Hybrid ranking could hang indefinitely: the query embedding was computed inline, and a cold/unavailable local model blocked the request past every client timeout. | `backend/app/api/routes/job_recommendations.py` now computes the embedding on a single-worker `ThreadPoolExecutor` with `EMBEDDING_TIMEOUT_SECONDS = 8.0`, and blocks retries for 15 minutes after a failure (`_embedding_blocked_until`). It falls back to rule-based scoring with the warning "Local embedding model unavailable or too slow; rule-based fallback was used." |
| 2.2 | Ranking (frontend) | `loadMatches` had no time budget, so a slow ranking left the job list spinning forever, and a workflow call gave up at the generic 15 s timeout. | `frontend/src/lib/live.ts`: ranking uses a 45 s budget (`AbortSignal.any([signal, budget])`) and falls back to `rules` on `ApiError`/`TimeoutError`; workflow start/review use `slowSignal()` (120 s). |
| 2.3 | Errors (frontend) | Timeouts were reported as "Cannot reach the API…", which sent users chasing a network problem. | `frontend/src/lib/api.ts` distinguishes a timeout ("This request took too long. Try again in a moment.") from a network failure. |
| 2.4 | Shortlists (frontend) | A stored workflow id survived an API restart without `LANGGRAPH_CHECKPOINT_URL`, so the shortlist screen kept requesting a workflow that no longer existed. | `forgetWorkflow()` in `live.ts` drops the id when its GET returns `404`. |
| 2.5 | Profile (frontend) | Pressing Enter in the "New skill" field submitted the whole profile form and silently discarded the typed skill. | `Profile.tsx`: `addSkill()` helper with `onKeyDown` handling for Enter. |
| 2.6 | Auth (frontend) | Supabase sign-up/sign-in errors surfaced as raw codes (e.g. `email_address_invalid`, `over_email_send_rate_limit`). | `Auth.tsx`: `authFailure()` maps the documented codes to plain sentences, and a successful sign-up that returns a session navigates straight to the dashboard. |
| 2.7 | Applications (frontend) | Opening an application before the live workspace finished loading initialised the cover-letter editor with an empty string. `813 / 15,000` became `0 / 15,000`, and a save in that window could overwrite a stored draft with a shorter text. | `Applications.tsx`: the editable copy is filled once the loaded record arrives (`loadedId` guard). Verified live: the editor now shows `813 / 15,000 characters` immediately after load. |
| 2.8 | Interviews (frontend) | The "Schedule interview" dialog offered applications in `submitted` status, but the API requires `interview` status and answered `409`, which the UI rendered as "This record changed. Reload it before trying again." Scheduling was impossible from the UI. | `Interviews.tsx`: live mode offers only applications in `interview` status (the sample journey keeps both), and the empty state explains that a reported submission must be moved to Interview status first. |
| 2.9 | Resume review (frontend) | In the sample journey, "Open sample review" required a chosen file before it would open, so the fixed sample never appeared — the demo path was dead and the Playwright journey timed out waiting for the review checkbox. | `Resume.tsx`: the demo branch of `analyze()` runs before the file requirement and clears the stale validation error. |

## 3. Verification

Commands run from the repository root unless stated.

| Check | Command | Result |
|-------|---------|--------|
| Frontend types | `cd frontend && npm run typecheck` | pass |
| Frontend lint | `npm run lint` | pass |
| Frontend format | `npm run format:check` | pass (was failing) |
| Frontend unit tests | `npm run test` | 36 tests, 4 files, pass |
| Frontend production build | `npm run build` | pass |
| API types in sync | `npm run api:types` | no diff |
| Backend lint | `.venv/Scripts/python.exe -m ruff check backend` | all checks passed |
| Backend tests | `.venv/Scripts/python.exe -m pytest -q backend/tests` | 484 passed |
| Browser journeys | `playwright test` (chromium + mobile, serial) | 4 passed |

The Playwright suite normally uses port 5173, which an unrelated local project occupies on this
machine, so it was run against the already-running dev server on port 3000 through a temporary
config (since removed). With two workers the first navigation exceeded the 30 s load budget on
this machine; serially every journey passes.

## 4. Live browser walkthrough

The whole journey was driven in a real browser against the real API (FastAPI on `127.0.0.1:8000`,
Vite on `127.0.0.1:3000`), not against mocks.

1. **Resume review** — an uploaded DOCX produced a real AI extraction (skills, roles, education)
   for approval before anything was written: `01-resume-review.png`.
2. **Extraction review** — the preview listed the parser, warnings, extracted skills, roles, and
   education, with editable skills and an explicit "I reviewed these details" gate:
   `02-resume-extraction-review.png`. Import added 6 skills, 2 roles, and 1 education entry.
3. **Job discovery and ranking** — 2,091 roles loaded, with `45% resume match` scores and reasons
   after the ranking fix: `03-jobs-ranked.png`.
4. **Shortlist review** — a workflow shortlist of five scored roles, awaiting approval:
   `04-shortlist-review.png`.
5. **Draft, revision, submission report** — a cover letter was generated, saved as revision 2,
   marked ready, handoff prepared, and the manual submission recorded ("Recorded your submission
   report. No employer confirmation was received."): `05-application-submitted.png`.
6. **Follow-up** — a follow-up was scheduled for the application, with the confirmation
   "Follow-up scheduled. No message has been sent."
7. **Interview** — after moving the application to Interview status (see 2.8), an interview was
   scheduled with two in-app reminders and a working `.ics` download:
   `06-interview-scheduled.png`.
8. **Notifications** — the reminder check ran the server processor and reported "You're caught
   up", listing both future reminders under "Scheduled for later".
9. **Settings** — account, data-handling, and expectation notes render correctly:
   `07-settings.png`.
10. **Mobile** — at 390×844 the layout collapses to a single column with no horizontal overflow
    (`scrollWidth - innerWidth = 0`): `08-dashboard-mobile.png`.

Screenshots live next to this report in `docs/audit/`.

## 5. Limitations and open items

These are environment or product-scope issues, not regressions from this work.

1. **Real account creation could not be exercised end to end.** The Supabase project requires
   email confirmation, the test address was rejected as `email_address_invalid`, and the mailer
   returned `over_email_send_limit` (HTTP 429). With no mailbox access, the signed-in UI was
   driven with a locally minted HS256 token (subject `11111111-…`, `local.e2e@example.com`) by
   starting the API with `SUPABASE_JWT_SECRET` set for that run only. The repository `.env` keeps
   the JWKS configuration, and the API was restarted without the temporary secret. Sign-up,
   confirmation, and sign-in through Supabase therefore remain untested against the real project.
2. **Shortlists do not survive an API restart** while `LANGGRAPH_CHECKPOINT_URL` is unset (the
   documented default). A stored workflow id then returns `404`; the frontend now recovers, but
   the shortlist itself is gone. Configure a checkpoint store for durable shortlists.
3. **First ranking request is slow** — measured 13–45 s for 500 jobs (9.5 s of it in scoring,
   with 81 matches), mostly the cold local embedding model. The UI now budgets and falls back
   instead of hanging, but a warm model or a precomputed index would be a real improvement.
4. **Reminders need the processor to run.** In-app reminders only become available after the
   server processor executes; there is no scheduled job in this checkout, so the Notifications
   screen exposes a manual "Check for due reminders" action.
5. **Account export and deletion are not implemented.** The Settings screen says so; signing out
   does not delete an account.

## 6. Files changed

- `.env` (untracked, local): Supabase identity settings — the fix for the `503`.
- `frontend/.prettierrc.json`, `frontend/src/pages/Profile.tsx`: formatting fix and the skill
  Enter-key bug.
- `frontend/src/pages/Auth.tsx`: friendly auth errors, navigate after sign-up.
- `frontend/src/pages/Applications.tsx`: cover-letter editor initialises from the loaded record.
- `frontend/src/pages/Interviews.tsx`: scheduling only offers applications the API accepts.
- `frontend/src/pages/Resume.tsx`: sample review no longer requires a file.
- `frontend/src/lib/api.ts`, `frontend/src/lib/live.ts`: timeouts, ranking budget and fallback,
  workflow recovery.
- `backend/app/api/routes/job_recommendations.py`: bounded embedding step with rule-based fallback.
- `backend/tests/test_release_readiness_api.py`: three tests made independent of local identity
  configuration.
- `docs/audit/*.png`: the live screenshots referenced above.

## 7. Second audit: security, resilience and container completeness

Date: 30 November 2026
Scope: every backend route, `backend/app/core`, the resume parser, the frontend API
client, `Dockerfile`, `compose.yaml`, the CI workflows and the environment template.
Method: read the route/dependency graph and services, then probe the running API and
the browser for each suspected weakness. 15 findings; all fixed in the working tree.
Nothing was committed.

### 7.1 Findings and fixes

| # | Severity | Finding | Fix |
|---|----------|---------|-----|
| 1 | High | `POST /api/v1/candidates` created a profile with no token in any environment (`optional_user` was optional), so anyone could write records and squat another person's email address, blocking the real owner. | Creation now requires a verified account outside an explicit development setup (`401`). |
| 2 | High | Deployment mode leaked: `compose.yaml` forced `APP_ENV=development` and `Settings.app_env` defaulted to `development`. In that mode the shared `DEV_JOB_WRITE_KEY` (and keyless development requests) reach every candidate record. | Code default is `production`; `Settings.is_development` is the single check; Compose uses `CONTAINER_APP_ENV` (default `production`), so a local `.env` value can no longer switch the container into development mode. |
| 3 | Medium | No abuse limits on expensive routes: resume AI parsing, hybrid ranking, workflow starts and job refreshes could be looped by one client, spending the owner's AI credits and process CPU. | New sliding-window limiter with per-route budgets and `429` + `Retry-After`. |
| 4 | Medium | `cors_origins` always added the local Vite origins (`localhost`/`127.0.0.1` ports 3000 and 5173), so a deployed API kept accepting browser calls from any developer machine. | Local origins are added only when `APP_ENV=development`. |
| 5 | Medium | Identity-provider outage signed every user out: `_load_jwks` raised `503` whenever a refresh failed, even though a full key set was cached (the cache expires after 10 minutes). One blip at the provider broke every authenticated request. | Cached signing keys are served for up to 15 minutes past expiry; only then is `503` returned. |
| 6 | Medium | Decompression bomb and pathological PDFs: the 5 MiB upload cap does not bound expansion. A 68 KB DOCX expanding to 70 MB was passed to `python-docx`; PDF page counts were unlimited. | DOCX is expanded under a 50 MiB / 2 000-entry budget before parsing, PDFs are capped at 40 pages, and both answer a readable `422`. |
| 7 | Medium | No browser hardening on API responses, and a deployment advertised itself: no CSP/nosniff/frame policy, `DEBUG=true` in the template enabled tracebacks, and `/docs` plus `/openapi.json` were public everywhere. | Security-header middleware, `Cache-Control: no-store` for candidate data, HSTS for HTTPS in production, debug only in development, docs and schema only in development. |
| 8 | Medium | Starting a refresh while one was running answered `500`: the error detail contained a raw run record with a `datetime`, which the JSON encoder cannot serialise. | The detail is serialised through `JobRefreshStatus` and now answers `409` with the run status. |
| 9 | Low | Public job list and application list accepted any `offset`, and every deep page is a full ordered scan of the table. | Offsets are capped at 10 000 (`422` beyond). |
| 10 | Low | The browser cancelled resume analysis after 15 s (the default request budget) although the API allows its AI provider 30 s, so a slow but successful extraction was reported as a timeout. | `previewResume` uses a 60 s budget. |
| 11 | Low | An oversized upload surfaced as "The request failed", because `errorMessage` had no `413` (or `500`) entry. | Both statuses now have plain-language messages. |
| 12 | Low | The serving image installed `pytest` and `ruff`, shipping test tooling and extra dependencies into production. | `requirements-dev.txt` holds the tooling; the image installs runtime requirements only and CI installs both. |
| 13 | High (deployment) | The frontend was never containerised: Compose ran only the API, with no SPA, no single origin and no security headers for the application itself. | New `frontend/Dockerfile` (multi-stage Node build to unprivileged nginx), `frontend/nginx.conf` (SPA fallback, `/api` and `/health` proxy, CSP and hardening headers, gzip, immutable assets) and a `web` service in Compose. |
| 14 | Medium | Compose trusted container liveness only and had no way to apply schema changes, so the API could be reported healthy while the database was unreachable and a fresh database had no tables. | Compose checks `/health/db` for readiness and adds a `migrate` service (`profiles: ["tools"]`) that runs `alembic upgrade head`; the guide documents when to run it. |
| 15 | Low | `.env.example` shipped `DEBUG=true`, listed `DATABASE_URL` twice and had no container guidance. | Rewritten with safe defaults, one database URL, `RATE_LIMIT_ENABLED`, `CONTAINER_*` overrides and the `VITE_*` build inputs. |

### 7.2 Backend changes

| File | Change |
|------|--------|
| `backend/app/core/config.py` | `app_env` defaults to `production`; new `is_development` and `rate_limit_enabled`; CORS origins include local ports only in development. |
| `backend/app/core/rate_limit.py` (new) | Sliding-window limiter, `throttle(name, max_requests, window_seconds)` dependency, `Retry-After`, bounded client table, `reset_rate_limits()` for tests. |
| `backend/app/core/auth.py` | Cached JWKS are reused for `JWKS_STALE_MAX_SECONDS` (900) when the provider cannot be reached; development checks use `settings.is_development`. |
| `backend/app/api/routes/candidates.py` | Profile creation requires a verified account outside development (`401` + `WWW-Authenticate`). |
| `backend/app/main.py` | Security-header middleware (`nosniff`, `DENY`, `no-referrer`, COOP, Permissions-Policy, API CSP), `no-store` for candidate/authorised responses, HSTS over HTTPS in production; debug and the interactive docs/schema are development-only. |
| `backend/app/api/routes/resumes.py` | Resume preview throttled to 20 requests / 5 minutes per client. |
| `backend/app/api/routes/job_recommendations.py` | Ranking throttled to 60 requests / minute. |
| `backend/app/api/routes/job_workflows.py` | Workflow start throttled to 30 requests / minute. |
| `backend/app/api/routes/jobs.py` | Refresh throttled to 10 requests / 10 minutes; `offset` capped at 10 000; conflict detail JSON-serialised so it returns `409` instead of `500`. |
| `backend/app/api/routes/application_tracking.py` | Application list `offset` capped at 10 000. |
| `backend/app/services/resume_parser.py` | DOCX archive expansion budget (50 MiB, 2 000 entries, real bytes rather than declared sizes) and a 40-page PDF limit, both reported as `ResumeParsingError`. |
| `backend/tests/conftest.py` (new) | Disables throttling for the suite so one shared test address cannot trip a route budget. |
| `backend/tests/test_security_hardening.py` (new) | 11 tests: auth gate, headers, no-store, offset cap, environment-scoped CORS, throttle on/off, refresh conflict, JWKS stale window. |
| `backend/tests/test_resume_parser.py` | 2 tests for the DOCX expansion bomb and the PDF page limit. |

### 7.3 Frontend changes

| File | Change |
|------|--------|
| `frontend/src/lib/api.ts` | `errorMessage` maps `413` ("That file is too large…") and `500`. |
| `frontend/src/lib/live.ts` | `previewResume` uses a 60 s signal, matching the API's AI budget. |
| `frontend/src/lib/api.test.ts` | Covers the new mappings (39 tests total). |

### 7.4 Container, CI and docs

| File | Change |
|------|--------|
| `Dockerfile` | Runtime-only dependencies, explicit cache paths (`XDG_CACHE_HOME`, `HF_HOME`, `SENTENCE_TRANSFORMERS_HOME`, `TORCH_HOME`) inside the non-root home, one-worker rationale updated. |
| `frontend/Dockerfile` (new) | Node 24 build stage (`npm ci`, `vite build`) then `nginxinc/nginx-unprivileged:1.29-alpine` as uid 101, healthcheck on `/healthz`. |
| `frontend/nginx.conf` (new) | SPA fallback, `/api/` and `/health` proxy to `api:8000`, CSP and security headers, gzip, one-year immutable assets, no-cache shell, 6 MB body limit for the 5 MiB upload. |
| `frontend/.dockerignore` (new) | Excludes `node_modules`, `dist`, `.env*`, tests and editor files from the build context. |
| `compose.yaml` | Adds the `web` service (same origin, build args for the public Supabase values), readiness healthcheck on `/health/db`, a `migrate` tool service, `CONTAINER_*` overrides, image tag `ai-job-agent:local`, and keeps the non-root/read-only/cap-drop hardening on both services. |
| `requirements.txt`, `requirements-dev.txt` (new) | Runtime dependencies separated from pytest/ruff. |
| `.github/workflows/backend-ci.yml` | Installs `requirements-dev.txt` (cache key updated). |
| `.github/workflows/container-ci.yml` | Matches the new image tag and sets `CONTAINER_APP_ENV=development` so the OpenAPI route check still runs. |
| `.env.example` | Safe defaults, one `DATABASE_URL`, container overrides, rate-limit switch, frontend build inputs. |
| `guide.md` (new) | Prerequisites, configuration, build/start, migrations, verification, operations, security posture, troubleshooting table and CI parity commands. |
| `.gitignore` | `docs/audit/` is no longer ignored, so this report and its screenshots can be committed. |

### 7.5 Verification

Commands run from the repository root unless stated.

| Check | Command | Result |
|-------|---------|--------|
| Backend lint | `.venv/Scripts/python.exe -m ruff check backend` | All checks passed |
| Backend tests | `.venv/Scripts/python.exe -m pytest -q backend/tests` | 500 passed (13 new) |
| Frontend types | `cd frontend && npm run typecheck` | pass |
| Frontend lint | `npm run lint` | pass |
| Frontend format | `npm run format:check` | pass |
| Frontend unit tests | `npm run test` | 39 passed (4 files) |
| Frontend build | `npm run build` | pass |
| Compose file | YAML parsed; services, images, healthchecks and profiles asserted | valid structure (see limitation 1) |
| Container images | `docker compose build` | not run: Docker is not installed on this machine |

Live API probes against `uvicorn` on `127.0.0.1:8000` with the repository `.env`:

| Probe | Result |
|-------|--------|
| `GET /api/v1/candidates/me` without a token | `401` "Sign in to continue" (never `503`) |
| `GET /api/v1/candidates/me` with a verified token | `200`, candidate `e4b4c5a4…` |
| Response headers on `/health` | `x-content-type-options: nosniff`, `x-frame-options: DENY`, `referrer-policy: no-referrer`, `content-security-policy: default-src 'none'; frame-ancestors 'none'…` |
| Response headers on a candidate route | `cache-control: no-store` |
| `GET /docs` and `/openapi.json` in development | `200` (development aid kept) |
| `GET /api/v1/jobs?offset=20000` | `422` |
| `POST …/resume/preview` with a 5.5 MB DOCX | `413` `"Resume must be 5 MiB or smaller"` |
| `POST …/resume/preview` with a 68 KB DOCX that expands to 70 MB | `422` `"DOCX resume expands beyond the supported size"` |
| `POST /api/v1/jobs/refresh` twice | `202` then `409` `{"reason":"already_running","status":{…}}` |
| 11 rapid refresh requests | first `202`, then `409`, eleventh `429` with `retry-after: 596` |
| CORS preflight from `http://127.0.0.1:3000` in development | allowed |

Browser run (Vite on `127.0.0.1:3000`, API on `127.0.0.1:8000`, session injected
locally because Supabase sign-up needs a mailbox):

1. Landing page, sign-in state and dashboard loaded from the API: 51 ranked roles,
   1 reported submission, 1 upcoming interview, no failed requests.
2. Resume review: a DOCX was selected through the real file input, sent to
   `POST /candidates/{id}/resume/preview`, and the `groq parser` extraction came back
   inside the new 60 s budget with roles, education and nine skills to review:
   `09-resume-analysis.png` and `10-resume-extraction-review.png`.
3. Network log for the run: every `/api/v1/...` request `200`; the only console
   error was the browser's automatic `/favicon.ico` request, which the app does not
   define (cosmetic, unchanged).
4. The temporary browser session and all temporary files were removed, and the API
   process started with a test signing secret was stopped.

### 7.6 Remaining limitations

1. **Container images were not built here.** Docker is not installed on this
   machine, so `docker compose build/up` and the nginx configuration could not be
   executed. The Compose file was parsed and its services, images, healthchecks,
   profiles and build contexts checked statically; `guide.md` records the exact
   commands to run. Treat the first `docker compose build` as the real verification.
2. **Real Supabase sign-up and sign-in remain untested** for the reason recorded in
   section 5.1 (email confirmation plus mailer limits). The signed-in UI was driven
   with a locally minted token on an API started with a test-only `SUPABASE_JWT_SECRET`;
   the repository `.env` keeps the JWKS configuration and no test server is left running.
3. **Rate limits are per process.** With one worker (the documented default) they are
   exact. A multi-worker deployment needs a shared store for a global limit.
4. **Shortlists still do not survive an API restart** while `LANGGRAPH_CHECKPOINT_URL`
   is unset; the same open item as section 5.2.
5. **Migration history is still not clean** (items 9–11 of
   `docs/production-readiness.md`). The new `migrate` service is where to apply the
   repaired history; it is intentionally manual.
6. **No TLS in the stack.** nginx serves HTTP on loopback; HTTPS, HSTS at the edge
   and the matching Supabase redirect URL are deployment steps listed in `guide.md`.
