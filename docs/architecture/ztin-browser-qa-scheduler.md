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

The browser fixture itself never calls an analytics endpoint. Optional schedule-result telemetry is handled by a separate delivery function in the lifecycle worker. The fixture contains trusted fixed HTML and JavaScript, blocks network access, and uses a fresh context. The independent manual GA4 diagnostic is explicitly initiated by an operator.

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

Automated tests use mocked browser results, controlled time, real SQLite, HTTP authentication checks and the actual background worker lifecycle. Local end-to-end Docker acceptance with a real sandboxed Chromium schedule remains required. This component is not a distributed worker service, production synthetic user generator, audience acquisition engine, or production analytics delivery mechanism.

## Optional QA telemetry extension

A separate schedule-level consent binds the dedicated QA property and measurement ID. A durable report record is linked to the schedule; only completed schedules with that recorded approval are eligible. The lifecycle worker validates and sends one custom result summary using a fixed Google Measurement Protocol endpoint and a server-only secret. The fixture stays offline. Reports are limited to four attempts per rolling day and five-minute spacing, with 15-minute freshness and no retries on unknown outcomes. The event contains real diagnostic counts and a stable synthetic installation identifier, not a human-session identifier or page view. No production property may be configured. HTTP accepted is distinct from provider receipt.

## Phase 3.1 — read-only receipt verification

New schedule summaries use a unique report reference and normal custom event collection (no debug mode, synthetic engagement duration or sessions). Register the event-scoped custom dimension `qa_report_id` in the dedicated QA property before publishing new summaries. Optional dedicated read-only OAuth credentials allow the Data API to query exact event name and reference. The receipt state and count are saved separately from HTTP delivery state. Earlier summaries have no reference; aggregate results are explicitly not individual receipt proof. Verification never resends events or modifies GA4 filters, custom dimensions or key events. Local QA evidence remains authoritative for browser execution.
