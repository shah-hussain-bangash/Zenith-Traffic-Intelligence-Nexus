"""V6.8 durable owner-reviewed local assessment queue; no network or website writes."""
import json
import os
import time
from typing import Literal

from fastapi import Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt

from .browser_sessions import local_only
from .seo_agents import build, encode, fingerprint, WORKFLOW_VERSION
from .seo_monitoring import STATIC, CSP

NOTE = ("Manual run-next executes one due, owner-approved local evidence assessment in an atomic transaction. "
        "Priority orders due tasks. Optional worker requires separate authorization. No model calls, crawler scheduling, website changes or traffic. "
        "Completion records an assessment, not a repair.")
MAX_ATTEMPTS = 3
ACTIVE_LIMIT = 100
STATES = ("pending_review","queued","completed","blocked","failed","cancelled","rejected")


class Enqueue(BaseModel):
    model_config=ConfigDict(extra="forbid")
    run_id:StrictInt=Field(gt=0)
    site_id:StrictInt=Field(gt=0)
    expected_run_hash:str=Field(pattern="^[a-f0-9]{64}$")
    priority:Literal["normal","high","critical"]
    delay_minutes:StrictInt=Field(ge=0,le=10080)
    confirm:StrictBool


class Decision(BaseModel):
    model_config=ConfigDict(extra="forbid")
    expected_hash:str=Field(pattern="^[a-f0-9]{64}$")
    expected_revision:StrictInt=Field(gt=0)
    action:Literal["approve","reject","cancel","retry"]
    confirm:StrictBool


class Execute(BaseModel):
    model_config=ConfigDict(extra="forbid")
    confirm:StrictBool


def read_snapshot(row):
    try:
        payload=json.loads(row["payload"])
        if not isinstance(payload,dict) or fingerprint(payload)!=row["snapshot_hash"]:
            raise ValueError
        return payload
    except (ValueError,TypeError):
        raise HTTPException(409,"Snapshot integrity failure") from None


def task_snapshot(row):
    try:
        d=json.loads(row["payload"])
        if (not isinstance(d,dict) or fingerprint(d)!=row["task_hash"]
            or d["account_id"]!=row["account_id"] or d["site_id"]!=row["site_id"]
            or d["run_id"]!=row["source_run_id"] or d["priority"]!=row["priority"]
            or d["due"]!=row["due"]):
            raise ValueError
        return d
    except (ValueError,KeyError,TypeError):
        raise HTTPException(409,"Task integrity failure") from None


def current(c,uid,d):
    try:
        r=c.execute("SELECT * FROM seo_agent_runs WHERE id=? AND account_id=?",(d["run_id"],uid)).fetchone()
        if not r or r["snapshot_hash"]!=d["run_hash"]:return None
        source=read_snapshot(r)
        chosen=[s for s in source["sites"] if s["site_id"]==d["site_id"]]
        if len(chosen)!=1 or fingerprint({**source,"sites":chosen})!=d["assessment_hash"]:return None
        p=build(c,uid,[d["site_id"]])
    except HTTPException:
        return None
    return p if fingerprint(p)==d["assessment_hash"] and p["sites"][0]["steps"][0]["status"]=="passed" and p["sites"][0]["steps"][1]["status"]=="assessed" else None


def install(app,db,log,require_user):
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS seo_control_tasks(
            id INTEGER PRIMARY KEY,account_id INTEGER NOT NULL REFERENCES accounts(id),
            site_id INTEGER NOT NULL REFERENCES sites(id),source_run_id INTEGER NOT NULL REFERENCES seo_agent_runs(id),
            payload TEXT NOT NULL,task_hash TEXT NOT NULL,priority TEXT NOT NULL,due INTEGER NOT NULL,
            state TEXT NOT NULL,revision INTEGER NOT NULL DEFAULT 1,attempts INTEGER NOT NULL DEFAULT 0,
            created INTEGER NOT NULL,updated INTEGER NOT NULL,approved_by INTEGER REFERENCES accounts(id),
            approved_hash TEXT,result_run_id INTEGER REFERENCES seo_agent_runs(id),detail TEXT NOT NULL);
        CREATE UNIQUE INDEX IF NOT EXISTS seo_control_active_site ON seo_control_tasks(account_id,site_id)
            WHERE state IN ('pending_review','queued','failed');
        CREATE INDEX IF NOT EXISTS seo_control_due ON seo_control_tasks(account_id,state,due,priority,id);
        CREATE TABLE IF NOT EXISTS seo_control_events(
            id INTEGER PRIMARY KEY,task_id INTEGER NOT NULL REFERENCES seo_control_tasks(id),
            account_id INTEGER NOT NULL REFERENCES accounts(id),action TEXT NOT NULL,revision INTEGER NOT NULL,
            detail TEXT NOT NULL,created INTEGER NOT NULL);
        CREATE INDEX IF NOT EXISTS seo_control_history ON seo_control_events(account_id,task_id,id);
        """)

    def owned(c,uid,tid):
        r=c.execute("SELECT * FROM seo_control_tasks WHERE id=? AND account_id=?",(tid,uid)).fetchone()
        if not r:raise HTTPException(404,"Task not found")
        return r

    def event(c,r,action,detail):
        c.execute("INSERT INTO seo_control_events(task_id,account_id,action,revision,detail,created) VALUES(?,?,?,?,?,?)",
                  (r["id"],r["account_id"],action,r["revision"],detail,int(time.time())))
        log(c,r["account_id"],"seo.control."+action,str(r["id"]))

    def transition(c,r,state,action,detail,**updates):
        allowed={"approved_by","approved_hash","attempts","result_run_id"}
        assert set(updates)<=allowed
        cols={"state":state,"detail":detail,"revision":r["revision"]+1,"updated":int(time.time()),**updates}
        c.execute("UPDATE seo_control_tasks SET "+",".join(k+"=?" for k in cols)+" WHERE id=?",
                  (*cols.values(),r["id"]))
        after=owned(c,r["account_id"],r["id"]);event(c,after,action,detail)
        return after

    @app.get("/seo-control",include_in_schema=False)
    async def seo_control_page(request:Request):
        local_only(request)
        try:await require_user(request)
        except HTTPException as exc:
            if exc.status_code!=401:raise
            return RedirectResponse("/login?next=seo-control",303,headers={"Cache-Control":"no-store"})
        return HTMLResponse((STATIC/"seo-control.html").read_text(encoding="utf8"),headers={"Cache-Control":"no-store","Content-Security-Policy":CSP})

    @app.get("/api/seo-control")
    async def seo_control_inventory(request:Request,user_id:int=Depends(require_user),before:int=Query(2**63-1,gt=0,le=2**63-1),limit:int=Query(30,ge=1,le=100)):
        local_only(request)
        with db() as c:
            rows=c.execute("""SELECT id,site_id,source_run_id,task_hash,priority,due,state,revision,attempts,created,updated,result_run_id,detail
              FROM seo_control_tasks WHERE account_id=? AND id<? ORDER BY id DESC LIMIT ?""",(user_id,before,limit+1)).fetchall()
            counts={r["state"]:r["n"] for r in c.execute("SELECT state,count(*) n FROM seo_control_tasks WHERE account_id=? GROUP BY state",(user_id,))}
            runs=[dict(r) for r in c.execute("SELECT id,snapshot_hash,created FROM seo_agent_runs WHERE account_id=? ORDER BY id DESC LIMIT 100",(user_id,))]
        return {"tasks":[dict(r) for r in rows[:limit]],"counts":{s:counts.get(s,0) for s in STATES},
                "next_before":rows[limit-1]["id"] if len(rows)>limit else None,"runs":runs,"max_attempts":MAX_ATTEMPTS,
                "active_limit":ACTIVE_LIMIT,"worker_enabled":os.getenv("ZTIN_SEO_CONTROL_WORKER")=="1","llm_enabled":False,"production_enabled":False,"note":NOTE}

    @app.get("/api/seo-control/tasks/{task_id}")
    async def seo_control_detail(task_id:int,request:Request,user_id:int=Depends(require_user)):
        local_only(request)
        with db() as c:
            r=owned(c,user_id,task_id);d=task_snapshot(r)
            history=[dict(x) for x in c.execute("SELECT action,revision,detail,created FROM seo_control_events WHERE task_id=? AND account_id=? ORDER BY id",(task_id,user_id))]
        return {"task":{k:r[k] for k in r.keys() if k!="payload"},"payload":d,"history":history}

    @app.post("/api/seo-control/tasks",status_code=201)
    async def seo_control_enqueue(item:Enqueue,request:Request,user_id:int=Depends(require_user)):
        local_only(request)
        if not item.confirm:raise HTTPException(422,"Confirm local task creation")
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            r=c.execute("SELECT * FROM seo_agent_runs WHERE id=? AND account_id=?",(item.run_id,user_id)).fetchone()
            if not r:raise HTTPException(404,"Source run not found")
            p=read_snapshot(r)
            if r["snapshot_hash"]!=item.expected_run_hash or p.get("account_id")!=user_id or p.get("version")!=WORKFLOW_VERSION:
                raise HTTPException(409,"Source run changed or incompatible")
            chosen=[s for s in p["sites"] if s["site_id"]==item.site_id]
            if len(chosen)!=1:raise HTTPException(404,"Site not in source run")
            single={**p,"sites":chosen}
            now=int(time.time())
            d={"version":"6.8.1","account_id":user_id,"site_id":item.site_id,"run_id":item.run_id,
               "run_hash":item.expected_run_hash,"assessment_hash":fingerprint(single),"url":chosen[0]["url"],
               "priority":item.priority,"due":now+item.delay_minutes*60,"operation":"local_assessment_only"}
            if current(c,user_id,d) is None:raise HTTPException(409,"Current compatible authorized assessment required; preview again")
            if c.execute("SELECT 1 FROM seo_control_tasks WHERE account_id=? AND site_id=? AND state IN ('pending_review','queued','failed')",(user_id,item.site_id)).fetchone():
                raise HTTPException(409,"Website already has an active task")
            n=c.execute("SELECT count(*) FROM seo_control_tasks WHERE account_id=? AND state IN ('pending_review','queued','failed')",(user_id,)).fetchone()[0]
            if n>=ACTIVE_LIMIT:raise HTTPException(409,"Active task limit reached")
            tid=c.execute("""INSERT INTO seo_control_tasks(account_id,site_id,source_run_id,payload,task_hash,priority,due,state,created,updated,detail)
                VALUES(?,?,?,?,?,?,?,'pending_review',?,?,?)""",(user_id,item.site_id,item.run_id,encode(d),fingerprint(d),item.priority,d["due"],now,now,"Awaiting owner review")).lastrowid
            row=owned(c,user_id,tid);event(c,row,"created","Exact task recorded for owner review")
        return {"id":tid,"hash":row["task_hash"],"revision":row["revision"],"state":row["state"]}

    @app.post("/api/seo-control/tasks/{task_id}/decision")
    async def seo_control_decision(task_id:int,item:Decision,request:Request,user_id:int=Depends(require_user)):
        local_only(request)
        if not item.confirm:raise HTTPException(422,"Confirm exact task decision")
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            r=owned(c,user_id,task_id);d=task_snapshot(r)
            if item.expected_hash!=r["task_hash"] or item.expected_revision!=r["revision"]:raise HTTPException(409,"Task changed; refresh")
            st=r["state"];action=item.action
            if action=="approve" and st=="pending_review":
                if current(c,user_id,d) is None:raise HTTPException(409,"Evidence or authorization changed; cancel and create a new task")
                after=transition(c,r,"queued",action,"Owner approved this exact local assessment",approved_by=user_id,approved_hash=r["task_hash"])
            elif action=="reject" and st=="pending_review":
                after=transition(c,r,"rejected",action,"Owner rejected assessment")
            elif action=="cancel" and st in ("pending_review","queued","failed"):
                after=transition(c,r,"cancelled",action,"Owner cancelled assessment")
            elif action=="retry" and st=="failed" and r["attempts"]<MAX_ATTEMPTS and r["approved_by"]==user_id and r["approved_hash"]==r["task_hash"]:
                if current(c,user_id,d) is None:raise HTTPException(409,"Evidence or authorization changed; cancel and create a new task")
                after=transition(c,r,"queued",action,"Owner requested bounded retry")
            else:raise HTTPException(409,"Invalid transition or retry budget exhausted")
        return {"id":task_id,"state":after["state"],"revision":after["revision"]}

    def execute_row(c,r,user_id):
        # Caller owns the immediate transaction and selects an eligible task.
        try:d=task_snapshot(r)
        except HTTPException:
            after=transition(c,r,"blocked","blocked","Task integrity failure")
            return {"id":after["id"],"state":after["state"],"production_enabled":False}
        if r["approved_by"]!=user_id or r["approved_hash"]!=r["task_hash"] or r["attempts"]>=MAX_ATTEMPTS:
            after=transition(c,r,"blocked","blocked","Approval or attempt budget invalid")
        else:
            # Everything is local SQLite work; no external side effects and no orphaned running state.
            c.execute("SAVEPOINT assessment")
            try:
                p=current(c,user_id,d)
                if p is None:
                    after=transition(c,r,"blocked","blocked","Evidence or authorization changed")
                else:
                    h=fingerprint(p);old=c.execute("SELECT id,payload FROM seo_agent_runs WHERE account_id=? AND snapshot_hash=?",(user_id,h)).fetchone()
                    if old and old["payload"]!=encode(p):raise ValueError("Integrity")
                    rid=old["id"] if old else c.execute("INSERT INTO seo_agent_runs(account_id,snapshot_hash,payload,created) VALUES(?,?,?,?)",(user_id,h,encode(p),int(time.time()))).lastrowid
                    after=transition(c,r,"completed","completed","Local assessment recorded; no repair executed",attempts=r["attempts"]+1,result_run_id=rid)
                c.execute("RELEASE assessment")
            except Exception:
                c.execute("ROLLBACK TO assessment");c.execute("RELEASE assessment")
                after=transition(c,r,"failed","failed","Local assessment failed; owner retry required",attempts=r["attempts"]+1)
        return {"id":after["id"],"state":after["state"],"attempts":after["attempts"],"result_run_id":after["result_run_id"],"production_enabled":False}

    app.state.seo_control_execute_row=execute_row

    @app.post("/api/seo-control/run-next")
    async def seo_control_run_next(item:Execute,request:Request,user_id:int=Depends(require_user)):
        local_only(request)
        if not item.confirm:raise HTTPException(422,"Confirm running one due local assessment")
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            r=c.execute("""SELECT * FROM seo_control_tasks WHERE account_id=? AND state='queued' AND due<=?
                ORDER BY CASE priority WHEN 'critical' THEN 0 WHEN 'high' THEN 1 ELSE 2 END,due,id LIMIT 1""",(user_id,int(time.time()))).fetchone()
            if not r:return {"state":"no_due_task","production_enabled":False}
            return execute_row(c,r,user_id)
