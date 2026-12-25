# ZTIN 2.0 — Agentic Organic Growth Reference Architecture

> **Status: proposed architecture, not deployed or benchmarked.** Public reference design; no production identifiers, credentials, private customer data, or confidential operating details. Version 2.0 expands the original architecture comparison with an implementation-oriented blueprint.

## 1. Design goals

- Discover genuine audience demand and prioritize useful, original website improvements.
- Use typed, permission-scoped AI recommendations with auditable human approval.
- Separate observed first-party metrics, external estimates, and synthetic QA telemetry.
- Coordinate multi-site operations without compromising site isolation or editorial quality.
- Measure outcomes against pre-change baselines; avoid promising search rankings or artificial traffic counts.

## 2. Enterprise system context and control planes

```mermaid
flowchart TB
 subgraph Experience["Experience plane"]
  UI["Growth console and approvals"]
  REPORT["Portfolio reporting"]
 end
 subgraph Control["Control plane"]
  API["API gateway and identity"]
  POLICY["Policy and authorization"]
  REG["Verified site registry"]
  ORCH["Durable workflow orchestration"]
  BUDGET["Workload and cost budgets"]
 end
 subgraph Intelligence["Intelligence plane"]
  INGEST["Read-only source adapters"]
  QUALITY["Schema, freshness and provenance validation"]
  KNOW["Search and content knowledge base"]
  A["Opportunity and intent agent"]
  T["Technical audit agent"]
  E["Editorial and entity agent"]
  P["Prioritization and evaluation agent"]
 end
 subgraph Execution["Controlled execution plane"]
  DRAFT["Proposed change set and evidence"]
  APPROVE{"Independent human approval"}
  PRE["Staging and preflight checks"]
  PUB["Supported publishing adapters"]
  POST["Post-publish verification and rollback"]
 end
 subgraph Measurement["Measurement plane"]
  OBS["Observed first-party metrics"]
  EST["Provider estimates"]
  QA["Authorized QA telemetry only"]
  EVAL["Baseline, outcome and uncertainty evaluation"]
 end
 UI --> API
 API --> POLICY
 POLICY --> REG
 POLICY --> ORCH
 BUDGET --> ORCH
 REG --> INGEST
 INGEST --> QUALITY --> KNOW
 ORCH --> A
 ORCH --> T
 ORCH --> E
 KNOW --> A
 KNOW --> T
 KNOW --> E
 A --> P
 T --> P
 E --> P
 P --> DRAFT --> APPROVE
 APPROVE -->|Approved exact change| PRE --> PUB --> POST
 APPROVE -->|Needs revision| DRAFT
 POST --> OBS
 INGEST --> OBS
 INGEST --> EST
 REG --> QA
 OBS --> EVAL
 EST --> EVAL
 QA --> REPORT
 EVAL --> REPORT
 EVAL --> P
 classDef control fill:#244c72,color:#fff,stroke:#638cb6
 classDef intel fill:#22634d,color:#fff,stroke:#74af94
 classDef governance fill:#62467d,color:#fff,stroke:#b69dd0
 classDef measurement fill:#394e64,color:#fff,stroke:#83a3c8
 class API,POLICY,REG,ORCH,BUDGET control
 class INGEST,QUALITY,KNOW,A,T,E,P intel
 class DRAFT,APPROVE,PRE,PUB,POST governance
 class OBS,EST,QA,EVAL measurement
```

## 3. Twenty-four proposed growth capabilities

| Domain | Capabilities | Expected evidence |
|---|---|---|
| Search intelligence | Query opportunity discovery; intent clustering; rank trend monitoring; competitor content-gap analysis | Source-linked query and landing-page opportunity records |
| Technical SEO | Sitemap and indexability auditing; canonical and duplicate detection; broken-link auditing; mobile/performance diagnostics | Reproducible page-level checks and issue evidence |
| Content intelligence | Content inventory; topical/entity mapping; editorial recommendations; freshness and factual-quality checks | Original reviewed proposals with source and change history |
| Site growth | Internal-link recommendations; accessibility improvements; conversion journey analysis; legitimate outreach planning | Approved changes and measurable engagement outcomes |
| Analytics intelligence | GA4 reconciliation; Search Console metrics; distinct Ahrefs estimates; distinct Similarweb estimates | Source, time window, unit, freshness and confidence for each metric |
| Governance and operations | Verified ownership; permissioned publishing; immutable approval trail; regression and rollback | Audit events, approval bindings, safety and recovery tests |

## 4. Agent contracts

Agents propose bounded actions, not unrestricted changes.

| Agent | Input | Output | Permission |
|---|---|---|---|
| Opportunity | Authorized query and landing-page metrics | Ranked opportunities with evidence | Read |
| Technical auditor | Approved website inventory | Findings with affected URLs and reproducible checks | Read |
| Editorial | Page content, verified facts, intent | Draft change set with evidence and uncertainty | Draft |
| Link graph | Site page and internal-link graph | Relevant, non-spammy link recommendations | Draft |
| Growth evaluator | Baseline and post-change observations | Outcome report, limitations, next test | Read |
| Publishing coordinator | Independently approved change set | Versioned publishing receipt | Scoped write only |
| Security reviewer | Policy and requested changes | Risk findings and deny reasons | Read; fail closed |

All tools have typed schemas, declared permissions, timeouts, and audit correlation IDs. An LLM recommendation cannot grant its own execution rights. Escalation and irreversible operations remain outside automated authority.

## 5. Change approval and execution sequence

```mermaid
sequenceDiagram
 participant S as Scheduler
 participant A as Growth Agent
 participant P as Policy Service
 participant H as Human Reviewer
 participant W as Publishing Worker
 participant V as Verifier
 S->>A: Evaluate verified site
 A->>P: Proposed change and evidence
 P-->>A: Validate ownership and risk
 A->>H: Exact change diff and rollback plan
 H->>P: Approve immutable payload hash
 P->>W: Authorized bounded job
 W->>W: Check expected page version and idempotency
 W->>V: Stage or publish through supported interface
 V-->>W: Verification result
 alt Regression or mismatch
  W->>W: Roll back or stop for review
 else Verified
  W->>S: Receipt and follow-up measurement task
 end
```

State machine: DRAFT → REVIEW_REQUIRED → APPROVED → EXECUTING → VERIFIED; alternate terminal states REJECTED, FAILED, CONFLICT, ROLLED_BACK. Changes in payload, target version or risk invalidate prior approval. Retries require idempotency keys and bounded attempts.

## 6. Backend and data design (candidate)

Candidate stack for prototyping: Next.js, FastAPI/Pydantic, PostgreSQL, Redis, LangGraph, event queue, object storage, container workers, Terraform and CI/CD. Cloud and provider selection remain design decisions, not claims about deployed systems.

Core entities:

| Entity | Key fields |
|---|---|
| site | site_id, tenant_id, canonical_url, ownership_status |
| source_connector | connector_id, site_id, source_type, scope, secret_reference |
| page_snapshot | site_id, page_id, content_hash, observed_at |
| metric_observation | site_id, source, metric, value, unit, period_start, period_end, freshness, quality |
| opportunity | site_id, page_id, category, evidence_ref, priority, confidence |
| change_set | change_id, expected_version, payload_hash, proposal, rollback_ref, state |
| approval | change_id, payload_hash, approver, decision, timestamp |
| execution | change_id, idempotency_key, attempt, outcome, receipt |
| evaluation | change_id, baseline_period, observation_period, outcome, caveats |
| audit_event | event_id, tenant_id, actor, action, correlation_id, timestamp |

Every query enforces tenant scope; secrets are stored outside data rows and repository files. Analytics event provenance is immutable and ingestion deduplicates by provider and source-specific key. Retention is policy-driven.

## 7. Organic opportunity ranking

Illustrative priority model, not a search-ranking prediction:

**Priority = (demand × relevance × business value × evidence confidence) / (effort + risk)**

Normalize inputs, avoid division by zero, and show component scores, underlying evidence and uncertainty. Human reviewers can override with a reason. Never optimize solely for counts or use fake search clicks.

Examples of legitimate high-value work: resolve accidental noindex; improve informative page titles; consolidate duplicate pages; add unique evidence and useful answers; improve internal navigation; validate mobile experience. Indexing or ranking gains cannot be guaranteed.

## 8. Measurement framework

| KPI | Source | Evaluation |
|---|---|---|
| Search impressions and organic clicks | Search Console | Pre/post comparable periods, segmented by page/query |
| Engaged organic sessions and conversion events | GA4 | Channel and landing page, excluding known synthetic QA |
| Organic keyword visibility | Ahrefs if authorized | External estimate, source-labelled |
| Website reach estimate | Similarweb if authorized | External estimate, no forced reconciliation |
| Indexability and quality | Own checks and authorized inspection | Compare issue counts, validate fixes |
| Change success / rollback | Execution and audit logs | Verified writes, failures and rollback rate |
| QA uptime and latency | Separate test telemetry | Reliability only; never audience KPIs |

No forced matching across providers. Missing data is unknown, not zero. Display measurement windows, lag, timezone, source and uncertainty; observational pre/post results are not necessarily causal.

## 9. Reliability, security and test gates

- Idempotent job dispatch, bounded retries, dead-letter queue, backpressure and per-site quotas.
- Allowlisted verified sites; fetch safeguards against private-network targets and unsafe redirects.
- Read-only default source permissions; scoped write service separated from AI components.
- Secrets manager references, private data redaction, rate limits, audit events and tenant isolation.
- CI: lint, typed contracts, unit tests, integration tests, authorization/approval tests and secret scanning.
- Before a publishing pilot: prove stale approvals, payload mutation, duplicate jobs and cross-tenant requests are rejected; demonstrate rollback.
- Before scaling: measure connector reliability, cost, freshness, throughput, error budget and human review load. Targets require load-test evidence.

## 10. Delivery checkpoints

| Stage | Gate |
|---|---|
| Discovery | Review public architecture; agree metric definitions and data access |
| Read-only MVP | Verify site ownership, authorized metric ingestion, freshness and normalized reporting |
| Intelligence MVP | Reproducible audits and evidence-backed recommendations |
| Approval pilot | Exact-diff approval, conflict detection, rollback verification |
| Controlled growth pilot | Baselines, small approved changes and transparent outcome reports |
| Scale | Capacity, cost, security and operational evidence; progressive rollout |

**Improvement over the initial conceptual design:** explicit agents and contracts, separated control/execution/measurement planes, durable approval state, data model, evidence-driven scoring, failure recovery and testable rollout gates. These are proposed engineering improvements; they do not establish competitive performance or traffic growth until implemented and verified.

## References

- [Google Search Central: SEO starter guide](https://developers.google.com/search/docs/fundamentals/seo-starter-guide)
- [Ahrefs: organic traffic metric](https://help.ahrefs.com/en/articles/1863206-what-is-organic-traffic-in-ahrefs-and-how-do-we-calculate-it)
- [Similarweb: data methodology](https://support.similarweb.com/hc/en-us/articles/360001631538-Similarweb-Data-Methodology)
