"""Local scheduled portfolio report snapshots and safe CSV export."""
import asyncio
import csv
import io
import json
import logging
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Literal

from fastapi import Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from pydantic import BaseModel, ConfigDict, StrictBool

STATIC=Path(__file__).parent/"static"
MAX_SNAPSHOTS=200
MAX_SITES=500
LAG=3
NOTE="Saved observations only. Missing evidence is not zero. Website counts are not combined visitors. No Google requests or messages are sent."
logger=logging.getLogger(__name__)


class Generate(BaseModel):
    model_config=ConfigDict(extra="forbid")
    end:date
    days:Literal[1,7]


class Schedule(BaseModel):
    model_config=ConfigDict(extra="forbid")
    days:Literal[1,7]
    enabled:StrictBool
    confirm:StrictBool


def utc_today():
    return datetime.now(timezone.utc).date()


def due_end(today,days):
    cutoff=today-timedelta(days=LAG)
    return cutoff if days==1 else cutoff-timedelta(days=(cutoff.weekday()+1)%7)


def validate_period(end,days,today):
    if end>=today or end<date(2001,1,1)+timedelta(days=2*days-1):
        raise ValueError("Choose a completed period with room for its comparison")


def spreadsheet_text(value):
    if isinstance(value,str) and value.lstrip(" \t\r\n\ufeff").startswith(("=","+","-","@")):
        return "'"+value
    return value


def csv_report(payload):
    out=io.StringIO(newline="")
    writer=csv.writer(out)
    writer.writerow(["Website","URL","Period start","Period end","Previous start","Previous end",
                     "Search current state","Search previous state","Search clicks","Previous clicks","Click change",
                     "GA4 current state","GA4 previous state","GA4 sessions","Previous sessions","Session change",
                     "Priority","Weekly SEO reviews","Weekly traffic review"])
    p=payload["period"]
    for s in payload["sites"]:
        search,ga=s["search"],s["ga4"]
        def val(v,metric):
            return v["values"].get(metric) if v["state"]=="ready" and v["values"] is not None else None
        row=[s["name"],s["url"],p["start"],p["end"],p["previous_start"],p["previous_end"],
             search["current"]["state"],search["previous"]["state"],val(search["current"],"clicks"),
             val(search["previous"],"clicks"),(search["delta"] or {}).get("clicks"),
             ga["current"]["state"],ga["previous"]["state"],val(ga["current"],"sessions"),
             val(ga["previous"],"sessions"),(ga["delta"] or {}).get("sessions"),s["priority"],
             (s.get("weekly_review") or {}).get("seo_count"),(s.get("weekly_review") or {}).get("traffic_state")]
        writer.writerow([spreadsheet_text(v) for v in row])
    return out.getvalue()


def schema(c):
    c.executescript("""
      CREATE TABLE IF NOT EXISTS performance_report_snapshots(
        id INTEGER PRIMARY KEY,account_id INTEGER NOT NULL REFERENCES accounts(id),
        days INTEGER NOT NULL,end TEXT NOT NULL,source TEXT NOT NULL,
        created TEXT NOT NULL,payload TEXT NOT NULL);
      CREATE INDEX IF NOT EXISTS performance_report_owner ON performance_report_snapshots(account_id,id);
      CREATE TABLE IF NOT EXISTS performance_report_schedules(
        account_id INTEGER NOT NULL REFERENCES accounts(id),days INTEGER NOT NULL,
        enabled INTEGER NOT NULL,last_end TEXT,last_attempt TEXT,status TEXT NOT NULL,
        PRIMARY KEY(account_id,days));
    """)


def snapshot(c,uid,end,days,source,portfolio,now):
    if c.execute("SELECT count(*) FROM performance_report_snapshots WHERE account_id=?",(uid,)).fetchone()[0]>=MAX_SNAPSHOTS:
        raise ValueError("Snapshot limit reached; delete unneeded reports")
    if c.execute("SELECT count(*) FROM sites WHERE account_id=? AND demo=0",(uid,)).fetchone()[0]>MAX_SITES:
        raise ValueError("Portfolio exceeds the 500-site reporting limit")
    payload=portfolio(c,uid,end,days)
    return c.execute("""INSERT INTO performance_report_snapshots(account_id,days,end,source,created,payload)
                 VALUES(?,?,?,?,?,?)""",(uid,days,str(end),source,now(),json.dumps(payload,allow_nan=False))).lastrowid


def run_pending(db,portfolio,now,today=None):
    today=today or utc_today()
    with db() as c:
        candidates=c.execute("""SELECT s.* FROM performance_report_schedules s JOIN accounts a ON a.id=s.account_id
                               WHERE s.enabled=1 AND a.disabled=0 ORDER BY COALESCE(s.last_attempt,''),s.account_id,s.days""").fetchall()
    runs=0
    for candidate in candidates:
        end=due_end(today,candidate["days"])
        if candidate["last_end"] and candidate["last_end"]>=str(end):
            continue
        if runs>=5:
            break
        uid,days=candidate["account_id"],candidate["days"]
        try:
            with db() as c:
                c.execute("BEGIN IMMEDIATE")
                row=c.execute("""SELECT s.* FROM performance_report_schedules s JOIN accounts a ON a.id=s.account_id
                                 WHERE s.account_id=? AND s.days=? AND s.enabled=1 AND a.disabled=0""",(uid,days)).fetchone()
                if row is None or (row["last_end"] and row["last_end"]>=str(end)):
                    continue
                try:
                    snapshot(c,uid,end,days,"scheduled",portfolio,now)
                except ValueError:
                    c.execute("UPDATE performance_report_schedules SET last_attempt=?,status='blocked' WHERE account_id=? AND days=?",(now(),uid,days))
                else:
                    c.execute("UPDATE performance_report_schedules SET last_end=?,last_attempt=?,status='saved' WHERE account_id=? AND days=?",(str(end),now(),uid,days))
                runs+=1
        except Exception:
            # Do not disclose provider data or credentials in log messages.
            logger.warning("Performance report generation failed")
            with db() as c:
                c.execute("UPDATE performance_report_schedules SET last_attempt=?,status='error' WHERE account_id=? AND days=?",(now(),uid,days))
            runs+=1
    return runs


def install(app,db,require_user,portfolio,now):
    with db() as c:schema(c)
    stop=None
    task=None

    async def loop(event):
        while not event.is_set():
            try:
                await asyncio.to_thread(run_pending,db,portfolio,now)
            except Exception:
                logger.warning("Performance report worker iteration failed")
            try:await asyncio.wait_for(event.wait(),timeout=60)
            except asyncio.TimeoutError:pass

    async def startup():
        nonlocal stop,task
        if task is None:
            stop=asyncio.Event()
            task=asyncio.create_task(loop(stop))

    async def shutdown():
        nonlocal stop,task
        if task is not None:
            stop.set()
            await task
            task=None

    app.state.performance_reports_startup=startup
    app.state.performance_reports_shutdown=shutdown

    def owned(c,rid,uid):
        row=c.execute("SELECT * FROM performance_report_snapshots WHERE id=? AND account_id=?",(rid,uid)).fetchone()
        if row is None:raise HTTPException(404,"Report not found")
        return row

    @app.get("/performance-reports",include_in_schema=False)
    async def performance_reports_page(request:Request):
        try:await require_user(request)
        except HTTPException as exc:
            if exc.status_code!=401:raise
            return RedirectResponse("/login?next=performance-reports",status_code=303,headers={"Cache-Control":"no-store"})
        return HTMLResponse((STATIC/"performance-reports.html").read_text(encoding="utf-8"),
            headers={"Cache-Control":"no-store","Content-Security-Policy":"default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"})

    @app.get("/api/performance-reports")
    async def performance_report_list(offset:int=Query(0,ge=0),limit:int=Query(25,ge=1,le=100),user_id:int=Depends(require_user)):
        with db() as c:
            total=c.execute("SELECT count(*) FROM performance_report_snapshots WHERE account_id=?",(user_id,)).fetchone()[0]
            rows=c.execute("SELECT id,days,end,source,created,payload FROM performance_report_snapshots WHERE account_id=? ORDER BY id DESC LIMIT ? OFFSET ?",(user_id,limit,offset)).fetchall()
            reports=[]
            for row in rows:
                item=dict(row);payload=json.loads(item.pop("payload"));item["summary"]=payload["summary"];reports.append(item)
            schedules=[dict(r) for r in c.execute("SELECT days,enabled,last_end,last_attempt,status FROM performance_report_schedules WHERE account_id=? ORDER BY days",(user_id,))]
            return JSONResponse({"reports":reports,"total":total,"limit":MAX_SNAPSHOTS,"schedules":schedules,"today":str(utc_today()),"note":NOTE},headers={"Cache-Control":"no-store"})

    @app.post("/api/performance-reports",status_code=201)
    async def performance_report_generate(item:Generate,user_id:int=Depends(require_user)):
        try:validate_period(item.end,item.days,utc_today())
        except ValueError as exc:raise HTTPException(422,str(exc)) from None
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            try:rid=snapshot(c,user_id,item.end,item.days,"manual",portfolio,now)
            except ValueError as exc:raise HTTPException(409,str(exc)) from None
            return {"id":rid}

    @app.post("/api/performance-reports/schedule")
    async def performance_report_schedule(item:Schedule,user_id:int=Depends(require_user)):
        if not item.confirm:raise HTTPException(422,"Confirm schedule change")
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            c.execute("""INSERT INTO performance_report_schedules(account_id,days,enabled,status) VALUES(?,?,?,?)
                         ON CONFLICT(account_id,days) DO UPDATE SET enabled=excluded.enabled,status=excluded.status""",
                      (user_id,item.days,int(item.enabled),"enabled" if item.enabled else "disabled"))
            return {"enabled":item.enabled,"days":item.days}

    @app.get("/api/performance-reports/{rid}")
    async def performance_report_detail(rid:int,user_id:int=Depends(require_user)):
        with db() as c:
            row=owned(c,rid,user_id);item=dict(row);item["payload"]=json.loads(item["payload"])
            return JSONResponse(item,headers={"Cache-Control":"no-store"})

    @app.get("/api/performance-reports/{rid}/csv")
    async def performance_report_download(rid:int,user_id:int=Depends(require_user)):
        with db() as c:
            row=owned(c,rid,user_id);data=csv_report(json.loads(row["payload"]))
            return Response(data,media_type="text/csv; charset=utf-8",
                headers={"Content-Disposition":f'attachment; filename="ztin-report-{rid}.csv"',"Cache-Control":"no-store","X-Content-Type-Options":"nosniff"})

    @app.delete("/api/performance-reports/{rid}")
    async def performance_report_delete(rid:int,user_id:int=Depends(require_user)):
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            owned(c,rid,user_id)
            c.execute("DELETE FROM performance_report_snapshots WHERE id=?",(rid,))
            return {"deleted":True}
