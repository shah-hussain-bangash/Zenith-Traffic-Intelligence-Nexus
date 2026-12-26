"""Opt-in, bounded HTTPS HEAD monitoring. No browser, cookies, analytics events or traffic simulation."""
import asyncio
import http.client
import ipaddress
import logging
import os
import re
import socket
import ssl
import time
from contextlib import suppress
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from fastapi import Depends, HTTPException
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

DUBAI = timezone(timedelta(hours=4))
INTERVAL = 300
MAX_CHECKS = 24
MAX_WINDOW_DAYS = 7

class QASchedule(BaseModel):
    authorized: bool

class QAControl(BaseModel):
    action: str

def enabled():
    return os.getenv("ZTIN_QA_WORKER") == "1"

def allowed_host(url):
    try:
        p = urlsplit(url)
        host = p.hostname
        if (p.scheme != "https" or p.port not in (None,443) or not host or
            p.username or p.password or p.path not in ("","/") or p.query or p.fragment or
            not re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?",host) or "." not in host):
            return None
    except ValueError:
        return None
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        return None
    approved = {value.strip().lower() for value in os.getenv("ZTIN_QA_ALLOWED_HOSTS","").split(",") if value.strip()}
    return host if host in approved else None

def public_address(host):
    records = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    addresses = [ipaddress.ip_address(r[4][0]) for r in records]
    if not addresses or any(not a.is_global or a.is_multicast or a.is_reserved or a.is_loopback or a.is_link_local or a.is_unspecified or getattr(a,"ipv4_mapped",None) for a in addresses):
        raise ValueError("Non-public DNS destination")
    return str(addresses[0])

def head_check(url):
    """Resolve once, pin the validated IP, retain TLS hostname validation, never follow redirects."""
    started = time.monotonic()
    host = allowed_host(url)
    if not host:
        return "blocked", None, None
    try:
        ip = public_address(host)
    except (ValueError, OSError):
        return "blocked", None, None
    conn = http.client.HTTPSConnection(host, 443, timeout=8, context=ssl.create_default_context())
    conn._create_connection = lambda address, timeout, source_address=None: socket.create_connection((ip,443), timeout, source_address)
    try:
        conn.request("HEAD", "/", headers={"User-Agent":"ZTIN-Authorized-Monitor/1.0", "Connection":"close"})
        response = conn.getresponse()
        code = response.status
        result = "ok" if 200 <= code < 300 else "redirect" if 300 <= code < 400 else "http_error"
        return result, code, round((time.monotonic()-started)*1000)
    except (OSError, http.client.HTTPException):
        return "network_error", None, round((time.monotonic()-started)*1000)
    finally:
        conn.close()

def install(app, db, log, require_user, now):
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS qa_jobs(campaign_id INTEGER PRIMARY KEY REFERENCES campaigns(id),host TEXT NOT NULL,url TEXT NOT NULL,state TEXT NOT NULL,target INTEGER NOT NULL,next_run INTEGER NOT NULL,authorized_at TEXT NOT NULL,authorized_by INTEGER NOT NULL REFERENCES accounts(id));
        CREATE TABLE IF NOT EXISTS qa_checks(id INTEGER PRIMARY KEY,campaign_id INTEGER NOT NULL REFERENCES qa_jobs(campaign_id),host TEXT NOT NULL,started INTEGER NOT NULL,finished INTEGER,result TEXT NOT NULL,status_code INTEGER,latency_ms INTEGER);
        CREATE INDEX IF NOT EXISTS qa_checks_host_started ON qa_checks(host,started);
        CREATE INDEX IF NOT EXISTS qa_checks_campaign ON qa_checks(campaign_id,id);
        """)

    def campaign(c, campaign_id, user_id):
        row=c.execute("""SELECT p.*,s.url,s.demo,s.account_id,a.disabled,d.target FROM campaigns p JOIN sites s ON s.id=p.site_id JOIN accounts a ON a.id=s.account_id LEFT JOIN campaign_details d ON d.campaign_id=p.id WHERE p.id=? AND s.account_id=?""",(campaign_id,user_id)).fetchone()
        if not row or row["disabled"]:
            raise HTTPException(404,"Campaign not found")
        if row["channel"]!="Website QA" or row["demo"]:
            raise HTTPException(409,"Only registered Website QA plans can be scheduled")
        return row

    @app.get("/api/qa/jobs")
    async def qa_jobs(user_id:int=Depends(require_user)):
        with db() as c:
            rows=c.execute("""SELECT p.id,p.status,s.url,j.state,j.next_run,j.target,j.host,j.authorized_at,(SELECT COUNT(*) FROM qa_checks k WHERE k.campaign_id=p.id AND k.result!='running') completed,(SELECT COUNT(*) FROM qa_checks k WHERE k.campaign_id=p.id AND k.result='ok') successful FROM campaigns p JOIN sites s ON s.id=p.site_id LEFT JOIN qa_jobs j ON j.campaign_id=p.id WHERE p.channel='Website QA' AND s.account_id=? AND s.demo=0""",(user_id,)).fetchall()
            return {"worker_enabled":enabled(),"jobs":[{**dict(r),"allowed":bool(allowed_host(r["url"]))} for r in rows]}

    @app.post("/api/qa/{campaign_id}/schedule",status_code=201)
    async def qa_schedule(campaign_id:int,item:QASchedule,user_id:int=Depends(require_user)):
        if not item.authorized:
            raise HTTPException(422,"Confirm permission for HTTPS HEAD monitoring")
        if not enabled():
            raise HTTPException(503,"Enable ZTIN_QA_WORKER=1 in local configuration")
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            row=campaign(c,campaign_id,user_id)
            host=allowed_host(row["url"])
            if not host:raise HTTPException(409,"Website host is not in the operator QA allowlist")
            if row["status"] not in ("planned","in_progress","paused"):raise HTTPException(409,"Campaign plan is closed")
            start=datetime.fromisoformat(row["start"]).replace(tzinfo=DUBAI)
            end=datetime.fromisoformat(row["end"]).replace(tzinfo=DUBAI)+timedelta(days=1)
            target=row["target"]
            stamp=int(time.time())
            first=max(stamp,int(start.timestamp()))
            if not target or not 1<=target<=MAX_CHECKS or (end-start).days>MAX_WINDOW_DAYS or first+(target-1)*INTERVAL>=int(end.timestamp()):
                raise HTTPException(422,"Choose 1–24 checks within a future or current Dubai date window of at most 7 days, allowing five minutes per check")
            if c.execute("SELECT 1 FROM qa_jobs WHERE campaign_id=?",(campaign_id,)).fetchone():
                raise HTTPException(409,"This plan already has a QA job")
            if c.execute("SELECT 1 FROM qa_jobs WHERE host=? AND state IN ('scheduled','running','paused')",(host,)).fetchone():
                raise HTTPException(409,"Another unfinished QA job exists for this host")
            c.execute("INSERT INTO qa_jobs VALUES(?,?,?,?,?,?,?,?)",(campaign_id,host,row["url"],"scheduled",target,first,now(),user_id))
            log(c,user_id,"qa.scheduled",row["name"])
        return {"state":"scheduled","next_run":first,"interval_seconds":INTERVAL}

    @app.post("/api/qa/{campaign_id}/control")
    async def qa_control(campaign_id:int,item:QAControl,user_id:int=Depends(require_user)):
        transitions={"pause":({"scheduled","running"},"paused"),"resume":({"paused"},"scheduled"),"stop":({"scheduled","running","paused"},"stopped")}
        if item.action not in transitions:raise HTTPException(422,"Unknown QA control")
        permitted,state=transitions[item.action]
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            row=campaign(c,campaign_id,user_id)
            j=c.execute("SELECT * FROM qa_jobs WHERE campaign_id=?",(campaign_id,)).fetchone()
            if not j or j["state"] not in permitted:raise HTTPException(409,"Invalid QA job transition")
            if item.action=="resume" and (not enabled() or allowed_host(row["url"])!=j["host"] or row["url"]!=j["url"] or row["status"] in ("cancelled","completed") or datetime.now(DUBAI).date().isoformat()>row["end"]):
                raise HTTPException(409,"Job cannot resume outside its approved configuration or schedule")
            c.execute("UPDATE qa_jobs SET state=? WHERE campaign_id=?",(state,campaign_id))
            log(c,user_id,"qa."+item.action,row["name"])
        return {"state":state}

    @app.get("/api/qa/{campaign_id}/checks")
    async def qa_checks(campaign_id:int,user_id:int=Depends(require_user)):
        with db() as c:
            campaign(c,campaign_id,user_id)
            return [dict(r) for r in c.execute("SELECT id,started,finished,result,status_code,latency_ms FROM qa_checks WHERE campaign_id=? ORDER BY id DESC",(campaign_id,))]

    def tick():
        if not enabled():return False
        stamp=int(time.time())
        today=datetime.now(DUBAI).date().isoformat()
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            # A crashed in-flight attempt is recorded, never silently repeated.
            c.execute("UPDATE qa_checks SET result='interrupted',finished=? WHERE result='running' AND started<=?",(stamp,stamp-120))
            c.execute("""UPDATE qa_jobs SET state='stopped' WHERE state IN ('scheduled','running','paused') AND campaign_id IN (SELECT p.id FROM campaigns p JOIN sites s ON s.id=p.site_id JOIN accounts a ON a.id=s.account_id WHERE a.disabled=1 OR s.demo=1 OR p.status IN ('completed','cancelled'))""")
            c.execute("UPDATE qa_jobs SET state='expired' WHERE state IN ('scheduled','running','paused') AND campaign_id IN (SELECT id FROM campaigns WHERE end<?)",(today,))
            c.execute("""UPDATE qa_jobs SET state='completed' WHERE state IN ('scheduled','running','paused') AND target<=(SELECT COUNT(*) FROM qa_checks k WHERE k.campaign_id=qa_jobs.campaign_id AND k.result!='running')""")
            row=c.execute("""SELECT j.*,p.name,s.account_id,s.url current_url FROM qa_jobs j JOIN campaigns p ON p.id=j.campaign_id JOIN sites s ON s.id=p.site_id JOIN accounts a ON a.id=s.account_id WHERE j.state IN ('scheduled','running') AND p.start<=? AND p.end>=? AND a.disabled=0 AND s.demo=0 AND j.next_run<=? AND NOT EXISTS(SELECT 1 FROM qa_checks k WHERE k.host=j.host AND (k.result='running' OR k.started>?)) ORDER BY j.next_run,j.campaign_id LIMIT 1""",(today,today,stamp,stamp-INTERVAL)).fetchone()
            if not row:return False
            if allowed_host(row["current_url"])!=row["host"] or row["current_url"]!=row["url"]:
                c.execute("UPDATE qa_jobs SET state='stopped' WHERE campaign_id=?",(row["campaign_id"],))
                return True
            job=dict(row)
            check_id=c.execute("INSERT INTO qa_checks(campaign_id,host,started,result) VALUES(?,?,?,'running')",(job["campaign_id"],job["host"],stamp)).lastrowid
            c.execute("UPDATE qa_jobs SET state='running',next_run=? WHERE campaign_id=?",(stamp+INTERVAL,job["campaign_id"]))
        result,code,latency=head_check(job["url"])
        with db() as c:
            c.execute("UPDATE qa_checks SET result=?,status_code=?,latency_ms=?,finished=? WHERE id=? AND result='running'",(result,code,latency,int(time.time()),check_id))
            c.execute("""UPDATE qa_jobs SET state='completed' WHERE campaign_id=? AND state IN ('scheduled','running') AND target<=(SELECT COUNT(*) FROM qa_checks k WHERE k.campaign_id=qa_jobs.campaign_id AND k.result!='running')""",(job["campaign_id"],))
        return True

    async def loop():
        while True:
            try:await run_in_threadpool(tick)
            except Exception:logging.getLogger(__name__).exception('QA worker tick failed')  # durable interrupted attempt
            await asyncio.sleep(15)

    async def startup():
        if enabled():app.state.qa_task=asyncio.create_task(loop())
    async def shutdown():
        task=getattr(app.state,"qa_task",None)
        if task:
            task.cancel()
            with suppress(asyncio.CancelledError):await task
    app.state.qa_startup=startup
    app.state.qa_shutdown=shutdown
    app.state.qa_tick=tick
