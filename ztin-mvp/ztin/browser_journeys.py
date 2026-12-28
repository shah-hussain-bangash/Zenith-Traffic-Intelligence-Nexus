"""Authorized staging-page diagnostics: identified HTTPS sampling and inert, offline Chromium journeys."""
import asyncio
import http.client
import json
import logging
import os
import re
import socket
import ssl
import time
from pathlib import Path
from typing import Literal

from fastapi import Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, field_validator
from starlette.concurrency import run_in_threadpool

from . import browser_sessions, browser_snapshot, qa, website_monitor

STATIC=Path(__file__).parent/"static"
WORKERS=2
DAILY_LIMIT=12
HOST_INTERVAL=7200
LEASE=600
MAX_ATTEMPTS=4
TTL=7*86400
MAX_BYTES=128*1024
MAX_PLANS=20
SELFTEST_COOLDOWN=120
SELFTEST_DAILY_LIMIT=12
SELFTEST_PAGES={
    "/fixture/start":"<h1>ZTIN local start</h1><p>Offline sample only</p>",
    "/fixture/detail":"<h1>ZTIN local details</h1><h2>Scroll checkpoint</h2>"+"<p>Fixed synthetic content for scroll verification.</p>"*45,
}
SELFTEST_STEPS=tuple({"path":path,"min_headings":1,"scroll":True} for path in SELFTEST_PAGES)
UA="ZTIN-Authorized-StagingQA/2.0"
PATH=re.compile(r"/(?:[a-zA-Z0-9_-]+/){0,5}[a-zA-Z0-9_.-]*")
DENIED={"admin","wp-admin","wp-login.php","login","logout","signin","signout","api","wp-json","checkout","cart","pay","payment","purchase","delete","unsubscribe","account","oauth","auth"}

class Step(BaseModel):
    model_config=ConfigDict(extra="forbid")
    path:str=Field(max_length=160)
    min_headings:StrictInt=Field(ge=0,le=10)
    scroll:StrictBool=True

    @field_validator("path")
    @classmethod
    def safe_path(cls,value):
        if not PATH.fullmatch(value) or any(p.lower() in DENIED or p in (".","..") for p in value.split("/")):
            raise ValueError("Use a public read-only relative page path with no query, fragment, credentials or traversal")
        return value

class Plan(BaseModel):
    model_config=ConfigDict(extra="forbid")
    site_ids:list[StrictInt]=Field(min_length=1,max_length=5)
    steps:list[Step]=Field(min_length=1,max_length=3)
    viewport:Literal["desktop","mobile"]
    interval_minutes:StrictInt=Field(ge=120,le=1440)
    attempts:StrictInt=Field(ge=1,le=MAX_ATTEMPTS)
    authorized:StrictBool

class SelfTest(BaseModel):
    model_config=ConfigDict(extra="forbid")
    authorized:StrictBool
    viewport:Literal["desktop","mobile"]

def enabled():
    return os.getenv("ZTIN_BROWSER_JOURNEYS")=="1" and browser_snapshot.enabled()

def allowed(url):
    host=qa.allowed_host(url)
    staging={h.strip().lower() for h in os.getenv("ZTIN_QA_STAGING_HOSTS","").split(",") if h.strip()}
    return host if host and host in staging else None

def fetch_page(url,path):
    """One identified request, no cookies, redirect following, scripts, subresources or tracking calls."""
    host=allowed(url)
    Step(path=path,min_headings=0)
    if not host:return {"state":"blocked"},None
    start=time.monotonic()
    conn=None
    try:
        ip=qa.public_address(host)
        conn=http.client.HTTPSConnection(host,443,timeout=8,context=ssl.create_default_context())
        conn._create_connection=lambda address,timeout,source_address=None:socket.create_connection((ip,443),timeout,source_address)
        conn.request("GET",path,headers={"User-Agent":UA,"Accept":"text/html,application/xhtml+xml","Accept-Encoding":"identity","Connection":"close","X-ZTIN-Synthetic-QA":"1"})
        r=conn.getresponse();code=r.status
        evidence={"http_status":code,"latency_ms":round((time.monotonic()-start)*1000)}
        if not 200<=code<300:return {**evidence,"state":"redirect" if 300<=code<400 else "http_error"},None
        if not any(x in r.getheader("Content-Type","").lower() for x in ("text/html","application/xhtml+xml")):return {**evidence,"state":"non_html"},None
        if r.getheader("Content-Encoding","identity").lower() not in ("identity",""):return {**evidence,"state":"encoded_html"},None
        body=bytearray()
        while len(body)<=MAX_BYTES:
            if time.monotonic()-start>20:return {**evidence,"state":"body_timeout"},None
            chunk=r.read1(min(16384,MAX_BYTES+1-len(body)))
            if not chunk:break
            body.extend(chunk)
        if len(body)>MAX_BYTES:return {**evidence,"state":"sample_too_large","sample_bytes":MAX_BYTES},None
        return {**evidence,"state":"sampled","sample_bytes":len(body)},body.decode("utf-8",errors="replace")
    except (OSError,ValueError,http.client.HTTPException):
        return {"state":"network_or_policy_error","latency_ms":round((time.monotonic()-start)*1000)},None
    finally:
        if conn:conn.close()

def run_journey(url,viewport,steps):
    """One sandboxed offline browser; sequentially render safe outlines in a fresh context."""
    started=time.monotonic();results=[];stage="launch";item=None
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return "browser_unavailable",0,[]
    try:
        with sync_playwright() as pw:
            browser=pw.chromium.launch(headless=True,chromium_sandbox=True,timeout=12000)
            try:
                stage="context"
                context=browser.new_context(offline=True,java_script_enabled=False,service_workers="block",
                    viewport=browser_sessions.VIEWPORTS[viewport],accept_downloads=False)
                try:
                    context.route("**/*",lambda route:route.abort())
                    page=context.new_page()
                    page.set_default_timeout(5000)
                    for step in steps:
                        item={"path":step["path"]};stage="sample";step_started=time.monotonic()
                        if url is None:
                            # Only the server-owned fixed fixture can select this internal branch.
                            sample=SELFTEST_PAGES[step["path"]]
                            evidence={"state":"sampled","sample_bytes":len(sample.encode()),"source":"fixed_local_fixture"}
                        else:
                            evidence,sample=fetch_page(url,step["path"])
                        item.update(evidence)
                        if sample is None:
                            item["failure_stage"]="sample";item["step_ms"]=round((time.monotonic()-step_started)*1000)
                            results.append(item);item=None;break
                        stage="outline";document,headings,links,blocks=browser_snapshot.inert_document(sample)
                        stage="render";render_started=time.monotonic()
                        page.set_content(document,wait_until="load",timeout=8000)
                        stage="assertions";render_ms=round((time.monotonic()-render_started)*1000)
                        measures=page.evaluate("() => ({height:document.documentElement.scrollHeight,width:document.documentElement.scrollWidth,viewport:innerWidth})")
                        checks={"nonempty":blocks>0,"headings":headings>=step["min_headings"],"outline_fits":measures["width"]<=measures["viewport"]}
                        if step["scroll"]:
                            checks["scroll"]=page.evaluate("() => {scrollTo(0,document.documentElement.scrollHeight);return Math.abs(scrollY-Math.max(0,document.documentElement.scrollHeight-innerHeight))<=2}")
                        item.update(state="passed" if all(checks.values()) else "failed",headings=headings,links=links,blocks=blocks,checks=checks,
                                    render_ms=render_ms,step_ms=round((time.monotonic()-step_started)*1000),
                                    outline_height=measures["height"],outline_width=measures["width"],viewport_width=measures["viewport"])
                        if not all(checks.values()):item["failure_stage"]="assertions"
                        results.append(item);passed=item["state"]=="passed";item=None
                        if not passed:break
                    stage="cleanup"
                finally:context.close()
            finally:browser.close()
        state="passed" if len(results)==len(steps) and all(r["state"]=="passed" for r in results) else "failed"
    except Exception:
        state="browser_"+stage+"_error"
        if item is not None:
            item.update(state="failed",failure_stage=stage)
            results.append(item)
    return state,round((time.monotonic()-started)*1000),results

def install(app,db,log,require_user):
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS browser_journey_plans(
          id INTEGER PRIMARY KEY,site_id INTEGER NOT NULL REFERENCES sites(id),url TEXT NOT NULL,host TEXT NOT NULL,
          steps TEXT NOT NULL,viewport TEXT NOT NULL,interval_minutes INTEGER NOT NULL,max_runs INTEGER NOT NULL,
          created INTEGER NOT NULL,expires INTEGER NOT NULL,next_run INTEGER NOT NULL,state TEXT NOT NULL);
        CREATE UNIQUE INDEX IF NOT EXISTS journey_active_host ON browser_journey_plans(host) WHERE state IN ('scheduled','paused');
        CREATE TABLE IF NOT EXISTS browser_journey_runs(
          id INTEGER PRIMARY KEY,plan_id INTEGER NOT NULL REFERENCES browser_journey_plans(id),host TEXT NOT NULL,
          started INTEGER NOT NULL,finished INTEGER,state TEXT NOT NULL,elapsed_ms INTEGER,results TEXT NOT NULL DEFAULT '[]');
        CREATE INDEX IF NOT EXISTS journey_run_started ON browser_journey_runs(started);
        CREATE INDEX IF NOT EXISTS journey_run_plan ON browser_journey_runs(plan_id,id);
        CREATE TABLE IF NOT EXISTS browser_journey_selftests(
          id INTEGER PRIMARY KEY,account_id INTEGER NOT NULL REFERENCES accounts(id),viewport TEXT NOT NULL,
          started INTEGER NOT NULL,finished INTEGER,state TEXT NOT NULL,elapsed_ms INTEGER,results TEXT NOT NULL DEFAULT '[]');
        CREATE INDEX IF NOT EXISTS journey_selftest_started ON browser_journey_selftests(started);
        CREATE INDEX IF NOT EXISTS journey_selftest_owner ON browser_journey_selftests(account_id,id);
        """)
    def valid(row):
        return not row["demo"] and not row["disabled"] and row["url"]==row["current_url"] and allowed(row["url"])==row["host"]
    def running_count(c):
        return c.execute("""SELECT (SELECT COUNT(*) FROM browser_journey_runs WHERE state='running')+
          (SELECT COUNT(*) FROM browser_journey_selftests WHERE state='running')""").fetchone()[0]
    def maintain(c,stamp):
        c.execute("UPDATE browser_journey_selftests SET state='interrupted',finished=? WHERE state='running' AND started<=?",(stamp,stamp-LEASE))
        c.execute("UPDATE browser_journey_runs SET state='interrupted',finished=? WHERE state='running' AND started<=?",(stamp,stamp-LEASE))
        c.execute("""UPDATE browser_journey_plans SET state='completed' WHERE state IN ('scheduled','paused')
          AND max_runs<=(SELECT COUNT(*) FROM browser_journey_runs r WHERE r.plan_id=browser_journey_plans.id AND r.state!='running')""")
        c.execute("UPDATE browser_journey_plans SET state='expired' WHERE state IN ('scheduled','paused') AND expires<=?",(stamp,))
        for row in c.execute("""SELECT j.*,s.url current_url,s.demo,a.disabled FROM browser_journey_plans j
          JOIN sites s ON s.id=j.site_id JOIN accounts a ON a.id=s.account_id WHERE j.state IN ('scheduled','paused')""").fetchall():
            if not valid(row):c.execute("UPDATE browser_journey_plans SET state='blocked' WHERE id=?",(row["id"],))
    def tick():
        if not enabled():return False
        stamp=int(time.time())
        with db() as c:
            c.execute("BEGIN IMMEDIATE");maintain(c,stamp)
            if running_count(c)>=WORKERS:return False
            if c.execute("SELECT COUNT(*) FROM browser_journey_runs WHERE started>?",(stamp-86400,)).fetchone()[0]>=DAILY_LIMIT:return False
            row=c.execute("""SELECT j.*,s.account_id FROM browser_journey_plans j JOIN sites s ON s.id=j.site_id
              WHERE j.state='scheduled' AND j.next_run<=? AND j.expires>?
              AND NOT EXISTS(SELECT 1 FROM browser_journey_runs r WHERE r.host=j.host AND (r.state='running' OR r.started>?))
              AND NOT EXISTS(SELECT 1 FROM website_monitor_checks k WHERE k.host=j.host AND (k.result='running' OR k.started>?))
              AND NOT EXISTS(SELECT 1 FROM qa_checks k WHERE k.host=j.host AND (k.result='running' OR k.started>?))
              AND NOT EXISTS(SELECT 1 FROM website_monitor_jobs k WHERE k.host=j.host AND k.state IN ('scheduled','paused'))
              AND NOT EXISTS(SELECT 1 FROM qa_jobs k WHERE k.host=j.host AND k.state IN ('scheduled','paused','running'))
              ORDER BY next_run,j.id LIMIT 1""",(stamp,stamp,stamp-HOST_INTERVAL,stamp-HOST_INTERVAL,stamp-HOST_INTERVAL)).fetchone()
            if not row:return False
            rid=c.execute("INSERT INTO browser_journey_runs(plan_id,host,started,state) VALUES(?,?,?,'running')",(row["id"],row["host"],stamp)).lastrowid
            c.execute("UPDATE browser_journey_plans SET next_run=? WHERE id=?",(stamp+row["interval_minutes"]*60,row["id"]))
        try:
            result,elapsed,steps=run_journey(row["url"],row["viewport"],json.loads(row["steps"]))
        except Exception:
            result,elapsed,steps="browser_error",0,[]
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            if c.execute("UPDATE browser_journey_runs SET state=?,finished=?,elapsed_ms=?,results=? WHERE id=? AND state='running'",(result,int(time.time()),elapsed,json.dumps(steps),rid)).rowcount:
                log(c,row["account_id"],"journey.finished",f"Plan {row['id']}: {result}")
            maintain(c,int(time.time()))
        return True
    def snapshot(c,user_id):
        stamp=int(time.time())
        sites=[{**dict(r),"eligible":bool(not r["demo"] and allowed(r["url"]))} for r in c.execute("SELECT id,name,url,demo FROM sites WHERE account_id=? ORDER BY name,id",(user_id,))]
        plans=[{**dict(r),"steps":json.loads(r["steps"])} for r in c.execute("""SELECT j.*,s.name site_name,
          (SELECT COUNT(*) FROM browser_journey_runs r WHERE r.plan_id=j.id) attempts,
          (SELECT COUNT(*) FROM browser_journey_runs r WHERE r.plan_id=j.id AND r.state='passed') passed
          FROM browser_journey_plans j JOIN sites s ON s.id=j.site_id WHERE s.account_id=? ORDER BY CASE WHEN j.state IN ('scheduled','paused') THEN 0 ELSE 1 END,j.id DESC LIMIT 100""",(user_id,))]
        runs=[{**dict(r),"results":json.loads(r["results"])} for r in c.execute("""SELECT r.*,s.name site_name,j.site_id,j.viewport
          FROM browser_journey_runs r JOIN browser_journey_plans j ON j.id=r.plan_id JOIN sites s ON s.id=j.site_id
          WHERE s.account_id=? ORDER BY r.id DESC LIMIT 100""",(user_id,))]
        selftests=[{**dict(r),"results":json.loads(r["results"])} for r in c.execute(
            "SELECT * FROM browser_journey_selftests WHERE account_id=? ORDER BY id DESC LIMIT 20",(user_id,))]
        return {"selftests":selftests,"selftest_cooldown_seconds":SELFTEST_COOLDOWN,"selftest_daily_limit":SELFTEST_DAILY_LIMIT,"scope":"authorized_staging_qa","enabled":enabled(),"workers":WORKERS,"daily_limit":DAILY_LIMIT,"sites":sites,"plans":plans,"runs":runs,"generated_at":stamp}
    @app.get("/browser-journeys",include_in_schema=False)
    async def journey_page(request:Request,user_id:int=Depends(require_user)):
        browser_sessions.local_only(request)
        return HTMLResponse((STATIC/"browser-journeys.html").read_text(encoding="utf-8"),headers={**website_monitor.HEADERS,"Content-Security-Policy":website_monitor.CSP})
    @app.get("/api/browser-journeys")
    async def journey_status(request:Request,user_id:int=Depends(require_user)):
        browser_sessions.local_only(request)
        with db() as c:
            c.execute("BEGIN IMMEDIATE");maintain(c,int(time.time()))
            return JSONResponse(snapshot(c,user_id),headers=website_monitor.HEADERS)
    @app.get("/api/browser-journeys/export")
    async def journey_export(request:Request,user_id:int=Depends(require_user)):
        browser_sessions.local_only(request)
        with db() as c:return JSONResponse(snapshot(c,user_id),headers={**website_monitor.HEADERS,"Content-Disposition":'attachment; filename="ztin-browser-journeys.json"'})
    @app.post("/api/browser-journeys/selftest",status_code=201)
    async def journey_selftest(item:SelfTest,request:Request,user_id:int=Depends(require_user)):
        browser_sessions.local_only(request)
        if not item.authorized:raise HTTPException(403,"Explicit local diagnostic authorization required")
        if not enabled():raise HTTPException(503,"Enable browser journeys and snapshots")
        stamp=int(time.time())
        with db() as c:
            c.execute("BEGIN IMMEDIATE");maintain(c,stamp)
            if running_count(c)>=WORKERS:raise HTTPException(429,"Both journey worker slots are occupied")
            if c.execute("SELECT 1 FROM browser_journey_selftests WHERE state='running' OR started>? LIMIT 1",(stamp-SELFTEST_COOLDOWN,)).fetchone():
                raise HTTPException(429,"Wait two minutes between local journey self-tests")
            if c.execute("SELECT COUNT(*) FROM browser_journey_selftests WHERE started>?",(stamp-86400,)).fetchone()[0]>=SELFTEST_DAILY_LIMIT:
                raise HTTPException(429,"Local journey self-test daily budget reached")
            rid=c.execute("INSERT INTO browser_journey_selftests(account_id,viewport,started,state) VALUES(?,?,?,'running')",(user_id,item.viewport,stamp)).lastrowid
        try:result,elapsed,steps=await run_in_threadpool(run_journey,None,item.viewport,SELFTEST_STEPS)
        except Exception:result,elapsed,steps="browser_error",0,[]
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            if c.execute("UPDATE browser_journey_selftests SET finished=?,state=?,elapsed_ms=?,results=? WHERE id=? AND state='running'",
                         (int(time.time()),result,elapsed,json.dumps(steps),rid)).rowcount:
                log(c,user_id,"journey.selftest",result)
            record=dict(c.execute("SELECT * FROM browser_journey_selftests WHERE id=? AND account_id=?",(rid,user_id)).fetchone())
            record["results"]=json.loads(record["results"])
        return record
    @app.post("/api/browser-journeys/plans",status_code=201)
    async def journey_create(item:Plan,request:Request,user_id:int=Depends(require_user)):
        browser_sessions.local_only(request)
        if not item.authorized:raise HTTPException(403,"Explicit staging-site authorization required")
        if not enabled():raise HTTPException(503,"Enable ZTIN_BROWSER_JOURNEYS and browser snapshots")
        if len(set(item.site_ids))!=len(item.site_ids) or len({s.path for s in item.steps})!=len(item.steps):raise HTTPException(422,"Duplicate sites or pages are not allowed")
        stamp=int(time.time())
        with db() as c:
            c.execute("BEGIN IMMEDIATE");maintain(c,stamp)
            if c.execute("SELECT COUNT(*) FROM browser_journey_plans WHERE state IN ('scheduled','paused')").fetchone()[0]+len(item.site_ids)>MAX_PLANS:raise HTTPException(429,"Active journey limit reached")
            targets=[]
            for sid in item.site_ids:
                s=c.execute("SELECT * FROM sites WHERE id=? AND account_id=?",(sid,user_id)).fetchone()
                if not s:raise HTTPException(404,"Registered website not found")
                host=allowed(s["url"])
                if s["demo"] or not host:raise HTTPException(409,"Only operator-allowlisted staging HTTPS roots are eligible")
                if any(t[1]==host for t in targets) or c.execute("SELECT 1 FROM browser_journey_plans WHERE host=? AND state IN ('scheduled','paused')",(host,)).fetchone():raise HTTPException(409,"A journey plan already exists for this host")
                if c.execute("SELECT 1 FROM website_monitor_jobs WHERE host=? AND state IN ('scheduled','paused') UNION SELECT 1 FROM qa_jobs WHERE host=? AND state IN ('scheduled','paused','running')",(host,host)).fetchone():raise HTTPException(409,"Stop competing monitoring plans for this host first")
                targets.append((s,host))
            ids=[]
            for s,host in targets:
                ids.append(c.execute("""INSERT INTO browser_journey_plans(site_id,url,host,steps,viewport,interval_minutes,max_runs,created,expires,next_run,state)
                  VALUES(?,?,?,?,?,?,?,?,?,?,'scheduled')""",(s["id"],s["url"],host,json.dumps([s.model_dump() for s in item.steps]),item.viewport,item.interval_minutes,item.attempts,stamp,stamp+TTL,stamp)).lastrowid)
            log(c,user_id,"journey.created",f"{len(ids)} staging plans")
        return {"plan_ids":ids}
    @app.post("/api/browser-journeys/plans/{plan_id}/control")
    async def journey_control(plan_id:int,item:website_monitor.Control,request:Request,user_id:int=Depends(require_user)):
        browser_sessions.local_only(request);stamp=int(time.time())
        with db() as c:
            c.execute("BEGIN IMMEDIATE");maintain(c,stamp)
            row=c.execute("""SELECT j.*,s.url current_url,s.demo,a.disabled FROM browser_journey_plans j JOIN sites s ON s.id=j.site_id
              JOIN accounts a ON a.id=s.account_id WHERE j.id=? AND s.account_id=?""",(plan_id,user_id)).fetchone()
            if not row:raise HTTPException(404,"Journey not found")
            states={"pause":("scheduled",),"resume":("paused",),"stop":("scheduled","paused")}
            if row["state"] not in states[item.action]:raise HTTPException(409,"Invalid state transition")
            if item.action=="resume" and (not enabled() or not valid(row)):raise HTTPException(409,"Staging authorization changed")
            state={"pause":"paused","resume":"scheduled","stop":"stopped"}[item.action]
            c.execute("UPDATE browser_journey_plans SET state=? WHERE id=?",(state,plan_id));log(c,user_id,"journey."+item.action,f"Plan {plan_id}")
        return {"state":state}
    async def loop(stop):
        while not stop.is_set():
            try:await run_in_threadpool(tick)
            except Exception:logging.getLogger(__name__).warning("Journey worker tick failed")
            try:await asyncio.wait_for(stop.wait(),timeout=15)
            except TimeoutError:pass
    async def startup():
        if enabled():
            app.state.journey_stop=asyncio.Event()
            app.state.journey_tasks=[asyncio.create_task(loop(app.state.journey_stop)) for _ in range(WORKERS)]
    async def shutdown():
        if getattr(app.state,"journey_tasks",None):
            app.state.journey_stop.set()
            await asyncio.gather(*app.state.journey_tasks)
    app.state.journey_startup=startup
    app.state.journey_shutdown=shutdown
    app.state.journey_tick=tick
