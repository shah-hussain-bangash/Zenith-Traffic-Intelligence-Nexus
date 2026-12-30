# V6.5 — multi-website SEO monitoring and scheduling
Date: 2026-12-30. Based on V6.4. Offline fixtures only.

## Implemented
- Durable per-website recurring owner authorization and version-bound technical attestation; daily, every 3 days, weekly and every 30 days schedules, four priorities, pause and reauthorize, persistent history.
- Existing crawler integration: both operator flags, exact HTTPS host allowlist and valid scope required. Oldest due first, priority as tie-breaker; one scheduled job only when no active/queued crawl exists. Shared 20 jobs/rolling day, one/host/day, one active worker and two HTML pages per job remain unchanged. No catch-up burst.
- Scheduled-job revision and current authorization rechecked at claim and each permission check; pause cancels queued scheduled jobs, blocks subsequent in-flight requests (cannot recall already sent requests). Manual jobs retain existing guards.
- Evidence reporting for 1/7/30 rolling days, current approved account-owned site URLs, diagnostic history changes, in-app notifications, proposal and rehearsal status totals. Unknown data never implies clearance; observed clear is not confirmed repair.
- Existing ZTIN dashboard CSS and navigation conventions retained, no existing stylesheet modifications.

## Verification
- 16 targeted tests passed in 15.417 seconds: nine new monitoring tests, six crawler regression tests, one integrated navigation test. Includes 320 registered synthetic records (one authorized schedule), budget, cooldown, pause/restart, priority, operator switches, worker integration via mock collection, cross-account access, and report transitions.
- Python compile and JavaScript syntax checks passed. Local HTTP smoke: health 200, fixture signup 201, dashboard/JS/CSS 200, same four existing CSS references as remediation, monitoring/report APIs 200, operator disabled and limit 20.
- Full regression suite: 220 tests passed in 156.543 seconds (exit code 0), with isolated database and external workers disabled.

## Limitations
No live external crawling, analytics events, repair execution, external alerts, visual browser verification or actual 320-host throughput test. Monitoring requires separate opt-in and valid recurring authorization per site; daily due dates do not guarantee daily coverage. 320 distinct hosts require at least 16 rolling-day budgets even with no congestion. Registration capacity is distinct from production crawl capacity. At this stage, reports count recorded observations and plans, not unobserved issues, genuine visitors, ranking improvements or verified live repairs.
