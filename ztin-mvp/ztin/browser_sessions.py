"""Bounded, local browser-session QA on a trusted fixture. No external destinations."""
import asyncio
import logging
import json
import os
import time
from typing import Literal

from fastapi import Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, StrictBool, Field
from starlette.concurrency import run_in_threadpool

from . import qa_telemetry, qa_reconciliation

COOLDOWN = 300
DAY = 86400
MAX_SCHEDULE_RUNS = 12
MAX_DAILY_SCHEDULED = 24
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


class CampaignPreview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target_attempts: int = Field(strict=True, ge=1, le=100000)
    interval_minutes: int = Field(strict=True, ge=2, le=1440)


class ScheduleRequest(BrowserSessionRequest):
    interval_minutes: int = Field(strict=True, ge=2, le=1440)
    max_runs: int = Field(strict=True, ge=1, le=MAX_SCHEDULE_RUNS)
    campaign_name: str | None = Field(default=None, min_length=1, max_length=80)
    report_qa: StrictBool = False
    qa_property_id: str | None = Field(default=None,max_length=20)
    qa_measurement_id: str | None = Field(default=None,max_length=22)


class ScheduleAction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["pause", "resume", "stop"]


def scheduler_enabled():
    return enabled() and os.getenv("ZTIN_QA_BROWSER_SCHEDULER") == "1"


def cooldown_seconds():
    # Acceleration is an explicit local offline-only scheduler configuration.
    return 120 if scheduler_enabled() and os.getenv("ZTIN_QA_BROWSER_FAST_TEST") == "1" else COOLDOWN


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
        c.execute("""CREATE TABLE IF NOT EXISTS browser_qa_schedules(
            id INTEGER PRIMARY KEY, account_id INTEGER NOT NULL REFERENCES accounts(id),
            viewport TEXT NOT NULL, interval_minutes INTEGER NOT NULL,
            max_runs INTEGER NOT NULL, created INTEGER NOT NULL, expires INTEGER NOT NULL,
            next_run INTEGER NOT NULL, state TEXT NOT NULL)""")
        # Preserve existing manual test history during upgrades.
        if "schedule_id" not in {row["name"] for row in c.execute("PRAGMA table_info(browser_qa_sessions)")}:
            c.execute("ALTER TABLE browser_qa_sessions ADD COLUMN schedule_id INTEGER REFERENCES browser_qa_schedules(id)")
        c.execute("CREATE INDEX IF NOT EXISTS browser_qa_sessions_owner ON browser_qa_sessions(account_id,id)")
        c.execute("CREATE INDEX IF NOT EXISTS browser_qa_sessions_schedule ON browser_qa_sessions(schedule_id,id)")
        if "campaign_name" not in {row["name"] for row in c.execute("PRAGMA table_info(browser_qa_schedules)")}:
            c.execute("ALTER TABLE browser_qa_schedules ADD COLUMN campaign_name TEXT")
        qa_telemetry.install_tables(c)

    def view(row):
        return {**dict(row), "checks": json.loads(row["checks"])}

    def recover(c, stamp):
        c.execute("UPDATE browser_qa_sessions SET state='interrupted',finished=? WHERE state='running' AND started<=?", (stamp, stamp-COOLDOWN))

    def refresh_schedules(c, stamp):
        c.execute("""UPDATE browser_qa_schedules SET state='stopped'
            WHERE state IN ('scheduled','paused') AND account_id IN
            (SELECT id FROM accounts WHERE disabled=1)""")
        c.execute("""UPDATE browser_qa_schedules SET state='completed'
            WHERE state IN ('scheduled','paused') AND max_runs <=
            (SELECT COUNT(*) FROM browser_qa_sessions s WHERE s.schedule_id=browser_qa_schedules.id AND s.state!='running')""")
        c.execute("UPDATE browser_qa_schedules SET state='expired' WHERE state IN ('scheduled','paused') AND expires<=?", (stamp,))

    def claim(c, user_id, viewport, stamp, schedule_id=None):
        # Same transaction and global cooldown for manual and scheduled sessions.
        recover(c, stamp)
        if c.execute("SELECT 1 FROM browser_qa_sessions WHERE state='running' OR started>? LIMIT 1", (stamp-cooldown_seconds(),)).fetchone():
            return None
        session_id = c.execute("INSERT INTO browser_qa_sessions(account_id,viewport,started,state,schedule_id) VALUES(?,?,?,'running',?)", (user_id,viewport,stamp,schedule_id)).lastrowid
        log(c,user_id,"qa.browser_session_started",viewport)
        return session_id

    def execute(session_id, user_id, viewport):
        try:
            state, elapsed, checks = run_fixture(viewport)
        except Exception:
            logging.getLogger(__name__).exception("Browser fixture execution failed")
            state, elapsed, checks = "browser_error", 0, {}
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            c.execute("UPDATE browser_qa_sessions SET state=?,finished=?,elapsed_ms=?,checks=? WHERE id=? AND state='running'", (state,int(time.time()),elapsed,json.dumps(checks),session_id))
            row = c.execute("SELECT id,viewport,started,finished,state,elapsed_ms,checks,schedule_id FROM browser_qa_sessions WHERE id=? AND account_id=?", (session_id,user_id)).fetchone()
            log(c,user_id,"qa.browser_session_finished",row["state"])
            refresh_schedules(c,int(time.time()))
            return view(row)

    @app.get("/api/browser-qa/sessions")
    async def browser_sessions(request: Request, user_id: int = Depends(require_user)):
        local_only(request)
        with db() as c:
            rows = c.execute("SELECT id,viewport,started,finished,state,elapsed_ms,checks,schedule_id FROM browser_qa_sessions WHERE account_id=? ORDER BY id DESC LIMIT 20", (user_id,)).fetchall()
            return {"enabled": enabled(), "sessions": [view(row) for row in rows], "cooldown_seconds": cooldown_seconds()}

    @app.post("/api/browser-qa/sessions", status_code=201)
    async def browser_session_run(item: BrowserSessionRequest, request: Request, user_id: int = Depends(require_user)):
        local_only(request)
        if not item.authorized:
            raise HTTPException(403, "Explicit synthetic session authorization required")
        if not enabled():
            raise HTTPException(503, "Enable ZTIN_QA_BROWSER_SESSIONS=1 in local configuration")
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            session_id = claim(c,user_id,item.viewport,int(time.time()))
            if session_id is None:
                raise HTTPException(429, f"Only one local browser diagnostic per {cooldown_seconds() // 60} minutes")
        return await run_in_threadpool(execute,session_id,user_id,item.viewport)

    def campaign_capacity(c, user_id, stamp, target, interval):
        minimum = cooldown_seconds() // 60
        used = c.execute("SELECT COUNT(*) FROM browser_qa_sessions WHERE schedule_id IS NOT NULL AND started>?", (stamp-DAY,)).fetchone()[0]
        remaining = max(0, MAX_DAILY_SCHEDULED-used)
        # The first attempt may be immediate; never promise available slots.
        slots = 1 + (DAY-1)//(max(minimum,interval)*60)
        ceiling = min(MAX_SCHEDULE_RUNS, remaining, slots)
        active = bool(c.execute("SELECT 1 FROM browser_qa_schedules WHERE account_id=? AND state IN ('scheduled','paused')", (user_id,)).fetchone())
        reasons = []
        if not scheduler_enabled(): reasons.append("Scheduler disabled")
        if active: reasons.append("Stop or complete the existing schedule first")
        if interval < minimum: reasons.append(f"Minimum interval is {minimum} minutes")
        if target > ceiling: reasons.append("Requested target exceeds the current bounded campaign capacity")
        return {"target_attempts":target,"maximum_now":ceiling,"unschedulable_attempts":max(0,target-ceiling),
                "schedule_limit":MAX_SCHEDULE_RUNS,"rolling_day_limit":MAX_DAILY_SCHEDULED,
                "rolling_day_remaining":remaining,"interval_slots_upper_bound":slots,
                "min_interval_minutes":minimum,"eligible":not reasons,"reasons":reasons,
                "scope":"fixed_offline_qa","analytics":"optional_single_qa_summary","capacity_is_estimate":True}

    @app.post("/api/browser-qa/campaign-preview")
    async def browser_qa_campaign_preview(item: CampaignPreview, request: Request, user_id: int = Depends(require_user)):
        local_only(request)
        stamp=int(time.time())
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            recover(c,stamp)
            refresh_schedules(c,stamp)
            return campaign_capacity(c,user_id,stamp,item.target_attempts,item.interval_minutes)

    @app.get("/api/browser-qa/schedules")
    async def browser_qa_schedules(request: Request, user_id: int = Depends(require_user)):
        local_only(request)
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            stamp = int(time.time())
            recover(c,stamp)
            refresh_schedules(c,stamp)
            rows = c.execute("""SELECT j.*, COUNT(s.id) attempts,
                SUM(CASE WHEN s.state='passed' THEN 1 ELSE 0 END) passed,
                SUM(CASE WHEN s.state NOT IN ('passed','running') THEN 1 ELSE 0 END) failed,
                SUM(CASE WHEN s.state='running' THEN 1 ELSE 0 END) running,
                AVG(s.elapsed_ms) average_ms, r.state telemetry_state,r.report_ref,r.diagnostics,r.verification_state,r.verified_at,r.observed_count,r.auto_state,r.auto_attempts,r.auto_next_at,r.attempted telemetry_attempted FROM browser_qa_schedules j
                LEFT JOIN browser_qa_sessions s ON s.schedule_id=j.id
                LEFT JOIN browser_qa_reports r ON r.schedule_id=j.id
                WHERE j.account_id=? GROUP BY j.id ORDER BY j.id DESC LIMIT 20""",(user_id,)).fetchall()
            return {"enabled":scheduler_enabled(),"max_runs":MAX_SCHEDULE_RUNS,
                    "daily_service_limit":MAX_DAILY_SCHEDULED,"min_interval_minutes":cooldown_seconds() // 60,"telemetry":qa_telemetry.telemetry_config(c,user_id),"verification_enabled":qa_reconciliation.configured(),"auto_reconciliation_enabled":qa_reconciliation.auto_enabled(),"auto_max_attempts":qa_reconciliation.MAX_AUTO_ATTEMPTS,"auto_initial_delay_seconds":qa_reconciliation.INITIAL_DELAY,"schedules":[dict(row) for row in rows]}

    @app.post("/api/browser-qa/schedules", status_code=201)
    async def browser_qa_schedule_create(item: ScheduleRequest, request: Request, user_id: int = Depends(require_user)):
        local_only(request)
        if not item.authorized:
            raise HTTPException(403,"Explicit local QA schedule authorization required")
        if not scheduler_enabled():
            raise HTTPException(503,"Enable ZTIN_QA_BROWSER_SESSIONS and ZTIN_QA_BROWSER_SCHEDULER")
        if item.interval_minutes < cooldown_seconds() // 60:
            raise HTTPException(422, f"Minimum interval is {cooldown_seconds() // 60} minutes in current local configuration")
        stamp = int(time.time())
        # First run is due immediately; all attempts must fit the finite 24h window.
        if (item.max_runs-1)*item.interval_minutes*60 >= DAY:
            raise HTTPException(422,"Requested attempts do not fit within 24 hours")
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            recover(c,stamp)
            refresh_schedules(c,stamp)
            if c.execute("SELECT 1 FROM browser_qa_schedules WHERE account_id=? AND state IN ('scheduled','paused')",(user_id,)).fetchone():
                raise HTTPException(409,"Only one active or paused schedule per account")
            if item.campaign_name is not None:
                if not item.campaign_name.strip():
                    raise HTTPException(422,"Campaign name cannot be blank")
                capacity=campaign_capacity(c,user_id,stamp,item.max_runs,item.interval_minutes)
                if not capacity["eligible"]:
                    raise HTTPException(409,"Campaign capacity changed; review the target again")
            if item.report_qa:
                config=qa_telemetry.telemetry_config(c,user_id)
                if not config["enabled"]:
                    raise HTTPException(403,"Dedicated QA telemetry not configured for this account")
                if (item.qa_property_id,item.qa_measurement_id)!=(config["property_id"],config["measurement_id"]):
                    raise HTTPException(409,"Review the current QA-only destination")
            elif item.qa_property_id is not None or item.qa_measurement_id is not None:
                raise HTTPException(422,"Telemetry destination requires explicit authorization")
            schedule_id=c.execute("""INSERT INTO browser_qa_schedules(account_id,viewport,interval_minutes,max_runs,created,expires,next_run,state,campaign_name)
                VALUES(?,?,?,?,?,?,?,'scheduled',?)""",(user_id,item.viewport,item.interval_minutes,item.max_runs,stamp,stamp+DAY,stamp,item.campaign_name.strip() if item.campaign_name is not None else None)).lastrowid
            if item.report_qa:
                c.execute("INSERT INTO browser_qa_reports(schedule_id,property_id,measurement_id) VALUES(?,?,?)",
                          (schedule_id,item.qa_property_id,item.qa_measurement_id))
            log(c,user_id,"qa.browser_schedule_created",str(schedule_id))
            return dict(c.execute("SELECT * FROM browser_qa_schedules WHERE id=?",(schedule_id,)).fetchone())

    @app.post("/api/browser-qa/schedules/{schedule_id}/control")
    async def browser_qa_schedule_control(schedule_id: int, item: ScheduleAction, request: Request, user_id: int = Depends(require_user)):
        local_only(request)
        stamp=int(time.time())
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            recover(c,stamp)
            refresh_schedules(c,stamp)
            row=c.execute("SELECT * FROM browser_qa_schedules WHERE id=? AND account_id=?",(schedule_id,user_id)).fetchone()
            if not row:
                raise HTTPException(404,"Schedule not found")
            allowed={"pause":("scheduled",),"resume":("paused",),"stop":("scheduled","paused")}
            if row["state"] not in allowed[item.action]:
                raise HTTPException(409,"Schedule cannot transition from current state")
            if item.action=="resume" and not scheduler_enabled():
                raise HTTPException(503,"Local scheduler is disabled")
            state={"pause":"paused","resume":"scheduled","stop":"stopped"}[item.action]
            c.execute("UPDATE browser_qa_schedules SET state=?,next_run=? WHERE id=?",(state,max(stamp,row["next_run"]),schedule_id))
            log(c,user_id,"qa.browser_schedule_"+item.action,str(schedule_id))
        return {"state":state}

    @app.post("/api/browser-qa/schedules/{schedule_id}/verify")
    async def browser_qa_report_verify(schedule_id: int, request: Request, user_id: int = Depends(require_user)):
        local_only(request)
        return await run_in_threadpool(qa_reconciliation.verify,db,log,user_id,schedule_id)

    def tick():
        if not scheduler_enabled():
            return False
        stamp=int(time.time())
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            recover(c,stamp)
            refresh_schedules(c,stamp)
            if c.execute("SELECT COUNT(*) FROM browser_qa_sessions WHERE schedule_id IS NOT NULL AND started>?",(stamp-DAY,)).fetchone()[0]>=MAX_DAILY_SCHEDULED:
                return False
            row=c.execute("""SELECT j.* FROM browser_qa_schedules j JOIN accounts a ON a.id=j.account_id
                WHERE j.state='scheduled' AND a.disabled=0 AND j.next_run<=? AND j.expires>?
                AND j.max_runs>(SELECT COUNT(*) FROM browser_qa_sessions s WHERE s.schedule_id=j.id)
                ORDER BY j.next_run,j.id LIMIT 1""",(stamp,stamp)).fetchone()
            if not row:
                return False
            session_id=claim(c,row["account_id"],row["viewport"],stamp,row["id"])
            if session_id is None:
                return False
            # No burst/catch-up after downtime; next slot is relative to this actual start.
            c.execute("UPDATE browser_qa_schedules SET next_run=? WHERE id=?",(stamp+max(cooldown_seconds(),row["interval_minutes"]*60),row["id"]))
        execute(session_id,row["account_id"],row["viewport"])
        return True

    async def worker(stop):
        while not stop.is_set():
            try:
                if scheduler_enabled():
                    await run_in_threadpool(tick)
                    await run_in_threadpool(qa_telemetry.tick,db,log)
            except Exception:
                logging.getLogger(__name__).exception("Browser QA scheduler tick failed")
            try:
                await run_in_threadpool(qa_reconciliation.tick,db,log)
            except Exception:
                logging.getLogger(__name__).exception("QA receipt reconciliation tick failed")
            try:
                await asyncio.wait_for(stop.wait(),timeout=15)
            except TimeoutError:
                pass

    async def startup():
        if scheduler_enabled() or qa_reconciliation.auto_enabled():
            app.state.browser_qa_stop=asyncio.Event()
            app.state.browser_qa_task=asyncio.create_task(worker(app.state.browser_qa_stop))

    async def shutdown():
        task=getattr(app.state,"browser_qa_task",None)
        if task:
            app.state.browser_qa_stop.set()
            await task

    app.state.browser_qa_startup=startup
    app.state.browser_qa_shutdown=shutdown
    app.state.browser_qa_tick=tick
    app.state.browser_qa_telemetry_tick=lambda: qa_telemetry.tick(db,log)
    app.state.browser_qa_reconciliation_tick=lambda: qa_reconciliation.tick(db,log)
