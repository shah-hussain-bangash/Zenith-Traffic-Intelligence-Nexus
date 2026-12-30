"""Durable opt-in scheduled reports. Operator-configured per-site secrets, no secret persistence."""
import asyncio
import os
import re
import json
import time
import threading
from datetime import date, timedelta
from urllib.parse import urlsplit
from contextlib import suppress
import httpx
from fastapi import Depends, HTTPException
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool
from .warehouse import capture_snapshot
from . import seo_intelligence
from .providers import PullInput, request_report
from .advanced import AdvancedInput, validate_window, ga4_snapshot, RealtimeInput, ga4_realtime, seo_snapshot

PROVIDERS={"GA4":"GA4","Search Console":"GSC","Ahrefs":"AHREFS","Similarweb":"SIMILARWEB"}
class ScheduleInput(BaseModel):
    site_id:int=Field(gt=0)
    provider:str
    interval_hours:int=Field(ge=24,le=720)
    authorized:bool

class StoredGooglePull(BaseModel):
    site_id:int=Field(gt=0)
    provider:str
    authorized:bool
    start:date|None=None
    end:date|None=None
    daily:bool=False

def google_pull_period(item,today=None):
    if not item.authorized or item.provider not in {"GA4","Search Console"}:
        raise HTTPException(422,"Select GA4 or Search Console and authorize the read")
    latest=period(item.provider,today)[1]
    if item.start is None and item.end is None:
        return latest,latest
    if item.start is None or item.end is None or item.start>item.end or (item.end-item.start).days>366 or item.end>latest:
        raise HTTPException(422,"Choose both dates, at most 367 calendar days, ending on or before "+str(latest))
    return item.start,item.end

def prefix(site_id,provider):
    return f"ZTIN_SITE_{site_id}_{PROVIDERS[provider]}_"

def configured(site_id,provider):
    p=prefix(site_id,provider)
    if provider in {"GA4","Search Console"}:
        return all(os.getenv(p+k) for k in ("CLIENT_ID","CLIENT_SECRET","REFRESH_TOKEN"))
    return bool(os.getenv(p+"API_KEY"))

def credential_source(c,site_id,provider):
    """Resolve only explicitly allowed, same-account local Google credential sources."""
    if provider not in {"GA4","Search Console"} or configured(site_id,provider):
        return site_id
    target=c.execute("SELECT s.account_id,s.demo,a.disabled FROM sites s JOIN accounts a ON a.id=s.account_id WHERE s.id=?",(site_id,)).fetchone()
    if not target or target["demo"] or target["disabled"]:
        return site_id
    prefix=f"ZTIN_GOOGLE_SHARED_ACCOUNT_{target['account_id']}_"
    source=os.getenv(prefix+"SOURCE_SITE_ID","").strip()
    allowed=os.getenv(prefix+"TARGET_SITE_IDS","").strip()
    if not re.fullmatch(r"[1-9][0-9]{0,9}",source) or not re.fullmatch(r"[1-9][0-9]{0,9}(?:\s*,\s*[1-9][0-9]{0,9})*",allowed):
        return site_id
    if str(site_id) not in {x.strip() for x in allowed.split(",")} or int(source)==site_id:
        return site_id
    row=c.execute("SELECT id FROM sites WHERE id=? AND account_id=? AND demo=0",(int(source),target["account_id"])).fetchone()
    if row and configured(row["id"],provider):
        return row["id"]
    return site_id

def credential(client,site_id,provider):
    p=prefix(site_id,provider)
    if not configured(site_id,provider):raise HTTPException(503,"Operator credentials not configured")
    if provider in {"GA4","Search Console"}:
        try:
            r=client.post("https://oauth2.googleapis.com/token",data={"grant_type":"refresh_token","client_id":os.environ[p+"CLIENT_ID"],"client_secret":os.environ[p+"CLIENT_SECRET"],"refresh_token":os.environ[p+"REFRESH_TOKEN"],
                "scope":"https://www.googleapis.com/auth/analytics.readonly" if provider=="GA4" else "https://www.googleapis.com/auth/webmasters.readonly"})
            if not r.is_success:raise ValueError()
            token=r.json()["access_token"]
            if not isinstance(token,str) or not token:raise ValueError()
            return token
        except Exception:raise HTTPException(502,"Google token refresh failed") from None
    return os.environ[p+"API_KEY"]

def period(provider,today=None):
    today=today or date.today()
    if provider=="Similarweb":
        end=today.replace(day=1)-timedelta(days=1)
        return end.replace(day=1),end
    day=today-timedelta(days=3 if provider=="Search Console" else 1)
    return day,day

def install(app,db,site,log,require_user,now):
    with db() as c:
        seo_intelligence.schema(c)
        c.executescript("""
        CREATE TABLE IF NOT EXISTS sync_jobs(id INTEGER PRIMARY KEY,site_id INTEGER NOT NULL REFERENCES sites(id),provider TEXT NOT NULL,interval_hours INTEGER NOT NULL,enabled INTEGER NOT NULL DEFAULT 1,next_run INTEGER NOT NULL,last_status TEXT NOT NULL DEFAULT 'pending',last_run TEXT,lease_until INTEGER NOT NULL DEFAULT 0,UNIQUE(site_id,provider));
        CREATE TABLE IF NOT EXISTS advanced_ga4_reports(id INTEGER PRIMARY KEY,site_id INTEGER NOT NULL REFERENCES sites(id),start TEXT NOT NULL,end TEXT NOT NULL,payload TEXT NOT NULL,created TEXT NOT NULL,UNIQUE(site_id,start,end));
        CREATE TABLE IF NOT EXISTS portfolio_search_reports(site_id INTEGER NOT NULL REFERENCES sites(id),start TEXT NOT NULL,end TEXT NOT NULL,property TEXT NOT NULL,totals TEXT NOT NULL,created TEXT NOT NULL,PRIMARY KEY(site_id,start,end));
        CREATE INDEX IF NOT EXISTS idx_advanced_latest ON advanced_ga4_reports(site_id,created DESC,id DESC);
        CREATE INDEX IF NOT EXISTS idx_portfolio_search_latest ON portfolio_search_reports(site_id,created DESC);
        """)
    @app.get("/api/portfolio/intelligence")
    async def portfolio_intelligence(start:date,end:date,user_id:int=Depends(require_user)):
        if start>end or (end-start).days>90 or end>=date.today():raise HTTPException(422,"Choose an exact period of up to 91 days ending no later than yesterday")
        result=[];st,en=str(start),str(end)
        with db() as c:
            sites=c.execute("""SELECT s.id,s.name,s.url,COALESCE(p.client,'') client,COALESCE(p.ga4_property,'') ga4_property,COALESCE(p.search_property,'') search_property FROM sites s LEFT JOIN site_profiles p ON p.site_id=s.id WHERE s.account_id=? AND s.demo=0 ORDER BY s.name,s.id""",(user_id,)).fetchall()
            jobs={(r['site_id'],r['provider']):dict(r) for r in c.execute("SELECT j.* FROM sync_jobs j JOIN sites s ON s.id=j.site_id WHERE s.account_id=? AND j.provider IN ('GA4','Search Console')",(user_id,))}
            for s in sites:
                sid=s['id'];item={k:s[k] for k in ('id','name','url','client')};item['ga4']=None;item['search']=None;item['providers']={}
                exact=c.execute("SELECT payload,created FROM advanced_ga4_reports WHERE site_id=? AND start=? AND end=?",(sid,st,en)).fetchone()
                latest=c.execute("SELECT start,end,created FROM advanced_ga4_reports WHERE site_id=? ORDER BY created DESC,id DESC LIMIT 1",(sid,)).fetchone()
                item['latest_ga4']=dict(latest) if latest else None
                if exact:
                    report=json.loads(exact['payload']);totals=report.get('totals')
                    if totals is not None and s['ga4_property'] and report.get('property_id')==s['ga4_property'] and report.get('hostname')==urlsplit(s['url']).hostname:
                        prior=report.get('comparison') or {};previous=prior.get('totals') or {};base=previous.get('sessions');sessions=totals.get('sessions');limited=bool(report.get('totals_limited'))
                        item['ga4']={**{k:totals.get(k) for k in ('sessions','activeUsers','engagementRate','bounceRate','engagedSessions','screenPageViews')},'limited':limited,'created':exact['created'],'session_change':(sessions-base)/base if sessions is not None and base and not limited and not prior.get('limited') else None}
                search=c.execute("SELECT * FROM portfolio_search_reports WHERE site_id=? AND start=? AND end=? AND property=?",(sid,st,en,s['search_property'])).fetchone()
                latest=c.execute("SELECT start,end,created FROM portfolio_search_reports WHERE site_id=? AND property=? ORDER BY created DESC LIMIT 1",(sid,s['search_property'])).fetchone();item['latest_search']=dict(latest) if latest else None
                if search:
                    totals=json.loads(search['totals'])
                    if totals is not None:item['search']={**{k:totals.get(k) for k in ('clicks','impressions','ctr','position')},'created':search['created']}
                for provider,ref in [('GA4',s['ga4_property']),('Search Console',s['search_property'])]:
                    source=credential_source(c,sid,provider);ready=configured(source,provider);job=jobs.get((sid,provider));item['providers'][provider]={'reference_saved':bool(ref),'configured':ready,'mode':('shared' if source!=sid else 'direct') if ready else 'not configured','sync':{k:job[k] for k in ('enabled','last_status','last_run','next_run')} if job else None}
                result.append(item)
        return {'start':st,'end':en,'sites':result,'worker_configured':os.getenv('ZTIN_SYNC_WORKER')=='1'}

    def process_one():
        stamp=int(time.time())
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            row=c.execute("""SELECT j.*,s.account_id,s.url FROM sync_jobs j JOIN sites s ON s.id=j.site_id JOIN accounts a ON a.id=s.account_id WHERE j.enabled=1 AND s.demo=0 AND a.disabled=0 AND j.next_run<=? AND j.lease_until<=? ORDER BY j.next_run,j.id LIMIT 1""",(stamp,stamp)).fetchone()
            if not row:return False
            job=dict(row)
            c.execute("UPDATE sync_jobs SET lease_until=?,last_status='running' WHERE id=?",(stamp+120,job["id"]))
            p=c.execute("SELECT * FROM site_profiles WHERE site_id=?",(job["site_id"],)).fetchone()
            profile=dict(p) if p else {}
        status="failed"
        try:
            with httpx.Client(timeout=20,follow_redirects=False,trust_env=False) as client:
                with db() as c:
                    source=credential_source(c,job["site_id"],job["provider"])
                token=credential(client,source,job["provider"])
                start,end=period(job["provider"])
                item=PullInput(site_id=job["site_id"],provider=job["provider"],start=start,end=end,credential=token,authorized=True)
                rows=request_report(client,item,job["url"],profile)
            with db() as c:
                active=c.execute("SELECT j.enabled,a.disabled FROM sync_jobs j JOIN sites s ON s.id=j.site_id JOIN accounts a ON a.id=s.account_id WHERE j.id=?",(job["id"],)).fetchone()
                if not active or not active["enabled"] or active["disabled"]:return True
                added=0
                for m,k,v,start,end,e in rows:
                    added+=c.execute("INSERT OR IGNORE INTO metrics(site_id,source,metric,kind,value,start,end,evidence,created) VALUES(?,?,?,?,?,?,?,?,?)",(job["site_id"],job["provider"],m,k,v,start,end,e[:300],now())).rowcount
                c.execute("INSERT INTO provider_pulls(site_id,provider,imported,created) VALUES(?,?,?,?)",(job["site_id"],job["provider"],added,now()))
                log(c,job["account_id"],"sync.completed",f"{job['provider']}: {added} observations")
            status=f"success: {added} imported"
        except HTTPException as e:status=f"provider or configuration error ({e.status_code})"
        except Exception:status="sync failed; check local configuration"
        finally:
            with db() as c:c.execute("UPDATE sync_jobs SET last_status=?,last_run=?,lease_until=0,next_run=? WHERE id=?",(status,now(),int(time.time())+job["interval_hours"]*3600,job["id"]))
        return True

    manual_google_inflight=set()
    inflight_lock=threading.Lock()
    def acquire(key):
        with inflight_lock:
            if key in manual_google_inflight:return False
            manual_google_inflight.add(key)
            return True
    def release(key):
        with inflight_lock:manual_google_inflight.discard(key)


    @app.post("/api/sync/google-pull")
    async def stored_google_pull(item:StoredGooglePull,user_id:int=Depends(require_user)):
        start,end=google_pull_period(item)
        with db() as c:
            s=site(c,item.site_id,user_id)
            if s["demo"]:raise HTTPException(409,"Demo sites cannot connect to providers")
            url=s["url"]
            p=c.execute("SELECT * FROM site_profiles WHERE site_id=?",(item.site_id,)).fetchone()
            profile=dict(p) if p else {}
            source=credential_source(c,item.site_id,item.provider)
        if not configured(source,item.provider):
            raise HTTPException(503,"Operator must configure per-website Google credentials first")
        key=(item.site_id,item.provider)
        if not acquire(key):
            raise HTTPException(409,"A Google report is already running for this website and provider")
        try:
            def pull():
                with httpx.Client(timeout=20,follow_redirects=False,trust_env=False) as client:
                    token=credential(client,source,item.provider)
                    report=PullInput(site_id=item.site_id,provider=item.provider,start=start,end=end,credential=token,authorized=True,daily=item.daily)
                    return request_report(client,report,url,profile)
            rows=await run_in_threadpool(pull)
            with db() as c:
                current=site(c,item.site_id,user_id)
                p=c.execute("SELECT * FROM site_profiles WHERE site_id=?",(item.site_id,)).fetchone()
                active=c.execute("SELECT disabled FROM accounts WHERE id=?",(user_id,)).fetchone()
                if current["demo"] or current["url"]!=url or (dict(p) if p else {})!=profile or not active or active["disabled"]:
                    raise HTTPException(409,"Website or account configuration changed; retry after checking settings")
                added=0
                for m,k,v,st,en,e in rows:
                    added+=c.execute("INSERT OR IGNORE INTO metrics(site_id,source,metric,kind,value,start,end,evidence,created) VALUES(?,?,?,?,?,?,?,?,?)",(item.site_id,item.provider,m,k,v,st,en,e[:300],now())).rowcount
                c.execute("INSERT INTO provider_pulls(site_id,provider,imported,created) VALUES(?,?,?,?)",(item.site_id,item.provider,added,now()))
                log(c,user_id,"sync.manual",f"{item.provider}: {added} observations")
            return {"provider":item.provider,"start":str(start),"end":str(end),"imported":added,"duplicates":len(rows)-added,"returned":len(rows)}
        finally:
            release(key)

    @app.get("/api/sync/advanced/{site_id}")
    async def advanced_latest(site_id:int,user_id:int=Depends(require_user)):
        with db() as c:
            selected=site(c,site_id,user_id)
            if selected["demo"]:return {"report":None}
            row=c.execute("SELECT payload,created FROM advanced_ga4_reports WHERE site_id=? ORDER BY created DESC,id DESC LIMIT 1",(site_id,)).fetchone()
            return {"report":json.loads(row["payload"]) if row else None,"created":row["created"] if row else None}

    @app.post("/api/sync/advanced")
    async def advanced_pull(item:AdvancedInput,user_id:int=Depends(require_user)):
        validate_window(item)
        with db() as c:
            selected=site(c,item.site_id,user_id)
            if selected["demo"]:raise HTTPException(409,"Demo websites cannot request Google data")
            url=selected["url"]
            p=c.execute("SELECT * FROM site_profiles WHERE site_id=?",(item.site_id,)).fetchone()
            profile=dict(p) if p else {}
            source=credential_source(c,item.site_id,"GA4")
        if not configured(source,"GA4"):raise HTTPException(503,"Configure Google credentials for this website first")
        key=(item.site_id,"GA4")
        if not acquire(key):raise HTTPException(409,"A GA4 report is already running")
        try:
            def pull():
                with httpx.Client(timeout=25,follow_redirects=False,trust_env=False) as client:
                    return ga4_snapshot(client,credential(client,source,"GA4"),url,profile,item.start,item.end)
            report=await run_in_threadpool(pull)
            with db() as c:
                selected=site(c,item.site_id,user_id)
                p=c.execute("SELECT * FROM site_profiles WHERE site_id=?",(item.site_id,)).fetchone()
                active=c.execute("SELECT disabled FROM accounts WHERE id=?",(user_id,)).fetchone()
                if selected["demo"] or selected["url"]!=url or (dict(p) if p else {})!=profile or not active or active["disabled"]:
                    raise HTTPException(409,"Website configuration changed; retry after checking settings")
                created=now()
                c.execute("INSERT INTO advanced_ga4_reports(site_id,start,end,payload,created) VALUES(?,?,?,?,?) ON CONFLICT(site_id,start,end) DO UPDATE SET payload=excluded.payload,created=excluded.created",(item.site_id,str(item.start),str(item.end),json.dumps(report),created))
                capture_snapshot(c,item.site_id,"GA4",url,profile.get("ga4_property",""),str(item.start),str(item.end),report,created,created)
                log(c,user_id,"analytics.advanced","GA4 performance snapshot retrieved")
            return {"report":report,"created":created}
        finally:
            release(key)

    @app.post("/api/sync/seo")
    async def seo_pull(item:AdvancedInput,user_id:int=Depends(require_user)):
        validate_window(item)
        if item.end>period("Search Console")[1]:raise HTTPException(422,"Choose an end date at least three days ago for final search data")
        with db() as c:
            selected=site(c,item.site_id,user_id)
            if selected["demo"]:raise HTTPException(409,"Demo websites cannot request Google data")
            p=c.execute("SELECT * FROM site_profiles WHERE site_id=?",(item.site_id,)).fetchone()
            profile=dict(p) if p else {}
            source=credential_source(c,item.site_id,"Search Console")
        if not configured(source,"Search Console"):raise HTTPException(503,"Configure Search Console credentials for this website first")
        key=(item.site_id,"Search Console")
        if not acquire(key):raise HTTPException(409,"A Search Console report is already running")
        try:
            def pull():
                with httpx.Client(timeout=20,follow_redirects=False,trust_env=False) as client:
                    return seo_snapshot(client,credential(client,source,"Search Console"),selected["url"],profile,item.start,item.end)
            report=await run_in_threadpool(pull)
            with db() as c:
                current=site(c,item.site_id,user_id)
                p=c.execute("SELECT * FROM site_profiles WHERE site_id=?",(item.site_id,)).fetchone()
                active=c.execute("SELECT disabled FROM accounts WHERE id=?",(user_id,)).fetchone()
                if current["demo"] or current["url"]!=selected["url"] or (dict(p) if p else {})!=profile or not active or active["disabled"]:raise HTTPException(409,"Website configuration changed; retry after checking settings")
                created=now()
                c.execute("INSERT INTO portfolio_search_reports(site_id,start,end,property,totals,created) VALUES(?,?,?,?,?,?) ON CONFLICT(site_id,start,end) DO UPDATE SET property=excluded.property,totals=excluded.totals,created=excluded.created",(item.site_id,str(item.start),str(item.end),profile.get('search_property',''),json.dumps(report.get('totals')),created))
                capture_snapshot(c,item.site_id,"Search Console",selected["url"],profile.get("search_property",""),str(item.start),str(item.end),report,created,created)
                seo_intelligence.capture(c,item.site_id,selected["url"],profile.get("search_property",""),str(item.start),str(item.end),report,created)
                log(c,user_id,"analytics.seo","Search Console SEO report retrieved")
            return {"report":report,"retrieved":created}
        finally:release(key)

    realtime_last={}

    @app.post("/api/sync/realtime")
    async def realtime_pull(item:RealtimeInput,user_id:int=Depends(require_user)):
        if not item.authorized:raise HTTPException(422,"Authorize property-wide realtime reporting")
        with db() as c:
            selected=site(c,item.site_id,user_id)
            if selected["demo"]:raise HTTPException(409,"Demo websites cannot request Google data")
            p=c.execute("SELECT * FROM site_profiles WHERE site_id=?",(item.site_id,)).fetchone()
            profile=dict(p) if p else {}
            source=credential_source(c,item.site_id,"GA4")
        if not configured(source,"GA4"):raise HTTPException(503,"Configure Google credentials for this website first")
        key=(item.site_id,"GA4")
        stamp=time.monotonic()
        for old,when in list(realtime_last.items()):
            if stamp-when>=60:realtime_last.pop(old,None)
        if item.site_id in realtime_last:raise HTTPException(429,"Wait one minute between realtime report requests")
        if not acquire(key):raise HTTPException(409,"A GA4 report is already running")
        realtime_last[item.site_id]=stamp
        try:
            def pull():
                with httpx.Client(timeout=20,follow_redirects=False,trust_env=False) as client:
                    return ga4_realtime(client,credential(client,source,"GA4"),profile)
            started=now()
            report=await run_in_threadpool(pull)
            with db() as c:
                current=site(c,item.site_id,user_id)
                p=c.execute("SELECT * FROM site_profiles WHERE site_id=?",(item.site_id,)).fetchone()
                active=c.execute("SELECT disabled FROM accounts WHERE id=?",(user_id,)).fetchone()
                if current["demo"] or current["url"]!=selected["url"] or (dict(p) if p else {})!=profile or not active or active["disabled"]:
                    raise HTTPException(409,"Website configuration changed; retry after checking settings")
                log(c,user_id,"analytics.realtime","Property-wide GA4 realtime report retrieved")
            return {"report":report,"started":started,"retrieved":now()}
        finally:release(key)

    @app.get("/api/sync/google-status/{site_id}")
    async def google_status(site_id:int,user_id:int=Depends(require_user)):
        with db() as c:
            selected=site(c,site_id,user_id)
            result=[]
            for provider in ("GA4","Search Console"):
                source=credential_source(c,site_id,provider)
                ready=not selected["demo"] and configured(source,provider)
                result.append({"provider":provider,"configured":ready,"mode":("shared" if source!=site_id else "direct") if ready else "not configured"})
            return result

    @app.get("/api/sync")
    async def schedules(user_id:int=Depends(require_user)):
        with db() as c:
            return [{**dict(r),"configured":configured(credential_source(c,r["site_id"],r["provider"]),r["provider"])} for r in c.execute("SELECT j.* FROM sync_jobs j JOIN sites s ON s.id=j.site_id WHERE s.account_id=? ORDER BY j.id",(user_id,))]

    @app.post("/api/sync")
    async def schedule(item:ScheduleInput,user_id:int=Depends(require_user)):
        if not item.authorized or item.provider not in PROVIDERS or (item.provider=="Similarweb" and item.interval_hours<672):
            raise HTTPException(422,"Authorize provider use; Similarweb requires a 28-day or longer interval")
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            if site(c,item.site_id,user_id)["demo"]:raise HTTPException(409,"Demo site cannot sync")
            if c.execute("SELECT 1 FROM portfolio_sync_jobs WHERE site_id=? AND provider=? AND state='scheduled' AND expires>?",(item.site_id,item.provider,int(time.time()))).fetchone():
                raise HTTPException(409,"Stop the portfolio report plan before enabling a legacy schedule")
            if not configured(credential_source(c,item.site_id,item.provider),item.provider):raise HTTPException(503,"Operator must configure direct or explicitly shared provider secrets first")
            c.execute("INSERT INTO sync_jobs(site_id,provider,interval_hours,next_run) VALUES(?,?,?,?) ON CONFLICT(site_id,provider) DO UPDATE SET interval_hours=excluded.interval_hours,enabled=1,next_run=excluded.next_run",(item.site_id,item.provider,item.interval_hours,int(time.time())))
            log(c,user_id,"sync.scheduled",item.provider)
        return {"enabled":True,"worker_running":os.getenv("ZTIN_SYNC_WORKER")=="1"}

    @app.post("/api/sync/{job_id}/disable")
    async def stop_sync(job_id:int,user_id:int=Depends(require_user)):
        with db() as c:
            if not c.execute("UPDATE sync_jobs SET enabled=0 WHERE id=? AND site_id IN (SELECT id FROM sites WHERE account_id=?)",(job_id,user_id)).rowcount:raise HTTPException(404,"Schedule not found")
            log(c,user_id,"sync.disabled",str(job_id))
        return {"disabled":True}

    from . import portfolio_sync, lead_intelligence
    lead_intelligence.install(app,db,site,log,require_user,now,configured,credential_source,lambda *args:credential(*args),acquire,release)
    rich_tick=portfolio_sync.install(app,db,log,require_user,now,configured,credential_source,lambda *args:credential(*args),acquire,release)

    async def loop():
        while True:
            try:
                if portfolio_sync.enabled():
                    await run_in_threadpool(rich_tick)
                if os.getenv("ZTIN_SYNC_WORKER")=="1":
                    for _ in range(8):
                        if not await run_in_threadpool(process_one):break
            except Exception:pass
            await asyncio.sleep(60)
    async def startup():
        if os.getenv("ZTIN_SYNC_WORKER")=="1" or portfolio_sync.enabled():app.state.sync_task=asyncio.create_task(loop())
    async def shutdown():
        task=getattr(app.state,"sync_task",None)
        if task:
            task.cancel()
            with suppress(asyncio.CancelledError):await task
    app.state.sync_startup=startup
    app.state.sync_shutdown=shutdown
    app.state.sync_tick=process_one

