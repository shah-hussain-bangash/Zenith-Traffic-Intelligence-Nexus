# ZTIN local MVP — Run, test and verify

ZTIN is a runnable FastAPI/SQLite application with a public website, account portal, source-labelled analytics, provider adapters, scheduled reports, reviewed growth workflows, site sharing and Stripe sandbox billing.

[Current capability and status table](../README.md) · [Detailed local setup](SETUP-LOCAL.md) · [Verification baseline](../docs/verification/step-01-ci-baseline.md)

## Supported local setup

Use Python 3.12 or newer. The automated matrix covers Linux Python 3.12/3.13 and Windows Python 3.12; other combinations need their own acceptance checks.

From PowerShell:

```powershell
git clone https://github.com/shah-hussain-bangash/Zenith-Traffic-Intelligence-Nexus.git
cd Zenith-Traffic-Intelligence-Nexus\ztin-mvp
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn ztin.app:app --host 127.0.0.1 --port 8001
```

Open http://127.0.0.1:8001. API documentation is at http://127.0.0.1:8001/docs.

On Linux/macOS, create the environment with `python3 -m venv .venv`, then use `.venv/bin/python` for the remaining commands.

The first account in a new database becomes local administrator. Save the one-time recovery code privately. Default data is stored in `data/ztin-v03.db`; an older incompatible database is not silently reassigned or migrated.

## Docker

```powershell
if (-not (Test-Path .env.local)) { Copy-Item .env.local.example .env.local }
docker compose up --build -d
docker compose ps
```

Only copy the example when creating a new local configuration; preserve an existing `.env.local`. Docker publishes **127.0.0.1:8001** and persists the database in a named volume. See [SETUP-LOCAL.md](SETUP-LOCAL.md) for optional browser-outline dependencies and private provider setup. A Docker configuration file is not proof of a successful build or restore test.

## Full test suite

PowerShell:

```powershell
$env:ZTIN_HTTP_TESTS = "1"
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Linux/macOS:

```bash
ZTIN_HTTP_TESTS=1 .venv/bin/python -m unittest discover -s tests -v
```

Without `ZTIN_HTTP_TESTS=1`, the three HTTP/ASGI tests are skipped. They use in-process transport and temporary test databases. The normal suite uses mocked external services and does not need provider, SMTP, model or Stripe credentials.

The application baseline `f619d14` passed **45 tests** on Python 3.12. [Hosted CI results](https://github.com/shah-hussain-bangash/Zenith-Traffic-Intelligence-Nexus/actions/workflows/ztin-tests.yml) establish the result for each pushed revision. This does not verify real network services or rendered UI behavior.

## Current workflows

1. Create an account and register sites or load the labelled illustrative demo.
2. Import authorized observations or configure read-only provider adapters.
3. Inspect metrics by source, reporting period and data class.
4. Configure opt-in scheduled basic reports. Advanced GA4/SEO reports use separate retrieval paths; scheduled intervals currently start at 24 hours.
5. Generate rule-based or optional AI growth proposals; review the exact payload before export.
6. Use site-scoped agency viewer/planner sharing where needed.
7. Configure the separate Facebook Page publisher only for specifically reviewed, approved posts.
8. Use Stripe **test mode** for sandbox checkout and webhook verification.

## Implemented boundaries

- Google OAuth helper and token refresh exist; actual authorization and provider results need live verification.
- Agency sharing is site-scoped, not full organization tenancy.
- SMTP verification and authenticator MFA are optional local controls, not proof of production identity readiness.
- Billing sandbox routes exist, but account/usage endpoints still label the workspace free and do not enforce paid entitlements.
- A reviewed growth plan is not an executed campaign. Facebook publishing code is a separate bounded path.
- QA HEAD/GET checks and the dedicated test-analytics lab are opt-in and separated from business KPIs.
- Optional offline browser-outline rendering strips original styling and active content. It is not original-site visual QA.
- Advanced analytics, realtime and Search Console reports have different scopes; do not combine their totals without checking those scopes.
- Live provider, email, AI, Stripe, publishing, Docker and rendered desktop/mobile acceptance require separate evidence.

## History and next work

The root [improvement plan](../README.md#step-by-step-improvement-plan) defines the next steps. Earlier version-by-version notes are retained in [Git history](https://github.com/shah-hussain-bangash/Zenith-Traffic-Intelligence-Nexus/blob/f619d1458918a1625965f7193158176bdc80a024/ztin-mvp/README.md).

The chosen delivery target remains **local Docker**, with **Stripe sandbox**. Public hosting, live payments and enterprise operations are future scope.


### V5.8 — Lead acquisition intelligence

Open `/lead-intelligence` after signing in. Select an authorized, non-demo website and a completed period (up to 31 days). View existing exact-period GA4 sessions and Search Console counts from the warehouse; explicitly authorize a read-only GA4 Data API report to retrieve the standard `generate_lead` event count for the mapped property and hostname. Retrieve each comparison period separately. Limited and empty reports remain distinct from measured zero. This does not create lead events or traffic, infer unique leads, establish attribution, or verify CRM qualifications. Google credentials are configured locally as before; no secret is saved by this feature. The existing QA property exclusion uses `ZTIN_QA_GA4_PROPERTY_ID`.

### V6.1 — Autonomous SEO registry foundation

Open `/seo-registry` after signing in locally. Existing account-owned, non-demo website records are reused (import up to 500 at a time through Portfolio Onboarding). Select up to 500 sites and explicitly attest authorized control, declare a platform, choose planned monitoring categories/cadence/priority, and record a non-secret approval reference with 30, 90 or 180-day validity. Each batch is atomic, exact-URL and version bound; changed scope, expired or revoked policies are distinct states. The history is durable and account scoped.

This is **read-only monitoring planning**, not independent ownership verification, automatic platform detection, live crawling, scheduled SEO monitoring, AI agent execution or website editing. The 18 logical roles are planned only. V6.2 requires a separate bounded, authorized crawler implementation. No Google or external requests are made by the registry.

### V6.2 — bounded SEO evidence crawler

Open `/seo-crawler` after signing in. This worker is disabled by default. It collects static HTML evidence (title, headings, description, canonical presence, missing alt attributes, and meta robots) and stores per-job observations and response hashes in SQLite. It does not execute scripts, send analytics, follow redirects, or modify websites.

Only after confirming authorization for specific owned HTTPS hostnames, the local operator may set `ZTIN_SEO_CRAWLER=1` and `ZTIN_SEO_CRAWLER_ALLOWED_HOSTS=owned.example.org` (replace the example with exact authorized hostnames, comma-separated) in the untracked `.env.local` configuration, then recreate the container. Each website must have an active technical SEO attestation in `/seo-registry` and a separately confirmed one-shot job. Limits: 20 jobs per rolling day globally, one job per hostname per rolling day, one active worker globally, one robots.txt request plus up to two HTML requests per job. Public DNS and verified HTTPS only. Robots policy is conservative and unsupported or restrictive directives can block collection. Queued jobs expire after one hour; cancellation stops queued work, and revocation prevents subsequent requests, not an already in-flight request. No recurring scheduling or automatic remediation is included.

### V6.3 — automated SEO diagnostics and governed repair proposals

Open `/seo-diagnostics` after signing in. Eligible finished crawl jobs are automatically assessed with 14 versioned static-evidence rules and saved observations. Use **Analyze saved evidence** to backfill earlier eligible jobs without network access. Each job retains flagged, clear and unknown checks, evidence, severity, possible cause, recommended action, validation and previous assessed result for the exact website URL, path and rule. Incomplete evidence never clears a prior flag. A clear result is a sampled observation, not proof of a deployment or ranking improvement.

Local repair drafts are available for flagged findings under a current technical attestation. Optional AI assistance requires locally configured `ZTIN_OPENAI_API_KEY` and `ZTIN_OPENAI_MODEL`, and explicit consent per AI request; sends the rule, severity, validated observation values and fixed recommendation only. A draft is bound to the exact saved payload hash and current site scope. Newer crawl jobs, revoked or changed authorization, stale payloads or repeated approvals block approval. Approved plans are recorded for manual review, not executed. No website writes, analytics events, or recurring crawler capacity expansion. AI output is untrusted advisory text.

### V6.4 — governed SEO remediation rehearsal

Open `/seo-remediation`. The workspace uses the existing ZTIN dashboard styling and lists approved V6.3 diagnostic proposals. Only missing title, meta description and H1 are supported for rehearsal, under a current technical attestation and an exact source proposal. WordPress, ChatGPT Sites and custom profiles are conceptual review labels, **not live CMS connectors**. Other rules require manual review; no indexability, robots, canonical, redirect, server or analytics modifications are possible.

Enter reviewed plain text to generate a diff against an isolated synthetic document. The plan is hash-bound to its source, site, policy version, declared platform and exact before/after fixture. Approve the exact plan, explicitly execute it, and examine the recorded pre-change backup and post-validation result. Failed validation rolls back the local transaction; successful rehearsals may restore the exact local backup. The state machine prevents replay, stale approvals, tampered fixtures and cross-account access. The audit log records each state transition. No production website content is copied, backed up or edited; all writes affect synthetic SQLite fixtures only. No AI text is executed automatically.

### V6.5 — multi-website SEO monitoring and scheduling

Open `/seo-monitoring` using the existing ZTIN dashboard. Each owned website may have a recurring authorization bound to the current exact URL, HTTPS host allowlist, technical policy version, schedule revision, cadence and priority. Cadences are 24, 72, 168 or 720 hours and must be no faster than the attested interval. Priority orders equally due schedules; older due work is considered first. Pausing cancels queued scheduled jobs and prevents additional requests from an in-flight scheduled job at the next permission check; an already sent request cannot be recalled.

Both local operator settings `ZTIN_SEO_CRAWLER=1` and `ZTIN_SEO_MONITORING=1` must be enabled, alongside the existing explicit exact-host allowlist and valid site-specific authorization. Recurring scheduling is disabled by default. The existing global 20-job rolling-day limit, per-host 24-hour cooldown, one active worker, HTTPS/robots rules, request limits and page bounds remain unchanged. The scheduler creates at most one job when the queue is empty, skips missed slots rather than replaying them, and never guarantees a due time. At full capacity 320 distinct hosts would require at least 16 rolling-day budgets; registration does not imply daily coverage.

Dashboard reports show rolling 1/7/30-day job, issue-observation, proposal and synthetic rehearsal counts for a selected site or all current site scopes. In-app notifications show recently observed new flags, flags after unknown evidence, or reobserved clear checks; none establish a repair or ranking improvement. No external notifications, analytics events, website writes, automatic repair or throughput expansion.

### V6.6 — SEO learning and quality evaluation

Open `/seo-learning` from the existing dashboard. This evidence-only workspace reads the current account's exact site scope, diagnostic rules, hash-verified proposals, owner approval/rejection, recorded local rehearsal states and subsequent crawl results. A comparable follow-up must be collected and completed after the approval, on the same site, URL, path, rule version and technical policy version. A newer terminal job with missing or incompatible evidence is inconclusive, not a repaired issue. The two latest post-approval terminal jobs can identify a sampled clear-to-flagged recurrence only when both are comparable and chronologically ordered. No causal ranking or traffic claims are made.

One immutable, hash-bound owner feedback rating per reviewed proposal is recorded in local SQLite and the audit log. Local and AI draft outcomes are separated, with counts for the displayed proposal page rather than distinct issues or a portfolio-wide score. The fourteen-rule knowledge base provides existing rule hypotheses, recommendations and validation guidance. Evidence grades are comparability labels, not model confidence probabilities. No model is trained, no repair executed, no live API called and no crawler setting is changed by this workspace.

### V6.7 — SEO agent orchestration

Open `/seo-agents` from the existing dashboard. Select up to 20 non-demo websites per assessment. Eight deterministic specialist roles form a governed workflow: current technical attestation, supervisor selection of the latest scoped diagnostic run, technical/content/indexing/internal-link analysis, prioritized owner-review candidates and QA handoff. Content and indexing require their policy check categories. The internal-link role reports only stored eligible same-origin link counts; there is no destination graph, content generator or independent indexation verification. Missing, failed or incompatible latest evidence blocks assessment; no older favorable fallback.

Preview is read-only. The owner can record the exact canonical snapshot hash; the server rebuilds within an immediate transaction, rejects changed evidence or scope, and deduplicates identical snapshots. The durable history is account-scoped and hash-checked; it is historical, not current authorization. Recording does not create, approve or execute a repair proposal. No model calls, external requests, traffic generation, scheduler changes, production writes or automated repair occur. Role statuses and dependencies describe deterministic local task evaluation, not deployed autonomous AI agents.

### V6.8 — enterprise SEO agent control center

Open `/seo-control`. Create a pending task for one site from an existing recorded V6.7 assessment, choosing normal/high/critical priority and delay of 0–10080 minutes. The source must be intact and the current owner-attested, compatible single-site assessment must match. A separate owner decision approves the exact task hash and revision. Only one active task per site and 100 active tasks per account are permitted.

Manual Run next selects one approved due task by priority, due time and ID. It revalidates source, current policy and evidence inside an immediate SQLite transaction; a stale or invalid task is blocked. A successful run records or reuses the identical local assessment and preserves the result reference, not a repair. Atomic local execution avoids orphaned running tasks; failed attempts require an owner-confirmed retry, up to three attempts total. Cancellation, rejection, completion and retries are audited and account-scoped. The queue is durable across database restart. No background worker, provider/model invocation, website changes, crawl scheduling or traffic generation is enabled.

### V6.9 — opt-in autonomous local assessment worker

Open `/seo-worker` from the existing dashboard. Background dispatch is disabled by default. With the operator switch and separate time-limited owner opt-in, the worker processes only previously approved due V6.8 local assessment tasks. Each dispatch revalidates the exact evidence and authorization using the same execution path as manual Run next. The worker never creates new recurring tasks or revisits external websites. At most one tick is committed every 30 seconds across processes sharing the database, with rolling limits of 20 dispatches per account and 100 globally per 24 hours. Owner opt-in expires after 1, 4 or 24 hours; pause stops subsequent dispatches. Optional automatic retry applies only to failures dispatched by this worker, at the same revision, with 60/300-second backoff and a three-attempt total limit. Heartbeat, dispatch history and assessment results are durable and account-scoped (heartbeat is global). No live AI calls, website changes, analytics events or traffic generation.

### V7.0 — AI-powered SEO repair intelligence and quality review

Open `/seo-repair-intelligence`. The workspace uses existing local or explicitly consented AI proposals from V6.3 diagnostics, verifies their scope/hash and recomputes the flagged observation from stored crawl fields. It checks current technical attestation, the absence of newer non-cancelled/non-expired crawls, compatible rule versions, and the draft's schema/plain-text structure. AI draft origin is labeled; structural checks are not proof of factual grounding of every model statement or semantic quality. The fixed rule-based hypothesis, recommendation, risk, independent validation checklist, and observed follow-up evidence are shown alongside the untrusted draft. All decisions require review of the exact snapshot hash. The immutable review is separate from the original diagnostic proposal approval and the V6.4 synthetic rehearsal approval; it does not authorize, execute or block those existing workflows. High-risk and unsupported actions remain manual specialist planning only. No new model requests occur in V7.0; the existing consented V6.3 optional provider remains available. Production integration, backup, rollback and repairs are not implemented here.

### V7.1 — controlled staging repair integration
Open `/seo-staging`. Requires a current approved diagnostic proposal and a separate current V7.0 planning-quality approval, followed by exact UTF-8 HTML source import matching the complete 200 HTML observation's SHA-256 and byte count. Only genuinely absent title and meta description elements can be inserted into an explicit, conservative HTML head. No DOM reserialization; the only modification is the escaped insertion before the closing head. Static evidence checks compare all sampled fields except the intended metadata change. Original and candidate hashes, backup, exact approval, local application, restoration and audit records persist in SQLite. Exports are non-rendered attachment files. WordPress/ChatGPT Sites/custom platform labels identify source scope only; no live CMS connector, credentials, remote write, full-site backup, browser verification or production rollback is provided. Dynamic HTML that cannot reproduce the original bytes must be rejected, not force-matched. The crawler does not retain raw HTML; the operator must have an exact authorized source copy already. Do not import personal data or secrets.
