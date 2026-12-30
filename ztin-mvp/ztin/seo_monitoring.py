"""V6.5 recurring owner-authorized read-only SEO scheduling and evidence reports."""
import os
import time
from pathlib import Path
from typing import Literal

from fastapi import Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt

from . import seo_crawler
from .browser_sessions import local_only

STATIC=Path(__file__).parent/"static"
CSP="default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
NOTE="Read-only recurring evidence collection. Both local operator switches, current exact-host authorization and explicit recurring consent are required. Shared limits remain 20 jobs per rolling 24 hours globally, one per host, one active worker and up to two HTML pages per job. No analytics events or website changes. A due date is not a guaranteed scan time."

class ScheduleInput(BaseModel):
    model_config=ConfigDict(extra="forbid")
    policy_version:StrictInt=Field(gt=0)
    expected_revision:StrictInt=Field(ge=0)
    cadence_hours:Literal[24,72,168,720]
    priority:Literal["normal","medium","high","critical"]
    authorized:StrictBool

class PauseInput(BaseModel):
    model_config=ConfigDict(extra="forbid")
    expected_revision:StrictInt=Field(gt=0)
    confirm:StrictBool

def enabled():return seo_crawler.enabled() and os.getenv("ZTIN_SEO_MONITORING")=="1"

def install(app,db,log,require_user):
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS seo_monitor_schedules(
          site_id INTEGER PRIMARY KEY REFERENCES sites(id),account_id INTEGER NOT NULL REFERENCES accounts(id),
          url TEXT NOT NULL,host TEXT NOT NULL,policy_version INTEGER NOT NULL,revision INTEGER NOT NULL,
          cadence_hours INTEGER NOT NULL,priority TEXT NOT NULL,state TEXT NOT NULL,next_due INTEGER NOT NULL,
          next_attempt INTEGER NOT NULL,created INTEGER NOT NULL,updated INTEGER NOT NULL,last_job_id INTEGER,
          status_detail TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS seo_monitor_due ON seo_monitor_schedules(state,next_attempt,next_due);
        CREATE TABLE IF NOT EXISTS seo_monitor_jobs(
          job_id INTEGER PRIMARY KEY REFERENCES seo_crawl_jobs(id),site_id INTEGER NOT NULL REFERENCES seo_monitor_schedules(site_id),
          revision INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS seo_monitor_history(
          id INTEGER PRIMARY KEY,site_id INTEGER NOT NULL REFERENCES sites(id),account_id INTEGER NOT NULL REFERENCES accounts(id),
          revision INTEGER NOT NULL,action TEXT NOT NULL,detail TEXT NOT NULL,created INTEGER NOT NULL);
        CREATE INDEX IF NOT EXISTS seo_monitor_history_scope ON seo_monitor_history(account_id,site_id,id);
        """)

    def history(c,row,action,detail,stamp):
        c.execute("INSERT INTO seo_monitor_history(site_id,account_id,revision,action,detail,created) VALUES(?,?,?,?,?,?)",(row["site_id"],row["account_id"],row["revision"],action,detail,stamp))
        log(c,row["account_id"],"seo.monitor."+action,str(row["site_id"]))

    def scope(c,row):
        value=app.state.seo_crawler_eligible(c,row["site_id"],row["account_id"],row["policy_version"])
        return value if value and value[0]["url"]==row["url"] and value[2]==row["host"] and row["cadence_hours"]>=value[1]["cadence_hours"] else None

    def job_allowed(c,job_id):
        r=c.execute("""SELECT s.*,m.revision job_revision FROM seo_monitor_jobs m JOIN seo_monitor_schedules s ON s.site_id=m.site_id WHERE m.job_id=?""",(job_id,)).fetchone()
        if r is None:return True # existing manual jobs retain their own guards
        return enabled() and r["state"]=="active" and r["revision"]==r["job_revision"] and bool(scope(c,r))

    def tick():
        if not enabled():return False
        stamp=int(time.time())
        with db() as c:
            c.execute("BEGIN IMMEDIATE");app.state.seo_crawler_maintenance(c,stamp)
            # Never accumulate a scheduled backlog or compete with manually queued work.
            if c.execute("SELECT 1 FROM seo_crawl_jobs WHERE state IN ('queued','running') LIMIT 1").fetchone():return False
            if c.execute("SELECT count(*) FROM seo_crawl_jobs WHERE started>?",(stamp-seo_crawler.DAY,)).fetchone()[0]>=seo_crawler.DAILY:return False
            # Oldest due first, priority within the same due time; avoids starving older schedules.
            for row in c.execute("""SELECT * FROM seo_monitor_schedules WHERE state='active' AND next_due<=? AND next_attempt<=?
                ORDER BY next_due,CASE priority WHEN 'critical' THEN 0 WHEN 'high' THEN 1 WHEN 'medium' THEN 2 ELSE 3 END,site_id LIMIT 100""",(stamp,stamp)).fetchall():
                if not scope(c,row):
                    c.execute("UPDATE seo_monitor_schedules SET state='blocked',status_detail='Authorization, allowlist or scope changed; reauthorize',updated=? WHERE site_id=?",(stamp,row["site_id"]))
                    history(c,row,"blocked","Current recurring authorization unavailable",stamp)
                    continue
                last=c.execute("SELECT max(started) FROM seo_crawl_jobs WHERE host=? AND started>?",(row["host"],stamp-seo_crawler.DAY)).fetchone()[0]
                if last is not None:
                    c.execute("UPDATE seo_monitor_schedules SET next_attempt=?,status_detail='Waiting for per-host cooldown' WHERE site_id=?",(last+seo_crawler.DAY+1,row["site_id"]));continue
                jid=c.execute("""INSERT INTO seo_crawl_jobs(site_id,account_id,host,url,policy_version,state,created,expires)
                    VALUES(?,?,?,?,?,'queued',?,?)""",(row["site_id"],row["account_id"],row["host"],row["url"],row["policy_version"],stamp,stamp+3600)).lastrowid
                c.execute("INSERT INTO seo_monitor_jobs VALUES(?,?,?)",(jid,row["site_id"],row["revision"]))
                due=stamp+row["cadence_hours"]*3600
                c.execute("UPDATE seo_monitor_schedules SET next_due=?,next_attempt=?,last_job_id=?,status_detail='Queued bounded crawl',updated=? WHERE site_id=?",(due,due,jid,stamp,row["site_id"]))
                history(c,row,"queued",f"Job {jid}; next due after requested interval",stamp)
                return True
        return False

    app.state.seo_monitor_tick=tick
    app.state.seo_monitor_job_allowed=job_allowed

    def owned(c,sid,uid):
        s=c.execute("SELECT * FROM sites WHERE id=? AND account_id=? AND demo=0",(sid,uid)).fetchone()
        if not s:raise HTTPException(404,"Website not found")
        return s

    def cancel_pending(c,sid,stamp):
        c.execute("""UPDATE seo_crawl_jobs SET state='cancelled',finished=? WHERE state='queued' AND id IN
            (SELECT job_id FROM seo_monitor_jobs WHERE site_id=?)""",(stamp,sid))

    @app.get("/seo-monitoring",include_in_schema=False)
    async def seo_monitoring_page(request:Request):
        local_only(request)
        try:await require_user(request)
        except HTTPException as e:
            if e.status_code!=401:raise
            return RedirectResponse("/login?next=seo-monitoring",303,headers={"Cache-Control":"no-store"})
        return HTMLResponse((STATIC/"seo-monitoring.html").read_text(encoding="utf8"),headers={"Cache-Control":"no-store","Content-Security-Policy":CSP})

    @app.get("/api/seo-monitoring")
    async def seo_monitoring_list(request:Request,user_id:int=Depends(require_user)):
        local_only(request);stamp=int(time.time())
        with db() as c:
            rows=[]
            for s in c.execute("SELECT id,name,url FROM sites WHERE account_id=? AND demo=0 ORDER BY name,id",(user_id,)):
                p=c.execute("SELECT * FROM seo_monitor_schedules WHERE site_id=? AND account_id=?",(s["id"],user_id)).fetchone()
                eligible=app.state.seo_crawler_eligible(c,s["id"],user_id)
                row={**dict(s),"eligible":bool(eligible),"policy_version":eligible[1]["version"] if eligible else None,"min_cadence":eligible[1]["cadence_hours"] if eligible else None,"schedule":dict(p) if p else None}
                if p:
                    row["current_scope"]=bool(scope(c,p))
                    job=c.execute("SELECT id,state,created,finished FROM seo_crawl_jobs WHERE id=? AND account_id=?",(p["last_job_id"],user_id)).fetchone()
                    row["last_job"]=dict(job) if job else None
                rows.append(row)
            # Report global budget without revealing other account details.
            reserved=c.execute("SELECT count(*) FROM seo_crawl_jobs WHERE state IN ('queued','running') OR started>?",(stamp-seo_crawler.DAY,)).fetchone()[0]
        return {"sites":rows,"enabled":enabled(),"crawler_enabled":seo_crawler.enabled(),"daily_limit":seo_crawler.DAILY,"remaining_budget":max(0,seo_crawler.DAILY-reserved),"note":NOTE}

    @app.post("/api/seo-monitoring/sites/{site_id}/schedule")
    async def seo_monitoring_schedule(site_id:int,item:ScheduleInput,request:Request,user_id:int=Depends(require_user)):
        local_only(request)
        if not item.authorized:raise HTTPException(422,"Confirm recurring read-only collection")
        stamp=int(time.time())
        with db() as c:
            c.execute("BEGIN IMMEDIATE");owned(c,site_id,user_id)
            scope_value=app.state.seo_crawler_eligible(c,site_id,user_id,item.policy_version)
            if not scope_value:raise HTTPException(409,"Current technical attestation and exact HTTPS allowlist required")
            s,p,h=scope_value
            if item.cadence_hours<p["cadence_hours"]:raise HTTPException(422,"Schedule cannot exceed attested frequency")
            old=c.execute("SELECT * FROM seo_monitor_schedules WHERE site_id=?",(site_id,)).fetchone()
            if (old["revision"] if old else 0)!=item.expected_revision:raise HTTPException(409,"Schedule changed; refresh")
            revision=item.expected_revision+1
            cancel_pending(c,site_id,stamp)
            # Do not reset the original cadence for the same existing active schedule or bypass host cooldown.
            due=max(stamp,old["next_due"]) if old else stamp
            if old and old["last_job_id"]:
                last=c.execute("SELECT created FROM seo_crawl_jobs WHERE id=?",(old["last_job_id"],)).fetchone()
                if last:due=max(due,last["created"]+item.cadence_hours*3600)
            c.execute("""INSERT INTO seo_monitor_schedules(site_id,account_id,url,host,policy_version,revision,cadence_hours,priority,state,next_due,next_attempt,created,updated,status_detail)
                VALUES(?,?,?,?,?,?,?,?,'active',?,?,?,?,?) ON CONFLICT(site_id) DO UPDATE SET
                url=excluded.url,host=excluded.host,policy_version=excluded.policy_version,revision=excluded.revision,cadence_hours=excluded.cadence_hours,
                priority=excluded.priority,state='active',next_due=excluded.next_due,next_attempt=excluded.next_attempt,updated=excluded.updated,status_detail=excluded.status_detail""",
                (site_id,user_id,s["url"],h,p["version"],revision,item.cadence_hours,item.priority,due,due,stamp,stamp,"Recurring consent recorded"))
            row=c.execute("SELECT * FROM seo_monitor_schedules WHERE site_id=?",(site_id,)).fetchone()
            history(c,row,"authorized",f"Cadence {item.cadence_hours}h; priority {item.priority}; policy {p['version']}",stamp)
        return {"state":"active","revision":revision,"worker_enabled":enabled()}

    @app.post("/api/seo-monitoring/sites/{site_id}/pause")
    async def seo_monitoring_pause(site_id:int,item:PauseInput,request:Request,user_id:int=Depends(require_user)):
        local_only(request)
        if not item.confirm:raise HTTPException(422,"Confirm pause")
        stamp=int(time.time())
        with db() as c:
            c.execute("BEGIN IMMEDIATE");owned(c,site_id,user_id)
            r=c.execute("SELECT * FROM seo_monitor_schedules WHERE site_id=? AND account_id=?",(site_id,user_id)).fetchone()
            if not r or r["revision"]!=item.expected_revision or r["state"]=="paused":raise HTTPException(409,"Schedule changed or already paused")
            cancel_pending(c,site_id,stamp)
            c.execute("UPDATE seo_monitor_schedules SET state='paused',revision=revision+1,updated=?,status_detail='Paused by owner' WHERE site_id=?",(stamp,site_id))
            row=c.execute("SELECT * FROM seo_monitor_schedules WHERE site_id=?",(site_id,)).fetchone()
            history(c,row,"paused","Queued scheduled jobs cancelled; running jobs stop before subsequent requests",stamp)
        return {"state":"paused","revision":row["revision"]}

    @app.get("/api/seo-monitoring/sites/{site_id}/history")
    async def seo_monitoring_history(site_id:int,request:Request,user_id:int=Depends(require_user),before:int=Query(2**63-1,gt=0,le=2**63-1)):
        local_only(request)
        with db() as c:
            owned(c,site_id,user_id)
            rows=[dict(r) for r in c.execute("SELECT * FROM seo_monitor_history WHERE site_id=? AND account_id=? AND id<? ORDER BY id DESC LIMIT 101",(site_id,user_id,before))]
        return {"history":rows[:100],"next_before":rows[99]["id"] if len(rows)>100 else None}

    @app.get("/api/seo-monitoring/report")
    async def seo_monitoring_report(request:Request,user_id:int=Depends(require_user),days:int=Query(7),site_id:int|None=Query(None,gt=0)):
        local_only(request)
        if days not in (1,7,30):raise HTTPException(422,"Select 1, 7 or 30 days")
        end=int(time.time());start=end-days*86400
        with db() as c:
            if site_id is not None:owned(c,site_id,user_id)
            args=(user_id,user_id,site_id,site_id)
            jobs=[dict(r) for r in c.execute("""SELECT j.state,count(*) count FROM seo_crawl_jobs j JOIN sites s ON s.id=j.site_id
                WHERE j.account_id=? AND s.account_id=? AND s.demo=0 AND s.url=j.url AND (? IS NULL OR j.site_id=?) AND j.created>=? AND j.created<=? GROUP BY j.state""",args+(start,end))]
            # Lag over all prior observations, then filter time window. Missing/unobserved evidence is not clear.
            observations="""WITH observations AS (
                SELECT f.id,f.job_id,j.site_id,s.name,j.url,f.path,f.code,f.severity,f.result,j.finished,
                lag(f.result) OVER(PARTITION BY j.site_id,j.url,f.path,f.code ORDER BY j.id) previous
                FROM seo_diagnostic_findings f JOIN seo_crawl_jobs j ON j.id=f.job_id JOIN sites s ON s.id=j.site_id
                WHERE j.account_id=? AND s.account_id=? AND s.demo=0 AND s.url=j.url AND (? IS NULL OR j.site_id=?)
                ), changes AS (
                SELECT *,CASE WHEN result='unknown' THEN 'unknown' WHEN result='flagged' AND previous='flagged' THEN 'persistent'
                WHEN result='flagged' AND (previous IS NULL OR previous='clear') THEN 'new_flag'
                WHEN result='flagged' THEN 'flag_after_unknown' WHEN result='clear' AND previous='flagged' THEN 'reobserved_clear'
                ELSE 'observed_clear' END change FROM observations WHERE finished>=? AND finished<=?
                ) """
            findings=[dict(r) for r in c.execute(observations+"SELECT change,count(*) count FROM changes GROUP BY change",args+(start,end))]
            alerts=[dict(r) for r in c.execute(observations+"SELECT * FROM changes WHERE change IN ('new_flag','flag_after_unknown','reobserved_clear') ORDER BY job_id DESC,id DESC LIMIT 100",args+(start,end))]
            repairs=[dict(r) for r in c.execute("""SELECT p.state,count(*) count FROM seo_repair_proposals p JOIN seo_diagnostic_findings f ON f.id=p.finding_id
                JOIN seo_crawl_jobs j ON j.id=f.job_id JOIN sites s ON s.id=j.site_id WHERE p.account_id=? AND j.account_id=? AND s.account_id=? AND s.demo=0 AND s.url=j.url
                AND (? IS NULL OR j.site_id=?) AND p.created>=? AND p.created<=? GROUP BY p.state""",(user_id,)+args+(start,end))]
            rehearsals=[dict(r) for r in c.execute("""SELECT p.state,count(*) count FROM seo_remediation_plans p JOIN sites s ON s.id=p.site_id
                WHERE p.account_id=? AND s.account_id=? AND s.demo=0 AND s.url=json_extract(p.payload,'$.url') AND (? IS NULL OR p.site_id=?) AND p.created>=? AND p.created<=? GROUP BY p.state""",args+(start,end))]
        return {"start":start,"end":end,"days":days,"jobs":jobs,"findings":findings,"notifications":alerts,"proposals":repairs,"rehearsals":rehearsals,"note":"Counts are observations and items created in the selected rolling window, not unique current issues or verified website repairs. New flags and reobserved clears are sample changes only; up to 100 recent notifications."}
