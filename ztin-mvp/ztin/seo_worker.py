"""V6.9 opt-in bounded worker for exact approved local assessments only."""
import asyncio
import os
import time
from typing import Literal

from fastapi import Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt

from .browser_sessions import local_only
from .seo_control import MAX_ATTEMPTS
from .seo_monitoring import STATIC, CSP

INTERVAL = 30
ACCOUNT_DAILY = 20
GLOBAL_DAILY = 100
BACKOFF = {1: 60, 2: 300}
NOTE = ("Only exact owner-approved, due local assessments. Worker is off by default. Operator enablement and "
        "time-limited owner opt-in are both required. Pause stops subsequent background dispatches, not an already "
        "committed assessment. No new recurring task, crawl, LLM call, analytics event or website write is generated.")


def enabled():
    return os.getenv("ZTIN_SEO_CONTROL_WORKER") == "1"


class WorkerConsent(BaseModel):
    model_config=ConfigDict(extra="forbid")
    expected_revision:StrictInt=Field(ge=0)
    duration_hours:Literal[1,4,24]
    auto_retry:StrictBool
    confirm:StrictBool


class Pause(BaseModel):
    model_config=ConfigDict(extra="forbid")
    expected_revision:StrictInt=Field(gt=0)
    confirm:StrictBool


def install(app,db,log,require_user):
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS seo_worker_settings(
           account_id INTEGER PRIMARY KEY REFERENCES accounts(id),revision INTEGER NOT NULL,
           active INTEGER NOT NULL,expires INTEGER NOT NULL,auto_retry INTEGER NOT NULL,
           updated INTEGER NOT NULL,last_dispatch INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS seo_worker_clock(
           id INTEGER PRIMARY KEY CHECK(id=1),heartbeat INTEGER NOT NULL);
        INSERT OR IGNORE INTO seo_worker_clock VALUES(1,0);
        CREATE TABLE IF NOT EXISTS seo_worker_dispatches(
           id INTEGER PRIMARY KEY,account_id INTEGER NOT NULL REFERENCES accounts(id),
           task_id INTEGER NOT NULL REFERENCES seo_control_tasks(id),task_revision INTEGER NOT NULL,
           outcome TEXT NOT NULL,attempts INTEGER NOT NULL,retry_due INTEGER,created INTEGER NOT NULL);
        CREATE INDEX IF NOT EXISTS seo_worker_recent ON seo_worker_dispatches(account_id,created);
        CREATE INDEX IF NOT EXISTS seo_worker_global ON seo_worker_dispatches(created);
        CREATE INDEX IF NOT EXISTS seo_worker_task ON seo_worker_dispatches(task_id,task_revision);
        """)

    def tick():
        if not enabled():return {"state":"disabled"}
        stamp=int(time.time())
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            last=c.execute("SELECT heartbeat FROM seo_worker_clock WHERE id=1").fetchone()[0]
            if stamp-last<INTERVAL:return {"state":"throttled"}
            # One committed tick across all processes. Crash rolls back heartbeat, assessment and dispatch together.
            c.execute("UPDATE seo_worker_clock SET heartbeat=? WHERE id=1",(stamp,))
            if c.execute("SELECT count(*) FROM seo_worker_dispatches WHERE created>?",(stamp-86400,)).fetchone()[0]>=GLOBAL_DAILY:
                return {"state":"global_budget"}
            # Only failed tasks previously dispatched by this worker, at the same revision, may be retried.
            row=c.execute("""SELECT t.*,w.auto_retry FROM seo_control_tasks t
                JOIN seo_worker_settings w ON w.account_id=t.account_id
                JOIN accounts a ON a.id=t.account_id
                WHERE w.active=1 AND w.expires>? AND a.disabled=0
                AND t.approved_by=t.account_id AND t.approved_hash=t.task_hash AND t.attempts<?
                AND (SELECT count(*) FROM seo_worker_dispatches d WHERE d.account_id=t.account_id AND d.created>?)<?
                AND ((t.state='queued' AND t.due<=?) OR
                  (w.auto_retry=1 AND t.state='failed' AND EXISTS(
                    SELECT 1 FROM seo_worker_dispatches d WHERE d.task_id=t.id AND d.account_id=t.account_id
                    AND d.task_revision=t.revision AND d.outcome='failed' AND d.retry_due<=?)))
                ORDER BY w.last_dispatch,t.account_id,CASE t.priority WHEN 'critical' THEN 0 WHEN 'high' THEN 1 ELSE 2 END,t.due,t.id LIMIT 1""",
                (stamp,MAX_ATTEMPTS,stamp-86400,ACCOUNT_DAILY,stamp,stamp)).fetchone()
            if not row:return {"state":"idle"}
            uid=row["account_id"]
            result=app.state.seo_control_execute_row(c,row,uid)
            after=c.execute("SELECT revision,attempts,state FROM seo_control_tasks WHERE id=? AND account_id=?",(row["id"],uid)).fetchone()
            retry_due=stamp+BACKOFF[after["attempts"]] if after["state"]=="failed" and row["auto_retry"] and after["attempts"] in BACKOFF else None
            c.execute("INSERT INTO seo_worker_dispatches(account_id,task_id,task_revision,outcome,attempts,retry_due,created) VALUES(?,?,?,?,?,?,?)",
                      (uid,row["id"],after["revision"],after["state"],after["attempts"],retry_due,stamp))
            c.execute("UPDATE seo_worker_settings SET last_dispatch=? WHERE account_id=?",(stamp,uid))
            log(c,uid,"seo.worker.dispatch",f"{row['id']}:{after['state']}")
            return {"state":result["state"],"task_id":row["id"]}

    # Tick is an internal service function, not an HTTP execution bypass.
    app.state.seo_worker_tick=tick
    stop=None
    runner=None
    async def loop():
        while not stop.is_set():
            try:
                await asyncio.to_thread(tick)
            except Exception:
                # SQLite rollback preserves the queued state. Do not reveal sensitive details in logs.
                import logging
                logging.getLogger(__name__).warning("SEO local worker tick failed; retry next interval")
            try:await asyncio.wait_for(stop.wait(),timeout=INTERVAL)
            except asyncio.TimeoutError:pass

    async def startup():
        nonlocal stop,runner
        if runner is None and enabled():
            stop=asyncio.Event();runner=asyncio.create_task(loop())

    async def shutdown():
        nonlocal runner
        if runner is not None:
            stop.set();await runner;runner=None

    app.state.seo_worker_startup=startup
    app.state.seo_worker_shutdown=shutdown

    @app.get("/seo-worker",include_in_schema=False)
    async def seo_worker_page(request:Request):
        local_only(request)
        try:await require_user(request)
        except HTTPException as exc:
            if exc.status_code!=401:raise
            return RedirectResponse("/login?next=seo-worker",303,headers={"Cache-Control":"no-store"})
        return HTMLResponse((STATIC/"seo-worker.html").read_text(encoding="utf8"),headers={"Cache-Control":"no-store","Content-Security-Policy":CSP})

    @app.get("/api/seo-worker")
    async def seo_worker_status(request:Request,user_id:int=Depends(require_user),before:int=Query(2**63-1,gt=0,le=2**63-1),limit:int=Query(30,ge=1,le=100)):
        local_only(request);stamp=int(time.time())
        with db() as c:
            p=c.execute("SELECT * FROM seo_worker_settings WHERE account_id=?",(user_id,)).fetchone()
            last=c.execute("SELECT heartbeat FROM seo_worker_clock WHERE id=1").fetchone()[0]
            rows=c.execute("SELECT id,task_id,task_revision,outcome,attempts,retry_due,created FROM seo_worker_dispatches WHERE account_id=? AND id<? ORDER BY id DESC LIMIT ?",(user_id,before,limit+1)).fetchall()
            daily={r["outcome"]:r["n"] for r in c.execute("SELECT outcome,count(*) n FROM seo_worker_dispatches WHERE account_id=? AND created>? GROUP BY outcome",(user_id,stamp-86400))}
        consent=bool(p and p["active"] and p["expires"]>stamp)
        return {"operator_enabled":enabled(),"consent_active":consent,"revision":p["revision"] if p else 0,
                "expires":p["expires"] if p else None,"auto_retry":bool(p and p["auto_retry"]),
                "heartbeat":last or None,"heartbeat_fresh":bool(enabled() and last and 0<=stamp-last<=INTERVAL*3),
                "account_limit":ACCOUNT_DAILY,"global_limit":GLOBAL_DAILY,"interval_seconds":INTERVAL,
                "daily":daily,"dispatches":[dict(r) for r in rows[:limit]],"next_before":rows[limit-1]["id"] if len(rows)>limit else None,
                "production_enabled":False,"note":NOTE}

    @app.post("/api/seo-worker/enable")
    async def seo_worker_enable(item:WorkerConsent,request:Request,user_id:int=Depends(require_user)):
        local_only(request)
        if not item.confirm:raise HTTPException(422,"Confirm background processing of approved local assessments")
        if not enabled():raise HTTPException(409,"Operator worker switch is disabled")
        stamp=int(time.time())
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            p=c.execute("SELECT * FROM seo_worker_settings WHERE account_id=?",(user_id,)).fetchone()
            if (p["revision"] if p else 0)!=item.expected_revision:raise HTTPException(409,"Worker settings changed; refresh")
            rev=item.expected_revision+1
            c.execute("""INSERT INTO seo_worker_settings(account_id,revision,active,expires,auto_retry,updated)
                VALUES(?,?,1,?,?,?) ON CONFLICT(account_id) DO UPDATE SET revision=excluded.revision,active=1,
                expires=excluded.expires,auto_retry=excluded.auto_retry,updated=excluded.updated""",
                (user_id,rev,stamp+item.duration_hours*3600,int(item.auto_retry),stamp))
            log(c,user_id,"seo.worker.enabled",f"{rev}:{item.duration_hours}h:retry={item.auto_retry}")
        return {"revision":rev,"expires":stamp+item.duration_hours*3600}

    @app.post("/api/seo-worker/pause")
    async def seo_worker_pause(item:Pause,request:Request,user_id:int=Depends(require_user)):
        local_only(request)
        if not item.confirm:raise HTTPException(422,"Confirm background pause")
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            p=c.execute("SELECT * FROM seo_worker_settings WHERE account_id=?",(user_id,)).fetchone()
            if not p or p["revision"]!=item.expected_revision or not p["active"]:raise HTTPException(409,"Worker settings changed or already paused")
            c.execute("UPDATE seo_worker_settings SET revision=revision+1,active=0,auto_retry=0,updated=? WHERE account_id=?",(int(time.time()),user_id))
            log(c,user_id,"seo.worker.paused",str(item.expected_revision+1))
        return {"revision":item.expected_revision+1,"paused":True}
