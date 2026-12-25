# ZTIN v0.8 — Local Docker and integration acceptance

The chosen scope is **local Docker only**, **Stripe sandbox only**, and provider setup instructions until authorized accounts exist. No public production deployment or real payment has been made.

## 1. Run on Windows

Start Docker Desktop as your normal Windows user, stop an existing Uvicorn process with Ctrl+C, then from `ztin-mvp`:

```powershell
git pull origin main
Copy-Item .env.local.example .env.local
docker compose config --quiet
docker compose up --build -d
docker compose ps
Invoke-RestMethod http://127.0.0.1:8001/api/health
```

Only copy the example once; never overwrite an existing credential file. The local container binds to localhost port 8001 and uses a **separate persistent volume**. Existing Windows SQLite data is not automatically migrated. Do not delete the old data or run `docker compose down -v` if you need the container database.

Open `http://127.0.0.1:8001`, create or sign in to your container-local account, save the recovery code, register a website and load the illustrative demo if desired.

## 2. Provider setup

### Google Analytics and Search Console
1. Create or select your Google Cloud project. Enable Google Analytics Data API and Search Console API.
2. Configure OAuth consent and create a web application client. Request only authorized read-only scopes: `https://www.googleapis.com/auth/analytics.readonly` and `https://www.googleapis.com/auth/webmasters.readonly`. Obtain a refresh token using a consent flow for your own authorized account. Google's OAuth documentation explains offline access and refresh tokens.
3. In ZTIN Portfolio management save the numeric GA4 property ID and the matching Search Console property, such as `sc-domain:example.org` or `https://example.org/`. Check the selected site id via the authenticated `/api/sites` API.
4. For one-time pulls, use your temporary OAuth access token directly in Connections. ZTIN does not store the token. Select the correct report period.
5. For automated sync, set the per-site client ID, secret and refresh token in `.env.local` using the variable names in the example (replace SITE_ID with the actual numeric site id). Keep the file private, never paste tokens in chat, and do not reuse the same secrets with an unrelated database or account.

### Ahrefs and Similarweb
1. Obtain authorized API access from the corresponding account. API availability and charges depend on subscription and quotas.
2. For manual pulls, use Connections and the authorized API key. Ahrefs accepts one snapshot date and reports estimated monthly organic visits; Similarweb requires complete calendar months and reports worldwide monthly estimates.
3. For recurring reads, set `ZTIN_SITE_<id>_AHREFS_API_KEY` and `ZTIN_SITE_<id>_SIMILARWEB_API_KEY`. Enable the schedule only after approving possible API usage costs.

Set `ZTIN_SYNC_WORKER=1` in your local env file, then recreate the container with `docker compose up -d --force-recreate`. Use Scheduled analytics to enable a provider and interval; GA4 and Ahrefs use the previous day's report/snapshot, Search Console uses three days ago, Similarweb uses the previous closed month and a 28-day minimum interval. Verify the job status and imported report in Analytics. Disable schedules or unset the worker flag to stop new pulls. This is a single-process local worker, not a distributed queue service. Failed jobs wait for their next configured interval.

Reference: [Google OAuth offline access](https://developers.google.com/identity/protocols/oauth2/web-server), [GA4 Data API](https://developers.google.com/analytics/devguides/reporting/data/v1), [Search Console query API](https://developers.google.com/webmaster-tools/v1/searchanalytics/query), [Ahrefs metrics API](https://docs.ahrefs.com/en/api/reference/site-explorer/get-metrics), [Similarweb visits API](https://developers.similarweb.com/reference/visits).

## 3. Stripe test subscription

1. In your Stripe sandbox, create a test product with a recurring test price. Obtain a test secret key (sk_test_ or rk_test_) and price ID. No live key is accepted.
2. Install Stripe CLI, authenticate to the sandbox and run `stripe listen --forward-to localhost:8001/api/billing/webhook`. Copy its webhook signing secret into the private env file, with the test key and test price ID.
3. Recreate the local container so the new environment is loaded.
4. Open Usage & Budget and choose Open Stripe test checkout. Use Stripe's test payment details, never a real card. Test checkout and management URLs are restricted to official Stripe hosts. The server verifies HMAC signatures and rejects live events; webhook events are idempotent. A browser return alone does not mark checkout paid.
5. Check your sandbox dashboard and ZTIN billing status. If the customer portal is not configured, enable its sandbox configuration in Stripe.

[Stripe Checkout](https://docs.stripe.com/payments/checkout) · [Stripe webhook signatures](https://docs.stripe.com/webhooks/signature) · [Stripe testing](https://docs.stripe.com/testing).

## 4. Agency workspace and AI

Invite a separately registered account to a specific owned website using a private one-time invitation, valid for 24 hours. Viewers can read shared observation reports; planners can also submit proposals to the owner. The owner approves/rejects proposals and revokes memberships. Existing private portal records remain account-scoped. This is site-level collaboration, not a complete corporate IAM hierarchy.

Local growth workflows work without an AI key. Optional AI mode uses OpenAI Responses with constrained structured output. Configure a valid model ID and API key in the private env file, authorize sharing aggregate source metrics and expect API usage costs. No website credentials, personal visitor records or raw evidence text are sent. All plans require exact-hash review and are exported for human execution; no automatic publishing or fabricated visits.

## 5. Verification checklist

- Run core tests from the Windows venv: `python -m unittest discover -s tests -v`.
- Run the three HTTP ASGI tests on the normal unrestricted host: set `$env:ZTIN_HTTP_TESTS="1"`, then run the same command. The test harness stalled inside the managed execution environment and was stopped.
- Docker Compose syntax validated, but Docker daemon access was denied during assistant testing. Execute the build on your normal Windows account and confirm health response.
- Browser: verify homepage, registration, login, dashboard, portfolio, scheduled analytics, Stripe sandbox, agency invitation and growth workflows on desktop and mobile. Do not report production readiness before live verification.
- Credentials/consent unavailable: live provider reports, token refresh, actual Stripe sandbox payments and actual AI calls remain unverified. Mocked core tests validate key behaviors, not real provider outcomes.
