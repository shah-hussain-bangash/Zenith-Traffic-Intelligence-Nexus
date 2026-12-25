# ZTIN v0.6 — Competitor capability gap and development backlog

**Review date:** 2026-12-25 (Dubai). **Current baseline:** v0.5, commit `8369637`.

## Scope and evidence

Reviewed the public Traffic Creator homepage, public product documentation and its October 2026 dashboard announcement. These sources describe the vendor's advertised functionality, not independently verified backend behavior, actual customer results or authenticated account access. Reviewed the ZTIN v0.5 README, current application routes and existing UI. This is a planning document, not a release of the capabilities below.

[Homepage](https://traffic-creator.com/) · [Dashboard announcement](https://traffic-creator.com/blog/new-traffic-creator-dashboard) · [Product overview](https://traffic-creator.com/buy-website-traffic) · [Help center](https://traffic-creator.com/helpdesk/) · [Limitations](https://traffic-creator.com/helpdesk/compliance/what-we-can-and-cannot-guarantee)

## Capability comparison

| Capability | Traffic Creator (published) | ZTIN v0.5 | ZTIN development direction |
| --- | --- | --- | --- |
| Marketing | Product demos, audience coverage, pricing, proof and help | One marketing page with imagery, free preview, FAQ | Original branded product tours, audience use cases, pricing estimator, factual evidence, resources |
| Identity | Verified sign-up and account management | Local registration, login, recovery code, admin | Verification, MFA, password reset and secure organization invitations |
| Website projects | Campaign-oriented workspace | Local site registry and selection | Bulk import, grouping, ownership verification, portfolio-wide comparison for 320+ sites |
| Campaign setup | Guided setup and preview; editable campaigns | Basic planning form and status | Draft wizard, audience objectives, budget and dates, UTM builder, approval, editable plans |
| Audience | Geography, channel, device controls | Broad channel categories | Genuine audience research and segment planning; measure actual geography, device and channel outcomes |
| Overview | Time series, plan progress, usage | Imported metric cards and source breakdown | Date range, verified-provider time series, plan-vs-actual, alerts, drilldowns |
| Analytics | Source, location, devices, engagement and top pages | Basic manual report imports | Read-only authorized GA4 and Search Console, CSV import, metric provenance, conversion and landing-page reports |
| Search and local | Search-click and local campaign pages | Rule-based SEO proposals | Query and rank monitoring from authorized data; useful content, technical SEO and local business listing optimization |
| Commercial | Credit balances, checkout, bills | No billing | Usage quotas, subscription plans, test-mode billing, receipts; no sale of fabricated visits |
| Agency | Branding and reseller workspace | Browser-local logo and local accounts | Tenant isolation, team roles, workspace branding, agency client reporting |
| Developer tools | API key management | Local API docs | Scoped credentials, audit, quotas, webhooks and provider adapters |
| Help and settings | Support, profile and theme | Account page and basic FAQ | Help center, support tickets, consent settings, accessible themes |
| Traffic generation | Simulated sessions and automated search clicks | Not implemented | Do not emulate synthetic traffic as human/organic traffic. Isolated authorized QA testing is separate from acquisition reporting. |

## Implementation sequence

1. **v0.6 experience:** original public website navigation, feature/product pages and interactive pricing estimator with clear non-payment status; richer portal overview; campaign draft wizard; audience, schedule, budget and UTM planning; date filters and demo time-series charts explicitly labelled.
2. **v0.7 website intelligence:** bulk CSV registry import, site groups, verified ownership, authorized read-only GA4 and Search Console integrations; honest separate Ahrefs/Similarweb estimates (subject to authorized access); real reports with dates, source, units, freshness and uncertainty.
3. **v0.8 growth execution:** site audit, content gap and keyword analysis, local SEO planning, distribution workflows for opt-in email and legitimate channels. Approval queues and outcome measurements. No automated search clicks, falsified engagement or fabricated referrals.
4. **v0.9 agency operations:** organization tenancy, roles, client portal, custom branding, support, budget and subscription workflows; scoped API and audit.
5. **v1.0 production readiness:** security/threat-model review, tested tenant isolation, privacy controls, observability, backups, deployment and independent outcome evaluation.

## Acceptance gates

- No fake customer metrics, testimonials or claims of live integrations.
- Keep observed, estimated, manually supplied, demo and synthetic QA data distinguishable.
- The interface must be visually distinct from the competitor, retain ZTIN branding and offer genuine useful capabilities.
- Every new feature has functional controls, API validation, persistent storage when required, tests and documented limitations.
- Never promise Google rankings, Similarweb or Ahrefs estimates, or a certain volume of organic visitors.
- Verify end-to-end flows, mobile and desktop layouts, and real authorized integrations before declaring readiness.
