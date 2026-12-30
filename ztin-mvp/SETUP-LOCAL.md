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


### Recommended private local setup (no OAuth Playground tokens to copy)
If credentials or tokens were exposed, first revoke ZTIN's Google Account grant and rotate the client secret. Do not reuse exposed credentials. In the existing Google web OAuth client, add the exact authorized redirect URI `http://127.0.0.1:8765/oauth/callback`; the helper uses a temporary loopback listener on your PC. Keep the app's GA4 and Search Console read-only scopes and authorized test user. In the signed-in ZTIN portal, register the site, save the real GA4 property ID and matching Search Console property in Portfolio, and find the numeric ZTIN site ID at `http://127.0.0.1:8001/api/sites` (not the GA4 property ID).

From `ztin-mvp` on Windows run:
```powershell
.\.venv\Scripts\python.exe tools\connect_google.py
```
If your local Python is available without a venv, use `python tools/connect_google.py`. Enter the numeric site ID, client ID and **fresh** client secret at the private prompts. Select the authorized Google account in the browser and approve the two read-only scopes. Do not share screenshots of OAuth callbacks, secrets, tokens, or the private env file. The one-time callback uses state and PKCE; the helper saves the refresh token with provider-specific names in `.env.local` without displaying it. It sets the local worker flag, preserves other env settings and does not enable schedules for individual providers. Existing target-site OAuth credentials are replaced. The local file is gitignored; restrict access to your PC account. For sustained use, note that external Testing-mode refresh tokens expire after seven days.

Recreate the local container using the same network options as your existing deployment (e.g. where the network override exists):
```powershell
docker compose -f compose.yaml -f compose.ztin-network.yaml up -d --force-recreate
```
Select the website and enable GA4 / Search Console in Scheduled analytics. Confirm job status and the imported observations; a token exchange alone does not prove property/report access. Do not publish configuration or credentials. The helper is tested with offline mocks; a live callback and report pull need operator verification.

### On-demand historical Google reports

With local Google credentials configured, open Scheduled analytics, select the website and use Google report retrieval. Choose GA4 or Search Console, authorize the request and click Sync now for the latest scheduled day, or choose a start and end date and click Import historical report. The result reports new observations, existing duplicate periods, or an empty provider response. Historical windows are aggregate reports (not daily series); do not add overlapping windows. Existing records and scheduled settings remain unchanged. The server uses only the selected site's configured credentials.

### Share one Google authorization across explicitly approved websites

Keep the existing Google credentials on the source website. Register the additional websites, save each site's own GA4 property ID and Search Console reference, and check their numeric IDs and account_id in /api/sites while signed in. In the existing private .env.local file, add the following example for ZTIN account 1, source site 1 and approved target sites 2 and 3 (replace all IDs with actual values):

```dotenv
ZTIN_GOOGLE_SHARED_ACCOUNT_1_SOURCE_SITE_ID=1
ZTIN_GOOGLE_SHARED_ACCOUNT_1_TARGET_SITE_IDS=2,3
```

Do not overwrite the existing file or add credentials to GitHub. Recreate the local container using the existing compose and network override. Under Scheduled analytics select a target website and check whether its Google provider status shows shared credentials loaded; use Sync now before enabling its schedule. Each target must belong to the same account as the source, be explicitly listed, and be a non-demo site; credentials configured directly on a target take precedence. No wildcard, transitive sharing, or sharing with other ZTIN accounts is allowed. Removing a target from the list and recreating the container removes shared access for that target. The Google account itself must have access to each target's actual analytics property. Discovery and bulk automatic property matching are not included in this update.

### Analytics dashboard

Open Analytics for the selected website. The headline cards show the latest stored measured report for each metric and its exact window, not a total of overlapping reports. The date filter is anchored to the newest saved report date and includes only entire reporting periods. The daily chart uses only daily observations; missing days are shown as gaps. Search visibility uses matching click and impression windows and omits CTR when there are no impressions. To populate the daily chart, select GA4 or Search Console, set historical dates and authorize Retrieve daily report. The read-only API returns daily values using existing local credentials without inventing missing dates or overwriting existing reports. Daily and aggregate observations can overlap, so do not sum them.

### Advanced audience and acquisition reports

In Analytics, scroll to Audience & acquisition, select a start and end date (up to 91 calendar days ending no later than yesterday), authorize and click Retrieve audience report. A single read-only GA4 batch retrieves totals, acquisition channels, country, device category and landing page sessions. The selected website's exact hostname and saved property are used for every request. The dashboard displays the latest stored successful snapshot and its exact reporting window; it is separate from the daily observation chart and is refreshed only on request. The device chart uses returned category shares; top segment lists show only returned rows and label provider limits. Missing totals remain unavailable rather than assumed zero. Export CSV downloads the displayed aggregate snapshot; it does not export tokens or visitor-level data. City, real-time and Search Console keyword reports are not included in this phase.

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

### Realtime visitor intelligence
In Analytics, authorize the property-wide realtime report and select Retrieve real-time report. The 30-minute window includes every website or app tracked by the selected GA4 property (realtime cannot filter hostname). Optional five-minute refresh runs only while Analytics is visible; it stops on navigation, website change, authorization removal or error. Requests are throttled to one per minute per website in the local process. Three read-only requests return totals, top country/city rows and minute event counts; missing rows are not invented. Realtime results are transient and not mixed with historical observations.

### Organic search intelligence
Select a registered website with a matching authorized Search Console property. In Analytics, choose up to 91 days ending at least three days ago, authorize the read-only request, and select Retrieve SEO report. The cards use property totals from final web search data; the charts show up to 20 query and page rows returned by Google, not exhaustive rankings. Switch between clicks and impressions. Query and page rows remain transient; property totals and report dates are saved locally for exact-period portfolio comparison. Reports do not modify observations, GA4, or the website. Empty responses are shown as missing, not fabricated data.

### Global audience intelligence
Retrieve a new audience report to populate the world map and traffic source/medium, city, browser and OS charts. The hostname-filtered GA4 audience report runs in batches of at most five; an incomplete batch does not replace a saved snapshot. Existing saved reports remain usable but lack the new breakdowns until refreshed. Country sessions are aggregate, not precise visitor locations; unreported areas are not interpreted as zero and tiny territories may only appear in the country list. Map geometry is bundled locally, derived from public-domain Natural Earth 1:110m admin-0 country data (https://github.com/nvkelso/natural-earth-vector/blob/master/geojson/ne_110m_admin_0_countries.geojson); no external map provider or API key is required. Boundaries are generalized and do not imply an official territorial position.

### Traffic quality intelligence
Retrieve a fresh audience report to populate engaged sessions, bounce rate, views per session, source and channel quality tables, and the equal-length immediately preceding period comparison. The 13 reports run in three batches (5, 5, 3); a failed or malformed batch does not overwrite the saved report. Previous zero or missing baselines are not invented, and comparisons are withheld if totals carry provider limitations. Review indicators use a local minimum sample of 20 sessions, engagement rate below 20 percent, and average engagement below five seconds; they are not fraud or bot scores. Review raw acquisition, tracking and page performance before drawing conclusions. CSV export includes current and prior totals and acquisition quality metrics.

### Portfolio intelligence
Open Portfolio management and choose an exact date range (maximum 91 days). Retrieve audience reports for each site using the same dates; retrieve organic search reports ending at least three days ago to save Search Console property totals. The comparison reads local saved snapshots only, excludes demo websites, checks the current GA4 property/hostname and Search Console property, and never substitutes another period or missing values. Existing SEO reports retrieved before this update must be retrieved again; query and page detail is not stored. Results include configuration status (not proof of live provider authorization), scheduled observation sync status, exact-period ranking, filtering, 25-row pages, and CSV export of filtered rows. Refresh the comparison after retrieving reports. Session sums are site counts, not unique users. Scheduled sync does not yet refresh these advanced snapshots.

## Website QA execution (opt-in)

Website QA uses identifiable HTTPS HEAD requests only, without browser scripts, cookies, GA4/GSC events or organic traffic simulation. For websites you have permission to monitor, set `ZTIN_QA_WORKER=1` and `ZTIN_QA_ALLOWED_HOSTS=example.com` (comma-separated exact HTTPS hostnames) in your existing untracked `.env.local`. Recreate the Docker container. In Campaign Management choose a Website QA plan with 1–24 checks in a current/future Dubai calendar window of up to seven days, then select Schedule QA and confirm authorization. Refresh status and open Check results to see HTTP status, latency and outcomes. Requests run no more than once per five minutes per hostname, with no redirects or retries of interrupted attempts; a check already in flight may finish after pause/stop. Results are stored separately from acquisition metrics. End dates are inclusive in Dubai time.

## Organic Facebook Page publishing (opt-in)

Configure your own approved Facebook Page application and Page access token with permissions required by the Page Feed publishing API (https://developers.facebook.com/docs/graph-api/reference/page/feed/). Set the supported Graph API version in ZTIN_FB_GRAPH_VERSION and the exact site-specific Page ID and token (e.g. ZTIN_SITE_2_FB_PAGE_ID and ZTIN_SITE_2_FB_PAGE_TOKEN) in untracked .env.local. Set ZTIN_SOCIAL_WORKER=1 and recreate Docker. Keep secrets outside chat, source control, and screenshots. Create an Organic social campaign whose dates include the intended publication time. Prepare one useful post, save it, review the exact message, Page ID, generated Facebook UTM link and Dubai schedule, then explicitly approve. The worker posts through the official Page Feed API, never generates browser visits, and limits publication to one post per Page per rolling 24 hours. A provider post ID indicates publication, not actual visitors. Refresh status after the scheduled time. Unknown outcomes are not retried; reconcile manually on Facebook. Expired or changed configurations are blocked. GA4 measures genuine visitors separately.

## Automated test page visits (HTTPS GET)

To test full homepage responses on an authorized registered website, set ZTIN_QA_WORKER=1, add its exact host to ZTIN_QA_ALLOWED_HOSTS, and set ZTIN_QA_PAGE_VISITS=1 in .env.local. Recreate Docker. Select Website test visits, choose the registered site, enter 1–24 planned test visits and a Dubai date window of up to seven days, then save and explicitly authorize Schedule test visits. A single identifiable HTTPS GET is made per attempt, at least five minutes apart per host shared with HEAD checks. There are no redirects, cookies, scripts, subresource loads, GA4 events or simulated human behavior. A bounded HTML body sample (512 KiB maximum), page title, HTTP status and header latency are stored separately from acquisition data. HTML inspection is not browser rendering or proof that analytics tags fired. Stop or finish any existing HEAD job for the same host before scheduling a GET job. Check results and optional auto-refresh display actual test outcomes. Existing HEAD jobs remain HEAD-only.

### Dedicated local GA4 browser QA lab
Create a separate QA-only property and web stream in GA4; never use an existing production property or its measurement ID. Set ZTIN_QA_GA4_ENABLED=1, ZTIN_QA_GA4_ACCOUNT_ID to your local ZTIN account ID, ZTIN_QA_GA4_PROPERTY_ID (numeric) and ZTIN_QA_GA4_MEASUREMENT_ID (G-...). Rebuild Docker, sign in and open /qa-lab on 127.0.0.1:8001. Review IDs, confirm authorization and run one debug event. Check ztin_qa_check in the dedicated property's DebugView. No API secret is needed. The authorization is rate-limited to one per five minutes; Google's receipt is not independently verified. This does not send page-view requests or deliver audience traffic.

### Scheduled offline browser outline QA
Use a new Website test visits plan with an authorized allowlisted HTTPS homepage and 1–24 checks. Set ZTIN_QA_BROWSER_SNAPSHOT=1 (also requires QA worker and page visits enabled). Add `-f compose.qa-browser.yaml` to your normal Docker Compose build/up command to install optional Chromium. Choose Schedule browser outline QA. Each run uses one identifiable GET, then renders an escaped text/heading outline offline in a clean script-disabled browser. Remote images, styles, scripts, cookies and URLs are not loaded. This tests sampled content structure, not original visual appearance, client-side app behavior or human visits. The browser requires OS support for its sandbox; if missing, the job records browser_error rather than weakening isolation. No analytics events are sent.


### Browser session QA lab — phase 1
Enable ZTIN_QA_BROWSER_SESSIONS=1 and use the browser-enabled Docker image with Chromium sandbox support. Sign in and open /qa-lab. Pick desktop or mobile, authorize one fixture session, and review the durable check results. The fixed fixture executes trusted JavaScript and checks local navigation, interaction and viewport fit in a fresh offline context. The global cooldown is five minutes; no remote website, external asset or analytics request is made by the worker. This is not a scheduled audience service. Independently, ZTIN_QA_GA4_PAGEVIEW_ENABLED=1 enables one explicitly authorized page-view diagnostic from the local operator browser using the already configured dedicated QA-only GA4 property. Verify its actual receipt in DebugView; it may also produce test session events, and a callback is not proof of receipt. Never configure production tracking IDs. Neither diagnostic contributes to reported website audience metrics.

### Automated browser QA session scheduler — phase 2

Keep the existing browser-enabled image and Chromium sandbox configuration. Add `ZTIN_QA_BROWSER_SCHEDULER=1` to your existing untracked `.env.local` alongside `ZTIN_QA_BROWSER_SESSIONS=1`, then rebuild/recreate with your existing Compose files. Sign in and open `http://127.0.0.1:8001/qa-lab`. Select desktop/mobile, a five-minute-or-longer interval and 1–12 attempts, explicitly authorize the schedule, and select Create schedule. The first run is eligible immediately; later attempts are spaced from the actual start time. Use Refresh results or automatic status refresh, and pause/resume/stop as needed.

Each schedule expires after 24 hours and is limited to one active/paused plan per account. A service-wide rolling daily maximum of 24 scheduled attempts and the existing shared five-minute cooldown apply. Missed slots are never replayed; failed and interrupted attempts consume the attempt budget. A restart preserves job state/results; stale reservations are marked interrupted after five minutes. Pause/stop prevents further starts, not completion of an already claimed attempt. Turning the scheduler off prevents new scheduled work. The local app worker polls every 15 seconds when enabled. The browser fixture does not load external websites or scripts or send analytics events. Manual dedicated GA4 diagnostics and optional explicitly authorized schedule-summary telemetry remain separate.

Architecture: authenticated local QA lab → validated schedule API → SQLite schedules and session reservations → worker tick (atomic claim and cooldown) → existing sandboxed offline fixture → durable results → account-scoped dashboard. End-to-end scheduled Chromium acceptance on the target Docker host is required after installing the update; tests exercise the scheduler with a mocked browser runner.

#### Accelerated local acceptance profile

For a short offline acceptance test, set `ZTIN_QA_BROWSER_FAST_TEST=1` in the untracked local environment and recreate the container. With both browser session and scheduler flags enabled, the minimum shared browser interval is two minutes rather than five. Stop an existing schedule and create a new two-minute schedule with two or three attempts. The fixture, sandbox, global daily cap, finite schedule budgets and GA4 separation remain unchanged. Set the flag to 0 and recreate to restore the default five-minute limit; any persisted shorter schedule will respect the restored shared cooldown. Stale reservation recovery remains five minutes.

### Optional GA4 QA schedule-result telemetry

In the separate QA-only property's web stream, create a Measurement Protocol API secret. In your untracked local environment set `ZTIN_QA_GA4_TELEMETRY=1` and `ZTIN_QA_GA4_API_SECRET` to that secret, leaving the dedicated property, measurement and account IDs unchanged. Never paste the secret into chat or commit it. Recreate the container. In /qa-lab create a NEW finite schedule and tick both the local QA and optional summary authorization checkboxes after reviewing the exact QA property and measurement ID.

A completed authorized schedule can transmit ONE custom `ztin_qa_schedule_result` event, with actual pass/fail counts, viewport, schedule reference and average execution duration. No page views, visit simulation, marketing attribution, user/engagement metrics, or production tracking events are requested. The browser stays offline. Delivery uses the official Measurement Protocol strict validation endpoint, then the collection endpoint; a successful HTTP status does not prove reporting receipt. No session ID or engagement time is fabricated, so the event is not expected to behave like a Realtime active user. Look for the custom event in the dedicated property's events or DebugView; actual receipt must be checked separately.

The service uses a stable synthetic installation identifier, a maximum of four delivery attempts per rolling day, and five-minute delivery spacing. Stopped/expired schedules do not send; configuration changes block delivery. Old schedules have no opt-in and are not backfilled. Pending completed summaries expire after 15 minutes. Unknown delivery results are not retried. The local scheduler remains functional without telemetry. This integration is tested with mocked transport; live GA4 acceptance is pending.

### Phase 3.1: read-only QA receipt reconciliation

New summaries use ordinary custom QA events (no debug_mode or fabricated engagement/session data). DebugView is not the acceptance target for these scheduled results. Under the dedicated QA property's Admin → Data display → Custom definitions, create an event-scoped custom dimension named ZTIN QA Report ID with event parameter `qa_report_id` **before** sending a new summary. GA4 standard reporting and new custom dimensions may take 24–48 hours. Do not create a key event or change production filters. Older sent summaries are never re-sent or assigned a retroactive reference.

Enable the Google Analytics Data API in your Google Cloud project and configure a web OAuth client with redirect URI `http://127.0.0.1:8765/oauth/callback`. In the local Python environment run `python tools/connect_google.py --qa`, approve only GA4 read-only access with an account authorized for the separate QA property, and recreate the Docker service. The helper saves the dedicated read-only credentials to untracked .env.local without printing them; it does not set up any production website or modify the existing sync worker.

Open the QA lab and select Verify GA4 receipt on an HTTP-accepted or uncertain report. The read-only Data API lookup filters the custom event name and exact report reference for new reports. A positive matching count is observed evidence; count >1 is flagged as duplicate observed. No rows is not observed, not proof of loss. Legacy reports without a reference (including phase 3 reports) can return only aggregate event observation, not individual confirmation. OAuth, permissions, custom-dimension and provider errors remain distinct. Requests are bounded to a seven-day verification window and one per minute globally; no automatic event retry. The dashboard exposes only sanitized validation/collection status codes, not secrets, raw responses or URLs.

### Phase 3.3: automated QA receipt reconciliation

After Phase 3.1 read-only OAuth is configured, set `ZTIN_QA_GA4_AUTO_RECONCILE=1` in untracked .env.local and recreate the container. This opt-in includes existing authorized exact-reference summaries submitted or of uncertain delivery within the last seven days. It does not submit or resend analytics events, require an API secret for reading, or extend OAuth scopes. Legacy aggregate-only summaries are excluded from automation.

The local worker checks one eligible reference at a time, starting at least 15 minutes after submission. For no matching event, custom-dimension readiness, quota or temporary provider errors, it retries reads after 1 hour, 6 hours, 24 hours and 24 hours (maximum five automatic attempts per report). Observed or duplicate-observed receipts stop further automated reads. Access, OAuth or destination errors block automation; repair the configuration and use the manual Verify GA4 receipt button within the seven-day window. A zero count or exhausted budget means receipt remains unconfirmed, not that the event was lost. A matching duplicate is flagged, not corrected or resent.

SQLite preserves claim counts, next eligible timestamps and status across restarts. A two-minute checking lease prevents concurrent claims, and manual/automatic checks share the existing one-minute service-wide cooldown. Interrupted claims consume their budget; downtime does not replay missed slots. The QA lab shows automatic status, attempts and next eligible lookup. The worker runs while the local service is running; disable the flag and recreate to stop automatic reads. All queries are restricted to the existing dedicated account and property, and blocked for any property registered in the production portfolio. No visitor traffic or production analytics writes are generated. Tests mock Google transport; live GA4 processing and receipt must be confirmed separately.

### Phase 3.4: QA observability and evidence

After rebuilding the existing local Docker service, sign in and select **QA observability** in the QA lab header or open `http://127.0.0.1:8001/qa-observability`. No additional environment flag or OAuth scope is required. Choose today, the last 7 days or the last 30 UTC calendar days. The dashboard shows local fixture attempts, completed pass rate, measured duration, daily trends, viewport breakdown, schedule states, summary delivery versus individual receipt confirmation, latest recorded QA connection status and on-screen alerts. A successful lookup with zero events remains an unconfirmed receipt, not an error or proof of loss.

The dashboard and JSON evidence export are authenticated, local-only, account-scoped and read-only. Refreshing (including the 30-second visible-tab refresh) reads SQLite only; it never initiates a browser test, Google request, or event submission. Aggregates cover the selected period; each detail table/export includes the latest 100 matching records with the full count and explicit cap. Individual completed receipt checks are persisted starting with Phase 3.4; existing verification snapshots remain available, but earlier individual check history is not reconstructed. Connection health is derived from the last saved lookup for the currently configured dedicated QA destination, not a new probe. Alerts are displayed locally only; no email, external notifications, or production analytics changes are made.

### Phase 3.5: multi-website synthetic monitoring

Open **Website monitoring** from the QA observability navigation, or visit `http://127.0.0.1:8001/qa-monitor` after signing in. Register owned/authorized website HTTPS roots in the existing portfolio (no paths, credentials, queries, non-default ports or IP literals). Set `ZTIN_WEBSITE_MONITOR=1` and add the exact authorized hostnames to the existing comma-separated `ZTIN_QA_ALLOWED_HOSTS` in untracked .env.local. Recreate the local Docker service. Do not replace existing allowlist entries that are still needed. No websites are monitored merely by enabling the flag or opening the dashboard.

Select up to 20 eligible websites per batch, confirm authorization, select a finite 1–4 attempt plan at intervals of 60–1440 minutes, then create the plans. Default HEAD mode makes one identifiable HTTPS HEAD request, records response-to-headers latency, HTTP status, verified TLS and certificate expiry when available. Redirects are reported, not followed. Optional outline mode additionally requires `ZTIN_QA_PAGE_VISITS=1` and `ZTIN_QA_BROWSER_SNAPSHOT=1`; it makes one bounded HTML GET instead of HEAD, closes the connection, then renders escaped text in offline sandboxed Chromium at desktop and mobile widths. It is not a full live-page screenshot, compatibility audit, Core Web Vitals measure, or visitor simulation. No remote scripts/assets, cookies, analytics calls or event writes. No TLS validation bypass; non-public DNS answers block the request and the validated IP is pinned.

Plans expire after seven days, share a service cap of 96 claimed checks per rolling day and one per minute across this worker, and require 30 minutes between checks of a host. Existing campaign QA jobs cannot overlap an active portfolio plan and the two workers respect the portfolio host cooldown. Missed time slots do not replay; interrupted claims count against the budget. Pause/stop prevents new claims, not an in-flight check. Restart preserves results and remaining plans. The dashboard lists portfolio status, latest sampled response and TLS alerts, offline outline results and up to 100 recent checks over 30 days. Use per-site or portfolio evidence JSON. The dashboard polls only local data. A 320-site portfolio can be registered and filtered, but actual checks are paced by the finite service budget; there is no continuous-uptime or throughput guarantee.

### Phase 3.6: enterprise website portfolio management

Rebuild the existing container and sign in. Open **Website portfolio** from Website monitoring, QA observability or Portfolio management in the main portal (`http://127.0.0.1:8001/website-portfolio`). No new environment variables or OAuth scopes are required. This dashboard shares the existing account website registry and profile tables; its classification table is additive.

Download the CSV template, upload or paste a CSV, then preview. Use required headers `name,url` and optional `project,category,client` in any order. For example:

```csv
name,url,project,category,client
Example investment,https://investment.example.org,Project A,Investment,Example client
Example development,https://development.example.org,Project B,Development,Example client
```

Import supports up to 500 rows per batch, including a 320-site inventory. Use HTTP(S) DNS roots; paths, query strings, credentials, IP literals and custom ports are rejected. Case, trailing slash and explicit default port normalize for duplicate detection; www and apex, and HTTP versus HTTPS, remain distinct. Invalid rows prevent any confirmed import. Existing sites and duplicate CSV rows are skipped without changing their labels or Google references; preview does not write and confirmation rechecks the registry atomically. Demo sites are excluded from the directory. Manage project and category labels from the individual site details. Existing portal profile controls still manage client and Google property references.

Use search, project, category and priority filters, 25-row pagination, monitoring results, certificate-expiry warnings, last sample dates and provider coverage. Critical means selected recorded HTTP/network/TLS failures or certificate expiry within seven days; attention includes other unsuccessful checks, blocked plans, stale samples (older than seven days), approaching expiry (30 days) and failed saved syncs. Setup means missing monitoring samples/eligibility or missing Google reference, credentials or matching saved report. Priority is a triage heuristic, not a security audit or continuous uptime indicator. A matching saved report is historical evidence scoped to the current GA4 property and hostname or Search Console property; configured credentials do not establish current access. Last sync status is a saved observation, not a live probe.

Export the inventory or selected site's JSON; the separate diagnostic export links to Phase 3.5 evidence. All reads and imports remain authenticated, local-only and account-scoped. No imports create monitoring plans, authorize or configure external integrations, alter the allowlist, make external requests or send analytics events. To begin diagnostics, separately authorize specific hostnames in the existing Phase 3.5 configuration and finite plans. The global request budgets remain unchanged; importing all 320 websites does not imply all can be checked daily. Tests cover a 320-row registry, duplicates, invalid atomic imports, ownership boundaries and mocked evidence; deployed visual acceptance and actual authorized target checks are separate.

### Phase 3.7: enterprise multi-website analytics synchronization

Open **Analytics synchronization** from Website portfolio or visit `http://127.0.0.1:8001/analytics-sync`. The dashboard reads only local inventory and evidence. In untracked `.env.local` set `ZTIN_PORTFOLIO_SYNC=1` and recreate the service if you wish to enable finite scheduled report retrieval. The older `ZTIN_SYNC_WORKER` remains independent. No additional OAuth scopes are required. Existing per-site Google credentials or explicitly authorized same-account shared credentials must be configured separately using the existing Google connection workflow; the dedicated QA credentials are not reused. The configured QA property ID is ineligible for production GA4 plans. Never copy secrets into the inventory or repository.

Register sites, set matching provider references (GA4 numeric property, Search Console exact domain or URL root), and verify legitimate access. Select one provider and at most 20 eligible sites, choose a 7- or 30-day report window, 24/72/168-hour interval and 1–12 cycles, then explicitly confirm. Both providers use a common period ending three UTC calendar days before the claim; this is a conservative reporting window, not a guarantee of provider finality. GA4 requests filter the exact registered hostname; Search Console uses the matching property. Full validated GA4 snapshots and Search Console totals feed existing exact-period portfolio intelligence; no data is recorded as a no-data attempt, preserving prior saved reports instead of fabricating zeros. Freshness compares saved matching report dates to the current target window (default seven days without a plan); a different range is not current. A matching saved report is historical evidence, not a current authorization check, and limited GA4 totals remain flagged.

Plans expire after 30 days or finish their cycle budget. One worker claims at most one attempt per minute, with 96 attempts per rolling day shared across this new worker. Each attempt can issue multiple Google API requests. Temporary failures and interrupted claims retry after one hour then six hours, at most three attempts per cycle; retries retain the original period. A quota response pauses this provider's new claims for at least an hour; access-denied/configuration errors block the plan. No missed cycles are replayed. The service-wide budget and provider quotas may prevent all 320 websites from receiving daily or weekly updates. Stop active plans to prevent further claims; an already in-flight read can complete but its report is discarded if stopped, expired, disabled or configuration changed. A five-minute persisted lease fences interrupted attempts. Single-process local worker; not a distributed queue or guaranteed quota scheduler. Existing manual stored-Google reads for the same site/provider share an in-process lock with this worker; enabled legacy scheduled jobs for that pair must be disabled before starting a rich plan. Legacy and new worker modes do not run concurrently in the same app loop, and their budgets are separate. Disable the new flag to stop new rich reads.

The directory shows eligibility, plan state, attempts and current exact-period coverage; export local evidence (latest 100 attempts, all account provider rows). Portfolio health flags recorded sync problems. All new routes are authenticated, local-only and account-scoped. Tests use mocked Google responses; live Google consent, production property access, configuration and returned reports still require verification on the actual machine.

### Phase 3.8: enterprise analytics warehouse and historical intelligence

No additional environment variables or services are required. Rebuild the current local Docker service and sign in, then open `http://127.0.0.1:8001/analytics-warehouse` via Website portfolio or Analytics synchronization.

1. Register a non-demo website and configure its genuine GA4 property and/or Search Console property through the existing portal. The dedicated QA GA4 property is excluded.
2. Use the existing manual saved reporting workflow or a Phase 3.7 synchronization plan to retrieve authorized Google reports. Successful report saves archive normalized totals, including exact dated GA4 comparison totals, in the same transaction.
3. To archive existing stored evidence, select historical dates, optionally select one website, confirm and click **Archive existing reports**. Backfill reads only the local source tables, not Google, and is idempotent. Limits: 366 days, 1,000 source reports per batch, 100,000 latest distinct records per query, 1,000 used evidence metadata entries and 100 selected exact-period revisions per export. Use narrower ranges for dense data.
4. Choose a metric and apply filters. Portfolio ranking compares matching windows, while a selected website shows calendar buckets clipped to the requested dates and exact-period revisions. Complete non-overlapping daily evidence is required for rollups; non-additive metrics (including sessions and unique users) require exact reports. Limited reports are visibly identified and excluded from growth calculations. Unknown remains missing.
5. Export JSON if needed. The export is local reporting evidence, not provider confirmation of a traffic acquisition campaign.

Archiving retains the source retrieval timestamp, archive timestamp, normalized metric digest and current website/property association. Pre-existing source tables may already have overwritten older versions; backfill cannot recover those versions. The warehouse does not automatically fetch missing days/years, combine users across domains, or distinguish genuine human visitors from bots; the provider reports are the source of truth for what was returned, subject to their limitations. Keep the database and private configuration local. 

### Browser Simulation V2 — authorized staging journeys

Open `http://127.0.0.1:8001/browser-journeys` after sign-in. The existing offline QA lab remains available. V2 is opt-in and requires the browser-enabled Docker image and Chromium sandbox override already used by the QA lab.

In the private local environment file, set `ZTIN_QA_BROWSER_SNAPSHOT=1` and `ZTIN_BROWSER_JOURNEYS=1`. Register the HTTPS root of an actual staging host that you control. Add that exact hostname to both `ZTIN_QA_ALLOWED_HOSTS` and `ZTIN_QA_STAGING_HOSTS`; preserve existing entries in the former. Do not use production websites, personalized pages, or hosts that count synthetic requests as visitor traffic. Configure staging/server analytics to exclude the identified QA requests. Recreate the service after changing environment values. No credentials, analytics measurement IDs or GA4 changes are needed.

Select up to five eligible staging sites, enter one to three distinct relative read-only page paths (for example / and /about), choose desktop or mobile, minimum headings, optional outline scroll check, and a 120–1440 minute interval with one to four attempts. Confirm authorization and create plans. View the execution results and JSON evidence; stop competing existing QA/monitoring plans for the same host. Stop or pause prevents further claims; an in-flight run may finish.

Two worker slots are claimed atomically across the service SQLite database, with at most 20 active/paused plans, 12 attempts per rolling day, one journey per host per two hours, seven-day expiry and a ten-minute interrupted-run lease. Each attempt may make at most three identified HTTPS requests, never follows redirects, pins a public DNS address and verifies TLS. HTML is limited to 128 KiB per page; oversize responses fail rather than assert on partial content. Remote markup, URLs and scripts are stripped; a sandboxed offline browser renders escaped outlines and checks headings, outline fit and scroll. No raw sampled content is retained. This does not test real site JavaScript, forms, visual fidelity, website conversions or visitor behavior. It does not submit Google Analytics events or simulate genuine audience acquisition. Results are synthetic QA evidence only; server request logs may still record the identified staging GET requests. Export contains up to 100 recent executions and 100 plans (active plans first).

Run the local tests with `ZTIN_HTTP_TESTS=1 python -m unittest discover -s tests -q` (PowerShell: set `$env:ZTIN_HTTP_TESTS="1"` first).

### Browser Simulation V2.1: runtime self-test and diagnostic evidence

On the Browser journeys dashboard, select **Self-test viewport**, authorize one offline check, then click **Run offline journey self-test**. This executes the same V2 runner with two fixed local HTML fixtures, including a long scrollable outline; no registered staging site is necessary. The server accepts only viewport and explicit authorization, not a URL or custom HTML. Existing V2 flags and sandbox setup apply; no new configuration is required.

The self-test has its own 2-minute service-wide cooldown, 12-attempt rolling-day budget, 20-result account-scoped history and interrupted-run recovery. It shares the two journey worker slots with staging runs. No external requests or analytics writes occur. Both staging and fixed-fixture results now include per-step duration, render duration, outline dimensions, checks and failure stage where available. These dimensions describe sanitized outlines, not live website rendering. Browser launch, context, sampling, outline parsing, rendering, assertion and cleanup errors are distinguishable without storing exception text. Runtime self-test data is included in the owner-scoped JSON export. Use the staging configuration separately to verify real authorized website samples.

### Browser Simulation V2.2: visual evidence and baseline comparison

On `/browser-journeys`, opt into **Capture viewport screenshots** and authorize a fixed offline self-test. Preview the two viewport PNGs in Visual regression evidence (click a thumbnail for the full image). Select **Use as baseline** on a passed run with both screenshots, confirm replacing the baseline, then run another capture after the existing two-minute cooldown. Desktop and mobile have separate baselines. Each step shows exact PNG-file SHA-256 equality, a changed file, or no baseline. A change can be caused by rendering or browser differences; it is not a pixel-level comparison or a functional failure. Captures use the top of the sanitized fixture viewport, not full-page screenshots.

Only server-owned fixed offline fixtures are captured; the staging journey endpoints do not capture screenshots. Images are retained for the latest 20 self-test runs per account plus explicitly pinned baselines (one per viewport); each is capped at 512 KiB. The account-scoped JSON export includes metadata and comparison results only, and authenticated local image routes serve retained PNGs. An image-capture error does not invalidate a successful functional check. No new flags, dependencies or external analytics calls are required.

### Browser QA V3.0: capacity-aware campaigns

Open `/qa-lab`, name the campaign, select the viewport, interval and requested test attempts for the next 24 hours, then click **Check capacity**. This makes no browser or analytics requests. The preview reports the current upper bound, remaining rolling-day budget and attempts outside capacity. For example, a 500-attempt target exceeds the maximum of 12 attempts per schedule even with unused service budget. Choose an eligible smaller target, explicitly authorize the offline tests and optionally approve the existing single custom summary to the dedicated QA-only GA4 property. Create the schedule; the worker retains its original cooldown, rolling limit, expiration and no-catch-up behavior.

The preview is an estimate, not a reservation or delivery guarantee. Other schedules may consume shared capacity; named campaign creation rechecks the current budget transactionally. Existing unnamed schedules and historical records remain compatible. No external website browsing, automatic page views or production audience data is added.

### V4.2 organic pilot onboarding

Open `/organic-pilots`. If signed out, the browser redirects to sign-in and returns to the pilot page after successful login. Register an authorized website, copy an actual GA4 sessions or Search Console clicks/impressions observation with its exact date range and report reference, and confirm the evidence. The pilot form remains disabled until a supported baseline exists. A real zero count is valid; missing data is not zero. These forms reuse the existing authenticated site and metric APIs; no live provider connection, website requests, automatic publishing, or visitor generation occurs. Later observations can be entered through the same form for comparison. Keep synthetic tests separate.

### V4.3 SEO opportunity intelligence

The organic pilot dashboard reads the latest saved final Search Console report for the selected website and current matching property. Existing authorized manual SEO report retrieval and portfolio synchronization now retain bounded top-20 query and page detail locally; older total-only reports require a fresh retrieval. Review opportunities with at least 50 impressions and CTR below that property's observed CTR. Up to ten queries and ten pages are ordered separately by impressions. These are editorial review suggestions, not traffic forecasts, and query/page samples must not be summed. Missing reports, changed properties and incomplete details are shown as unavailable. No extra provider requests or website visits occur when reviewing opportunities. Configure existing Search Console authorization and retrieve final data before using the feature.

### V4.4 content optimization and organic distribution
In Organic growth, load current Search Console opportunities and choose **Create editorial draft**. Provide accurate title, meta description, page improvements and internal link notes; choose an optional owned social, opted-in email or earned referral manual plan. Query and page evidence remains separate; the operator selects a same-origin target for queries, and page opportunities require the exact observed URL. Each draft stores the exact report, selected evidence and content payload. Review locks that payload; changed search evidence requires a fresh draft for approval. Approved plans are local instructions only: perform edits and any distribution manually through authorized channels, then record evidence once. No content is automatically generated as factual copy, published, messaged or injected into analytics. Two consecutive exact seven-day property reports support descriptive weekly comparisons, not causation. No paid model or publishing API is required.

### V4.5 portfolio growth command center

Open `/growth-command` (or Organic growth → Growth command center). Register authorized websites using the existing portfolio CSV preview and confirmed bulk import, configure their own GA4 and Search Console properties, retrieve reports for the selected period and its immediately preceding equal period, and archive/backfill in Analytics Warehouse. The command center reads exact scoped archive revisions only, excluding demo sites and the configured QA property. Select one or seven days; the default end date is three days ago. Missing/limited reports are not substituted with zeros, and GA4 sessions are all-channel. Measured Search Console click declines rank first; current matching SEO suggestions rank next. Editorial counts and organic pilots are local all-time workflow records. Use search, priority filters and 25-row pagination to find websites. No new external requests, content publishing, simulated visits or analytics writes occur. A 320-site fixture exercises the inventory, not actual client websites or live data.

### V4.6 weekly organic growth intelligence

Open `/growth-intelligence` from the command center. Select a completed week ending date. The report compares two exact adjacent seven-day periods, using current matching site/property archive totals and revision-matched Search Console query samples. Each of four evidence checks contributes 25 points: current and previous totals, current and previous query detail. This is an **evidence coverage score**, not an SEO audit or prediction. Review the generated priority queue, filter by website, and open query detail. Only paired observed queries support change calculations; missing samples are not zero. Current query suggestions use measured CTR against the current property CTR with at least 50 impressions, or paired click declines. Positive position improvement means closer to position 1. Use the existing editorial workflow for review and authorized manual implementation. No scheduled posting, automatic indexing, visitor generation or analytics writes. Weekly reports are generated on request, not automatically emailed. GA4 sessions remain all-channel context.

### V4.7 real portfolio mapping and readiness

Open `/portfolio-onboarding` from Website Portfolio. Download the CSV template and enter up to 500 authorized websites per batch: `name,url,ga4_property,search_property`. Use the exact HTTP(S) root, numeric GA4 property ID (not a G- measurement ID), and matching Search Console URL-prefix or exact domain reference. Blank properties preserve existing mappings; corrections to a nonempty existing value must be made individually. Duplicate input roots, QA property, invalid or conflicting rows block the complete batch. Preview, confirm authority, and apply the reviewed batch; a stale preview must be regenerated. New site IDs appear in readiness for the local Google setup tool. Configure read-only OAuth credentials locally or explicitly allow same-account sharing using the existing setup instructions; do not include secrets in the CSV or Git. Readiness separates valid references, configured credentials, scheduled plans, and exact saved weekly evidence. It does not probe Google or prove live access. Use the existing Analytics Synchronization scheduler with explicit authorization (maximum 20 sites per batch/provider, shared daily cap 96) and the Growth Intelligence dashboard for on-demand weekly comparison. This feature does not create visitor sessions, send analytics events, publish content, or automatically email reports. Import authorized real domains after deployment; tests use fixture records only.


### V4.8 weekly traffic evidence review

Open /growth-intelligence after saving exact current and previous seven-day GA4 and Search Console totals. A session spike requires at least 10 prior sessions, at least double the prior total and at least 100 additional sessions. Flat or declining search clicks during a spike and zero observed search clicks with at least 100 sessions are contextual review flags, not invalid-traffic determinations. Limited, incomplete or missing observations are never converted to zero. Click View evidence for both weekly values, flags and limitations. GA4 measures all-channel sessions, not just organic search; inspect source attribution, campaigns, tagging and known automation before interpreting the result. This report makes no Google requests and sends no events or visits. Existing SEO priority and coverage are unchanged.


### V4.9 evidence-based SEO recommendation engine

In /growth-intelligence select the completed weekly period, then View evidence. The new review queue uses matched current Search Console query and page samples (up to 20 each). High priority: at least 3 clicks lost in two observed matching rows; medium: at least 50 impressions and observed CTR below the positive property CTR; low: at least 100 impressions and observed average position 4–20. Each row has at most one recommendation, with evidence, current metrics, optional matched prior metrics and editorial action. Missing detail is not treated as zero. Query and page metrics overlap and must not be added. Filter by priority and dimension. Recommendations are deterministic heuristics, not rankings, traffic forecasts, or automated content changes. Review proposed improvements using the existing editorial workflow; no publication, external requests or analytics writes occur.


### V5.0 enterprise analytics command center

Open /growth-command. Compare 1-day or seven-day exact archived periods. Portfolio counts distinguish increases, declines, unchanged values and unavailable comparisons separately for Search Console clicks and GA4 sessions, plus current coverage by state and both-provider paired coverage. Sort website rows by current clicks or sessions, measured changes, or name, and filter by missing evidence or weekly review status. Seven-day reports include V4.8 traffic-review status and V4.9 SEO recommendation counts from exact matched detail; one-day reports show these as unavailable. Use the existing synchronization and warehouse workflows to obtain missing evidence; the command center does not initiate sync or modify Google data. No cross-site visitor totals, since properties can overlap. Counts are observed website-level directions, not proof of genuine growth or forecast performance. Existing site ownership, demo exclusions, priorities and local workflow counts remain intact.


### V5.1 organic growth campaign management

Open /organic-campaigns through Growth Command Center or Organic Pilots. Register authorized sites and map an actual Search Console property first. Use Analytics Synchronization and Warehouse to save an exact completed baseline of 7, 14 or 28 days. Select the same duration for a future/current campaign, enter an editorial objective, channel and target observed Search Console clicks or impressions, then save a draft and explicitly activate by its start date. The baseline snapshot stays fixed; changed site/property scope blocks measurement and activation. Record authorized human work during the campaign. After its last day, archive the exact campaign report to see the observed count, measured change and target comparison. Missing or limited evidence is not zero. Campaigns do not publish, message, visit sites, send analytics events or guarantee traffic. Work records are operator-supplied; results are descriptive, not causal. Existing QA campaigns and organic pilots remain separate. No database reset is required.
