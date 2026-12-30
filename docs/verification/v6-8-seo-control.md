# V6.8 — SEO agent control center
Date: 2026-12-30. Base V6.7 d65eb9d1d14641e70fa64156e350ceb6278ebec8.

## Scope
Durable owner-reviewed local assessment tasks (one active per site, 100 per account), priority and relative delay up to seven days, exact source-run and single-site assessment hash, task hash/revision approval, reject/cancel/retry, audited transitions and account-scoped history. Manual run-next selects one approved due task ordered by priority/due/id; revalidates source integrity, authorization and current evidence, records/reuses a matching local assessment, and atomically records the result. Explicit failed-task retry capped at three attempts; stale evidence is blocked. A transaction and savepoint protect local state; no running worker or external side effects. Existing crawler capacity is unchanged. Model calls, background execution, traffic and production writes remain disabled.

## Verification
- Nine new control tests and one integration navigation/unique route test passed (10 total in 14.618 seconds). Synthetic fixture scenarios: separate approval, wrong hash/revision/confirmation, active-site duplicate, due delay, reject/cancel, priority (two sites), source staleness and revocation, source integrity, account isolation, restart persistence, retry cap with injected failures, concurrent run-next and tampered approval, no extra crawler/proposal/repair side effects, local request guards.
- Local HTTP smoke passed: health 200, login redirect 303, signup 201, dashboard/CSS/JS/API 200, disabled worker, empty queue. Python compile and JS syntax passed. Four stylesheet references match V6.7; no existing stylesheet changes.
- V6.7 full regression: 234 tests run, 231 passed, 3 skipped, zero failures (264.264 seconds). V6.8 full regression initiated, final result pending.
- Visual browser verification and live provider/production verification pending; no live LLM agent, website repair, independent ranking improvement or 320-site load test is claimed.
