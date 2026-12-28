"""Opt-in, bounded HTTPS HEAD and GET page tests. No scripts, cookies or analytics events."""
import asyncio
import json
from .browser_snapshot import enabled as snapshot_enabled, render_outline
import http.client
import ipaddress
import logging
import os
import re
import socket
import ssl
import time
from contextlib import suppress
from html.parser import HTMLParser
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from fastapi import Depends, HTTPException
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

DUBAI = timezone(timedelta(hours=4))
INTERVAL = 300
MAX_CHECKS = 24
MAX_WINDOW_DAYS = 7
MAX_PAGE_BYTES = 512 * 1024
QA_CHANNELS = ("Website QA", "Website test visits")

class QASchedule(BaseModel):
    authorized: bool
    browser_snapshot: bool = False

class QAControl(BaseModel):
    action: str

def enabled():
    return os.getenv("ZTIN_QA_WORKER") == "1"

def page_visits_enabled():
    return os.getenv("ZTIN_QA_PAGE_VISITS")=="1"

class PageTitle(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.in_title=False
        self.parts=[]
    def handle_starttag(self,tag,attrs):
        if tag=="title":self.in_title=True
    def handle_endtag(self,tag):
        if tag=="title":self.in_title=False
    def handle_data(self,data):
        if self.in_title and sum(map(len,self.parts))<300:self.parts.append(data[:300])
    def title(self):return " ".join(" ".join(self.parts).split())[:240]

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

def page_check(url, snapshot_hook=None):
    """Exactly one identifiable HTTPS GET, bounded HTML inspection, no redirects or script execution."""
    started=time.monotonic()
    host=allowed_host(url)
    if not host or not page_visits_enabled():return "blocked",None,None,None,None
    try:ip=public_address(host)
    except (ValueError,OSError):return "blocked",None,None,None,None
    conn=http.client.HTTPSConnection(host,443,timeout=8,context=ssl.create_default_context())
    conn._create_connection=lambda address,timeout,source_address=None:socket.create_connection((ip,443),timeout,source_address)
    try:
        conn.request("GET","/",headers={"User-Agent":"ZTIN-Authorized-PageTest/1.0","Accept":"text/html,application/xhtml+xml","Accept-Encoding":"identity","Connection":"close"})
        response=conn.getresponse()
        code=response.status
        latency=round((time.monotonic()-started)*1000)  # time to response headers
        if not 200<=code<300:
            return ("redirect" if 300<=code<400 else "http_error"),code,latency,0,None
        content_type=response.getheader("Content-Type","").lower()
        if "text/html" not in content_type and "application/xhtml+xml" not in content_type:
            return "non_html",code,latency,0,None
        if response.getheader("Content-Encoding","identity").lower() not in ("identity",""):
            return "encoded_html",code,latency,0,None
        body=bytearray()
        while len(body)<MAX_PAGE_BYTES:
            if time.monotonic()-started>20:
                return "body_timeout",code,latency,len(body),None
            chunk=response.read1(min(16384,MAX_PAGE_BYTES-len(body)))
            if not chunk:break
            body.extend(chunk)
        parser=PageTitle()
        try:parser.feed(body.decode("utf-8",errors="replace"));parser.close();title=parser.title()
        except (ValueError,AssertionError):title=None
        if snapshot_hook is not None:snapshot_hook(body.decode("utf-8",errors="replace"))
        return ("html_sampled" if len(body)>=MAX_PAGE_BYTES else "ok"),code,latency,len(body),title
    except (OSError,http.client.HTTPException):
        return "network_error",None,round((time.monotonic()-started)*1000),None,None
    finally:conn.close()

def install(app, db, log, require_user, now):
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS qa_jobs(campaign_id INTEGER PRIMARY KEY REFERENCES campaigns(id),host TEXT NOT NULL,url TEXT NOT NULL,state TEXT NOT NULL,target INTEGER NOT NULL,next_run INTEGER NOT NULL,authorized_at TEXT NOT NULL,authorized_by INTEGER NOT NULL REFERENCES accounts(id));
        CREATE TABLE IF NOT EXISTS qa_checks(id INTEGER PRIMARY KEY,campaign_id INTEGER NOT NULL REFERENCES qa_jobs(campaign_id),host TEXT NOT NULL,started INTEGER NOT NULL,finished INTEGER,result TEXT NOT NULL,status_code INTEGER,latency_ms INTEGER);
        CREATE INDEX IF NOT EXISTS qa_checks_host_started ON qa_checks(host,started);
        CREATE INDEX IF NOT EXISTS qa_checks_campaign ON qa_checks(campaign_id,id);
        """)
        # Additive migrations preserve existing HEAD jobs/results.
        for table,column,definition in (
            ("qa_jobs","method","TEXT NOT NULL DEFAULT 'HEAD'"),
            ("qa_checks","method","TEXT NOT NULL DEFAULT 'HEAD'"),
            ("qa_checks","sample_bytes","INTEGER"),
            ("qa_checks","page_title","TEXT"),
            ("qa_checks","browser_evidence","TEXT"),
        ):
            if column not in {row["name"] for row in c.execute(f"PRAGMA table_info({table})")}:
                c.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")

    def campaign(c, campaign_id, user_id):
        row=c.execute("""SELECT p.*,s.url,s.demo,s.account_id,a.disabled,d.target FROM campaigns p JOIN sites s ON s.id=p.site_id JOIN accounts a ON a.id=s.account_id LEFT JOIN campaign_details d ON d.campaign_id=p.id WHERE p.id=? AND s.account_id=?""",(campaign_id,user_id)).fetchone()
        if not row or row["disabled"]:
            raise HTTPException(404,"Campaign not found")
        if row["channel"] not in QA_CHANNELS or row["demo"]:
            raise HTTPException(409,"Only registered Website QA and page-test plans can be scheduled")
        return row

    @app.get("/api/qa/jobs")
    async def qa_jobs(user_id:int=Depends(require_user)):
        with db() as c:
            rows=c.execute("""SELECT p.id,p.status,p.channel,s.url,j.method,j.state,j.next_run,j.target,j.host,j.authorized_at,(SELECT COUNT(*) FROM qa_checks k WHERE k.campaign_id=p.id AND k.result!='running') completed,(SELECT COUNT(*) FROM qa_checks k WHERE k.campaign_id=p.id AND k.result IN ('ok','html_sampled')) successful FROM campaigns p JOIN sites s ON s.id=p.site_id LEFT JOIN qa_jobs j ON j.campaign_id=p.id WHERE p.channel IN ('Website QA','Website test visits') AND s.account_id=? AND s.demo=0""",(user_id,)).fetchall()
            return {"worker_enabled":enabled(),"page_visits_enabled":page_visits_enabled(),"browser_snapshot_enabled":snapshot_enabled(),"jobs":[{**dict(r),"allowed":bool(allowed_host(r["url"]))} for r in rows]}

    @app.post("/api/qa/{campaign_id}/schedule",status_code=201)
    async def qa_schedule(campaign_id:int,item:QASchedule,user_id:int=Depends(require_user)):
        if not item.authorized:
            raise HTTPException(422,"Confirm permission for identifiable HTTPS monitoring or page testing")
        if not enabled():
            raise HTTPException(503,"Enable ZTIN_QA_WORKER=1 in local configuration")
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            row=campaign(c,campaign_id,user_id)
            method="GET" if row["channel"]=="Website test visits" else "HEAD"
            if item.browser_snapshot:
                if method!="GET":raise HTTPException(422,"Browser outline QA requires a website test visits plan")
                if not snapshot_enabled():raise HTTPException(503,"Enable ZTIN_QA_BROWSER_SNAPSHOT=1")
                method="OUTLINE"
            if method in ("GET","OUTLINE") and not page_visits_enabled():raise HTTPException(503,"Enable ZTIN_QA_PAGE_VISITS=1 for explicit page testing")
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
            if c.execute("SELECT 1 FROM website_monitor_jobs WHERE host=? AND state IN ('scheduled','paused')",(host,)).fetchone():
                raise HTTPException(409,"A portfolio monitoring plan already exists for this host")
            c.execute("INSERT INTO qa_jobs(campaign_id,host,url,state,target,next_run,authorized_at,authorized_by,method) VALUES(?,?,?,?,?,?,?,?,?)",(campaign_id,host,row["url"],"scheduled",target,first,now(),user_id,method))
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
            if item.action=="resume" and (not enabled() or (j["method"] in ("GET","OUTLINE") and not page_visits_enabled()) or (j["method"]=="OUTLINE" and not snapshot_enabled()) or allowed_host(row["url"])!=j["host"] or row["url"]!=j["url"] or row["status"] in ("cancelled","completed") or datetime.now(DUBAI).date().isoformat()>row["end"]):
                raise HTTPException(409,"Job cannot resume outside its approved configuration or schedule")
            c.execute("UPDATE qa_jobs SET state=? WHERE campaign_id=?",(state,campaign_id))
            log(c,user_id,"qa."+item.action,row["name"])
        return {"state":state}

    @app.get("/api/qa/{campaign_id}/checks")
    async def qa_checks(campaign_id:int,user_id:int=Depends(require_user)):
        with db() as c:
            campaign(c,campaign_id,user_id)
            return [{**dict(r),"browser_evidence":json.loads(r["browser_evidence"]) if r["browser_evidence"] else None} for r in c.execute("SELECT id,started,finished,result,status_code,latency_ms,method,sample_bytes,page_title,browser_evidence FROM qa_checks WHERE campaign_id=? ORDER BY id DESC",(campaign_id,))]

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
            row=c.execute("""SELECT j.*,p.name,s.account_id,s.url current_url FROM qa_jobs j JOIN campaigns p ON p.id=j.campaign_id JOIN sites s ON s.id=p.site_id JOIN accounts a ON a.id=s.account_id WHERE j.state IN ('scheduled','running') AND p.start<=? AND p.end>=? AND a.disabled=0 AND s.demo=0 AND j.next_run<=? AND NOT EXISTS(SELECT 1 FROM qa_checks k WHERE k.host=j.host AND (k.result='running' OR k.started>?)) AND NOT EXISTS(SELECT 1 FROM website_monitor_checks k WHERE k.host=j.host AND (k.result='running' OR k.started>?)) ORDER BY j.next_run,j.campaign_id LIMIT 1""",(today,today,stamp,stamp-INTERVAL,stamp-1800)).fetchone()
            if not row:return False
            if (row["method"] in ("GET","OUTLINE") and not page_visits_enabled()) or (row["method"]=="OUTLINE" and not snapshot_enabled()) or allowed_host(row["current_url"])!=row["host"] or row["current_url"]!=row["url"]:
                c.execute("UPDATE qa_jobs SET state='stopped' WHERE campaign_id=?",(row["campaign_id"],))
                return True
            job=dict(row)
            check_id=c.execute("INSERT INTO qa_checks(campaign_id,host,started,result,method) VALUES(?,?,?,'running',?)",(job["campaign_id"],job["host"],stamp,job["method"])).lastrowid
            c.execute("UPDATE qa_jobs SET state='running',next_run=? WHERE campaign_id=?",(stamp+INTERVAL,job["campaign_id"]))
        browser_evidence=None
        if job["method"]=="OUTLINE":
            rendered={}
            def capture(sample):
                rendered.update(render_outline(sample))
            result,code,latency,sample_bytes,title=page_check(job["url"],snapshot_hook=capture)
            browser_evidence=rendered or {"state":"not_rendered"}
            if result in ("ok","html_sampled") and browser_evidence["state"]!="rendered":result="outline_failed"
        elif job["method"]=="GET":result,code,latency,sample_bytes,title=page_check(job["url"])
        else:
            result,code,latency=head_check(job["url"])
            sample_bytes,title=None,None
        with db() as c:
            c.execute("UPDATE qa_checks SET result=?,status_code=?,latency_ms=?,sample_bytes=?,page_title=?,browser_evidence=?,finished=? WHERE id=? AND result='running'",(result,code,latency,sample_bytes,title,json.dumps(browser_evidence) if browser_evidence else None,int(time.time()),check_id))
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
