"""Bounded opt-in scheduled Google report reads for registered production sites."""
import json
import math
import os
import time
from datetime import date, datetime, timezone, timedelta
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

import httpx
from fastapi import Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt

from . import browser_sessions, website_monitor
from .warehouse import capture_snapshot, METRICS
from . import seo_intelligence
from .advanced import ga4_snapshot, seo_snapshot

DAY = 86400
DAILY_LIMIT = 96
SPACING = 60
LEASE = 300
BATCH_LIMIT = 20
MAX_TRIES = 3
WINDOW = 30 * DAY
PROVIDERS = ("GA4", "Search Console")
STATIC = Path(__file__).parent / "static"


class Plan(BaseModel):
    model_config = ConfigDict(extra="forbid")
    site_ids: list[StrictInt] = Field(min_length=1, max_length=BATCH_LIMIT)
    provider: Literal["GA4", "Search Console"]
    interval_hours: Literal[24, 72, 168]
    days: Literal[7, 30]
    cycles: int = Field(strict=True, ge=1, le=12)
    authorized: StrictBool


def enabled():
    return os.getenv("ZTIN_PORTFOLIO_SYNC") == "1"


def report_window(stamp, days):
    end = datetime.fromtimestamp(stamp, timezone.utc).date() - timedelta(days=3)
    return str(end-timedelta(days=days-1)), str(end)


def valid_reference(url, provider, ref):
    try:
        host = urlsplit(url).hostname
    except ValueError:
        return False
    if not host or not ref:
        return False
    if provider == "GA4":
        return ref.isascii() and ref.isdigit() and ref != os.getenv("ZTIN_QA_GA4_PROPERTY_ID", "")
    return (ref.startswith("sc-domain:") and ref[10:].lower() == host.lower()) or ref.rstrip("/") == url.rstrip("/")



def verification(c, t, provider, st, en):
    """Reconcile local current-scope source totals with the newest exact archive.
    This does not contact Google or establish that credentials still work.
    """
    scoped = (t["id"], provider, t["reference"], t["url"])
    attempt = c.execute("""SELECT a.result,a.started,a.finished,a.period_start,a.period_end
        FROM portfolio_sync_attempts a JOIN portfolio_sync_jobs j ON j.id=a.job_id
        WHERE j.site_id=? AND j.provider=? AND j.reference=? AND j.url=? AND j.source_site=?
        ORDER BY a.id DESC LIMIT 1""", (*scoped, t["source"])).fetchone()
    result = {"state":"missing_source", "attempt":dict(attempt) if attempt else None,
              "archive_id":None, "source_retrieved":None, "metrics":[], "limited":False}
    if not t["valid"]:
        result["state"]="invalid_reference"
        return result
    if provider == "GA4":
        source=c.execute("SELECT payload,created FROM advanced_ga4_reports WHERE site_id=? AND start=? AND end=?",
                         (t["id"],st,en)).fetchone()
    else:
        source=c.execute("SELECT totals,created FROM portfolio_search_reports WHERE site_id=? AND property=? AND start=? AND end=?",
                         (t["id"],t["reference"],st,en)).fetchone()
    if not source:
        return result
    try:
        if provider=="GA4":
            report=json.loads(source["payload"])
            if (report.get("property_id"),report.get("hostname"),report.get("start"),report.get("end")) != (
                t["reference"],urlsplit(t["url"]).hostname,st,en):
                return result
            raw=report["totals"]
            result["limited"]=bool(report.get("totals_limited"))
        else:
            raw=json.loads(source["totals"])
        def normalize(values):
            if not isinstance(values,dict):
                raise ValueError()
            out={}
            for key in METRICS[provider]:
                if key not in values:continue
                v=values[key]
                if isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) or not 0<=v<=1e12:
                    raise ValueError()
                if key in ("engagementRate","bounceRate","ctr") and v>1:raise ValueError()
                out[key]=float(v)
            if not out or ("clicks" in out and "impressions" in out and out["clicks"]>out["impressions"]):
                raise ValueError()
            return out
        observed=normalize(raw)
        result["source_retrieved"]=source["created"]
        archived=c.execute("""SELECT id,totals,limited,retrieved FROM warehouse_reports
            WHERE site_id=? AND provider=? AND reference=? AND site_url=? AND start=? AND end=?
            ORDER BY retrieved DESC,id DESC LIMIT 1""",(*scoped,st,en)).fetchone()
        result["state"]="missing_archive"
        if not archived:
            result["metrics"]=[{"name":k,"source":v,"archive":None} for k,v in observed.items()]
            return result
        stored=normalize(json.loads(archived["totals"]))
        result["archive_id"]=archived["id"]
        result["metrics"]=[{"name":k,"source":observed.get(k),"archive":stored.get(k)}
                           for k in METRICS[provider] if k in observed or k in stored]
        if observed!=stored or result["limited"]!=bool(archived["limited"]):
            result["state"]="mismatch"
        elif source["created"]!=archived["retrieved"]:
            result["state"]="different_revision"
        else:
            result["state"]="matched_limited" if result["limited"] else "matched"
        return result
    except (ValueError,TypeError,KeyError,AttributeError,OverflowError):
        result["state"]="invalid_evidence"
        return result

def install(app, db, log, require_user, now, configured, credential_source, credential, acquire, release):
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS portfolio_sync_jobs(
            id INTEGER PRIMARY KEY,site_id INTEGER NOT NULL REFERENCES sites(id),provider TEXT NOT NULL,
            url TEXT NOT NULL,reference TEXT NOT NULL,source_site INTEGER NOT NULL REFERENCES sites(id),
            interval_hours INTEGER NOT NULL,days INTEGER NOT NULL,max_cycles INTEGER NOT NULL,
            cycles_done INTEGER NOT NULL DEFAULT 0,tries INTEGER NOT NULL DEFAULT 0,
            created INTEGER NOT NULL,expires INTEGER NOT NULL,next_run INTEGER NOT NULL,
            period_start TEXT,period_end TEXT,state TEXT NOT NULL,last_status TEXT NOT NULL DEFAULT 'pending');
        CREATE UNIQUE INDEX IF NOT EXISTS portfolio_sync_active ON portfolio_sync_jobs(site_id,provider) WHERE state='scheduled';
        CREATE INDEX IF NOT EXISTS portfolio_sync_due ON portfolio_sync_jobs(state,next_run);
        CREATE INDEX IF NOT EXISTS portfolio_sync_site ON portfolio_sync_jobs(site_id,provider,id);
        CREATE TABLE IF NOT EXISTS portfolio_sync_attempts(
            id INTEGER PRIMARY KEY,job_id INTEGER NOT NULL REFERENCES portfolio_sync_jobs(id),
            provider TEXT NOT NULL,started INTEGER NOT NULL,finished INTEGER,
            period_start TEXT NOT NULL,period_end TEXT NOT NULL,result TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS portfolio_sync_attempt_started ON portfolio_sync_attempts(started);
        CREATE INDEX IF NOT EXISTS portfolio_sync_attempt_job ON portfolio_sync_attempts(job_id,id);
        """)

    def target(c, sid, provider):
        row = c.execute("""SELECT s.id,s.account_id,s.name,s.url,s.demo,a.disabled,
            COALESCE(p.ga4_property,'') ga4_property,COALESCE(p.search_property,'') search_property
            FROM sites s JOIN accounts a ON a.id=s.account_id LEFT JOIN site_profiles p ON p.site_id=s.id
            WHERE s.id=?""", (sid,)).fetchone()
        if not row or row["demo"] or row["disabled"]:
            return None
        ref = row["ga4_property" if provider == "GA4" else "search_property"]
        source = credential_source(c, sid, provider)
        legacy = bool(c.execute("SELECT 1 FROM sync_jobs WHERE site_id=? AND provider=? AND enabled=1", (sid, provider)).fetchone())
        return {**dict(row), "reference":ref, "source":source, "legacy":legacy,
                "configured":bool(configured(source,provider)), "valid":valid_reference(row["url"],provider,ref)}

    def eligible(t):
        return bool(t and t["valid"] and t["configured"] and not t["legacy"])

    def matches(t, j):
        return eligible(t) and t["url"] == j["url"] and t["reference"] == j["reference"] and t["source"] == j["source_site"]

    def finish(c, j, attempt, result, stamp):
        c.execute("UPDATE portfolio_sync_attempts SET result=?,finished=? WHERE id=? AND result='running'", (result,stamp,attempt))
        if j["state"] != "scheduled":
            c.execute("UPDATE portfolio_sync_jobs SET last_status=? WHERE id=?",(result,j["id"]))
            return
        if result in ("configuration_changed","access_denied"):
            c.execute("UPDATE portfolio_sync_jobs SET state='blocked',last_status=? WHERE id=?", (result,j["id"]))
        elif result in ("quota","temporary_error","interrupted") and j["tries"] < MAX_TRIES and stamp < j["expires"]:
            delay = 3600 if j["tries"] == 1 else 6*3600
            c.execute("UPDATE portfolio_sync_jobs SET last_status=?,next_run=? WHERE id=?", (result,stamp+delay,j["id"]))
        else:
            count = j["cycles_done"]+1
            state = "completed" if count >= j["max_cycles"] else "expired" if stamp+j["interval_hours"]*3600 >= j["expires"] else "scheduled"
            c.execute("""UPDATE portfolio_sync_jobs SET cycles_done=?,tries=0,period_start=NULL,period_end=NULL,
                         last_status=?,next_run=?,state=? WHERE id=?""",(count,result,stamp+j["interval_hours"]*3600,state,j["id"]))

    def maintenance(c, stamp):
        for a in c.execute("SELECT id,job_id FROM portfolio_sync_attempts WHERE result='running' AND started<=?",(stamp-LEASE,)).fetchall():
            j=c.execute("SELECT * FROM portfolio_sync_jobs WHERE id=?",(a["job_id"],)).fetchone()
            finish(c,j,a["id"],"interrupted",stamp)
        c.execute("UPDATE portfolio_sync_jobs SET state='expired' WHERE state='scheduled' AND expires<=?",(stamp,))

    def tick():
        if not enabled():
            return False
        stamp=int(time.time())
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            maintenance(c,stamp)
            if c.execute("SELECT COUNT(*) FROM portfolio_sync_attempts WHERE started>?",(stamp-DAY,)).fetchone()[0]>=DAILY_LIMIT:
                return False
            if c.execute("SELECT 1 FROM portfolio_sync_attempts WHERE result='running' OR started>? LIMIT 1",(stamp-SPACING,)).fetchone():
                return False
            rows=c.execute("""SELECT * FROM portfolio_sync_jobs WHERE state='scheduled' AND next_run<=?
                AND NOT EXISTS(SELECT 1 FROM portfolio_sync_attempts a WHERE a.provider=portfolio_sync_jobs.provider
                               AND a.result='quota' AND a.finished>?)
                ORDER BY next_run,id""",(stamp,stamp-3600)).fetchall()
            job=None
            for j in rows:
                t=target(c,j["site_id"],j["provider"])
                if not matches(t,j):
                    c.execute("UPDATE portfolio_sync_jobs SET state='blocked',last_status='configuration_changed' WHERE id=?",(j["id"],))
                    continue
                key=(j["site_id"],j["provider"])
                if not acquire(key):
                    continue
                job=dict(j)
                break
            if job is None:
                return False
            try:
                st,en=(job["period_start"],job["period_end"]) if job["period_start"] else report_window(stamp,job["days"])
                aid=c.execute("""INSERT INTO portfolio_sync_attempts(job_id,provider,started,period_start,period_end,result)
                                VALUES(?,?,?,?,?,'running')""",(job["id"],job["provider"],stamp,st,en)).lastrowid
                c.execute("UPDATE portfolio_sync_jobs SET tries=tries+1,period_start=?,period_end=?,last_status='running' WHERE id=?",(st,en,job["id"]))
            except BaseException:
                release(key)
                raise
        try:
            result="temporary_error"
            report=None
            try:
                # This is analytics API retrieval, never browser visits or event delivery.
                with httpx.Client(timeout=25,follow_redirects=False,trust_env=False) as client:
                    token=credential(client,job["source_site"],job["provider"])
                    fn=ga4_snapshot if job["provider"]=="GA4" else seo_snapshot
                    profile={"ga4_property" if job["provider"]=="GA4" else "search_property":job["reference"]}
                    report=fn(client,token,job["url"],profile,date.fromisoformat(st),date.fromisoformat(en))
                    expected=report.get("property_id" if job["provider"]=="GA4" else "property")
                    if expected!=job["reference"] or report.get("start")!=st or report.get("end")!=en or (
                         job["provider"]=="GA4" and report.get("hostname")!=urlsplit(job["url"]).hostname):
                        raise ValueError("Mismatched report")
                    result="saved" if isinstance(report.get("totals"),dict) else "no_data"
            except HTTPException as exc:
                result="access_denied" if exc.status_code in (401,403) else "configuration_changed" if exc.status_code in (422,503) else "quota" if exc.status_code==429 else "temporary_error"
            except Exception:
                result="temporary_error"
            with db() as c:
                c.execute("BEGIN IMMEDIATE")
                fresh=c.execute("SELECT * FROM portfolio_sync_jobs WHERE id=?",(job["id"],)).fetchone()
                a=c.execute("SELECT result,started FROM portfolio_sync_attempts WHERE id=?",(aid,)).fetchone()
                done=int(time.time())
                if not a or a["result"]!="running":
                    return True  # a stale worker may never write after lease recovery
                if done>=a["started"]+LEASE:
                    finish(c,fresh,aid,"interrupted",done)
                    return True
                if fresh["state"]!="scheduled" or done>=fresh["expires"] or not enabled():
                    finish(c,fresh,aid,"cancelled",done)
                    if fresh["state"]=="scheduled":
                        c.execute("UPDATE portfolio_sync_jobs SET state='stopped' WHERE id=?",(fresh["id"],))
                    return True
                t=target(c,job["site_id"],job["provider"])
                if not matches(t,job):
                    result="configuration_changed"
                if result=="saved":
                    created=now()
                    if job["provider"]=="GA4":
                        c.execute("""INSERT INTO advanced_ga4_reports(site_id,start,end,payload,created)
                           VALUES(?,?,?,?,?) ON CONFLICT(site_id,start,end) DO UPDATE SET payload=excluded.payload,created=excluded.created""",
                           (job["site_id"],st,en,json.dumps(report),created))
                    else:
                        c.execute("""INSERT INTO portfolio_search_reports(site_id,start,end,property,totals,created)
                           VALUES(?,?,?,?,?,?) ON CONFLICT(site_id,start,end) DO UPDATE SET property=excluded.property,totals=excluded.totals,created=excluded.created""",
                           (job["site_id"],st,en,job["reference"],json.dumps(report["totals"]),created))
                    if job["provider"]=="Search Console":
                        seo_intelligence.capture(c,job["site_id"],job["url"],job["reference"],st,en,report,created)
                    capture_snapshot(c,job["site_id"],job["provider"],job["url"],job["reference"],st,en,report,created,created)
                    log(c,t["account_id"],"portfolio_sync.saved",f"{job['provider']} report {st} to {en}")
                finish(c,fresh,aid,result,done)
            return True
        finally:
            release(key)

    def snapshot(c,user_id):
        stamp=int(time.time())
        inventory=c.execute("SELECT id,name,url FROM sites WHERE account_id=? AND demo=0 ORDER BY name,id",(user_id,)).fetchall()
        items=[]
        for s in inventory:
            for provider in PROVIDERS:
                t=target(c,s["id"],provider)
                if not t:
                    continue
                job=c.execute("SELECT * FROM portfolio_sync_jobs WHERE site_id=? AND provider=? ORDER BY id DESC LIMIT 1",(s["id"],provider)).fetchone()
                # Only current matching saved rich evidence counts; no provider calls.
                latest=None
                desired_start,desired_end=report_window(stamp,job["days"] if job else 7)
                if provider=="GA4":
                    for r in c.execute("SELECT start,end,payload,created FROM advanced_ga4_reports WHERE site_id=? ORDER BY CASE WHEN start=? AND end=? THEN 0 ELSE 1 END,end DESC,created DESC",(s["id"],desired_start,desired_end)):
                        try:
                            rep=json.loads(r["payload"])
                            if rep.get("property_id")==t["reference"] and rep.get("hostname")==urlsplit(s["url"]).hostname and isinstance(rep.get("totals"),dict):
                                latest={k:r[k] for k in ("start","end","created")};latest["limited"]=bool(rep.get("totals_limited"));break
                        except (ValueError,AttributeError):
                            continue
                else:
                    for r in c.execute("SELECT start,end,totals,created FROM portfolio_search_reports WHERE site_id=? AND property=? ORDER BY CASE WHEN start=? AND end=? THEN 0 ELSE 1 END,end DESC,created DESC",(s["id"],t["reference"],desired_start,desired_end)):
                        try:
                            if isinstance(json.loads(r["totals"]),dict):
                                latest={k:r[k] for k in ("start","end","created")};break
                        except (ValueError,TypeError):
                            continue
                freshness=("missing" if latest is None else "current" if (latest["start"],latest["end"])==(desired_start,desired_end)
                           else "behind" if latest["end"]<desired_end else "different_window")
                j=dict(job) if job else None
                if j:
                    for k in ("source_site","url","reference"):
                        j.pop(k,None)
                items.append({**dict(s),"provider":provider,"reference":t["reference"],"configured":t["configured"],
                              "eligible":eligible(t),"legacy":t["legacy"],"job":j,"latest":latest,"freshness":freshness,"target_start":desired_start,"target_end":desired_end,
                              "verification":verification(c,t,provider,desired_start,desired_end)})
        history=[dict(r) for r in c.execute("""SELECT a.id,a.job_id,a.provider,a.started,a.finished,a.period_start,a.period_end,a.result,s.name site_name,s.id site_id
                    FROM portfolio_sync_attempts a JOIN portfolio_sync_jobs j ON j.id=a.job_id JOIN sites s ON s.id=j.site_id
                    WHERE s.account_id=? ORDER BY a.id DESC LIMIT 100""",(user_id,))]
        return {"enabled":enabled(),"generated_at":stamp,"daily_limit":DAILY_LIMIT,"batch_limit":BATCH_LIMIT,"items":items,"history":history}

    @app.get("/api/portfolio-sync/capacity")
    async def portfolio_sync_capacity(request:Request,days:int=7,user_id:int=Depends(require_user)):
        """Read-only one-cycle portfolio planner; never creates jobs or reserves quota."""
        browser_sessions.local_only(request)
        if days not in (7,30):raise HTTPException(422,"Select a 7 or 30 day reporting window")
        stamp=int(time.time())
        st,en=report_window(stamp,days)
        with db() as c:
            c.execute("BEGIN")
            sites=c.execute("SELECT id,name,url FROM sites WHERE account_id=? AND demo=0 ORDER BY name,id",(user_id,)).fetchall()
            used=c.execute("SELECT COUNT(*) FROM portfolio_sync_attempts WHERE started>?",(stamp-DAY,)).fetchone()[0]
            backlog=c.execute("""SELECT COALESCE(SUM(max_cycles-cycles_done),0) FROM portfolio_sync_jobs
                                   WHERE state='scheduled' AND expires>?""",(stamp,)).fetchone()[0]
            provider_rows={}
            for provider in PROVIDERS:
                counts={k:0 for k in ("configuration_required","legacy_schedule","active","access_denied","current","limited","needs_report")}
                ready=[]
                for site in sites:
                    t=target(c,site["id"],provider)
                    if not t or not t["valid"] or not t["configured"]:
                        counts["configuration_required"]+=1
                        continue
                    if t["legacy"]:
                        counts["legacy_schedule"]+=1
                        continue
                    if c.execute("""SELECT 1 FROM portfolio_sync_jobs WHERE site_id=? AND provider=?
                                    AND state='scheduled' AND expires>?""",(site["id"],provider,stamp)).fetchone():
                        counts["active"]+=1
                        continue
                    proof=verification(c,t,provider,st,en)
                    if proof["attempt"] and proof["attempt"]["result"]=="access_denied":
                        counts["access_denied"]+=1
                    elif proof["state"]=="matched":
                        counts["current"]+=1
                    elif proof["state"]=="matched_limited":
                        counts["limited"]+=1
                    else:
                        counts["needs_report"]+=1
                        ready.append({"id":site["id"],"name":site["name"],"url":site["url"],"evidence":proof["state"]})
                # No inferred permissions: next batch only includes eligible sites
                # and still requires the existing explicit batch authorization.
                provider_rows[provider]={"counts":counts,"next_batch":ready[:BATCH_LIMIT],
                                         "batches":math.ceil(len(ready)/BATCH_LIMIT)}
            demand=sum(x["counts"]["needs_report"] for x in provider_rows.values())
            return JSONResponse({"enabled":enabled(),"start":st,"end":en,"registered_sites":len(sites),
                "provider_targets":len(sites)*len(PROVIDERS),"providers":provider_rows,
                "capacity":{"attempt_limit":DAILY_LIMIT,"attempts_used":used,"remaining_now":max(0,DAILY_LIMIT-used),
                            "existing_worker_cycles":backlog,"additional_cycles":demand,
                            "budget_days_without_retries":math.ceil((demand+backlog)/DAILY_LIMIT),
                            "budget_days_with_max_attempts":math.ceil((demand+backlog)*MAX_TRIES/DAILY_LIMIT),
                            "batch_limit":BATCH_LIMIT,"max_attempts_per_cycle":MAX_TRIES,
                            "spacing_seconds":SPACING}},
                headers=website_monitor.HEADERS)

    @app.get("/analytics-sync",include_in_schema=False)
    async def portfolio_sync_page(request:Request,user_id:int=Depends(require_user)):
        browser_sessions.local_only(request)
        return HTMLResponse((STATIC/"analytics-sync.html").read_text(encoding="utf-8"),headers={**website_monitor.HEADERS,"Content-Security-Policy":website_monitor.CSP})

    @app.get("/api/portfolio-sync")
    async def portfolio_sync_status(request:Request,user_id:int=Depends(require_user)):
        browser_sessions.local_only(request)
        with db() as c:
            c.execute("BEGIN")
            return JSONResponse(snapshot(c,user_id),headers=website_monitor.HEADERS)

    @app.get("/api/portfolio-sync/export")
    async def portfolio_sync_export(request:Request,user_id:int=Depends(require_user)):
        browser_sessions.local_only(request)
        with db() as c:
            c.execute("BEGIN")
            return JSONResponse(snapshot(c,user_id),headers={**website_monitor.HEADERS,"Content-Disposition":'attachment; filename="ztin-analytics-sync.json"'})

    @app.post("/api/portfolio-sync/plans",status_code=201)
    async def portfolio_sync_schedule(item:Plan,request:Request,user_id:int=Depends(require_user)):
        browser_sessions.local_only(request)
        if not item.authorized:
            raise HTTPException(403,"Explicit authorization is required for the selected read-only reports")
        if not enabled():
            raise HTTPException(503,"Portfolio sync worker is disabled")
        if len(set(item.site_ids))!=len(item.site_ids):
            raise HTTPException(422,"Select distinct website IDs")
        stamp=int(time.time())
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            maintenance(c,stamp)
            targets=[]
            for sid in item.site_ids:
                t=target(c,sid,item.provider)
                if not t or t["account_id"]!=user_id:
                    raise HTTPException(404,"Registered website not found")
                if not eligible(t):
                    raise HTTPException(409,"All selected websites require matching non-QA references, configured credentials, and no enabled legacy schedule")
                if c.execute("SELECT 1 FROM portfolio_sync_jobs WHERE site_id=? AND provider=? AND state='scheduled'",(sid,item.provider)).fetchone():
                    raise HTTPException(409,"An active plan already exists")
                targets.append(t)
            ids=[]
            for t in targets:
                ids.append(c.execute("""INSERT INTO portfolio_sync_jobs(site_id,provider,url,reference,source_site,interval_hours,days,max_cycles,created,expires,next_run,state)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,'scheduled')""",
                    (t["id"],item.provider,t["url"],t["reference"],t["source"],item.interval_hours,item.days,item.cycles,stamp,stamp+WINDOW,stamp)).lastrowid)
            log(c,user_id,"portfolio_sync.scheduled",f"{len(ids)} {item.provider} plans")
        return {"job_ids":ids}

    @app.post("/api/portfolio-sync/plans/{job_id}/stop")
    async def portfolio_sync_stop(job_id:int,request:Request,user_id:int=Depends(require_user)):
        browser_sessions.local_only(request)
        with db() as c:
            if not c.execute("""UPDATE portfolio_sync_jobs SET state='stopped' WHERE id=? AND state='scheduled'
                AND site_id IN (SELECT id FROM sites WHERE account_id=?)""",(job_id,user_id)).rowcount:
                raise HTTPException(404,"Active plan not found")
            log(c,user_id,"portfolio_sync.stopped",str(job_id))
        return {"stopped":True}

    app.state.portfolio_sync_tick=tick
    return tick

