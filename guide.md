# Docker execution guide

This guide runs the complete project — FastAPI API and React frontend — with
Docker Compose.

| Service | Image | Port (host) | What it is |
|---------|-------|-------------|------------|
| `api` | `ai-job-agent:local` | `127.0.0.1:8000` | FastAPI, Alembic migrations, background job refresh |
| `web` | `ai-job-agent-web:local` | `127.0.0.1:8080` | Built React SPA served by unprivileged nginx, proxies `/api` and `/health` to `api` |
| `migrate` | `ai-job-agent:local` | none | One-shot `alembic upgrade head`, behind the `tools` profile |

Open **http://127.0.0.1:8080** after starting. The browser only talks to
nginx, so the SPA and the API share one origin (no CORS, no third-party
`Authorization` target).

## 1. Prerequisites

- Docker Desktop (or Docker Engine) with Compose v2: `docker compose version`
- A PostgreSQL database (the project uses Supabase PostgreSQL)
- A Supabase project for sign-in (URL + publishable key)
- About 3 GB of free disk: the ML dependencies (`sentence-transformers`) dominate the API image
- Optional: a Groq API key for AI resume analysis (without it, extraction falls back to the rule-based parser)

## 2. Configure

1. Create the environment file:

   ```bash
   cp .env.example .env
   ```

2. Fill in `.env`:

   | Variable | Required | Notes |
   |----------|----------|-------|
   | `DATABASE_URL` | yes | `postgresql+psycopg://USER:PASSWORD@HOST:PORT/postgres?sslmode=require` |
   | `SUPABASE_URL` | yes | `https://<project>.supabase.co` — enables bearer-token verification |
   | `SUPABASE_JWT_AUDIENCE` | yes | `authenticated` |
   | `GROQ_API_KEY` | optional | Server-side only; AI resume analysis |
   | `VITE_SUPABASE_URL` | yes (web) | Public project URL, baked into the SPA at build time |
   | `VITE_SUPABASE_PUBLISHABLE_KEY` | yes (web) | Public publishable (anon) key, baked into the SPA |
   | `LANGGRAPH_CHECKPOINT_URL` | recommended | PostgreSQL URL for durable shortlists; empty keeps them in process memory |
   | `HOST_API_PORT` / `HOST_WEB_PORT` | optional | Default `8000` / `8080` |

   The two `VITE_*` values are public browser configuration, not secrets. Compose
   reads them from the shell or from `.env` when building the `web` image.

3. In the Supabase dashboard, set the Site URL and redirect URLs to the browser
   origin, including the callback:

   ```
   http://127.0.0.1:8080
   http://127.0.0.1:8080/auth/callback
   ```

   Add your deployed origin later; the API's `FRONTEND_URL` must match it.

4. Container mode defaults to `APP_ENV=production` (`CONTAINER_APP_ENV`). That
   turns off the shared `DEV_JOB_WRITE_KEY` path, the interactive API docs
   (`/docs`, `/openapi.json`) and localhost CORS. For a throwaway local demo you
   can set `CONTAINER_APP_ENV=development`, but never for a reachable deployment.

## 3. Build and start

```bash
docker compose config --quiet          # validate the compose file
docker compose build                   # build api and web images
docker compose up -d                   # start the stack
docker compose ps                      # both services should be running
```

First build takes several minutes because of the ML dependencies; later builds
reuse the pip and npm layers.

Apply the database schema once (and after every new migration):

```bash
docker compose run --rm migrate
```

`migrate` runs `alembic upgrade head` inside the API image. It is intentionally
not part of `docker compose up`, so a normal start never changes the schema.

## 4. Verify

```bash
# API liveness and database readiness
curl http://127.0.0.1:8000/health
curl http://127.0.0.1:8000/health/db

# Reverse proxy and SPA shell
curl -I http://127.0.0.1:8080/healthz
curl -I http://127.0.0.1:8080/
```

- `GET /api/v1/candidates/me` without a token must answer **401**, never `503`.
  A `503` means `SUPABASE_URL`/`SUPABASE_JWKS_URL` is missing in `.env`.
- `docker compose ps` shows `api` as `healthy` only when `/health/db` answers.
  A `starting`/`unhealthy` API with a working `/health` is a database problem.
- The browser at `http://127.0.0.1:8080` shows the landing page, and the
  **Create account** button works when the `VITE_SUPABASE_*` build values were set.

Useful smoke checks inside the container:

```bash
docker compose exec api python -m app.scripts.smoke_deployment --skip-database
docker compose exec api python -m app.scripts.smoke_deployment   # includes /health/db
```

## 5. Day-to-day operations

```bash
docker compose logs -f api            # follow API logs
docker compose logs -f web            # nginx access/error log
docker compose restart api            # restart after a configuration change
docker compose build api && docker compose up -d api   # after backend code changes
docker compose build web && docker compose up -d web   # after frontend code changes
docker compose down                   # stop and remove containers (data stays)
```

`docker compose down -v` also deletes the `huggingface_cache` volume. That only
drops downloaded models (the next ranking request re-downloads them); it does
not touch your database, which lives in Supabase.

The API serves worker scripts from the same image, for example:

```bash
docker compose exec api python -m app.scripts.process_interview_notifications
docker compose exec api python -m app.scripts.ingest_jobs --help
```

## 6. What the container configuration protects

- **Loopback only:** both published ports bind to `127.0.0.1`, so nothing is
  reachable from the network by default.
- **No secrets in images:** `.dockerignore` excludes `.env`, `.git`, tests and
  docs; secrets arrive at runtime through `env_file`.
- **Non-root, read-only:** the API runs as uid/gid `10001` with a read-only root
  filesystem, `cap_drop: ALL`, `no-new-privileges` and a pid limit. nginx runs
  unprivileged on port 8080 with the same hardening.
- **Runtime-only dependencies:** `pytest` and `ruff` are in
  `requirements-dev.txt`, so the serving image does not carry test tooling.
- **Same-origin delivery:** nginx adds CSP, `X-Content-Type-Options`,
  `X-Frame-Options`, `Referrer-Policy`, `Permissions-Policy` and
  `Cross-Origin-Opener-Policy` to every response.
- **Deployed defaults:** `APP_ENV=production` unless you opt out, which disables
  the development key, localhost CORS, debug tracebacks and the public schema.
- **Abuse limits:** resume analysis, ranking, workflow starts and job refreshes
  are throttled per client and answer `429` with `Retry-After`.

TLS is terminated outside this stack. Put the `web` port behind a reverse proxy
that serves HTTPS, forwards `X-Forwarded-Proto`, and adds
`Strict-Transport-Security`; the API adds HSTS itself when it sees an HTTPS
request in production mode.

## 7. Troubleshooting

| Symptom | Cause | Fix |
|---------|-------|-----|
| `api` is `unhealthy`, `/health` is 200 | Database unreachable | Check `DATABASE_URL`, the Supabase network/SSL settings, and `curl /health/db` inside the container |
| Signed-in pages show `401` / "Sign in to continue" | Identity not configured, or the token is from another project | Set `SUPABASE_URL` and `SUPABASE_JWT_AUDIENCE`, restart `api` |
| `503` on `/api/v1/candidates/me` | `SUPABASE_URL`/`SUPABASE_JWKS_URL` missing | Add it to `.env` and `docker compose up -d api` |
| "Account sign-in is not configured" in the browser | `VITE_SUPABASE_*` were empty at build time | Set them in `.env`, then `docker compose build web` |
| Ranking always says "rule-based fallback was used" | The embedding model could not load within the budget | Confirm the `huggingface_cache` volume is writable; the first run needs network and time |
| `Permission denied` writing the model cache | A volume was created by another uid | `docker compose down`, then `docker volume rm ai-job-agent_huggingface_cache` and start again |
| `port is already allocated` | Port 8000/8080 in use | Set `HOST_API_PORT`/`HOST_WEB_PORT` in `.env` |
| `403` for `/api/v1/ops/...` | Development-only routes; container runs in production mode | Set `CONTAINER_APP_ENV=development` for local inspection only |
| `413` on resume upload | File above 5 MiB | Upload a smaller PDF/DOCX |
| `429` on analysis or ranking | Client exceeded the throttle window | Wait for `Retry-After` seconds |

## 8. CI parity

The same checks the workflows run, without building images:

```bash
# Backend
.venv/Scripts/python.exe -m pip install -r requirements-dev.txt
.venv/Scripts/python.exe -m ruff check .
.venv/Scripts/python.exe -m pytest -q

# Frontend
cd frontend
npm ci
npm run lint && npm run format:check && npm run typecheck && npm run test && npm run build

# Container configuration
docker compose config --quiet
```

`Container CI` builds the API image, starts `api` and smoke-tests it; it sets
`CONTAINER_APP_ENV=development` so the `/openapi.json` route check still applies.
