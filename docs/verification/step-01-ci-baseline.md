# Step 1 — Automated test baseline

Review date: 2026-12-27. Application baseline: `f619d1458918a1625965f7193158176bdc80a024`.

## Scope

This step adds GitHub Actions and replaces the two introductory READMEs with current implementation, setup and verification boundaries. Application behavior is unchanged.

## Local evidence

Environment: Linux, Python 3.12.16.

Run from `ztin-mvp`:

```bash
ZTIN_HTTP_TESTS=1 python -m unittest discover -s tests -v
```

Baseline result: **45 tests passed**, including all three opt-in in-process HTTP/ASGI tests, 38 core tests and four Google setup tests.

HTTP tests use ASGI transport rather than a separately running socket server. External analytics, email, model, publisher and payment behavior is mocked. This result does not establish live provider authorization, rendered browser acceptance, successful Docker build or measured customer outcomes.

## Hosted test configuration

[Workflow](../../.github/workflows/ztin-tests.yml) runs on main pushes, pull requests targeting main, and manual dispatch:

| Runner | Python |
|---|---|
| Ubuntu | 3.12 |
| Ubuntu | 3.13 |
| Windows | 3.12 |

The workflow enables `ZTIN_HTTP_TESTS=1`, disables optional workers, uses a temporary database, requires no service secrets, and grants read-only repository permission. Checkout and Python setup actions are pinned to verified release commit SHAs. Each job has a ten-minute timeout.

[Actions results](https://github.com/shah-hussain-bangash/Zenith-Traffic-Intelligence-Nexus/actions/workflows/ztin-tests.yml) are the authority for each pushed revision. Local success is not a claim that hosted jobs passed.

## Remaining acceptance work

1. Observe hosted jobs and resolve any platform-specific failures.
2. Verify Docker startup, persistence and restore locally.
3. Record rendered desktop/mobile application checks.
4. Authorize real read-only analytics providers and validate report scope and freshness.
5. Verify Stripe sandbox events and entitlement handling before claiming subscription support.

Sync backfill and refreshed observations belong to the next implementation step.
