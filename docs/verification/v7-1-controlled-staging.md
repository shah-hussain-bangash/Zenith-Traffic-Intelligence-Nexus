# V7.1 controlled staging — verification evidence

Date: 2026-12-31 (Dubai). Base: V7.0 df4276902344b6bdcf34c071440458e31390f4f8.
V7.0 Windows deployment was confirmed by operator-supplied Docker and API health output.

## V7.1 automated results
- Final targeted suite: 16 passed, zero failed in 24.932s (7 new tests, 8 V7.0 quality tests, 1 integrated route/navigation test).
- Python compilation and JavaScript syntax validation passed.
- Verified byte-preserving UTF-8/CRLF import/export; escaped metadata insertion only; exact hash and independent current diagnostic/quality approvals; local backup, apply, restart and restoration; stale evidence and mismatched source rejection; duplicate, account isolation, local origin, tampered backup/current artifact, and ambiguous/existing element rejection.
- All observations and documents used for testing were fixtures. No external site requests or analytics events, model calls, CMS writes, production backups or publication.
- The original bytes are retained in the local database, not an offsite backup. The crawler stores a hash, not the source body; a matching authorized copy must be supplied separately. WordPress and ChatGPT Sites output is for human review, not CMS import. Static parser checks are not full browser validation.

Reproduction in ztin-mvp with dependencies:
```powershell
$env:PYTHONPATH="tests;."
$env:ZTIN_SEO_CONTROL_WORKER="0"
$env:ZTIN_SEO_CRAWLER="0"
$env:ZTIN_SEO_MONITORING="0"
python -m unittest test_seo_staging test_seo_repair_intelligence test_release_integration.IntegratedRelease.test_navigation_and_unique_route_names -v
```
Pending: full suite, visual/browser verification, Windows deployment and a separately authorized real staging CMS connector/pilot.
