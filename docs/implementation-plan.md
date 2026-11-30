# RestaurantAI implementation plan

## Existing system inspection (2026-11-11)

- Product app: FastAPI + SQLAlchemy + Alembic backend and Next.js App Router frontend. The legacy root JSON demo is a separate application and must remain intact.
- Authentication uses account-scoped database sessions, signed tokens, password hashing, and owner filters on restaurant/campaign APIs. Existing migrations are 0001–0008; legacy unowned restaurant rows are intentionally retained.
- Existing persistence includes users/sessions, restaurants, campaigns with checkpointed multi-agent outputs, append-only campaign approvals, menu categories/items, and social drafts.
- Existing AI providers are backend-only Gemini, OpenAI, and deterministic Mock. Campaign workflow currently coordinates Project Manager, Market Research, Marketing Strategist, Content Creator, SEO, Social Media, Analytics, and Quality Assurance, with partial checkpoints. Image upload validates image signatures and size and stores references locally.
- Existing UI includes overview, restaurant directory/profile editing, campaign workflow and approvals, content drafts, reports, analytics, settings, and public menu. Instagram/Facebook publishing is explicitly unconfigured. Analytics currently derives campaign and restaurant metrics from the database.
- Current worktree contains user changes in both root and product app; these will be preserved.

## Safe implementation sequence

1. Preserve existing code/data; use additive Alembic revisions only and verify migration SQL before applying it to any configured database.
2. Add persistent owner-scoped reviews, reservations, AI execution history, campaign lifecycle/content fields, and useful workflow analytics. Add CRUD and validation at authenticated API boundaries.
3. Harden restaurant/menu/media lifecycle, ordering, public menu/QR assets, social status/draft actions, and CSV reporting while retaining existing routes.
4. Add eight separately instructed, schema-validated agent actions plus a checkpointed coordinated workflow. Store each execution, provider, status, and output; keep external image creation and Meta publishing explicitly unavailable unless configured.
5. Integrate each product area into the existing responsive frontend, preserving current campaign, restaurant, menu, approval, and authentication flows.
6. Add targeted API tests, run the backend suite, lint/build the frontend, check Alembic heads and health, and report any checks blocked by local dependencies or credentials.

## Remaining gaps and verification limits

- Restaurant email/gallery persistence, owner-scoped image deletion, QR PNG downloads, review/reservation management, eight product agent endpoints/history, campaign CRUD endpoints, and dashboard navigation are implemented. Menus are still edited in the restaurant profile. QR print uses the browser print dialog.
- Campaign edit/delete APIs exist, but the existing Campaigns UI does not yet expose complete edit/delete controls. Campaign date-range filtering and PDF export endpoints are not implemented.
- The eight product agents execute individually and through a sequential workflow; workflow results are returned after completion, with each execution checkpointed. The campaign generator retains its existing Project Manager/Market Research pipeline separately.
- Four account roles (Super Admin, Restaurant Owner, Restaurant Admin, and Employee), restaurant invitations, branch-scoped permissions, workforce tasks, and approval gates are implemented. There is no separate agency-admin role or dedicated workspace-switching feature. Meta OAuth and generated images are implemented but require credentials/configuration. Live publishing and performance analytics, external review and reservation imports, billing, and a durable job queue require additional implementation and/or credentials.
- A clean SQLite migration upgrade and integrated local HTTP workflow were verified. The configured application database was intentionally not migrated. Windows browser capture timed out twice, so no visual browser walkthrough was verified.
