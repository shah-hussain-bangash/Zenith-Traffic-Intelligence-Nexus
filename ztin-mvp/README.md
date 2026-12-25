# ZTIN 0.1 — End-to-End Local MVP

This runnable prototype implements the local data-to-recommendation workflow: website registry, illustrative demo or manually imported source observations, separate observed/estimated/synthetic metrics, rule-based opportunity analysis, exact-hash approval/rejection, approved plan export and activity audit history. It uses FastAPI, SQLite and a responsive vanilla web UI. It is not a live traffic generator, deployed enterprise platform, or connected SEO/AI service.

## Run in Visual Studio Code on Windows

```powershell
git clone https://github.com/shah-hussain-bangash/Zenith-Traffic-Intelligence-Nexus.git
cd Zenith-Traffic-Intelligence-Nexus\ztin-mvp
code .
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn ztin.app:app --host 127.0.0.1 --port 8000
```

Open http://127.0.0.1:8000, click **Sign up free**, save the one-time recovery code, then enter your portal and click **Load demo**. On Visual Studio, open the folder using Python development support and run the same terminal commands. Swagger API reference: http://127.0.0.1:8000/docs. Stop with Ctrl+C.

## Version 0.3 customer journey

- Public homepage with feature, workflow, free-plan and FAQ sections.
- Free local registration, session-based login/logout, recovery-code password reset and authenticated password change.
- Account-scoped portal, website records, metrics, recommendations, campaign plans, report downloads and activity history.
- Campaign planning states: planned, in progress, paused, completed and cancelled. Dates are planning metadata; no automatic campaign scheduling or external delivery.
- First local account is administrator. The admin screen can list and enable or disable other local accounts; administrators cannot disable themselves.
- Provider connections are visibly unconnected; manual report imports are supported. Domain ownership verification, live OAuth, paid subscriptions and real campaign delivery remain pending.
- **Data preservation:** version 0.3 uses a new database `data/ztin-v03.db`. Existing `data/ztin.db` remains unchanged. Previous local records are not migrated or assigned silently; create a free account and import your authorized records again.
- Save the recovery code securely. No email delivery or email verification is configured. Run only on localhost; this is not production authentication or a publicly deployable service.

## Version 0.4 user experience

- Refined public homepage with distinct light SaaS design, dark product preview and explicitly labelled illustrative values.
- Responsive public navigation, shared browser-local logo across homepage, authentication and portal, and password visibility control.
- Dedicated, directly navigable portal views: overview, registry, analytics, growth studio, campaigns, connections, reports, account, authorized admin and activity.
- Website and observation search; campaign-status filtering; persistent active-site selection during navigation.
- No backend provider or traffic delivery capabilities have been added or claimed. Live browser rendering and visual QA remain pending; core workflow tests and JavaScript/DOM checks passed.

## Verify

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

The default suite exercises core route/business workflow functions without a socket. For the separate HTTP/ASGI integration suite on an unrestricted development machine, set `$env:ZTIN_HTTP_TESTS="1"` before running the test command. A successful core test does not prove a live server or browser integration.

## Workflow

1. Load illustrative data or register a website locally (registration does not verify ownership; no remote requests occur).
2. Manually import an authorized source observation with period and evidence. Demo sites cannot mix with imported data.
3. View latest observations and their kinds independently; the dashboard does not combine distinct units or estimates.
4. Analyze the selected site; recommendations use deterministic rules and evidence, not an LLM or search-ranking prediction.
5. Approve or reject the exact proposal hash. An approved plan can be exported as JSON for human review, never automatically published.
6. Review local activity history. SQLite data persists in ignored `data/ztin.db`.

## Boundaries and next steps

- Local development only. Account-scoped records and sessions are implemented; production identity, organization tenancy, verified ownership, live provider APIs, LLM integration, external publisher, synthetic testing worker, billing and cloud deployment are not yet implemented. Do not expose this server publicly.
- Imported values are user-supplied observations, not independently verified traffic. Synthetic values are classified separately. Demo data is clearly labelled and cannot be appended to via import.
- Replace the rule-based evaluator with reviewed typed agent workflows, implement verified ownership and scoped read-only provider adapters, then independently test authorization, staging, publishing and rollback before production.
- No automated or fabricated audience acquisition, fake search clicks, or analytics manipulation.



## Version 0.5 visual identity

- Two original AI-generated images: Dubai skyline and analytics workspace, self-hosted as optimized JPEGs.
- Responsive homepage imagery, workflow feature, account and portal branding; images are illustrative, not actual analytics evidence.
- Assets served through the existing allowlisted static endpoint with binary JPEG responses. Existing account data and workflow remain unchanged.

## Version 0.6 enterprise operations

- Additive SQLite schema: existing accounts, sites, observations and campaign plans remain in the same database.
- Portfolio CSV import (name,url; up to 500), client groups and provider reference fields. References do not verify ownership or connect providers.
- Audience CSV import (date,segment,value; up to 2,000 rows, one source/metric/dimension at a time), date filtering, daily/segment charts and CSV export. Imports are user supplied, not independently verified. Demo trend reconciles to the existing 920-session fixture.
- Campaign wizard with objective, audience, dates, target, budget and optional UTM link. Targets are goals; campaign execution stays manual.
- Usage metrics, budget allocation calculator, local support log, site-scoped revocable API keys, sign out all sessions and portal theme switch.
- Public solution cards, budget calculator and consistent original imagery.
- No production email verification, MFA, OAuth, automatic report sync, live payments, multi-user agency tenant sharing, automated acquisition, or independent real-world verification. Support tickets are local records only.
- All new controls are local MVP workflows; live browser acceptance and three opt-in HTTP integration tests remain pending. Seven core tests passed.

## Version 0.7 — New visual identity, provider connections and identity security

- Original ivory/plum/terracotta public website and portal, light theme by default (dark remains selectable), original local visual assets, updated authenticated screens.
- On-demand read-only provider adapters: GA4 sessions (numeric property and exact hostname filter); final Search Console clicks/impressions (matching property); Ahrefs monthly estimate snapshot; Similarweb worldwide monthly estimates. Use an authorized short-lived access token or provider API key for each request. GA4 and Search Console property references are saved in Portfolio. The key is removed from the form after use and not persisted. Provider quotas or costs may apply. No automatic OAuth refresh or recurring synchronization.
- Optional authenticator MFA: generate manual setup key, add to an authenticator app, confirm a six-digit TOTP code, sign in again. Login rejects reused codes. Recovery resets MFA. The setup secret is stored in local SQLite, so production encryption and independent review remain necessary.
- Optional email verification via SMTP over implicit TLS. Set environment variables ZTIN_SMTP_HOST, ZTIN_SMTP_PORT (default 465), ZTIN_SMTP_FROM, and if necessary ZTIN_SMTP_USER and ZTIN_SMTP_PASSWORD before starting the server. Do not commit secrets. If not configured, the email-send control is disabled. Verification is optional; existing accounts are preserved.
- Provider requests have fixed HTTPS endpoints, no redirects, and do not trigger any external traffic creation. The reporting API remains distinct from real acquisition outcomes. Live provider and SMTP access are not verified without your credentials. Mocked adapter and security tests passed.
- Live checkout, multi-user organizations/agency permissions, externally executed AI acquisition workflows and public production deployment are still pending. Local preview only.

Official provider documentation:
- https://developers.google.com/analytics/devguides/reporting/data/v1/rest/v1beta/properties/runReport
- https://developers.google.com/webmaster-tools/v1/searchanalytics/query
- https://docs.ahrefs.com/en/api/reference/site-explorer/get-metrics
- https://developers.similarweb.com/reference/visits

### Optional local container run

Stop the existing server on port 8001, then run docker compose up --build from ztin-mvp. The compose file binds the service to localhost and uses its own named data volume. This is a separate database; it does not migrate your existing Windows data. Container build was not run in this session. Do not expose publicly.

## Version 0.8 local enterprise operations

- Durable opt-in synchronization scheduler with per-site environment-only credentials, Google OAuth refresh, lease, persistent job status, and clearly separated provider metrics.
- Stripe test-mode Checkout, signed webhook events, replay protection, subscription status and test customer portal. No live key or real payments. Complete sandbox setup and tests require your Stripe account.
- Site-scoped agency invitations, viewer/planner roles, revocation, report access and owner review of proposals.
- Local evidence-based growth workflow plus optional OpenAI structured-response adapter, exact-payload approval and manual export. No automatic external publishing or simulated audience acquisition.
- Local Docker Compose optional .env.local configuration, persistent independent volume and loopback binding. Follow SETUP-LOCAL.md for exact setup and acceptance steps.
- 15 core tests passed, including mocked report sync and Stripe checkout/webhook processing. Three HTTP ASGI tests were attempted but stalled in the managed environment and remain opt-in. Docker config validated; daemon permission denied. Browser acceptance and live provider/Stripe/AI tests are pending. No public deployment requested.
