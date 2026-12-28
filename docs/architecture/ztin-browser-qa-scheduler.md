# ZTIN browser QA scheduler — implementation (local MVP)

## Execution flow

```mermaid
flowchart TD
    A[Authenticated localhost QA lab] --> B[Schedule API and explicit authorization]
    B --> C[(SQLite schedule and session records)]
    D[FastAPI lifecycle worker: 15 second poll] --> C
    C --> E{Due and eligible?}
    E -->|Atomic claim| F[One sandboxed offline Chromium fixture]
    F --> G[Persist checks, outcome and elapsed time]
    G --> C
    C --> H[Account-scoped schedule status and recent results]
    A --> I[Independent manual QA-only GA4 diagnostic]
    I --> J[Dedicated GA4 test property]
```

The scheduled worker never calls the analytics endpoint. The fixture contains trusted fixed HTML and JavaScript, blocks network access, and uses a fresh context. The independent GA4 diagnostic is explicitly initiated by an operator.

## Data and API

- `browser_qa_schedules`: account, viewport, interval, maximum attempts, creation/expiry/next-run Unix timestamps and state.
- `browser_qa_sessions.schedule_id`: nullable reference to a schedule, preserving existing manual tests. Existing session records remain intact.
- GET and POST `/api/browser-qa/schedules`: account-scoped history and explicit schedule creation.
- POST `/api/browser-qa/schedules/{schedule_id}/control`: pause, resume or stop.
- Existing GET/POST `/api/browser-qa/sessions`: recent evidence and manual fixture check.
- Job states: scheduled, paused, stopped, completed, expired. A running attempt is represented separately by its session record. A completed schedule has exhausted its attempt budget, not necessarily passed every check.

## Runtime guarantees and limits

Both browser session and scheduler flags must be enabled; defaults are off. First attempt is eligible immediately. Each schedule has 1–12 attempts and a maximum lifetime of 24 hours, with at most one active (including paused) schedule per account. The service permits at most 24 scheduled attempts per rolling 24 hours; manual and scheduled work share a five-minute global cooldown by default. The explicit local `ZTIN_QA_BROWSER_FAST_TEST=1` profile (with both browser flags enabled) permits a two-minute interval and shared cooldown for offline acceptance; disabling it restores five-minute pacing even for existing schedules. These are local QA resource limits, not audience delivery targets.

SQLite BEGIN IMMEDIATE serializes reservations. Each attempt is recorded before execution. Stale running records are marked interrupted after five minutes, and failed/interrupted attempts count toward the finite budget. The scheduler does not catch up missed slots; the next slot is measured from actual execution start. Pause/stop blocks future reservations; a claimed attempt can finish. Account disabling blocks future runs. Normal shutdown waits for the worker to finish its current tick.

## Acceptance

Automated tests use mocked browser results, controlled time, real SQLite, HTTP authentication checks and the actual background worker lifecycle. Local end-to-end Docker acceptance with a real sandboxed Chromium schedule remains required. This component is not a distributed worker service, production synthetic user generator, audience acquisition engine, or live analytics delivery mechanism.
