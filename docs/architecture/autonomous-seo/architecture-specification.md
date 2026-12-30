# System specification — ZTIN autonomous SEO subsystem

**Proposal only.** Existing ZTIN capabilities and the new subsystem must be verified separately. The platform goal is to support 320+ authorized sites, not to claim that they have been onboarded or repaired.

## 1. Context and architecture

Website platforms: WordPress, ChatGPT Sites and custom sites. A connection is eligible for write operations only where a platform-supported authorized interface exists and recovery has been tested. Otherwise it remains read-only or recommendation-only.

```mermaid
flowchart TD
  A[Authorized website portfolio] --> B[Registry and connector scopes]
  B --> C[Scheduler and scoped read workers]
  C --> D[GA4 / GSC / crawler / browser / infrastructure]
  D --> E[Source-labelled evidence warehouse]
  E --> F[AI supervisor and specialist agents]
  F --> G[Typed repair proposal and policy validation]
  G --> H{Authorized preapproved action?}
  H -->|Yes| J[Backup and staged execution gateway]
  H -->|No| I[Owner approval or denial]
  I -->|Approved exact payload| J
  I -->|Rejected or expired| M[Durable decision history]
  J --> K{Post-change verification passes?}
  K -->|Yes| L[Close issue with evidence]
  K -->|No| N[Rollback and escalate]
  L --> M
  N --> M
  M --> O[Daily reports and knowledge review]
  O --> F
```

## 2. Full workflow traceability (48 steps)

| Step | Action | Persisted evidence or guard |
|---:|---|---|
| 01 | Register website | Site ID, owner, domain |
| 02 | Classify platform | Platform type and adapter capability |
| 03 | Verify ownership | Control evidence, owner identity |
| 04 | Configure website | Priority, timezone, canonical URL |
| 05 | Map GA4 | Exact property and hostname |
| 06 | Map Search Console | Verified property scope |
| 07 | Configure editing access | Least-privilege connector, supported methods only |
| 08 | Define policy | Allowlist, risk, approval, rate limits, backup |
| 09 | Scan eligible pages | Authorized URL scope, scan ID |
| 10 | Collect HTTP status | Timestamp, status, redirect path |
| 11 | Parse titles/meta/headings | Source evidence and page scope |
| 12 | Inspect links | Destination status and source page |
| 13 | Validate robots and sitemap | Parsed directives, crawl scope, errors |
| 14 | Assess mobile/performance | Lab measurement provenance, device and run data |
| 15 | Retrieve GA4 | Property, hostname, exact period, limitations |
| 16 | Retrieve Search Console | Property, period, retrieval timestamp |
| 17 | Diagnose SSL/DNS/availability | Read-only checks, no automatic DNS changes |
| 18 | Normalize observations | Validation, schema, deduplication, coverage |
| 19 | Classify and deduplicate issue | Fingerprint, severity, first/last observed |
| 20 | Collect before evidence | Hash, source, scoped snapshot |
| 21 | Retrieve prior verified cases | Tenant-isolated knowledge source IDs |
| 22 | Generate repair proposal | Typed action, expected effect, rationale |
| 23 | Preview exact diff | Resource version and proposed payload hash |
| 24 | Validate permissions and risk | Policy version and denied-action reason |
| 25 | Obtain owner approval where required | Identity, payload binding, expiry, decision |
| 26 | Prepare recoverable backup | Backup identifier, recovery feasibility |
| 27 | Execute approved change | Idempotency key, lease, least privilege |
| 28 | Re-scan affected scope | New observation and original finding linkage |
| 29 | Verify issue resolution | Deterministic checks and success assertions |
| 30 | Check regression | Smoke tests, unrelated functionality |
| 31 | Roll back unsuccessful change | Restore verification or escalate |
| 32 | Persist audit result | Execution outcome, evidence, decision |
| 33 | Collect trusted SEO knowledge | Source/version and review metadata |
| 34 | Store verified historical problems | Issue/evidence/repair links |
| 35 | Record failures and successes | Outcomes, rollback and errors |
| 36 | Sanitize content | No secrets, unnecessary personal data or cross-tenant leakage |
| 37 | Generate searchable embeddings | Model/version, corpus digest |
| 38 | Store knowledge | Tenant-scoped pgvector/hybrid index |
| 39 | Retrieve relevant historical cases | Grounding, confidence and source IDs |
| 40 | Evaluate repair candidates offline | Fixtures, negative cases and regressions |
| 41 | Review new automation rules | Human approval, version, policy scope |
| 42 | Monitor agent quality | Precision, false positives, rollback and drift |
| 43 | Store daily operations | Append-oriented daily ledger |
| 44 | Track per-site history | Date, timezone, issue lifecycle |
| 45 | Summarize outcomes | Detected/resolved/reopened/pending/failed/rolled back |
| 46 | Notify authorized owners | Summary, approvals, links and escalation |
| 47 | Compare genuine performance | Exact-period GA4/GSC observations; no causal claim |
| 48 | Prioritize preventive improvements | Recurrence and reviewed playbook candidate |

## 3. Agent responsibility map

The following 18 roles are logical responsibilities (not necessarily 18 independent services or model deployments).

| Agent | Primary remit | Boundary |
|---|---|---|
| Technical SEO | HTTP status, crawl errors, directives, canonical, sitemap | Rule-first, no unapproved changes |
| On-page SEO | Title, meta, headings | Exact content preview |
| Content optimization | Duplicate, stale, thin content; FAQs | Factual review and editorial approval |
| Keyword intelligence | Query, CTR, relevance and keyword overlap | Genuine observed data |
| Indexing intelligence | Index coverage and crawl accessibility | Search engine controls indexing |
| Internal linking | Link health and relevant destinations | Confirm valid replacements |
| Performance | LCP/INP/CLS, cache, scripts | Regression tests, staged changes |
| Mobile UX | Responsive layout and interactions | Preserve design |
| Image optimization | ALT, asset health and compression | Preserve originals and meaning |
| Structured data | Schema checks and proposals | Truthful page-matching data |
| GA4 analytics | Property, tag, event scope and anomalies | Read-only reporting; no fake events |
| Search Console | Search performance and query/page evidence | Provider scope and freshness |
| Competitor intelligence | Public, authorized research and comparison | No copying or restricted crawling |
| Website security | SSL and configuration risk | No automatic privileged security changes |
| Server monitoring | Availability and authorized logs | Least privilege |
| Automated repair | Approved typed adapter calls | No direct model privilege |
| Quality assurance | Browser/staging tests and regression | Synthetic labelled; no lead inflation |
| Continuous learning | Verified outcomes and playbook review | No uncontrolled self-training |

The AI supervisor routes findings, checks budgets and produces structured proposals. A separate policy evaluator and execution gateway enforce permissions. Page content is untrusted input; it cannot alter the agent's system instructions or permissions.

## 4. Data and control contracts

- Observation: tenant_id, site_id, run_id, source, property/hostname, URL, start/end, retrieved_at, coverage, state (ready/missing/limited/error), evidence hash.
- Issue: fingerprint, taxonomy ID, severity, evidence IDs, status (open/triaged/proposed/pending_approval/approved/executing/verified/blocked/failed/rolled_back/escalated/reopened), timestamps.
- Repair plan: exact typed action, target resource, precondition version, diff, rationale, expected result, risk, policy version, tests and proven recovery plan.
- Approval: tenant/site, authenticated reviewer, plan hash, decision, expiry, permission scope. Changed payload or changed resource invalidates approval.
- Execution: attempt ID, idempotency key, lease, backup ID, status, bounded adapter result, audit correlation.
- Verification: original finding, test suite and evidence, pass/fail, regression result, rollback confirmation.
- Daily ledger: tenant, site, date/timezone, new/resolved/reopened/pending/failed/blocked/rolled_back counts, links and data coverage.
- Knowledge case: redacted evidence, outcome, source/version, human review, allowed scope and expiry.

Database entities: tenants/users/roles, websites/connectors, audit runs/observations/pages, findings/issues, repair plans/approvals, executions/verification/rollback, backup references, GA4/GSC historical observations, separate QA evidence, daily history, knowledge corpus/vectors, notifications/audit logs. Credentials are stored outside those records in a restricted secret store.

## 5. Deployment and nonfunctional design

Current deployment target remains local Docker. Candidate future components: FastAPI control plane, PostgreSQL/pgvector, Redis/Celery or equivalent durable scheduling, LangGraph orchestration, Playwright browser tests, HTML crawler, Lighthouse lab performance, optional n8n workflow integration, OpenTelemetry, Prometheus/Grafana, GitHub Actions. These are architecture choices, not installed services.

Read collectors, AI planning and privileged repair workers have separate credentials, permissions, queues and budgets. Cap per-site requests, enforce global provider quota, backoff, leases, idempotency, dead-letter records and cancellation. Restrict outbound network to authorized scope; prevent unauthorized internal resource requests; avoid claims based only on AI output. Authenticated approval is bound to exact payload and resource version, and fails closed.

Production readiness criteria: tenant isolation and authorization tests, safe credential rotation, secret redaction, HTTPS and CSRF protections, backup/restore drills, measured load and resource use, deployment rollback, migration validation, incident alerts and owner support.

## 6. Proposed cadence

15-minute availability checks, hourly critical triage, daily scheduled SEO audits and source sync, weekly keyword/content review, monthly playbook and quality review. These are planning defaults, adjustable to authorization, API quota, rate limits, workload and measured capacity. Staging-first small pilot; no unsupported claims about 320 concurrent sites.

## 7. Evidence boundaries

Analytics counts are historical source observations, not a conversion funnel or proof of causation. QA traffic is isolated from marketing totals. Search Console impressions/clicks are not GA4 sessions; lead-event counts are not unique or qualified leads. Missing/limited records are not zero. Google indexing/rank decisions remain external. Repairs do not promise rankings, volume or leads.
