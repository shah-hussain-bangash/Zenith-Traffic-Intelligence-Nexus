"""Finite, authorized multi-site HTTPS diagnostics. No audience generation or analytics writes."""
import asyncio
import http.client
import json
import logging
import os
import socket
import ssl
import time
from pathlib import Path
from typing import Literal

from fastapi import Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt
from starlette.concurrency import run_in_threadpool

from . import qa, browser_snapshot, browser_sessions

STATIC=Path(__file__).parent/"static"
DAY=86400
WINDOW=7*DAY
GLOBAL_INTERVAL=60
HOST_INTERVAL=1800
LEASE=180
DAILY_LIMIT=96
BATCH_LIMIT=20
MAX_RUNS=4
DETAIL_LIMIT=100
CSP="default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
HEADERS={"Cache-Control":"no-store","Referrer-Policy":"no-referrer"}


class MonitorRequest(BaseModel):
    model_config=ConfigDict(extra="forbid")
    site_ids:list[StrictInt]=Field(min_length=1,max_length=BATCH_LIMIT)
    authorized:StrictBool
    interval_minutes:int=Field(strict=True,ge=60,le=1440)
    attempts:int=Field(strict=True,ge=1,le=MAX_RUNS)
    mode:Literal["head","outline"]="head"


class Control(BaseModel):
    model_config=ConfigDict(extra="forbid")
    action:Literal["pause","resume","stop"]


def enabled():
    return os.getenv("ZTIN_WEBSITE_MONITOR")=="1"


def outline_enabled():
    return qa.page_visits_enabled() and browser_snapshot.enabled()


def diagnostic(url,mode):
    """Make one identified request to the exact validated public HTTPS root."""
    started=time.monotonic()
    result={"result":"blocked","status_code":None,"latency_ms":None,"tls_state":"unchecked",
            "certificate_expires":None,"sample_bytes":None,"desktop":None,"mobile":None}
    host=qa.allowed_host(url)
    if not host or mode not in ("head","outline") or (mode=="outline" and not outline_enabled()):
        return result
    try:
        ip=qa.public_address(host)
    except (OSError,ValueError):
        result["result"]="dns_blocked"
        return result
    conn=http.client.HTTPSConnection(host,443,timeout=8,context=ssl.create_default_context())
    conn._create_connection=lambda address,timeout,source_address=None:socket.create_connection((ip,443),timeout,source_address)
    try:
        conn.connect() # verified TLS with the original hostname and pinned public IP
        result["tls_state"]="verified"
        cert=conn.sock.getpeercert()
        if cert.get("notAfter"):
            result["certificate_expires"]=int(ssl.cert_time_to_seconds(cert["notAfter"]))
        conn.request("HEAD" if mode=="head" else "GET","/",headers={
            "User-Agent":"ZTIN-Authorized-WebsiteMonitor/1.0","Connection":"close",
            "Accept":"text/html,application/xhtml+xml","Accept-Encoding":"identity"})
        response=conn.getresponse()
        code=response.status
        result.update(status_code=code,latency_ms=round((time.monotonic()-started)*1000),
            result="ok" if 200<=code<300 else "redirect" if 300<=code<400 else "http_error")
        if mode=="head" or result["result"]!="ok":
            return result
        if not any(t in response.getheader("Content-Type","").lower() for t in ("text/html","application/xhtml+xml")):
            result["result"]="non_html"
            return result
        if response.getheader("Content-Encoding","identity").lower() not in ("identity",""):
            result["result"]="encoded_html"
            return result
        body=bytearray()
        while len(body)<qa.MAX_PAGE_BYTES:
            if time.monotonic()-started>20:
                result.update(result="body_timeout",sample_bytes=len(body))
                return result
            chunk=response.read1(min(16384,qa.MAX_PAGE_BYTES-len(body)))
            if not chunk:
                break
            body.extend(chunk)
        result["sample_bytes"]=len(body)
    except ssl.SSLError:
        result.update(result="tls_error",tls_state="failed",latency_ms=round((time.monotonic()-started)*1000))
        return result
    except (OSError,http.client.HTTPException,ValueError):
        result.update(result="network_error",latency_ms=round((time.monotonic()-started)*1000))
        return result
    finally:
        conn.close()
    # Network is already closed. Only escaped text is rendered in fresh offline contexts.
    sample=body.decode("utf-8",errors="replace")
    for key,viewport in (("desktop",{"width":1280,"height":800}),("mobile",{"width":390,"height":844})):
        result[key]=browser_snapshot.render_outline(sample,viewport=viewport)
    if any(result[k].get("state")!="rendered" or result[k].get("overflow") for k in ("desktop","mobile")):
        result["result"]="outline_attention"
    elif len(body)>=qa.MAX_PAGE_BYTES:
        result["result"]="html_sampled"
    return result


def install(app,db,log,require_user):
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS website_monitor_jobs(
            id INTEGER PRIMARY KEY,site_id INTEGER NOT NULL REFERENCES sites(id),
            host TEXT NOT NULL,url TEXT NOT NULL,mode TEXT NOT NULL,interval_minutes INTEGER NOT NULL,
            max_runs INTEGER NOT NULL,created INTEGER NOT NULL,expires INTEGER NOT NULL,next_run INTEGER NOT NULL,state TEXT NOT NULL);
        CREATE UNIQUE INDEX IF NOT EXISTS website_monitor_active_host ON website_monitor_jobs(host) WHERE state IN ('scheduled','paused');
        CREATE INDEX IF NOT EXISTS website_monitor_sites ON website_monitor_jobs(site_id,id);
        CREATE TABLE IF NOT EXISTS website_monitor_checks(
            id INTEGER PRIMARY KEY,job_id INTEGER NOT NULL REFERENCES website_monitor_jobs(id),
            host TEXT NOT NULL,started INTEGER NOT NULL,finished INTEGER,result TEXT NOT NULL,
            status_code INTEGER,latency_ms INTEGER,tls_state TEXT,certificate_expires INTEGER,
            sample_bytes INTEGER,desktop TEXT,mobile TEXT);
        CREATE INDEX IF NOT EXISTS website_monitor_checks_host ON website_monitor_checks(host,started);
        CREATE INDEX IF NOT EXISTS website_monitor_checks_started ON website_monitor_checks(started);
        CREATE INDEX IF NOT EXISTS website_monitor_checks_job ON website_monitor_checks(job_id,id);
        """)

    def current_allowed(row):
        return (not row["demo"] and not row["disabled"] and row["url"]==row["current_url"]
            and qa.allowed_host(row["url"])==row["host"] and (row["mode"]=="head" or outline_enabled()))

    def maintenance(c,stamp):
        c.execute("UPDATE website_monitor_checks SET result='interrupted',finished=? WHERE result='running' AND started<=?",(stamp,stamp-LEASE))
        c.execute("""UPDATE website_monitor_jobs SET state='completed' WHERE state IN ('scheduled','paused')
            AND max_runs<=(SELECT COUNT(*) FROM website_monitor_checks k WHERE k.job_id=website_monitor_jobs.id AND k.result!='running')""")
        c.execute("UPDATE website_monitor_jobs SET state='expired' WHERE state IN ('scheduled','paused') AND expires<=?",(stamp,))
        rows=c.execute("""SELECT j.*,s.url current_url,s.demo,a.disabled FROM website_monitor_jobs j
            JOIN sites s ON s.id=j.site_id JOIN accounts a ON a.id=s.account_id WHERE j.state IN ('scheduled','paused')""").fetchall()
        for row in rows:
            if not current_allowed(row):
                c.execute("UPDATE website_monitor_jobs SET state='blocked' WHERE id=?",(row["id"],))

    def tick():
        if not enabled():return False
        stamp=int(time.time())
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            maintenance(c,stamp)
            if c.execute("SELECT COUNT(*) FROM website_monitor_checks WHERE started>?",(stamp-DAY,)).fetchone()[0]>=DAILY_LIMIT:
                return False
            if c.execute("SELECT 1 FROM website_monitor_checks WHERE result='running' OR started>? LIMIT 1",(stamp-GLOBAL_INTERVAL,)).fetchone():
                return False
            row=c.execute("""SELECT j.*,s.account_id FROM website_monitor_jobs j JOIN sites s ON s.id=j.site_id
                WHERE j.state='scheduled' AND j.next_run<=? AND j.expires>?
                AND NOT EXISTS(SELECT 1 FROM website_monitor_checks k WHERE k.host=j.host AND (k.result='running' OR k.started>?))
                AND NOT EXISTS(SELECT 1 FROM qa_checks k WHERE k.host=j.host AND (k.result='running' OR k.started>?))
                AND NOT EXISTS(SELECT 1 FROM qa_jobs q WHERE q.host=j.host AND q.state IN ('scheduled','running','paused'))
                ORDER BY j.next_run,j.id LIMIT 1""",(stamp,stamp,stamp-HOST_INTERVAL,stamp-HOST_INTERVAL)).fetchone()
            if not row:return False
            check_id=c.execute("INSERT INTO website_monitor_checks(job_id,host,started,result) VALUES(?,?,?,'running')",(row["id"],row["host"],stamp)).lastrowid
            c.execute("UPDATE website_monitor_jobs SET next_run=? WHERE id=?",(stamp+row["interval_minutes"]*60,row["id"]))
        try:
            evidence=diagnostic(row["url"],row["mode"])
        except Exception:
            evidence={"result":"diagnostic_error"}
            logging.getLogger(__name__).warning("Website diagnostic failed")
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            updated=c.execute("""UPDATE website_monitor_checks SET finished=?,result=?,status_code=?,latency_ms=?,tls_state=?,
                certificate_expires=?,sample_bytes=?,desktop=?,mobile=? WHERE id=? AND result='running'""",(
                int(time.time()),evidence["result"],evidence.get("status_code"),evidence.get("latency_ms"),
                evidence.get("tls_state"),evidence.get("certificate_expires"),evidence.get("sample_bytes"),
                json.dumps(evidence["desktop"]) if evidence.get("desktop") is not None else None,
                json.dumps(evidence["mobile"]) if evidence.get("mobile") is not None else None,check_id))
            if updated.rowcount:
                log(c,row["account_id"],"website_monitor.finished",f"Job {row['id']}: {evidence['result']}")
            maintenance(c,int(time.time()))
        return True

    def check_view(row):
        d=dict(row)
        for k in ("desktop","mobile"):
            d[k]=json.loads(d[k]) if d[k] else None
        return d

    def snapshot(c,user_id,stamp,site_id=None):
        if site_id is not None and not c.execute("SELECT 1 FROM sites WHERE id=? AND account_id=?",(site_id,user_id)).fetchone():
            raise HTTPException(404,"Registered website not found")
        sites=[{**dict(row),"allowed":bool(not row["demo"] and qa.allowed_host(row["url"]))} for row in c.execute(
            "SELECT id,name,url,demo FROM sites WHERE account_id=? AND (? IS NULL OR id=?) ORDER BY name,id",(user_id,site_id,site_id))]
        # Latest plan/check per site plus durable owner-scoped check history.
        jobs=[dict(row) for row in c.execute("""SELECT j.*,s.name site_name,
            (SELECT COUNT(*) FROM website_monitor_checks k WHERE k.job_id=j.id) attempts,
            (SELECT COUNT(*) FROM website_monitor_checks k WHERE k.job_id=j.id AND k.result IN ('ok','html_sampled')) successful
            FROM website_monitor_jobs j JOIN sites s ON s.id=j.site_id
            WHERE s.account_id=? AND (? IS NULL OR s.id=?) AND j.id=(SELECT MAX(j2.id) FROM website_monitor_jobs j2 WHERE j2.site_id=j.site_id)
            ORDER BY s.name,j.id""",(user_id,site_id,site_id))]
        latest=[check_view(row) for row in c.execute("""SELECT k.*,j.site_id,j.mode,s.name site_name FROM website_monitor_checks k
            JOIN website_monitor_jobs j ON j.id=k.job_id JOIN sites s ON s.id=j.site_id WHERE s.account_id=? AND (? IS NULL OR s.id=?)
            AND k.id=(SELECT MAX(k2.id) FROM website_monitor_checks k2 JOIN website_monitor_jobs j2 ON j2.id=k2.job_id WHERE j2.site_id=j.site_id)
            ORDER BY s.name,j.site_id""",(user_id,site_id,site_id))]
        args=(user_id,stamp-30*DAY,site_id,site_id)
        where=""" FROM website_monitor_checks k JOIN website_monitor_jobs j ON j.id=k.job_id
            JOIN sites s ON s.id=j.site_id WHERE s.account_id=? AND k.started>=? AND (? IS NULL OR s.id=?) """
        history=[check_view(row) for row in c.execute("SELECT k.*,j.site_id,j.mode,s.name site_name"+where+"ORDER BY k.started DESC,k.id DESC LIMIT ?",(*args,DETAIL_LIMIT))]
        total=c.execute("SELECT COUNT(*)"+where,args).fetchone()[0]
        return {"scope":"authorized_synthetic_monitoring","generated_at":stamp,"enabled":enabled(),"outline_enabled":outline_enabled(),
            "batch_limit":BATCH_LIMIT,"daily_limit":DAILY_LIMIT,"sites":sites,"jobs":jobs,"latest":latest,"history":history,
            "history_total":total,"history_limit":DETAIL_LIMIT}

    @app.get("/qa-monitor",include_in_schema=False)
    async def website_monitor_page(request:Request,user_id:int=Depends(require_user)):
        browser_sessions.local_only(request)
        return HTMLResponse((STATIC/"qa-monitor.html").read_text(encoding="utf-8"),headers={**HEADERS,"Content-Security-Policy":CSP})

    @app.get("/api/website-monitor")
    async def website_monitor_status(request:Request,user_id:int=Depends(require_user)):
        browser_sessions.local_only(request)
        with db() as c:
            c.execute("BEGIN")
            return JSONResponse(snapshot(c,user_id,int(time.time())),headers=HEADERS)

    @app.get("/api/website-monitor/export")
    async def website_monitor_export(request:Request,site_id:int|None=None,user_id:int=Depends(require_user)):
        browser_sessions.local_only(request)
        with db() as c:
            c.execute("BEGIN")
            return JSONResponse(snapshot(c,user_id,int(time.time()),site_id),headers={**HEADERS,"Content-Disposition":'attachment; filename="ztin-website-monitor.json"'})

    @app.post("/api/website-monitor/schedules",status_code=201)
    async def website_monitor_schedule(item:MonitorRequest,request:Request,user_id:int=Depends(require_user)):
        browser_sessions.local_only(request)
        if not item.authorized:raise HTTPException(403,"Confirm permission to monitor each selected website")
        if not enabled():raise HTTPException(503,"Enable ZTIN_WEBSITE_MONITOR=1")
        if item.mode=="outline" and not outline_enabled():raise HTTPException(503,"Enable both optional page testing and offline browser snapshot")
        if len(set(item.site_ids))!=len(item.site_ids):raise HTTPException(422,"Select each site once")
        stamp=int(time.time())
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            maintenance(c,stamp)
            ids=[]
            for site_id in item.site_ids:
                site=c.execute("SELECT * FROM sites WHERE id=? AND account_id=? AND demo=0",(site_id,user_id)).fetchone()
                if not site:raise HTTPException(404,"Registered website not found")
                host=qa.allowed_host(site["url"])
                if not host:raise HTTPException(409,"Each selected HTTPS root must be in the operator allowlist")
                if c.execute("SELECT 1 FROM website_monitor_jobs WHERE host=? AND state IN ('scheduled','paused')",(host,)).fetchone() or c.execute("SELECT 1 FROM qa_jobs WHERE host=? AND state IN ('scheduled','running','paused')",(host,)).fetchone():
                    raise HTTPException(409,"An unfinished QA plan already exists for a selected host")
                ids.append(c.execute("""INSERT INTO website_monitor_jobs(site_id,host,url,mode,interval_minutes,max_runs,created,expires,next_run,state)
                    VALUES(?,?,?,?,?,?,?,?,?,'scheduled')""",(site_id,host,site["url"],item.mode,item.interval_minutes,item.attempts,stamp,stamp+WINDOW,stamp)).lastrowid)
            log(c,user_id,"website_monitor.authorized",f"{len(ids)} finite {item.mode} plans")
        return {"job_ids":ids,"state":"scheduled"}

    @app.post("/api/website-monitor/schedules/{job_id}/control")
    async def website_monitor_control(job_id:int,item:Control,request:Request,user_id:int=Depends(require_user)):
        browser_sessions.local_only(request)
        stamp=int(time.time())
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            maintenance(c,stamp)
            row=c.execute("""SELECT j.*,s.url current_url,s.demo,a.disabled FROM website_monitor_jobs j JOIN sites s ON s.id=j.site_id
                JOIN accounts a ON a.id=s.account_id WHERE j.id=? AND s.account_id=?""",(job_id,user_id)).fetchone()
            if not row:raise HTTPException(404,"Monitor plan not found")
            allowed={"pause":("scheduled",),"resume":("paused",),"stop":("scheduled","paused")}
            if row["state"] not in allowed[item.action]:raise HTTPException(409,"Invalid state transition")
            if item.action=="resume" and (not enabled() or not current_allowed(row)):
                raise HTTPException(409,"Plan no longer matches approved configuration")
            state={"pause":"paused","resume":"scheduled","stop":"stopped"}[item.action]
            c.execute("UPDATE website_monitor_jobs SET state=? WHERE id=?",(state,job_id))
            log(c,user_id,"website_monitor."+item.action,f"Job {job_id}")
        return {"state":state}

    async def loop(stop):
        while not stop.is_set():
            try:await run_in_threadpool(tick)
            except Exception:logging.getLogger(__name__).exception("Website monitoring tick failed")
            try:await asyncio.wait_for(stop.wait(),timeout=15)
            except TimeoutError:pass

    async def startup():
        if enabled():
            app.state.website_monitor_stop=asyncio.Event()
            app.state.website_monitor_task=asyncio.create_task(loop(app.state.website_monitor_stop))

    async def shutdown():
        task=getattr(app.state,"website_monitor_task",None)
        if task:
            app.state.website_monitor_stop.set()
            await task
    app.state.website_monitor_startup=startup
    app.state.website_monitor_shutdown=shutdown
    app.state.website_monitor_tick=tick
