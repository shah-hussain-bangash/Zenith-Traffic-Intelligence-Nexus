"""One approved organic Facebook Page post per campaign, tracked separately from sessions."""
import asyncio
import hashlib
import json
import logging
import os
import re
import time
from contextlib import suppress
from datetime import datetime, timezone, timedelta
from urllib.parse import urlencode
import httpx
from fastapi import Depends, HTTPException
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

DUBAI=timezone(timedelta(hours=4))
class SocialDraft(BaseModel):
    message:str=Field(min_length=10,max_length=1500)
    publish_at:str=Field(min_length=16,max_length=16)
class SocialApproval(BaseModel):
    expected_hash:str=Field(pattern=r"^[a-f0-9]{64}$")
    authorized:bool

def worker_enabled():return os.getenv("ZTIN_SOCIAL_WORKER")=="1"
def config(site_id):
    prefix=f"ZTIN_SITE_{site_id}_FB_"
    page=os.getenv(prefix+"PAGE_ID","")
    token=os.getenv(prefix+"PAGE_TOKEN","")
    version=os.getenv("ZTIN_FB_GRAPH_VERSION","")
    if re.fullmatch(r"[1-9][0-9]{4,23}",page) and token and re.fullmatch(r"v[0-9]{2}\.0",version):
        return page,token,version
    return None

def post_page(page,token,version,message,link):
    """No automatic retries; ambiguous outcomes require operator reconciliation."""
    try:
        with httpx.Client(timeout=15,follow_redirects=False,trust_env=False) as client:
            r=client.post(f"https://graph.facebook.com/{version}/{page}/feed",
                          headers={"Authorization":"Bearer "+token},
                          data={"message":message,"link":link})
            if not r.is_success:
                return ("rejected" if 400<=r.status_code<500 and r.status_code!=429 else "unknown"),None
            post_id=r.json().get("id")
            if isinstance(post_id,str) and re.fullmatch(r"[0-9]+(?:_[0-9]+)?",post_id):
                return "published",post_id
    except (httpx.HTTPError,ValueError,TypeError,AttributeError):
        pass
    return "unknown",None

def hash_payload(payload):
    return hashlib.sha256(json.dumps(payload,sort_keys=True,separators=(",",":")).encode()).hexdigest()

def install(app,db,log,require_user,now):
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS social_posts(campaign_id INTEGER PRIMARY KEY REFERENCES campaigns(id),site_id INTEGER NOT NULL REFERENCES sites(id),page_id TEXT NOT NULL,version TEXT NOT NULL,message TEXT NOT NULL,link TEXT NOT NULL,publish_at INTEGER NOT NULL,payload_hash TEXT NOT NULL,state TEXT NOT NULL DEFAULT 'draft',approved_at TEXT,approved_by INTEGER REFERENCES accounts(id),claimed_at INTEGER,post_id TEXT,finished_at TEXT);
        CREATE INDEX IF NOT EXISTS idx_social_due ON social_posts(state,publish_at);
        CREATE INDEX IF NOT EXISTS idx_social_page_claim ON social_posts(page_id,claimed_at);
        """)
    def campaign(c,campaign_id,user_id):
        p=c.execute("SELECT p.*,s.url,s.demo,s.account_id,a.disabled FROM campaigns p JOIN sites s ON s.id=p.site_id JOIN accounts a ON a.id=s.account_id WHERE p.id=? AND s.account_id=?",(campaign_id,user_id)).fetchone()
        if not p or p["disabled"]:raise HTTPException(404,"Campaign not found")
        if p["demo"] or p["channel"]!="Organic social":raise HTTPException(409,"Create a registered Organic social campaign")
        return p
    def payload_for(row):
        return {k:row[k] for k in ("site_id","page_id","version","message","link","publish_at")}
    def live_campaign(p):
        return p["status"] not in ("paused","completed","cancelled")
    @app.get("/api/social/posts")
    async def social_posts(user_id:int=Depends(require_user)):
        with db() as c:
            rows=c.execute("""SELECT p.id,p.site_id,q.page_id,q.message,q.link,q.publish_at,q.payload_hash,q.state,q.post_id,q.finished_at,q.approved_at FROM campaigns p JOIN sites s ON s.id=p.site_id LEFT JOIN social_posts q ON q.campaign_id=p.id WHERE s.account_id=? AND s.demo=0 AND p.channel='Organic social'""",(user_id,)).fetchall()
            return {"worker_enabled":worker_enabled(),"posts":[{**dict(r),"configured":bool(config(r["site_id"])),"configured_page":config(r["site_id"])[0] if config(r["site_id"]) else None} for r in rows]}

    @app.post("/api/social/{campaign_id}/draft")
    async def social_draft(campaign_id:int,item:SocialDraft,user_id:int=Depends(require_user)):
        try:
            dt=datetime.strptime(item.publish_at,"%Y-%m-%dT%H:%M").replace(tzinfo=DUBAI)
        except ValueError:raise HTTPException(422,"Choose a Dubai local date and time") from None
        if dt.timestamp()<time.time() or dt.timestamp()>time.time()+31*86400:raise HTTPException(422,"Choose a future time within 31 days")
        message=item.message.strip()
        if len(message)<10:raise HTTPException(422,"Write a meaningful post")
        if re.search(r"https?://|www\.",message,re.I):raise HTTPException(422,"Use the generated campaign link instead of additional URLs")
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            p=campaign(c,campaign_id,user_id)
            cfg=config(p["site_id"])
            if not cfg:raise HTTPException(409,"Configure the site's Facebook Page ID, Page token and Graph API version locally")
            if not live_campaign(p) or not p["start"]<=dt.date().isoformat()<=p["end"]:raise HTTPException(409,"Choose a time in an active campaign window")
            old=c.execute("SELECT state FROM social_posts WHERE campaign_id=?",(campaign_id,)).fetchone()
            if old and old["state"]!="draft":raise HTTPException(409,"An already reviewed post cannot be edited or repeated")
            page,_,version=cfg
            link=p["url"]+"/?"+urlencode({"utm_source":"facebook","utm_medium":"social","utm_campaign":f"ztin_{campaign_id}"})
            payload={"site_id":p["site_id"],"page_id":page,"version":version,"message":message,"link":link,"publish_at":int(dt.timestamp())}
            digest=hash_payload(payload)
            c.execute("""INSERT INTO social_posts(campaign_id,site_id,page_id,version,message,link,publish_at,payload_hash) VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(campaign_id) DO UPDATE SET page_id=excluded.page_id,version=excluded.version,message=excluded.message,link=excluded.link,publish_at=excluded.publish_at,payload_hash=excluded.payload_hash WHERE social_posts.state='draft'""",(campaign_id,p["site_id"],page,version,message,link,payload["publish_at"],digest))
            log(c,user_id,"social.drafted",str(campaign_id))
        return {**payload,"payload_hash":digest,"state":"draft"}

    @app.post("/api/social/{campaign_id}/approve")
    async def social_approve(campaign_id:int,item:SocialApproval,user_id:int=Depends(require_user)):
        if not item.authorized:raise HTTPException(422,"Approve the exact post, destination and schedule")
        if not worker_enabled():raise HTTPException(503,"Enable the social worker first")
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            p=campaign(c,campaign_id,user_id)
            row=c.execute("SELECT * FROM social_posts WHERE campaign_id=?",(campaign_id,)).fetchone()
            cfg=config(p["site_id"])
            if (not row or row["state"]!="draft" or row["payload_hash"]!=item.expected_hash or hash_payload(payload_for(row))!=item.expected_hash or not cfg or cfg[0]!=row["page_id"] or cfg[2]!=row["version"] or not live_campaign(p) or row["publish_at"]<time.time()):
                raise HTTPException(409,"Draft, schedule or destination changed; review again")
            # Keep owned-page posting modest: one approved post per page per rolling 24 hours.
            if c.execute("SELECT 1 FROM social_posts WHERE page_id=? AND state IN ('scheduled','publishing','published','unknown') AND ABS(publish_at-?)<86400",(row["page_id"],row["publish_at"])).fetchone():
                raise HTTPException(409,"Another post is scheduled for this Page within 24 hours")
            c.execute("UPDATE social_posts SET state='scheduled',approved_at=?,approved_by=? WHERE campaign_id=?",(now(),user_id,campaign_id))
            log(c,user_id,"social.approved",str(campaign_id))
        return {"state":"scheduled"}

    @app.post("/api/social/{campaign_id}/cancel")
    async def social_cancel(campaign_id:int,user_id:int=Depends(require_user)):
        with db() as c:
            campaign(c,campaign_id,user_id)
            if not c.execute("UPDATE social_posts SET state='cancelled',finished_at=? WHERE campaign_id=? AND state IN ('draft','scheduled')",(now(),campaign_id)).rowcount:raise HTTPException(409,"Post cannot be cancelled after dispatch")
            log(c,user_id,"social.cancelled",str(campaign_id))
        return {"state":"cancelled"}

    def tick():
        if not worker_enabled():return False
        stamp=int(time.time())
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            c.execute("UPDATE social_posts SET state='unknown',finished_at=? WHERE state='publishing' AND claimed_at<=?",(now(),stamp-120))
            # Only dispatch within 60 minutes of the approved time, never catch up late posts.
            c.execute("UPDATE social_posts SET state='expired',finished_at=? WHERE state='scheduled' AND publish_at<?",(now(),stamp-3600))
            row=c.execute("""SELECT q.*,p.status plan_status,p.start,p.end,s.url,s.demo,a.disabled FROM social_posts q JOIN campaigns p ON p.id=q.campaign_id JOIN sites s ON s.id=q.site_id JOIN accounts a ON a.id=s.account_id WHERE q.state='scheduled' AND q.publish_at<=? ORDER BY q.publish_at,q.campaign_id LIMIT 1""",(stamp,)).fetchone()
            if not row:return False
            cfg=config(row["site_id"])
            today=datetime.now(DUBAI).date().isoformat()
            conflict=c.execute("SELECT 1 FROM social_posts WHERE page_id=? AND campaign_id!=? AND claimed_at>? AND state IN ('publishing','published','unknown')",(row["page_id"],row["campaign_id"],stamp-86400)).fetchone()
            if (not cfg or cfg[0]!=row["page_id"] or cfg[2]!=row["version"] or row["disabled"] or row["demo"] or row["plan_status"] in ("paused","completed","cancelled") or not row["start"]<=today<=row["end"] or not row["link"].startswith(row["url"]+"/?") or row["payload_hash"]!=hash_payload(payload_for(row)) or conflict):
                c.execute("UPDATE social_posts SET state='blocked',finished_at=? WHERE campaign_id=?",(now(),row["campaign_id"]))
                return True
            post=dict(row)
            c.execute("UPDATE social_posts SET state='publishing',claimed_at=? WHERE campaign_id=?",(stamp,row["campaign_id"]))
        state,post_id=post_page(cfg[0],cfg[1],cfg[2],post["message"],post["link"])
        with db() as c:
            c.execute("UPDATE social_posts SET state=?,post_id=?,finished_at=? WHERE campaign_id=? AND state='publishing'",(state,post_id,now(),post["campaign_id"]))
        return True

    async def loop():
        while True:
            try:await run_in_threadpool(tick)
            except Exception:logging.getLogger(__name__).exception("Social publisher worker tick failed")
            await asyncio.sleep(30)
    async def startup():
        if worker_enabled():app.state.social_task=asyncio.create_task(loop())
    async def shutdown():
        task=getattr(app.state,"social_task",None)
        if task:
            task.cancel()
            with suppress(asyncio.CancelledError):await task
    app.state.social_startup=startup
    app.state.social_shutdown=shutdown
    app.state.social_tick=tick
