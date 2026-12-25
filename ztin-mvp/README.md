# ZTIN 0.2 — End-to-End Local MVP

This runnable prototype implements the local data-to-recommendation workflow: website registry, illustrative demo or manually imported source observations, separate observed/estimated/synthetic metrics, rule-based opportunity analysis, exact-hash approval/rejection, approved plan export and activity audit history. It uses FastAPI, SQLite and a responsive vanilla web UI. It is not a live traffic generator, deployed enterprise platform, or connected SEO/AI service.

## Run in Visual Studio Code on Windows

```powershell
git clone https://github.com/shah-hussain-bangash/Zenith-Traffic-Intelligence-Nexus.git
cd Zenith-Traffic-Intelligence-Nexus\ztin-mvp
code .
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn ztin.app:app --host 127.0.0.1 --port 8000
```

Open http://127.0.0.1:8000 and click **Load illustrative demo**. On Visual Studio, open the folder using Python development support and run the same terminal commands. Swagger API reference: http://127.0.0.1:8000/docs. Stop with Ctrl+C.

## Dashboard branding and interface

The 0.2 UI uses a distinct navy, gold and cyan enterprise design, with a website summary, provider-specific metrics, source intelligence, a filterable observation table, clear site-selection controls and a guided approval/export workflow.

To place your company logo in the dashboard, open the **Choose company logo** control in the sidebar and select a PNG, JPEG or WebP file up to 2 MB. The app validates and decodes the image, then retains it in this browser's local storage. Reset logo restores the ZTIN mark. The exact uploaded artwork could not be materialized during development, so no image asset is bundled; select your original image locally. No logo is sent to the backend or committed to the public repository.

The live reference website could not be visually inspected due to managed browser restrictions. The design reflects the user's branding and comparable high-level dashboard needs while remaining visually distinct; no competitor interface was copied. Actual visual/browser verification remains pending.

## Verify

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

The default suite exercises core route/business workflow functions without a socket. For the separate HTTP/ASGI integration suite on an unrestricted development machine, set `$env:ZTIN_HTTP_TESTS="1"` before running the test command. A successful core test does not prove a live server or browser integration.

## Workflow

1. Load illustrative data or register a website locally (registration does not verify ownership; no remote requests occur).
2. Manually import an authorized source observation with period and evidence. Demo sites cannot mix with imported data.
3. View latest observations and their kinds independently; the dashboard does not combine distinct units or estimates.
4. Analyze the selected site; recommendations use deterministic rules and evidence, not an LLM or search-ranking prediction.
5. Approve or reject the exact proposal hash. An approved plan can be exported as JSON for human review, never automatically published.
6. Review local activity history. SQLite data persists in ignored `data/ztin.db`.

## Boundaries and next steps

- Single-user local development only. No authentication, organization isolation, live GA4/Search Console/Ahrefs/Similarweb API credentials, LLM integration, external publisher, synthetic testing worker or cloud deployment yet. Do not expose this server publicly.
- Imported values are user-supplied observations, not independently verified traffic. Synthetic values are classified separately. Demo data is clearly labelled and cannot be appended to via import.
- Replace the rule-based evaluator with reviewed typed agent workflows, implement verified ownership and scoped read-only provider adapters, then independently test authorization, staging, publishing and rollback before production.
- No automated or fabricated audience acquisition, fake search clicks, or analytics manipulation.
