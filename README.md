# Zenith Traffic Intelligence Nexus (ZTIN)

**A runnable local traffic-intelligence and growth-workflow MVP built with FastAPI, SQLite and a vanilla JavaScript portal.**

[![ZTIN tests](https://github.com/shah-hussain-bangash/Zenith-Traffic-Intelligence-Nexus/actions/workflows/ztin-tests.yml/badge.svg)](https://github.com/shah-hussain-bangash/Zenith-Traffic-Intelligence-Nexus/actions/workflows/ztin-tests.yml)

ZTIN brings website records, source-labelled analytics, report synchronization, reviewed growth proposals and limited publishing workflows into one local application. It keeps measured observations, external estimates, manually supplied data, illustrative demos and synthetic QA distinguishable.

**Current delivery scope: local operation, optional local Docker, and Stripe test mode.** The enterprise architecture documents describe a broader target; they are not evidence of a deployed enterprise service or proven audience growth.

[Run locally](ztin-mvp/README.md) · [Detailed setup](ztin-mvp/SETUP-LOCAL.md) · [Verification baseline](docs/verification/step-01-ci-baseline.md)

## Autonomous SEO architecture — visual overview

![ZTIN autonomous AI SEO architecture proposal](docs/architecture/autonomous-seo/graphics/00-platform-overview.svg)

[Explore all 11 architecture graphics](docs/architecture/autonomous-seo/graphics/README.md) · [Editable Draw.io source](docs/architecture/autonomous-seo/ZTIN-Autonomous-SEO-Architecture.drawio)

The graphic represents the proposed V6.1–V8.0 design, not the current local MVP's implemented capabilities.

## What is implemented

| Area | Current implementation | Verification boundary |
|---|---|---|
| Public site and portal | Homepage, free signup, session login/logout, recovery, account and admin views | Core and in-process HTTP tests; rendered browser acceptance pending |
| Website portfolio | Account-owned sites, bulk import, client references and portfolio reporting | Includes a 320-site fixture test; not a 320-site production benchmark |
| Analytics | Manual imports, GA4 historical/advanced/realtime adapters, Search Console totals/top queries/pages, Ahrefs and Similarweb adapters | Mocked provider tests; live account acceptance is separate |
| Report synchronization | Opt-in persistent jobs, Google token refresh, explicit same-account credential sharing and status history | Single-process worker; minimum scheduled interval is 24 hours |
| Agency collaboration | Per-site viewer/planner invitations, reports, proposals and membership revocation | Local role/isolation tests; not a full organization-tenancy product |
| Growth planning | Rule-based proposals, optional structured AI response, payload-bound review and export | AI provider calls need configuration and live acceptance; approval is not execution |
| Organic social | A reviewed, scheduled Facebook Page post with explicit destination and bounded dispatch | Mocked publisher tests; actual publishing and resulting audience growth are unverified |
| Billing | Stripe sandbox checkout, webhook processing, subscription status and customer portal adapter | Test mode only; plan entitlements and consistent account billing labels remain open |
| Account controls | Password/session controls, optional SMTP verification, optional authenticator MFA and scoped API keys | Local implementation; hosted identity and secret-storage hardening remain open |
| QA telemetry | Opt-in allowlisted HEAD/GET checks, dedicated QA analytics lab, optional inert offline outline rendering and a local browser session fixture with saved results and finite opt-in browser QA schedules | Separate from genuine audience KPIs; scheduler runs offline; optional explicit QA-only schedule summary reports custom test outcomes (bounded automatic read-only receipt reconciliation and local QA observability dashboard implemented; live GA4 receipt confirmation pending) |

## Start the local application

Use **Python 3.12 or newer**. CI targets Linux with Python 3.12/3.13 and Windows with Python 3.12.

```powershell
git clone https://github.com/shah-hussain-bangash/Zenith-Traffic-Intelligence-Nexus.git
cd Zenith-Traffic-Intelligence-Nexus\ztin-mvp
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn ztin.app:app --host 127.0.0.1 --port 8001
```

Open **http://127.0.0.1:8001**. Sign up for a free local account, keep the one-time recovery code private, and use the clearly labelled demo or import authorized observations. The first account in a new database becomes local administrator.

Linux/macOS: use `python3 -m venv .venv` and `.venv/bin/python` in place of the Windows Python path.

For Docker, provider credentials, SMTP, Stripe sandbox and optional workers, follow [SETUP-LOCAL.md](ztin-mvp/SETUP-LOCAL.md). Docker binds the app to localhost port 8001. No credentials are needed to run the offline test suite.

## Run all tests

From `ztin-mvp` on PowerShell:

```powershell
$env:ZTIN_HTTP_TESTS = "1"
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Linux/macOS:

```bash
ZTIN_HTTP_TESTS=1 .venv/bin/python -m unittest discover -s tests -v
```

The reviewed application baseline `f619d14` passed **45 tests** on Python 3.12, including the three opt-in HTTP/ASGI tests. Those tests use an in-process ASGI transport, not a running public server. Provider/publisher/billing calls are mocked; a passing suite does not prove live connectivity, browser appearance, Docker behavior, production security or commercial results.

[GitHub Actions results](https://github.com/shah-hussain-bangash/Zenith-Traffic-Intelligence-Nexus/actions/workflows/ztin-tests.yml) are the authority for hosted runs of each revision. See the [verification record](docs/verification/step-01-ci-baseline.md) for scope.

## Architecture and measurement

![ZTIN target architecture](docs/architecture/ztin-enterprise-traffic-growth-architecture.svg)

The diagram is a **target architecture**, not a deployment inventory.

| Measurement | Interpretation |
|---|---|
| GA4 | Provider-reported first-party analytics within the retrieved report scope; not proof that every recorded visit is human or qualified |
| Search Console | Google Search performance within the selected property and period |
| Ahrefs / Similarweb | External estimates, not equivalent to GA4 sessions |
| Manual imports | User-supplied observations, not independently verified provider evidence |
| Demo / synthetic QA | Illustrative or test data, kept separate from genuine audience outcomes |

[Agentic growth design](docs/architecture/ztin-v2-agentic-growth.md) · [Audience acquisition architecture](docs/architecture/ztin-v2.1-audience-acquisition.md) · [Earlier product gap review](docs/architecture/ztin-v0.6-product-gap-review.md)

## Step-by-step improvement plan

| Step | Deliverable | Current state |
|---|---|---|
| 1 | Automated tests and a current-state README | CI workflow added; local baseline passed; hosted result shown in Actions |
| 2 | Reliable synchronization and freshness | Pending: rich-report scheduling, missed-period backfill, correction policy and retries |
| 3 | Docker and browser acceptance | Pending documented build, persistence and desktop/mobile journeys |
| 4 | One verified Google integration | Pending sanitized live retrieval, token-refresh and reconciliation evidence |
| 5 | Consistent billing and entitlements | Pending account/usage integration and plan-limit enforcement; remain in sandbox |
| 6 | Acquisition expansion and hosted hardening | Future work according to approved product scope |

Do not present a planned step as completed, an approved plan as published, a provider post ID as visitors, or a fixture-scale test as a production benchmark.

## Project history

The project evolved from an architecture proposal through local MVP releases. Earlier READMEs contain historical feature statements and test counts; they are not the current status:

- [Earlier root README at the reviewed baseline](https://github.com/shah-hussain-bangash/Zenith-Traffic-Intelligence-Nexus/blob/f619d1458918a1625965f7193158176bdc80a024/README.md)
- [Earlier MVP release notes](https://github.com/shah-hussain-bangash/Zenith-Traffic-Intelligence-Nexus/blob/f619d1458918a1625965f7193158176bdc80a024/ztin-mvp/README.md)

Local databases and real environment files are not portfolio evidence and must stay out of version control. No genuine growth or production-readiness claim is made.


### QA observability dashboard (Phase 3.4)

Open `/qa-observability` from the authenticated local QA lab. Review UTC trends, tests, delivery/receipt status, recorded connection health, local alerts and bounded JSON evidence export. Refresh reads SQLite only; QA results remain separate from audience KPIs. See [local setup](ztin-mvp/SETUP-LOCAL.md).

### Multi-website synthetic monitoring (Phase 3.5)

The authenticated local `/qa-monitor` dashboard supports authorized, finite HTTPS root diagnostics across registered sites with verified TLS, certificate expiry, bounded offline desktop/mobile text outlines, per-site evidence and portfolio history. Exact host allowlisting and explicit batch authorization are required. Default off; no audience delivery. See [local setup](ztin-mvp/SETUP-LOCAL.md).

### Enterprise website portfolio management (Phase 3.6)

Open the authenticated local [website portfolio](http://127.0.0.1:8001/website-portfolio) from the portal or monitoring navigation. Preview and confirm CSV imports of up to 500 sites, preserve existing records, classify by project/category/client, filter a paginated issue-prioritized directory, and export account-scoped inventory or per-site JSON reports. Monitoring samples, saved provider report evidence and credential configuration remain distinct. Registration never starts probes, grants Google permissions or sends analytics. See [local setup](ztin-mvp/SETUP-LOCAL.md).

### Enterprise multi-website analytics synchronization (Phase 3.7)

The authenticated local `/analytics-sync` dashboard creates explicit finite read-only GA4 and Search Console snapshot plans for selected registered websites, writes validated matching reports into the existing portfolio intelligence tables, and shows freshness, bounded retry status and exportable attempt history. The new worker is disabled by default; enable `ZTIN_PORTFOLIO_SYNC=1` only after configuring authorized per-site Google credentials and references. No visits, analytics writes, or QA-property reads are driven by these plans. See the [local setup](ztin-mvp/SETUP-LOCAL.md).

### Enterprise analytics warehouse and historical intelligence (Phase 3.8)

Open [Historical intelligence](http://127.0.0.1:8001/analytics-warehouse) after signing in to the local workspace. The warehouse archives normalized, scoped GA4 and Search Console report totals from successful manual and scheduled report reads, including explicitly dated GA4 prior-period totals. It retains distinct report revisions with timestamps and evidence digests, rather than replacing historical results.

- Select provider, metric, up to 366 historical days, and website; inspect the portfolio ranking, immediately preceding equal-length comparison, day/week/month/year trend, coverage, and exact-period revisions.
- Exact-period totals take precedence. Complete daily observations may roll up page views, engagement duration, search clicks/impressions, and weighted CTR only. Unique users, sessions, engagement rates and average search position require an exact report. No extrapolation, zero-filling, overlapping rollup, or cross-site user aggregation.
- Backfill is an explicit local import of up to 1,000 already-saved source reports in a selected window (and optionally one website). It cannot restore reports overwritten before the warehouse existed or fetch Google data. Existing manual and Phase 3.7 scheduled reads populate the warehouse automatically.
- JSON evidence exports contain scoped aggregate metrics, report IDs, dates and provenance (not credentials or raw visitor records). Report queries use current website/property associations, exclude demo and configured QA GA4 property, and limit normalized records and evidence metadata. Review flags are a simple count-change heuristic, not causal or statistical findings.
- Local SQLite MVP; no production deployment, external warehouse infrastructure, synthetic page views, or analytics event submission. See [local setup](ztin-mvp/SETUP-LOCAL.md) and [warehouse source](ztin-mvp/ztin/warehouse.py).

### Browser Simulation V2 — staging browser journeys

Phase 3.9 is paused while this opt-in QA module extends the local browser engine. [Browser journeys dashboard](http://127.0.0.1:8001/browser-journeys) | [Backend](ztin-mvp/ztin/browser_journeys.py) | [Setup](ztin-mvp/SETUP-LOCAL.md).

- Multi-website plans for explicitly allowlisted, operator-owned staging HTTPS roots; up to three distinct public read-only paths, desktop/mobile viewport, heading and outline scroll assertions.
- Finite durable schedules, pause/resume/stop, two parallel worker slots, shared daily and per-host budgets, interrupted-run recovery and account-scoped JSON execution evidence.
- Identified bounded HTTP samples, TLS verification and public-IP pinning; sanitized local outline rendering in offline Chromium, no remote scripts, tracking calls, forms or audience delivery. Synthetic diagnostics are deliberately separate from production analytics.

### Browser Simulation V2.1 — runtime assurance and execution evidence

The existing [browser journeys dashboard](http://127.0.0.1:8001/browser-journeys) now offers an explicitly authorized, fixed two-document offline self-test using the same sandboxed journey runner. No staging hostname or external traffic is needed. It records durable account-scoped evidence, shares the two journey slots, and provides bounded cooldown and daily limits. Staging and local results expose step/render latency, outline dimensions and failure stages without raw HTML, exceptions or analytics writes. See [setup](ztin-mvp/SETUP-LOCAL.md).

### Browser Simulation V2.2 — offline visual regression evidence

The browser journeys dashboard adds optional viewport PNG capture for the two fixed offline fixtures, per-viewport baseline selection and exact SHA-256 PNG-file comparison. Screenshots are local, authenticated and account-scoped; no external site images or analytics traffic are generated. The JSON evidence export includes screenshot metadata, not image bytes. This is a reproducible visual regression signal, not a pixel similarity score or full live website rendering.

### Browser QA V3.0 — capacity-aware campaign planning

The local QA lab supports named, finite offline campaigns, with a server-side capacity preview before authorization and a fresh capacity check when creating a named schedule. A request for 500 daily tests is explicitly rejected as outside the current 12-attempt schedule and 24-attempt rolling service limits; no automatic batching or limit increase occurs. Eligible campaigns reuse the existing bounded scheduler, durable attempt evidence and optional single GA4 QA-only completion summary. No synthetic visitor or page-view delivery is added.


## V4.1 — Dual-engine campaign workspace (organic growth pilots)

Open `/organic-pilots` from Campaign management. Register a real website and import an observed GA4 or Search Console baseline using the existing portal. Create an authorized pilot, review its five free organic-growth tasks, and record completion evidence after actual editorial work. Later imported observations are compared only with a non-overlapping period of equal duration for the same metric. GA4 sessions are all-channel; imported reports are not independently verified and a delta does not establish causation. The page never sends visits, publishes content, changes browser limits or calls analytics providers. Existing Browser QA and staging journeys remain separate. Run `python -m unittest discover -s tests -p test_organic_pilot.py -v` from `ztin-mvp` for the targeted regressions.

### V4.5 Organic growth command center

Portfolio-wide exact historical GA4 and Search Console comparisons, evidence coverage, measured click decline priorities, editorial workload and search/filter/pagination. Open `/growth-command`; see `ztin-mvp/SETUP-LOCAL.md`. Read-only archived observations; no automated visitor generation or analytics inflation.

### V4.6 Weekly organic growth intelligence

Read-only weekly action queue, evidence coverage score, paired observed query performance, and content review suggestions. Open `/growth-intelligence`; see `ztin-mvp/SETUP-LOCAL.md`. No ranking forecasts or artificial traffic. Reports are generated on demand.

### V4.7 Portfolio onboarding

Bulk CSV preview and confirmed mapping for up to 500 authorized websites; preserves existing references and blocks mismatched or QA destinations. Readiness distinguishes references, local credentials, scheduled reporting and saved weekly evidence. Open `/portfolio-onboarding`; see `ztin-mvp/SETUP-LOCAL.md`. Uses existing bounded read-only synchronization; no provider writes or simulated traffic.


## Autonomous AI SEO — architecture evidence (proposed V6.1–V8.0)

[Complete architecture evidence pack](docs/architecture/autonomous-seo/README.md) · [Editable Draw.io architecture](docs/architecture/autonomous-seo/ZTIN-Autonomous-SEO-Architecture.drawio) · [63-issue catalogue](docs/architecture/autonomous-seo/seo-issue-catalogue.md) · [Acceptance roadmap](docs/architecture/autonomous-seo/implementation-roadmap.md)

The design targets authorized monitoring and governed remediation across 320+ websites. It contains ten architecture diagrams, 48 workflow steps, 63 candidate SEO checks and offline artifact verification. It is **not a claim of implemented autonomous remediation, production-scale operation, ranking improvements or traffic increases**.


### V6.1 — Autonomous SEO registry foundation

The local `/seo-registry` workspace reuses the account-owned website portfolio and stores expiring owner attestations, declared platform, planned checks, priority, cadence and append-oriented history. Batches support up to 500 records with exact URL/version checks and atomic validation. [Verification record](docs/verification/v6-1-seo-registry.md). No independent ownership verification, crawls, automatic platform identification, AI execution or website writes are enabled in this milestone.


### V6.2 — Bounded SEO evidence crawler

The local `/seo-crawler` workspace adds owner-authorized one-shot crawl jobs and durable metadata observations. Default disabled; exact approved HTTPS host allowlist and active technical SEO attestation required. A maximum of 20 jobs per rolling day globally, one per hostname, and two HTML pages plus robots.txt per job. No scripts, analytics events, redirects or website repairs. [Verification record](docs/verification/v6-2-seo-crawler.md).


### V6.3 — Automated SEO diagnostics and governed repair review

The `/seo-diagnostics` workspace applies 14 versioned rules to authorized crawl observations, with severity, cautious hypotheses, remediation recommendations, historical comparison and exact-payload draft review. Optional AI drafting requires provider configuration and explicit consent; no external execution. [Verification record](docs/verification/v6-3-seo-diagnostics.md).


### V6.4 — Governed SEO remediation rehearsal

The `/seo-remediation` workspace retains the existing dashboard CSS and introduces exact-approval local synthetic repair rehearsals with risk policy, backup, validation, rollback and audit history. Three narrow editable fixture fields; WordPress, ChatGPT Sites and custom review profiles are not real CMS adapters. No production edits or publication. [Verification record](docs/verification/v6-4-seo-remediation.md).


### V6.5 — Multi-website SEO monitoring

The `/seo-monitoring` workspace adds owner-authorized recurring schedules, priorities, pause controls, observed-change notifications and rolling reports. Existing exact-host authorization, 20-job rolling daily global budget, one-per-host cooldown and two-page cap remain unchanged. Both operator flags must be enabled; no analytics or production editing. [Verification record](docs/verification/v6-5-seo-monitoring.md).
