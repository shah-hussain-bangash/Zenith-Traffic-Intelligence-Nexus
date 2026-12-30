"""Finite opt-in HTTPS SEO evidence collector. No JS, cookies, analytics or repairs."""
import asyncio
import hashlib
import http.client
import json
import os
import re
import socket
import ssl
import time
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from fastapi import Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt
from starlette.concurrency import run_in_threadpool

from . import qa, seo_registry, seo_diagnostics
from .browser_sessions import local_only

STATIC=Path(__file__).parent/"static"
USER_AGENT="ZTIN-Authorized-SEO-Crawler/1.0"
MAX_BYTES=128*1024
MAX_PAGES=2
BATCH=20
DAILY=20
DAY=86400
LEASE=180
GAP=2
NOTE="One-shot SEO evidence only: one robots request and up to two HTML pages per site, without JavaScript, cookies, redirects, analytics or repairs. Results are not visitor sessions."
CSP="default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"


class Target(BaseModel):
    model_config=ConfigDict(extra="forbid")
    site_id:StrictInt=Field(gt=0)
    version:StrictInt=Field(gt=0)


class CrawlRequest(BaseModel):
    model_config=ConfigDict(extra="forbid")
    targets:list[Target]=Field(min_length=1,max_length=BATCH)
    authorized:StrictBool


class Cancel(BaseModel):
    model_config=ConfigDict(extra="forbid")
    confirm:StrictBool


def enabled():
    return os.getenv("ZTIN_SEO_CRAWLER")=="1"


def host_for(url):
    try:
        r=seo_registry.root(url)
        if not r or not r.startswith("https://"):return None
        host=urlsplit(r).hostname
        allowed={h.strip().lower() for h in os.getenv("ZTIN_SEO_CRAWLER_ALLOWED_HOSTS","").split(",") if h.strip()}
        return host if host in allowed else None
    except (ValueError,TypeError):return None


def safe_path(raw,host):
    """Only root or simple same-origin public-looking HTML routes. Never query, fragment, credentials or sensitive paths."""
    if not isinstance(raw,str) or not raw or len(raw)>500 or raw!=raw.strip() or any(ord(ch)<32 or ord(ch)==127 for ch in raw):
        return None
    if not raw.startswith(("/", "https://")) or raw.startswith("//") or any(ch in raw for ch in ("%", "\\", "?", "#")):return None
    try:
        if any(part in (".","..") for part in urlsplit(raw).path.split("/")):return None
        p=urlsplit(urljoin("https://"+host+"/",raw))
        if p.scheme!="https" or p.hostname!=host or p.port not in (None,443) or p.username is not None or p.password is not None or p.query or p.fragment:
            return None
        path=p.path or "/"
        if not re.fullmatch(r"/(?:[A-Za-z0-9_-]+/?){0,5}",path) or "//" in path or len(path)>200:return None
        denied={"admin","administrator","api","auth","account","login","logout","signin","signout","register","signup","cart","checkout","payment","payments","delete","remove","unsubscribe","wp-admin","wp-login","wp-json","reset","password","download","search","preview","edit","submit","contact","form"}
        if any(any(word in part.lower().split("-") or part.lower()==word for word in denied) for part in path.split("/") if part):return None
        return path
    except (ValueError,UnicodeError):return None


def fetch(host,path):
    """Resolve public addresses, pin a single verified public IP, verify TLS, do not follow redirects."""
    if path!="/robots.txt" and safe_path(path,host)!=path:
        return {"state":"blocked","status":None,"body":b"","complete":False,"mime":""}
    if host_for("https://"+host)!=host or not enabled():return {"state":"blocked","status":None,"body":b"","complete":False,"mime":""}
    conn=None
    started=time.monotonic()
    outcome={"state":"network_error","status":None,"body":b"","complete":False,"mime":""}
    try:
        ip=qa.public_address(host)
        conn=http.client.HTTPSConnection(host,443,timeout=5,context=ssl.create_default_context())
        conn._create_connection=lambda address,timeout,source_address=None:socket.create_connection((ip,443),timeout,source_address)
        conn.request("GET",path,headers={"User-Agent":USER_AGENT,"Accept":"text/plain" if path=="/robots.txt" else "text/html,application/xhtml+xml",
                                        "Accept-Encoding":"identity","Connection":"close"})
        r=conn.getresponse()
        outcome.update(status=r.status,mime=r.getheader("Content-Type","").split(";")[0].strip().lower())
        if not 200<=r.status<300:
            outcome["state"]="redirect" if 300<=r.status<400 else "http_error"
            return outcome
        if r.getheader("Content-Encoding","identity").lower() not in ("identity",""):
            outcome["state"]="encoded";return outcome
        types=("text/plain",) if path=="/robots.txt" else ("text/html","application/xhtml+xml")
        if outcome["mime"] not in types:outcome["state"]="unsupported_type";return outcome
        body=bytearray()
        while len(body)<=MAX_BYTES:
            if time.monotonic()-started>12:outcome["state"]="timeout";return outcome
            chunk=r.read1(min(16384,MAX_BYTES+1-len(body)))
            if not chunk:
                if r.length not in (None,0):
                    outcome.update(state="incomplete",body=bytes(body));return outcome
                outcome.update(state="ok",body=bytes(body),complete=True);return outcome
            body.extend(chunk)
        outcome.update(state="truncated",body=bytes(body[:MAX_BYTES]))
        return outcome
    except (OSError,http.client.HTTPException,ValueError):
        return outcome
    finally:
        if conn:conn.close()


def robots_rules(response):
    """Conservative policy: apply all nonempty disallows (including other groups);
    ignore Allow overrides; refuse nonstandard rate directives; 404 means absent."""
    if response["status"]==404:return "absent",[]
    if response["status"]!=200 or response["state"]!="ok" or not response["complete"]:return "unavailable",[]
    try:
        text=response["body"].decode("utf-8-sig")
    except UnicodeError:return "unavailable",[]
    if "<html" in text.lower() or "\x00" in text:return "unavailable",[]
    patterns=[]
    for line in text.splitlines():
        line=line.split("#",1)[0].strip()
        if not line:continue
        if ":" not in line:return "unavailable",[]
        key,value=(x.strip() for x in line.split(":",1))
        if key.lower() in ("crawl-delay","request-rate") and value:return "rate_directive",[]
        if key.lower()=="disallow" and value:
            if not value.startswith("/") or len(value)>500 or len(patterns)>=2000:return "unavailable",[]
            # Encoded rules are conservatively unsupported rather than bypassed.
            if "%" in value or value.count("*")>1 or "$" in value[:-1]:return "unavailable",[]
            pattern=re.escape(value.rstrip("$")).replace(r"\*",".*")+("$" if value.endswith("$") else "")
            patterns.append(re.compile("^"+pattern))
    return "parsed",patterns


class EvidenceParser(HTMLParser):
    def __init__(self,host):
        super().__init__(convert_charrefs=True)
        self.host=host;self.title_count=0;self.title_chars=0;self.in_title=False
        self.descriptions=0;self.h1=0;self.images=0;self.missing_alt=0;self.canonical=0;self.noindex=False;self.links=set();self.candidates=[]
    def handle_starttag(self,tag,attrs):
        attrs=dict(attrs)
        if tag=="title":self.title_count+=1;self.in_title=True
        if tag=="h1":self.h1+=1
        if tag=="meta":
            name=(attrs.get("name") or "").lower()
            content=(attrs.get("content") or "")
            if name=="description" and content.strip():self.descriptions+=1
            if name=="robots" and "noindex" in content.lower().replace(","," ").split():self.noindex=True
        if tag=="link" and "canonical" in (attrs.get("rel") or "").lower().split() and attrs.get("href"):self.canonical+=1
        if tag=="img":
            self.images+=1
            if "alt" not in attrs:self.missing_alt+=1
        if tag=="a" and len(self.links)<1000:
            href=attrs.get("href") or ""
            if href.startswith(("/", "https://")):
                path=safe_path(href,self.host)
                if path and path not in self.links:
                    self.links.add(path)
                    if path!="/":self.candidates.append(path)
    def handle_endtag(self,tag):
        if tag=="title":self.in_title=False
    def handle_data(self,data):
        if self.in_title:self.title_chars+=len(data.strip())
    def result(self):
        return {"title_count":self.title_count,"title_characters":self.title_chars,"meta_description_count":self.descriptions,
                "h1_count":self.h1,"image_count":self.images,"missing_alt_attribute":self.missing_alt,
                "canonical_count":self.canonical,"meta_robots_noindex":self.noindex,"eligible_same_origin_links":len(self.links)}


def collect(host,allowed,save):
    """Persist page observations immediately, re-check permission before every HTTP request."""
    def checked(path):
        if not allowed():return None
        return fetch(host,path)
    r=checked("/robots.txt")
    if r is None:return "blocked"
    policy,deny=robots_rules(r)
    save("/robots.txt",r,{"robots_policy":policy})
    if policy not in ("parsed","absent"):return "robots_blocked"
    if any(x.search("/") for x in deny):return "robots_blocked"
    path="/"
    for i in range(MAX_PAGES):
        time.sleep(GAP)
        r=checked(path)
        if r is None:return "blocked"
        fields={}
        candidates=[]
        if r["state"]=="ok" and r["complete"]:
            try:
                parser=EvidenceParser(host);parser.feed(r["body"].decode("utf-8",errors="replace"));parser.close()
                fields=parser.result();candidates=parser.candidates
            except (ValueError,AssertionError):r["state"]="parse_error"
        save(path,r,fields)
        if r["state"]!="ok":return "partial"
        if i==0:
            path=next((p for p in candidates if not any(x.search(p) for x in deny)),None)
            if not path:break
    return "completed"


def install(app,db,log,require_user):
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS seo_crawl_jobs(
          id INTEGER PRIMARY KEY,site_id INTEGER NOT NULL REFERENCES sites(id),account_id INTEGER NOT NULL REFERENCES accounts(id),
          host TEXT NOT NULL,url TEXT NOT NULL,policy_version INTEGER NOT NULL,state TEXT NOT NULL,
          created INTEGER NOT NULL,expires INTEGER NOT NULL,started INTEGER,finished INTEGER);
        CREATE UNIQUE INDEX IF NOT EXISTS seo_crawl_active_host ON seo_crawl_jobs(host) WHERE state IN ('queued','running');
        CREATE INDEX IF NOT EXISTS seo_crawl_history ON seo_crawl_jobs(account_id,id);
        CREATE TABLE IF NOT EXISTS seo_crawl_observations(
          id INTEGER PRIMARY KEY,job_id INTEGER NOT NULL REFERENCES seo_crawl_jobs(id),path TEXT NOT NULL,
          state TEXT NOT NULL,http_status INTEGER,mime TEXT NOT NULL,bytes INTEGER NOT NULL,complete INTEGER NOT NULL,
          sha256 TEXT,fields TEXT NOT NULL,created INTEGER NOT NULL,UNIQUE(job_id,path));
        """)
    def eligible(c,sid,uid,version=None):
        s=c.execute("""SELECT s.*,a.disabled FROM sites s JOIN accounts a ON a.id=s.account_id WHERE s.id=? AND s.account_id=?""",(sid,uid)).fetchone()
        if not s or s["demo"] or s["disabled"]:return None
        p=c.execute("SELECT * FROM seo_registry WHERE site_id=?",(sid,)).fetchone()
        stamp=seo_registry.clock().isoformat(timespec="seconds")
        if seo_registry.state(p,s["url"],stamp)!="attested_read_only" or not p or (version is not None and p["version"]!=version) or "technical" not in json.loads(p["checks"]):return None
        h=host_for(s["url"])
        if not h:return None
        return dict(s),dict(p),h

    def maintenance(c,stamp):
        c.execute("UPDATE seo_crawl_jobs SET state='expired',finished=? WHERE state='queued' AND expires<=?",(stamp,stamp))
        c.execute("UPDATE seo_crawl_jobs SET state='interrupted',finished=? WHERE state='running' AND started<=?",(stamp,stamp-LEASE))

    def tick():
        if not enabled():return False
        stamp=int(time.time())
        with db() as c:
            c.execute("BEGIN IMMEDIATE");maintenance(c,stamp)
            if c.execute("SELECT 1 FROM seo_crawl_jobs WHERE state='running' OR started>? LIMIT 1",(stamp-60,)).fetchone():return False
            if c.execute("SELECT count(*) FROM seo_crawl_jobs WHERE started>?",(stamp-DAY,)).fetchone()[0]>=DAILY:return False
            job=c.execute("SELECT * FROM seo_crawl_jobs WHERE state='queued' ORDER BY id LIMIT 1").fetchone()
            if not job:return False
            job=dict(job)
            scope=eligible(c,job["site_id"],job["account_id"],job["policy_version"])
            if not scope or scope[0]["url"]!=job["url"] or scope[2]!=job["host"] or not app.state.seo_monitor_job_allowed(c,job["id"]):
                c.execute("UPDATE seo_crawl_jobs SET state='blocked',finished=? WHERE id=?",(stamp,job["id"]));return True
            if c.execute("SELECT 1 FROM seo_crawl_jobs WHERE host=? AND started>? LIMIT 1",(job["host"],stamp-DAY)).fetchone():
                c.execute("UPDATE seo_crawl_jobs SET state='blocked',finished=? WHERE id=?",(stamp,job["id"]));return True
            c.execute("UPDATE seo_crawl_jobs SET state='running',started=? WHERE id=?",(stamp,job["id"]))
        def permitted():
            if not enabled() or time.time()>=stamp+LEASE:return False
            with db() as c:
                row=c.execute("SELECT state,expires FROM seo_crawl_jobs WHERE id=?",(job["id"],)).fetchone()
                scope=eligible(c,job["site_id"],job["account_id"],job["policy_version"])
                return bool(row and row["state"]=="running" and row["expires"]>time.time() and scope and scope[0]["url"]==job["url"] and scope[2]==job["host"] and app.state.seo_monitor_job_allowed(c,job["id"]))
        def save(path,r,fields):
            with db() as c:
                c.execute("BEGIN IMMEDIATE")
                row=c.execute("SELECT state FROM seo_crawl_jobs WHERE id=?",(job["id"],)).fetchone()
                if row and row["state"]=="running":
                    c.execute("INSERT INTO seo_crawl_observations(job_id,path,state,http_status,mime,bytes,complete,sha256,fields,created) VALUES(?,?,?,?,?,?,?,?,?,?)",
                              (job["id"],path,r["state"],r["status"],r["mime"][:80],len(r["body"]),int(r["complete"]),
                               hashlib.sha256(r["body"]).hexdigest() if r["body"] else None,json.dumps(fields,sort_keys=True),int(time.time())))
        try:result=collect(job["host"],permitted,save)
        except Exception:result="error"
        if not permitted():result="blocked"
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            if c.execute("UPDATE seo_crawl_jobs SET state=?,finished=? WHERE id=? AND state='running'",(result,int(time.time()),job["id"])).rowcount:
                log(c,job["account_id"],"seo.crawl.finished",f"Job {job['id']}: {result}")
                if result in seo_diagnostics.TERMINAL:
                    c.execute("SAVEPOINT diagnostics")
                    try:
                        seo_diagnostics.capture(c,job["id"])
                    except Exception:
                        c.execute("ROLLBACK TO diagnostics")
                        log(c,job["account_id"],"seo.diagnostics.pending",str(job["id"]))
                    finally:
                        c.execute("RELEASE diagnostics")
        return True

    @app.get("/seo-crawler",include_in_schema=False)
    async def seo_crawler_page(request:Request):
        local_only(request)
        try:await require_user(request)
        except HTTPException as exc:
            if exc.status_code!=401:raise
            return RedirectResponse("/login?next=seo-crawler",303,headers={"Cache-Control":"no-store"})
        return HTMLResponse((STATIC/"seo-crawler.html").read_text(encoding="utf8"),headers={"Cache-Control":"no-store","Content-Security-Policy":CSP})

    @app.get("/api/seo-crawler")
    async def seo_crawler_list(request:Request,user_id:int=Depends(require_user),limit:int=Query(50,ge=1,le=100),before:int=Query(2**63-1,gt=0,le=2**63-1)):
        local_only(request)
        with db() as c:
            c.execute("BEGIN IMMEDIATE");maintenance(c,int(time.time()))
            sites=[]
            for s in c.execute("SELECT id,name,url FROM sites WHERE account_id=? AND demo=0 ORDER BY name,id",(user_id,)):
                scope=eligible(c,s["id"],user_id)
                sites.append({**dict(s),"eligible":bool(scope),"version":scope[1]["version"] if scope else None})
            jobs=[dict(r) for r in c.execute("SELECT j.*,s.name FROM seo_crawl_jobs j JOIN sites s ON s.id=j.site_id WHERE j.account_id=? AND s.account_id=? AND j.id<? ORDER BY j.id DESC LIMIT ?",(user_id,user_id,before,limit+1))]
            more=len(jobs)>limit;jobs=jobs[:limit]
        return {"sites":sites,"jobs":jobs,"next_before":jobs[-1]["id"] if more else None,"enabled":enabled(),"note":NOTE,"daily_limit":DAILY,"batch_limit":BATCH}

    @app.post("/api/seo-crawler/jobs",status_code=201)
    async def seo_crawler_create(item:CrawlRequest,request:Request,user_id:int=Depends(require_user)):
        local_only(request)
        if not item.authorized:raise HTTPException(403,"Authorize one bounded crawl per selected website")
        if not enabled():raise HTTPException(503,"Crawler disabled; enable local operator configuration")
        if len({t.site_id for t in item.targets})!=len(item.targets):raise HTTPException(422,"Duplicate website")
        stamp=int(time.time())
        with db() as c:
            c.execute("BEGIN IMMEDIATE");maintenance(c,stamp)
            if c.execute("SELECT count(*) FROM seo_crawl_jobs WHERE state IN ('queued','running') OR started>?",(stamp-DAY,)).fetchone()[0]+len(item.targets)>DAILY:
                raise HTTPException(429,"Global one-day job budget exhausted; try later")
            ids=[]
            for t in item.targets:
                scope=eligible(c,t.site_id,user_id,t.version)
                if not scope:raise HTTPException(409,"Website missing current technical SEO attestation or exact HTTPS allowlist")
                s,p,h=scope
                if c.execute("SELECT 1 FROM seo_crawl_jobs WHERE host=? AND (state IN ('queued','running') OR started>?)",(h,stamp-DAY)).fetchone():
                    raise HTTPException(409,"A job is already active or this host was scanned within 24 hours")
                ids.append(c.execute("INSERT INTO seo_crawl_jobs(site_id,account_id,host,url,policy_version,state,created,expires) VALUES(?,?,?,?,?,'queued',?,?)",
                                     (s["id"],user_id,h,s["url"],p["version"],stamp,stamp+3600)).lastrowid)
            log(c,user_id,"seo.crawl.queued",f"{len(ids)} bounded one-shot jobs")
        return {"job_ids":ids,"state":"queued"}

    @app.get("/api/seo-crawler/jobs/{job_id}")
    async def seo_crawler_detail(job_id:int,request:Request,user_id:int=Depends(require_user)):
        local_only(request)
        with db() as c:
            j=c.execute("SELECT j.* FROM seo_crawl_jobs j JOIN sites s ON s.id=j.site_id WHERE j.id=? AND j.account_id=? AND s.account_id=?",(job_id,user_id,user_id)).fetchone()
            if not j:raise HTTPException(404,"Job not found")
            rows=[dict(r) for r in c.execute("SELECT * FROM seo_crawl_observations WHERE job_id=? ORDER BY id",(job_id,))]
            for r in rows:r["fields"]=json.loads(r["fields"])
        return {"job":dict(j),"observations":rows}

    @app.post("/api/seo-crawler/jobs/{job_id}/cancel")
    async def seo_crawler_cancel(job_id:int,item:Cancel,request:Request,user_id:int=Depends(require_user)):
        local_only(request)
        if not item.confirm:raise HTTPException(422,"Confirm cancellation")
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            j=c.execute("SELECT j.* FROM seo_crawl_jobs j JOIN sites s ON s.id=j.site_id WHERE j.id=? AND j.account_id=? AND s.account_id=?",(job_id,user_id,user_id)).fetchone()
            if not j:raise HTTPException(404,"Job not found")
            if j["state"]!="queued":raise HTTPException(409,"Only queued jobs can be cancelled; revoke policy to stop subsequent requests in flight")
            c.execute("UPDATE seo_crawl_jobs SET state='cancelled',finished=? WHERE id=?",(int(time.time()),job_id))
        return {"state":"cancelled"}

    async def loop(stop):
        while not stop.is_set():
            try:await run_in_threadpool(app.state.seo_monitor_tick)
            except Exception:pass
            try:await run_in_threadpool(tick)
            except Exception:pass
            try:await asyncio.wait_for(stop.wait(),timeout=15)
            except TimeoutError:pass
    async def startup():
        if enabled():
            app.state.seo_crawler_stop=asyncio.Event()
            app.state.seo_crawler_task=asyncio.create_task(loop(app.state.seo_crawler_stop))
    async def shutdown():
        task=getattr(app.state,"seo_crawler_task",None)
        if task:
            app.state.seo_crawler_stop.set();await task
    app.state.seo_crawler_startup=startup
    app.state.seo_crawler_shutdown=shutdown
    app.state.seo_crawler_tick=tick
    app.state.seo_crawler_eligible=eligible
    app.state.seo_crawler_maintenance=maintenance
