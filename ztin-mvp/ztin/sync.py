"""Durable opt-in scheduled reports. Operator-configured per-site secrets, no secret persistence."""
import asyncio
import os
import time
from datetime import date, timedelta
from contextlib import suppress
import httpx
from fastapi import Depends, HTTPException
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool
from .providers import PullInput, request_report

PROVIDERS={"GA4":"GA4","Search Console":"GSC","Ahrefs":"AHREFS","Similarweb":"SIMILARWEB"}
class ScheduleInput(BaseModel):
    site_id:int=Field(gt=0)
    provider:str
    interval_hours:int=Field(ge=24,le=720)
    authorized:bool

def prefix(site_id,provider):
    return f"ZTIN_SITE_{site_id}_{PROVIDERS[provider]}_"

def configured(site_id,provider):
    p=prefix(site_id,provider)
    if provider in {"GA4","Search Console"}:
        return all(os.getenv(p+k) for k in ("CLIENT_ID","CLIENT_SECRET","REFRESH_TOKEN"))
    return bool(os.getenv(p+"API_KEY"))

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
        c.executescript("""
        CREATE TABLE IF NOT EXISTS sync_jobs(id INTEGER PRIMARY KEY,site_id INTEGER NOT NULL REFERENCES sites(id),provider TEXT NOT NULL,interval_hours INTEGER NOT NULL,enabled INTEGER NOT NULL DEFAULT 1,next_run INTEGER NOT NULL,last_status TEXT NOT NULL DEFAULT 'pending',last_run TEXT,lease_until INTEGER NOT NULL DEFAULT 0,UNIQUE(site_id,provider));
        """)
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
                token=credential(client,job["site_id"],job["provider"])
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

    @app.get("/api/sync")
    async def schedules(user_id:int=Depends(require_user)):
        with db() as c:
            return [{**dict(r),"configured":configured(r["site_id"],r["provider"])} for r in c.execute("SELECT j.* FROM sync_jobs j JOIN sites s ON s.id=j.site_id WHERE s.account_id=? ORDER BY j.id",(user_id,))]

    @app.post("/api/sync")
    async def schedule(item:ScheduleInput,user_id:int=Depends(require_user)):
        if not item.authorized or item.provider not in PROVIDERS or (item.provider=="Similarweb" and item.interval_hours<672):
            raise HTTPException(422,"Authorize provider use; Similarweb requires a 28-day or longer interval")
        with db() as c:
            if site(c,item.site_id,user_id)["demo"]:raise HTTPException(409,"Demo site cannot sync")
            if not configured(item.site_id,item.provider):raise HTTPException(503,"Operator must configure per-website provider secrets first")
            c.execute("INSERT INTO sync_jobs(site_id,provider,interval_hours,next_run) VALUES(?,?,?,?) ON CONFLICT(site_id,provider) DO UPDATE SET interval_hours=excluded.interval_hours,enabled=1,next_run=excluded.next_run",(item.site_id,item.provider,item.interval_hours,int(time.time())))
            log(c,user_id,"sync.scheduled",item.provider)
        return {"enabled":True,"worker_running":os.getenv("ZTIN_SYNC_WORKER")=="1"}

    @app.post("/api/sync/{job_id}/disable")
    async def stop_sync(job_id:int,user_id:int=Depends(require_user)):
        with db() as c:
            if not c.execute("UPDATE sync_jobs SET enabled=0 WHERE id=? AND site_id IN (SELECT id FROM sites WHERE account_id=?)",(job_id,user_id)).rowcount:raise HTTPException(404,"Schedule not found")
            log(c,user_id,"sync.disabled",str(job_id))
        return {"disabled":True}

    async def loop():
        while True:
            try:
                for _ in range(8):
                    if not await run_in_threadpool(process_one):break
            except Exception:pass
            await asyncio.sleep(60)
    async def startup():
        if os.getenv("ZTIN_SYNC_WORKER")=="1":app.state.sync_task=asyncio.create_task(loop())
    async def shutdown():
        task=getattr(app.state,"sync_task",None)
        if task:
            task.cancel()
            with suppress(asyncio.CancelledError):await task
    app.state.sync_startup=startup
    app.state.sync_shutdown=shutdown
    app.state.sync_tick=process_one
