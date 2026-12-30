# Architecture graphics gallery

**Design evidence only:** diagrams depict the proposed architecture, not verified production operation. Click an image to inspect at full resolution. Editable source: [Draw.io](../ZTIN-Autonomous-SEO-Architecture.drawio).

![Compact platform overview](00-platform-overview.svg)

## ZTIN | Autonomous AI SEO platform

End-to-end control plane for 320+ websites • proposed architecture • read-only by default

![ZTIN | Autonomous AI SEO platform](01-master-architecture.svg)

## Onboarding | Identity & authorization

A website is not eligible for writable automation until control, permissions and recovery are verified.

![Onboarding | Identity & authorization](02-website-onboarding.svg)

## Observability | Data acquisition plane

Separate analytics observations, synthetic QA and website health. Preserve source, coverage, timing and missing-data status.

![Observability | Data acquisition plane](03-collection-synchronization.svg)

## Intelligence | Specialist agents

Supervisor invokes deterministic checks and narrowly scoped AI tools. No direct privileged execution from model output.

![Intelligence | Specialist agents](04-agent-orchestration.svg)

## Remediation | Technical and editorial issue coverage

Detect all supported checks; repair only with verified platform access and change policy. Diagnose-only where direct control is unavailable.

![Remediation | Technical and editorial issue coverage](05-seo-issue-catalog.svg)

## Control plane | End-to-end remediation lifecycle

Every write is scoped, previewed and traceable. Fail closed on missing permission, stale state, unsafe changes or failed verification.

![Control plane | End-to-end remediation lifecycle](06-approval-repairs.svg)

## Storage | Evidence, issue lifecycle and analytics

Logical data architecture. Credentials are stored separately; raw and derived records preserve ownership and source lineage.

![Storage | Evidence, issue lifecycle and analytics](07-data-audit.svg)

## AI learning | Governed knowledge lifecycle

Retrieval and validated repair playbooks first; no uncontrolled self-training or automatic expansion of tool permissions.

![AI learning | Governed knowledge lifecycle](08-learning-evaluation.svg)

## Deployment | 320-site scalable worker topology

Start on local Docker. Production scaling is gated by measured capacity, permissions, provider quotas, isolation and recovery tests.

![Deployment | 320-site scalable worker topology](09-runtime-security.svg)

## Operations | Daily loop and implementation gates

Schedule by priority and quota; deliver outcomes, not promised traffic or ranking. V6.1–V8.0 is a proposal, not an implemented release.

![Operations | Daily loop and implementation gates](10-operations-roadmap.svg)
