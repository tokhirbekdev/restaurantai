# RestaurantAI

A marketing workspace for restaurants. RestaurantAI helps teams plan, create, review, and manage campaigns. It is not a POS, ordering, reservation, or restaurant operations system. Campaigns run through eight roles: a Project Manager coordinates six marketing specialists and Quality Assurance reviews the full deliverable bundle.

## Requirements

- Node.js 20 or newer and npm
- Python 3.11 or newer
- PostgreSQL 15 or newer for a persistent shared database, or use the SQLite development default

## Run on Windows PowerShell

From this folder, open two PowerShell windows.

### 1. Backend

```powershell
cd backend
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item ..\.env.example .env
python -m alembic upgrade head
python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

The API is at `http://localhost:8000`; interactive OpenAPI docs are at `http://localhost:8000/docs`. Health check: `http://localhost:8000/health`.

The default provider is `mock`; it creates structured, restaurant-specific example deliverables and clearly records `provider=mock` and `mode=mock`. Mock responses do not represent live research or real AI generation. They make no network calls. Tests always use Mock and do not make paid calls.

To enable OpenAI, set `AI_PROVIDER=openai`, `OPENAI_MODEL=gpt-4o-mini`, and `OPENAI_API_KEY` in `backend/.env`, then restart the API. To use Google Gemini, set `AI_PROVIDER=gemini`, `GEMINI_MODEL=gemini-3.8-flash` (or another supported model), and `GEMINI_API_KEY` there. Both providers keep credentials on the backend and send structured JSON through all eight campaign roles; generated fields are validated before storage. Provider requests may incur charges. With no explicit `AI_PROVIDER`, a single configured provider key is selected automatically; if both provider keys exist, Mock mode is used until you choose one explicitly.

`AI_PROVIDER=mock` forces local Mock mode and makes no network calls; without a key and without an explicit provider, Mock is selected by default. Selecting OpenAI or Gemini without that provider's key returns a configuration error instead of silently falling back. Campaign failures are persisted with completed partial outputs and a failed agent; the campaign detail view offers a retry action. Retry re-runs the entire workflow with the same campaign brief and selected provider.

Apply database migrations with `python -m alembic upgrade head` after setting `DATABASE_URL`. Campaign runs persist their brief, provider/mode, workflow progress, specialist output, and QA feedback.

### Authentication and current data scope

Registration and login create a revocable server-side session and return a signed HS256 JWT as `access_token`; the same JWT is set in an HttpOnly cookie for the dashboard. API clients can send it as `Authorization: Bearer <access_token>`. Both forms use the same database-backed session record, so logout and password changes revoke access. Set `FRONTEND_ORIGIN` to the exact frontend origin (comma-separated for local alternatives). For production, set `APP_ENV=production` and a random `JWT_SECRET_KEY` of at least 32 characters; startup also requires secure cookies. Use HTTPS. `AUTH_COOKIE_SAMESITE=lax` is the default and supports a frontend/API on sibling subdomains using the same scheme. If the frontend and API are on unrelated registrable domains, set `AUTH_COOKIE_SAMESITE=none` with HTTPS; browser third-party-cookie restrictions may still block this deployment shape. CORS is restricted to configured frontend origins and does not replace the request Origin/Referer checks used for CSRF defense.

Restaurant and campaign records are scoped by tenant ownership and authorized restaurant memberships. The ownership migration intentionally leaves records created before account ownership was introduced unassigned; those records remain in the database but are hidden from every account until an administrator maps them to the correct owner. RestaurantAI supports four account roles: Super Admin, Restaurant Owner, Restaurant Admin, and Employee. Restaurant Admin access is granted through an owner-created invitation; workforce memberships can be scoped to a branch and assigned permissions. There is no separate agency-admin role or dedicated workspace-switching feature.

Authentication rate limits are held in process memory and use the connection peer address plus normalized email. They reset on restart and do not coordinate across workers or instances. Behind a reverse proxy, configure trusted proxy handling before relying on the peer address; do not blindly trust client-supplied forwarded headers. Multi-worker or multi-instance deployments need a shared rate-limit store before relying on these limits operationally.

The frontend uses `POST /api/v1/campaigns/async` and `POST /api/v1/campaigns/{campaign_id}/retry/async` so generation runs after the initial response; progress is checkpointed in the database and polled by campaign ID. The synchronous `POST /api/v1/campaigns` and `/retry` routes remain for compatibility. This background execution uses FastAPI in-process tasks, not a durable queue: a process crash can interrupt work, and multi-instance deployments need a shared worker queue. Stale runs can be resumed after the lease timeout.

Campaign API also includes list/detail/run lookup endpoints. Human decisions are recorded append-only at `GET /api/v1/approvals` and `POST /api/v1/approvals/campaigns/{campaign_id}`. Only completed, QA-passing campaigns can be approved; rejected or QA-failed completed work can be rejected. CSV and `.eml` draft downloads are at `/api/v1/approvals/campaigns/{campaign_id}/export.csv` and `/email-draft.eml`. The `.eml` file is never sent. Scratch has no live Google Sheets connector; use CSV import as the fallback until a separately reviewed integration is implemented.

The dashboard exposes database-derived campaign counts, pending approvals, approval rate, recent activity, saved agent deliverables, and campaign measurement plans. The Analytics view does not claim live reach or engagement because no performance APIs are connected. Employees and Tasks provide team invitations, workforce roles, branch access, task assignment, and human approvals. Settings currently shows account/provider-management guidance; user-editable provider settings are not implemented.

For local PostgreSQL development, copy `.env.example` to `.env`, set a local-only `POSTGRES_PASSWORD`, and run `docker compose up -d db` from this folder. In `backend/.env`, set `DATABASE_URL` to `postgresql+psycopg://restaurantai:<your-local-password>@localhost:5432/restaurantai` before running migrations. Keep both values in ignored local environment files. The compose file is a development database only; its published port is not a production deployment configuration. Production deployment files, backup/restore procedures, and a managed queue are still required.

### 2. Frontend

```powershell
cd frontend
npm install
Copy-Item ..\.env.example .env.local
npm run dev
```

Open `http://localhost:3000`. Browser API requests use the same-origin `/api/v1` path and Next.js forwards them to `RESTAURANTAI_BACKEND_ORIGIN` (default `http://127.0.0.1:8000`). This keeps the session cookie first-party while allowing Uvicorn to remain bound to loopback. Set `RESTAURANTAI_BACKEND_ORIGIN` before starting or building the frontend when the backend uses a different origin; set `NEXT_PUBLIC_API_URL` only when intentionally bypassing the frontend proxy.

## Tests and checks

Backend tests: `cd backend; python -m pytest`

Frontend checks: `cd frontend; npm run lint; npm run build`

## Project layout

```text
backend/                 FastAPI application, SQLAlchemy models, schemas, API, Alembic, tests
frontend/                Next.js App Router, TypeScript, Tailwind dashboard
docker-compose.yml       Local PostgreSQL service
.env.example             Safe local configuration template
```

All eight roles are defined in `backend/app/agents/definitions.py`: Project Manager, Market Research, Marketing Strategist, Content Creator, SEO, Social Media, Analytics, and Quality Assurance. The Project Manager is a workflow coordinator, not an extra specialist. OpenAI and Gemini requests happen only in the backend; generated JSON is checked against each agent's required output fields before it is stored. The default Mock mode remains deterministic and local.

### Restaurant profiles, menus, images, and social drafts

Migration `0008_restaurant_menus_social` adds owner-scoped restaurant address, phone, opening hours, status, logo and cover paths, restaurant-specific menu categories and items, and saved social drafts. Apply it with the migration command above. Restaurant cards support search, cuisine filtering, and sorting. The profile page manages categories and items, including price/currency, availability, food photos, and a public customer menu at `/menu/{restaurant_id}` backed by `/api/v1/public/restaurants/{restaurant_id}/menu`. Use **Add sample data** in the directory to add two clearly labeled editable sample restaurants and sample menus; the sample data is illustrative and is not a complete worldwide directory.

Image uploads accept JPEG, PNG, GIF, or WebP up to 8 MB, verify the file signature, preview before saving, and persist under `backend/uploads` for serving at `/uploads/`. Back up this folder with the database. This local filesystem storage is suitable for a single application host; multi-host production needs shared object storage and a coordinated media migration.

Social Media Studio generates food marketing images with Google's official `google-genai` Python SDK, the Gemini Interactions API, and `gemini-3.1-flash-image` (Nano Banana 2). Set `GEMINI_API_KEY` in `backend/.env`; image generation uses this key regardless of the text `AI_PROVIDER` and does not use `OPENAI_API_KEY`. Generated image files persist under `backend/uploads/generated-images`, with owner-scoped metadata in migration `0013_generated_images`. Image delivery requires the signed-in session, and the upload directory must be backed up with the database. Quota, rate-limit, provider, and invalid-image failures return safe messages without provider response bodies or credentials.

Social Media connects Instagram Professional accounts through Instagram Business Login and can separately connect Facebook Pages through the existing Facebook OAuth flow. Tokens are encrypted and kept on the backend. The app supports image previews and human approval, publishes immediately or at a scheduled time, and records the Meta post ID, timestamp, and any API error.

#### Meta Developer setup

1. In the Meta app, set up **Instagram API with Instagram Login** and Business Login. Grant `instagram_business_basic` and `instagram_business_content_publish`. This flow does not use a Facebook Login `config_id`; it opens Instagram's authorization window at `www.instagram.com`.
2. Add this exact Instagram callback URL to Instagram's OAuth redirect URIs: `https://YOUR_API_HOST/api/v1/social/instagram/callback` (local development: `http://127.0.0.1:8000/api/v1/social/instagram/callback`). Set it as `META_INSTAGRAM_REDIRECT_URL`. The older Facebook Page OAuth callback remains `https://YOUR_API_HOST/api/v1/social/meta/callback` (`http://127.0.0.1:8000/api/v1/social/meta/callback` locally), configured with `META_REDIRECT_URL`.
3. Set `META_APP_ID`, `META_APP_SECRET`, `META_INSTAGRAM_REDIRECT_URL`, `META_GRAPH_API_VERSION`, and optionally `META_TOKEN_ENCRYPTION_KEY` in `backend/.env`. If Meta displays separate Instagram Login app credentials, set `META_INSTAGRAM_APP_ID` and `META_INSTAGRAM_APP_SECRET`; otherwise the existing Meta App ID and App Secret are used. Use a stable encryption key for saved tokens; if omitted, the App Secret is used to derive it. Keep the secret private and preserve it across deployments or stored tokens cannot be decrypted. Do not put secrets in `NEXT_PUBLIC_*` variables.
4. For public deployments, set `BACKEND_PUBLIC_URL` to the externally reachable HTTPS backend origin so Meta can fetch uploaded images. The image URL must also be publicly reachable by Meta.
5. Run `python -m alembic upgrade head`. In Social Media, click Connect Instagram, complete Instagram Business Login, create a post with an image, and approve it before publishing or scheduling. Instagram publishing requires a Professional Business or Creator account and the configured permissions; Meta App Review/Advanced Access may be required for users outside app roles.

The Instagram short-lived-to-long-lived token exchange uses Meta's unversioned `https://graph.instagram.com/access_token` endpoint; normal Instagram Graph API requests use `META_GRAPH_API_VERSION`. On callback failures, backend logs report the OAuth stage and safe provider status/type/code fields. Callback query strings are removed from Uvicorn access logs; authorization codes, tokens, secrets, and OAuth state are never included in the diagnostic event.

Meta's review requirements and supported Graph API version can change. Consult [Business Login for Instagram](https://developers.facebook.com/docs/instagram-platform/instagram-api-with-instagram-login/business-login/), [Instagram API with Instagram Login: get started](https://developers.facebook.com/docs/instagram-platform/instagram-api-with-instagram-login/get-started/), and [Meta permissions reference](https://developers.facebook.com/docs/permissions/) before submitting or upgrading an app. Scheduled posts are processed by the backend polling worker; keep the API process running for scheduled delivery. The current scheduler is in-process and should run as a single application worker to avoid duplicate concurrent publishing. Meta credentials, Page tokens, and user tokens are never returned by the API.

### Agent runs, reviews, reservations, and QR menus

The Agent workspace exposes eight product agents (Marketing Strategist, Content Creator, Designer, SEO Specialist, Social Media Manager, Campaign Manager, Data Analyst, Quality Assurance). `POST /api/v1/agents/{slug}/execute` runs one role; `POST /api/v1/agents/workflow` runs all eight in order and stores each status/output, preserving successes when a role fails. Each response is schema-checked. Mock mode is deterministic and labeled; Gemini/OpenAI use the configured server-side provider. Designer results are text prompts only until an image provider is configured.

Migration `0009_operations_ai` adds owner-scoped review, reservation, and AI execution history. Migration `0010_restaurant_contact_gallery` adds restaurant email and gallery references. Apply them with `python -m alembic upgrade head`; they are additive and do not reassign or delete legacy records. New authenticated APIs include `/reviews`, `/reservations`, and `/analytics/summary`. Reviews entered here are manual records; no external review platform is connected. Review response suggestions are drafts and require staff review. Reservation records are local; no booking provider is connected.

The dashboard adds Reviews, Reservations, Menus, and QR Menu navigation. Public QR images are available at `/api/v1/public/restaurants/{id}/qr.png` and point to `/menu/{id}`. Set `FRONTEND_PUBLIC_URL` for the externally reachable frontend origin before printing codes. The browser print dialog can save the QR page to PDF. Uploaded gallery assets are stored alongside other local uploads and must be included in backups.

Run checks from the backend and frontend folders with `python -m pytest -q`, `npm run lint`, and `npm run build`. Meta OAuth and publishing require a configured Meta app; external campaign performance analytics remain unavailable.
