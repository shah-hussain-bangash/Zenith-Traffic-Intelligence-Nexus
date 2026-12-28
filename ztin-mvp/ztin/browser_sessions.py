"""Bounded, local browser-session QA on a trusted fixture. No external destinations."""
import json
import os
import time
from typing import Literal

from fastapi import Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, StrictBool
from starlette.concurrency import run_in_threadpool

COOLDOWN = 300
VIEWPORTS = {"desktop": {"width": 1280, "height": 800}, "mobile": {"width": 390, "height": 844}}
# This is a fixed local test document; no remote HTML, input, links or assets are used.
FIXTURE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>ZTIN synthetic browser fixture</title>
<style>body{font:16px system-ui;margin:0;padding:24px}main{max-width:640px;margin:auto}
button{padding:12px;max-width:100%}section{margin-top:24px;overflow-wrap:anywhere}</style></head>
<body><main><h1>ZTIN synthetic browser fixture</h1>
<a href="#review">Review test section</a>
<section id="review"><h2>Local interaction check</h2>
<button type="button" id="confirm">Confirm test interaction</button>
<p id="result" role="status">Pending</p></section></main>
<script>document.getElementById("confirm").addEventListener("click",function(){
document.getElementById("result").textContent="Confirmed";});</script>
</body></html>"""


class BrowserSessionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    authorized: StrictBool
    viewport: Literal["desktop", "mobile"]


def local_only(request):
    if request.url.hostname not in {"127.0.0.1", "localhost", "::1"}:
        raise HTTPException(403, "Local QA lab only")
    origin = request.headers.get("origin")
    if origin and origin != str(request.base_url).rstrip("/"):
        raise HTTPException(403, "Same-origin QA lab only")


def enabled():
    return os.getenv("ZTIN_QA_BROWSER_SESSIONS") == "1"


def run_fixture(viewport):
    """One fresh, offline Chromium context; no site navigation or analytics requests."""
    start = time.monotonic()
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return "browser_unavailable", 0, {}
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True, chromium_sandbox=True, timeout=12000)
            try:
                context = browser.new_context(
                    offline=True, java_script_enabled=True, service_workers="block",
                    viewport=VIEWPORTS[viewport], accept_downloads=False,
                )
                try:
                    context.route("**/*", lambda route: route.abort())
                    page = context.new_page()
                    page.set_default_timeout(5000)
                    page.set_content(FIXTURE, wait_until="load", timeout=5000)
                    checks = {"document_loaded": page.title() == "ZTIN synthetic browser fixture"}
                    page.get_by_role("link", name="Review test section").click()
                    checks["local_navigation"] = page.url.endswith("#review")
                    page.get_by_role("button", name="Confirm test interaction").click()
                    checks["interaction"] = page.get_by_role("status").inner_text() == "Confirmed"
                    checks["viewport_fit"] = page.evaluate("() => document.documentElement.scrollWidth <= innerWidth")
                    result = "passed" if all(checks.values()) else "failed"
                finally:
                    context.close()
            finally:
                browser.close()
        return result, round((time.monotonic() - start) * 1000), checks
    except Exception:
        return "browser_error", round((time.monotonic() - start) * 1000), {}


def install(app, db, log, require_user):
    with db() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS browser_qa_sessions(
            id INTEGER PRIMARY KEY, account_id INTEGER NOT NULL REFERENCES accounts(id),
            viewport TEXT NOT NULL, started INTEGER NOT NULL, finished INTEGER,
            state TEXT NOT NULL, elapsed_ms INTEGER, checks TEXT NOT NULL DEFAULT '{}')""")
        c.execute("CREATE INDEX IF NOT EXISTS browser_qa_sessions_owner ON browser_qa_sessions(account_id,id)")

    def view(row):
        return {**dict(row), "checks": json.loads(row["checks"])}

    @app.get("/api/browser-qa/sessions")
    async def browser_sessions(request: Request, user_id: int = Depends(require_user)):
        local_only(request)
        with db() as c:
            rows = c.execute("SELECT id,viewport,started,finished,state,elapsed_ms,checks FROM browser_qa_sessions WHERE account_id=? ORDER BY id DESC LIMIT 20", (user_id,)).fetchall()
            return {"enabled": enabled(), "sessions": [view(row) for row in rows], "cooldown_seconds": COOLDOWN}

    @app.post("/api/browser-qa/sessions", status_code=201)
    async def browser_session_run(item: BrowserSessionRequest, request: Request, user_id: int = Depends(require_user)):
        local_only(request)
        if not item.authorized:
            raise HTTPException(403, "Explicit synthetic session authorization required")
        if not enabled():
            raise HTTPException(503, "Enable ZTIN_QA_BROWSER_SESSIONS=1 in local configuration")
        stamp = int(time.time())
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            c.execute("UPDATE browser_qa_sessions SET state='interrupted',finished=? WHERE state='running' AND started<=?", (stamp, stamp-COOLDOWN))
            if c.execute("SELECT 1 FROM browser_qa_sessions WHERE state='running' OR started>? LIMIT 1", (stamp-COOLDOWN,)).fetchone():
                raise HTTPException(429, "Only one local browser diagnostic per five minutes")
            session_id = c.execute("INSERT INTO browser_qa_sessions(account_id,viewport,started,state) VALUES(?,?,?,'running')", (user_id,item.viewport,stamp)).lastrowid
            log(c,user_id,"qa.browser_session_started",item.viewport)
        state, elapsed, checks = await run_in_threadpool(run_fixture, item.viewport)
        with db() as c:
            c.execute("UPDATE browser_qa_sessions SET state=?,finished=?,elapsed_ms=?,checks=? WHERE id=? AND state='running'", (state,int(time.time()),elapsed,json.dumps(checks),session_id))
            row = c.execute("SELECT id,viewport,started,finished,state,elapsed_ms,checks FROM browser_qa_sessions WHERE id=? AND account_id=?", (session_id,user_id)).fetchone()
            log(c,user_id,"qa.browser_session_finished",row["state"])
        return view(row)
