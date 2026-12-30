# ZTIN Autonomous AI SEO — architecture evidence pack

**Design baseline:** 2026-12-30 | **Status:** proposed, not implemented | **Target:** 320+ authorized websites | **Roadmap:** V6.1–V8.0.

This is a portfolio-ready design record for the proposed AI SEO and website self-healing subsystem. It extends the existing ZTIN local MVP. The artifacts demonstrate architecture and design reasoning, not production performance, actual customer data, traffic generation, or completed website repairs.

![ZTIN visual architecture overview](graphics/00-platform-overview.svg)

[View all 11 rendered architecture graphics](graphics/README.md) · [Full-resolution master PNG](ZTIN-Architecture-Overview.png)

## Evidence index

| Artifact | Purpose |
|---|---|
| [Editable architecture](ZTIN-Autonomous-SEO-Architecture.drawio) | Ten editable diagrams: master system, onboarding, data, agents, issue coverage, approval and repair, storage, learning, deployment and operations |
| [Rendered architecture gallery](graphics/README.md) | 11 scalable graphics: compact overview plus ten diagrams |
| [Overview PNG](ZTIN-Architecture-Overview.png) | Rendered master architecture |
| [Architecture specification](architecture-specification.md) | 48-step workflow, agents, boundaries, deployment and record model |
| [SEO issue catalogue](seo-issue-catalogue.md) | 63 candidate diagnostics and remediation policies |
| [Implementation and acceptance roadmap](implementation-roadmap.md) | V6.1–V8.0 traceable delivery plan and acceptance gates |
| [Verification record](verification-record.md) | What was actually checked and what remains unverified |
| [Artifact manifest](manifest.json) | SHA-256 and byte count for the two diagram artifacts |
| [Verifier](verify_artifacts.py) | Offline structural and integrity checks, no provider calls |

Open the .drawio file in diagrams.net and select the ten tabs. The PNG is the master diagram only. The file is deliberately editable; its details can evolve through reviewed architecture changes.

## Key architecture decisions

- Read-only onboarding first, with explicit write scope per platform and website.
- Typed repair proposals and exact payload-bound approval; fail closed on expired approval, changed resource, absent permission or unsupported connector.
- Evidence-based diagnosis, deterministic checks, governed AI/RAG planning, and separate privileged execution.
- Backups, staged/dry-run validation, post-change verification and rollback before closure.
- GA4, Search Console, infrastructure checks and synthetic QA remain independently labelled. No manufactured visitors, referral attribution or lead events.
- Daily audit history is durable; verified repairs become reviewed playbooks, not self-granted permissions.
- The 320-site count is a target, not a throughput benchmark. The architecture does not guarantee rankings, indexing, traffic or leads.

## Reproduce structural verification

```bash
python docs/architecture/autonomous-seo/verify_artifacts.py
```

No network or live-site modifications are performed by the verifier.
