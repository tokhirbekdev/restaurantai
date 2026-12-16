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

Registration and login create a revocable server-side session and return a signed HS256 JWT as `access_token`; the same JWT is set in an HttpOnly cookie for the dashboard. API clients can send it as `Authorization: Bearer <access_token>`. Both forms use the same database-backed session record, so logout and password changes revoke access. `FRONTEND_ORIGIN` accepts exact origins (comma-separated for additional deployments); the backend also allows the production frontends `https://restaurantai-1nh7.vercel.app` and `https://restaurantai-orpin.vercel.app`. For production, set `APP_ENV=production` and a random `JWT_SECRET_KEY` of at least 32 characters; startup also requires secure cookies. Use HTTPS. `AUTH_COOKIE_SAMESITE=lax` is the default and supports a frontend/API on sibling subdomains using the same scheme. If the frontend and API are on unrelated registrable domains, set `AUTH_COOKIE_SAMESITE=none` with HTTPS; browser third-party-cookie restrictions may still block this deployment shape. CORS is restricted to exact allowed frontend origins and does not replace the request Origin/Referer checks used for CSRF defense.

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

Social Media connects Instagram Professional accounts through Meta Unified Login and can separately connect Facebook Pages through the existing Facebook OAuth flow. Tokens are encrypted and kept on the backend; the Instagram connection also stores the client business and system user IDs needed to manage the Unified Login token. Expiration is recorded when Meta returns it, publishing stops when a known token has expired, and the Integrations screen offers reconnect and disconnect actions. The app supports image previews and human approval, publishes immediately or at a scheduled time, and records the Meta post ID, timestamp, and any safe API error. Instagram single-image posts must use JPEG. Generated images are exposed to Meta through short-lived signed URLs and converted to JPEG during publishing. Uploaded images and the backend must be publicly reachable by Meta over HTTPS at publishing time.

#### Meta Developer setup

1. In Meta App Dashboard, use a Business app owned by your app's business portfolio and add the **Manage messaging & content on Instagram** use case. Open **Use cases → Manage messaging & content on Instagram → Customize → API setup with Unified login**. Create a Facebook Login for Business configuration for the Instagram Professional account and choose the **System-user access token** type. Select only the assets and permissions this app needs: `instagram_basic` (account discovery), `instagram_content_publish` (publishing), and `business_management` (required if using Meta's token management API). The configuration ID is not a secret; set it as `META_INSTAGRAM_UNIFIED_CONFIG_ID`. Meta documents that a Business Integration System User token's expiration depends on the configuration; choose a non-expiring token for ongoing publishing where the dashboard allows it, otherwise reconnect before the configured expiry. The app records expiry metadata when Meta returns it and blocks publish after expiry.
2. In that configuration's **Redirect URL**, register the exact backend URI `https://<your-backend-host>/api/v1/social/instagram/callback`. Copy the same exact value into `META_INSTAGRAM_REDIRECT_URL`. Add it to the app's valid OAuth redirect URI list if Meta Dashboard requires it. For local testing, use the actual local callback URL and redirect settings accepted by your Meta app; do not copy the example local origin into production. The separate Facebook Page OAuth callback remains `https://<your-backend-host>/api/v1/social/meta/callback`, configured with `META_REDIRECT_URL`.
3. Configure the Instagram app's privacy policy and other required public app details. Add your own Professional Business or Creator account as an Instagram Tester, accept the invite under Instagram **Settings → Website permissions → Apps and websites → Tester Invites**, and use **Generate access tokens** or the app's Connect Instagram button for a Development mode test. Standard Access is limited to app roles. For restaurant owners who do not have a role on your app, request Advanced Access for the needed permissions through App Review and put the app in Live mode.
4. Set `META_APP_ID`, `META_APP_SECRET`, `META_INSTAGRAM_UNIFIED_CONFIG_ID`, `META_INSTAGRAM_REDIRECT_URL`, and `META_GRAPH_API_VERSION` in `backend/.env`. Set `META_TOKEN_ENCRYPTION_KEY` to a stable random secret in production; if omitted, the App Secret is used to derive it. Keep it private and unchanged across deployments or saved tokens cannot be decrypted. Set `FRONTEND_PUBLIC_URL` to the real frontend origin for callback return. Set `BACKEND_PUBLIC_URL` to the real externally reachable HTTPS backend origin for published image delivery. Do not put secrets in `NEXT_PUBLIC_*` variables. The only frontend setting is `NEXT_PUBLIC_API_URL` (normally `/api/v1`).
5. Run `python -m alembic upgrade head`. In Integrations, connect Instagram and verify the returned username and connected status. In Social Media, create a post, choose Instagram, add a JPEG or generate an image, approve it, then publish or schedule it. Publishing needs a publicly reachable image URL; generated images use temporary signed URLs. Keep the backend scheduler running as one application worker for scheduled delivery.

Unified Login authorization uses the Meta app ID, configuration ID, redirect URI, response type, and single-use signed state. The server exchanges the returned code using the Meta app ID and secret, then requests `/me?fields=id,client_business_id` and `/me/assigned_instagram_accounts?fields=id,username`. The encrypted token, explicit expiry when returned, client business ID, system user ID, and Instagram account ID are stored server-side. The current expiration policy blocks publishing after expiry and asks the owner to reconnect; token rotation through the Business Integration System User Access Token Management API is not automated. On callback failures, backend logs report the OAuth stage and exception type without including codes, tokens, secrets, or OAuth state. Callback query strings are removed from Uvicorn access logs.

Meta's review requirements and supported Graph API version can change. Check Meta's official [Unified Login setup](https://developers.facebook.com/documentation/instagram-platform/instagram-api-with-unified-login/get-started), [authentication and token expiration guide](https://developers.facebook.com/documentation/instagram-platform/instagram-api-with-unified-login/authentication), [content publishing guide](https://developers.facebook.com/documentation/instagram-platform/content-publishing), and [Unified Login permissions](https://developers.facebook.com/documentation/instagram-platform/instagram-api-with-unified-login/permissions) before submitting or upgrading an app. Scheduled posts are processed by the backend polling worker; keep the API process running for scheduled delivery. The current scheduler is in-process and should run as a single application worker to avoid duplicate concurrent publishing. Meta credentials, Page tokens, and user tokens are never returned by the API.

### Agent runs, reviews, reservations, and QR menus

The Agent workspace exposes eight product agents (Marketing Strategist, Content Creator, Designer, SEO Specialist, Social Media Manager, Campaign Manager, Data Analyst, Quality Assurance). `POST /api/v1/agents/{slug}/execute` runs one role; `POST /api/v1/agents/workflow` runs all eight in order and stores each status/output, preserving successes when a role fails. Each response is schema-checked. Mock mode is deterministic and labeled; Gemini/OpenAI use the configured server-side provider. Designer results are text prompts only until an image provider is configured.

Migration `0009_operations_ai` adds owner-scoped review, reservation, and AI execution history. Migration `0010_restaurant_contact_gallery` adds restaurant email and gallery references. Apply them with `python -m alembic upgrade head`; they are additive and do not reassign or delete legacy records. New authenticated APIs include `/reviews`, `/reservations`, and `/analytics/summary`. Reviews entered here are manual records; no external review platform is connected. Review response suggestions are drafts and require staff review. Reservation records are local; no booking provider is connected.

The dashboard adds Reviews, Reservations, Menus, and QR Menu navigation. Public QR images are available at `/api/v1/public/restaurants/{id}/qr.png` and point to `/menu/{id}`. Set `FRONTEND_PUBLIC_URL` for the externally reachable frontend origin before printing codes. The browser print dialog can save the QR page to PDF. Uploaded gallery assets are stored alongside other local uploads and must be included in backups.

Run checks from the backend and frontend folders with `python -m pytest -q`, `npm run lint`, and `npm run build`. Meta OAuth and publishing require a configured Meta app; external campaign performance analytics remain unavailable.
