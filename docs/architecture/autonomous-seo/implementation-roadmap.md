# Implementation and acceptance roadmap

Design roadmap only; no module below has been declared complete in this evidence pack.

| Version | Deliverable | Acceptance gate |
|---|---|---|
| V6.1 | Website registry and authorization | Tenant isolation, ownership/scope verification, read-only default |
| V6.2 | Multi-site crawler | Scope limits, redirect controls, rate limits, deduplicated observations |
| V6.3 | Technical SEO diagnostics | Positive and negative fixtures, evidence-backed findings |
| V6.4 | Supervisor and agents | Typed tool requests, bounded routing, grounded diagnosis, prompt-injection tests |
| V6.5 | RAG knowledge base | Tenant-separated retrieval, source/version provenance, redaction |
| V6.6 | Content optimization | Accurate drafts, preview, review, no unintended publishing |
| V6.7 | Keyword and competitor intelligence | Exact GSC comparison, lawful public research, uncertainty |
| V6.8 | Indexing diagnostics | Crawl and canonical evidence; no guarantees about indexing |
| V6.9 | Automated repair planning | Typed diff, risk classification, expected verification, backup plan |
| V7.0 | Owner approval and governance | Exact payload-bound authenticated approval, expiry, deny and replay tests |
| V7.1 | WordPress remediation | Staging-only pilot, authorized API, idempotency and rollback |
| V7.2 | ChatGPT Sites integration | Verify supported authorized editing interface; otherwise recommendation-only |
| V7.3 | Performance optimization | Baseline and post-change measurements, regression checks |
| V7.4 | Backup and rollback | Restore test, failure injection, verified recovery or escalation |
| V7.5 | Daily history and audit | Append-oriented transitions, dedupe, timezone and owner reports |
| V7.6 | Governed continuous learning | Versioned playbooks, offline evaluation, approval before new rules |
| V7.7 | Parallel worker infrastructure | Measured throughput, backpressure, quotas, leases, crash recovery |
| V7.8 | SEO dashboard and reporting | Scoped drill-down, separate QA, genuine GA4/GSC, no missing-to-zero |
| V7.9 | Security and production acceptance | Threat model, tenant/access tests, staging load/restore and audit validation |
| V8.0 | Enterprise release | Completed signed acceptance gates, staged rollout, owner review, documented limitations |

## Rollout stages

1. Offline fixtures and deterministic checks; no external modifications.
2. Single authorized read-only pilot, establish baselines and source coverage.
3. Staging repair pilot with tested backups and exact approval.
4. Controlled production allowlist after owner authorization.
5. Gradual portfolio cohorts; increase scope only after measured capacity, accuracy, rate and rollback review.
6. Continuous quality monitoring; pause or revoke automation on regressions or authorization changes.

## Evidence expected at release

- Test commands, date, commit, results and failure records.
- Actual provider read receipt with scope and timestamp, no secrets.
- Before/after repair evidence, approval binding and rollback test.
- Measured worker capacity, per-site limits, quota handling and resource use.
- Actual portfolio onboarding count, not a target.
- Actual genuine organic visibility/lead observations with source/date, not forecasts or fabricated user events.
