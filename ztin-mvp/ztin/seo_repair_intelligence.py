"""V7.0 review of existing local/AI draft evidence. No execution or model calls."""
import json
import time
import unicodedata
from datetime import datetime, timezone
from typing import Literal

from fastapi import Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from .browser_sessions import local_only
from .seo_diagnostics import RULES, VERSION, assess, AIDraft
from .seo_learning import SOURCE, validated, evaluate
from .seo_remediation import policy, pack, digest, ADAPTERS
from .seo_monitoring import STATIC, CSP
from . import seo_registry

NOTE = ("Review of stored local or AI-generated drafts. Structural checks are not a factual or semantic AI evaluation. "
        "All recommendations require human validation. No website edits, new provider requests, production backup or repair execution.")
RUBRIC = "7.0.1"

class Review(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_hash: str = Field(pattern="^[a-f0-9]{64}$")
    decision: Literal["approved_for_planning", "needs_revision", "rejected"]
    confirm: StrictBool

def structure(doc):
    draft = doc.get("draft")
    try:
        parsed = AIDraft.model_validate(draft).model_dump()
    except Exception:
        return False
    return all(v.strip() and not any(ch in "<>" or (unicodedata.category(ch).startswith("C") and ch not in "\n\t") for ch in v) for v in parsed.values())

def source(c, pid, uid):
    row = c.execute(SOURCE+" AND p.id=?", (uid,uid,uid,pid)).fetchone()
    if not row: raise HTTPException(404,"Proposal not found")
    return row

def snapshot(c,row,uid):
    doc=validated(row)
    if not doc or doc.get("execution")!="none" or row["rule_version"]!=VERSION:
        raise HTTPException(409,"Invalid or incompatible proposal evidence")
    f=c.execute("SELECT * FROM seo_diagnostic_findings WHERE id=?",(row["finding_id"],)).fetchone()
    o=c.execute("SELECT * FROM seo_crawl_observations WHERE id=? AND job_id=? AND path=?",(f["observation_id"],row["job_id"],row["path"])).fetchone()
    matches=[(status,severity,json.loads(evidence)) for code,status,severity,evidence in assess(o) if code==row["code"]] if o else []
    expected=json.loads(row["evidence"])
    # robots terminal evidence is derived in diagnostics.capture; validate separately.
    if row["code"]=="robots_policy":
        j=c.execute("SELECT state FROM seo_crawl_jobs WHERE id=?",(row["job_id"],)).fetchone()
        if j and j["state"]=="robots_blocked":
            matches=[("flagged",severity,{**value,"crawl_terminal":"robots_blocked"}) for _,severity,value in matches]
    verified=any(status=="flagged" and severity==f["severity"] and value==expected for status,severity,value in matches)
    p=c.execute("SELECT * FROM seo_registry WHERE site_id=?",(row["site_id"],)).fetchone()
    active=bool(p and seo_registry.state(p,row["url"],datetime.now(timezone.utc).isoformat(timespec="seconds"))=="attested_read_only"
        and p["version"]==row["policy_version"] and "technical" in json.loads(p["checks"]))
    newer=bool(c.execute("SELECT 1 FROM seo_crawl_jobs WHERE site_id=? AND account_id=? AND url=? AND id>? AND state NOT IN ('cancelled','expired') LIMIT 1",(row["site_id"],uid,row["url"],row["job_id"])).fetchone())
    risk=policy(row["code"]); platform=p["platform"] if p else None
    _,hypothesis,recommendation,validation=RULES[row["code"]]
    checks={"source_matches_observation":verified,"current_attestation":active,"latest_evidence":not newer,"draft_structure":structure(doc),"proposal_not_rejected":row["state"]!="rejected"}
    eligible=all(checks.values())
    # Only expose structured text, never render HTML or treat model text as executable instructions.
    draft=doc["draft"] if checks["draft_structure"] else None
    result={"rubric":RUBRIC,"proposal_id":row["id"],"source_hash":row["hash"],"proposal_state":row["state"],"site_id":row["site_id"],"name":row["name"],"url":row["url"],"path":row["path"],
        "job_id":row["job_id"],"finding_id":row["finding_id"],"rule":row["code"],"policy_version":row["policy_version"],"rule_version":row["rule_version"],"mode":doc["mode"],"severity":f["severity"],
        "evidence":expected,"checks":checks,"eligible_for_planning_review":eligible,"risk":risk["risk"],"platform":platform,
        "hypothesis":hypothesis,"baseline_recommendation":recommendation,"validation":validation,"draft":draft,
        "rehearsal_available":bool(risk["rehearsal"] and platform in ADAPTERS),
        "handoff":("Review exact replacement in existing synthetic rehearsal workflow after separate diagnostic approval."
            if risk["rehearsal"] and platform in ADAPTERS else "Manual specialist review only; no automated change path."),
        "rollback_preparation":["Identify exact configuration or content owner.","Record and independently verify original values and a restorable backup before any future authorized production change.","Define validation and rollback conditions; do not publish from this workspace."]}
    return result

def install(app,db,log,require_user):
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS seo_repair_quality_reviews(
            id INTEGER PRIMARY KEY,account_id INTEGER NOT NULL REFERENCES accounts(id),
            proposal_id INTEGER NOT NULL REFERENCES seo_repair_proposals(id),snapshot TEXT NOT NULL,
            snapshot_hash TEXT NOT NULL,decision TEXT NOT NULL,reviewed INTEGER NOT NULL,
            UNIQUE(account_id,proposal_id,snapshot_hash));
        CREATE INDEX IF NOT EXISTS seo_repair_quality_scope ON seo_repair_quality_reviews(account_id,id);
        """)
    @app.get("/seo-repair-intelligence",include_in_schema=False)
    async def seo_repair_intelligence_page(request:Request):
        local_only(request)
        try: await require_user(request)
        except HTTPException as e:
            if e.status_code!=401:raise
            return RedirectResponse("/login?next=seo-repair-intelligence",303,headers={"Cache-Control":"no-store"})
        return HTMLResponse((STATIC/"seo-repair-intelligence.html").read_text(encoding="utf8"),headers={"Cache-Control":"no-store","Content-Security-Policy":CSP})

    @app.get("/api/seo-repair-intelligence")
    async def seo_repair_quality_list(request:Request,user_id:int=Depends(require_user),before:int=Query(2**63-1,gt=0,le=2**63-1),limit:int=Query(30,ge=1,le=100)):
        local_only(request)
        with db() as c:
            rows=c.execute(SOURCE+" AND p.id<? ORDER BY p.id DESC LIMIT ?",(user_id,user_id,user_id,before,limit+1)).fetchall()
            proposals=[{**{k:r[k] for k in ("id","name","path","code","state","job_id")},"mode":(validated(r) or {}).get("mode","unknown")} for r in rows[:limit]]
            history=[]
            for r in c.execute("SELECT q.id,q.proposal_id,q.snapshot_hash,q.snapshot,q.decision,q.reviewed FROM seo_repair_quality_reviews q JOIN seo_repair_proposals p ON p.id=q.proposal_id WHERE q.account_id=? AND p.account_id=? ORDER BY q.id DESC LIMIT 50",(user_id,user_id)):
                d=dict(r); raw=d.pop("snapshot"); d["integrity_valid"]=digest(raw)==d["snapshot_hash"]; history.append(d)
        return {"proposals":proposals,"next_before":proposals[-1]["id"] if len(rows)>limit else None,"reviews":history,"note":NOTE,"production_enabled":False}

    @app.get("/api/seo-repair-intelligence/proposals/{proposal_id}")
    async def seo_repair_quality_preview(proposal_id:int,request:Request,user_id:int=Depends(require_user)):
        local_only(request)
        with db() as c:
            r=source(c,proposal_id,user_id); d=snapshot(c,r,user_id); h=digest(pack(d))
            prior=c.execute("SELECT id,decision,reviewed FROM seo_repair_quality_reviews WHERE account_id=? AND proposal_id=? AND snapshot_hash=?",(user_id,proposal_id,h)).fetchone()
            outcome=evaluate(c,r,user_id)
        return {"assessment":d,"hash":h,"review":dict(prior) if prior else None,"observed_outcome":outcome,"production_enabled":False}

    @app.post("/api/seo-repair-intelligence/proposals/{proposal_id}/review",status_code=201)
    async def seo_repair_quality_review(proposal_id:int,item:Review,request:Request,user_id:int=Depends(require_user)):
        local_only(request)
        if not item.confirm:raise HTTPException(422,"Confirm this exact quality-review decision")
        with db() as c:
            c.execute("BEGIN IMMEDIATE");r=source(c,proposal_id,user_id);d=snapshot(c,r,user_id);raw=pack(d);h=digest(raw)
            if h!=item.expected_hash:raise HTTPException(409,"Evidence changed; refresh assessment")
            if item.decision=="approved_for_planning" and not d["eligible_for_planning_review"]:raise HTTPException(409,"Quality checks not satisfied")
            if c.execute("SELECT 1 FROM seo_repair_quality_reviews WHERE account_id=? AND proposal_id=? AND snapshot_hash=?",(user_id,proposal_id,h)).fetchone():raise HTTPException(409,"Exact assessment already reviewed")
            rid=c.execute("INSERT INTO seo_repair_quality_reviews(account_id,proposal_id,snapshot,snapshot_hash,decision,reviewed) VALUES(?,?,?,?,?,?)",(user_id,proposal_id,raw,h,item.decision,int(time.time()))).lastrowid
            log(c,user_id,"seo.repair.quality_review",f"{proposal_id}:{rid}:{item.decision}")
        return {"id":rid,"decision":item.decision,"hash":h,"production_enabled":False}

    @app.get("/api/seo-repair-intelligence/reviews/{review_id}")
    async def seo_repair_quality_history(review_id:int,request:Request,user_id:int=Depends(require_user)):
        local_only(request)
        with db() as c:
            r=c.execute("SELECT q.* FROM seo_repair_quality_reviews q JOIN seo_repair_proposals p ON p.id=q.proposal_id WHERE q.id=? AND q.account_id=? AND p.account_id=?",(review_id,user_id,user_id)).fetchone()
            if not r:raise HTTPException(404,"Review not found")
            d=dict(r);raw=d.pop("snapshot")
            if digest(raw)!=d["snapshot_hash"]:raise HTTPException(409,"Historical review integrity failure")
            d["assessment"]=json.loads(raw)
        return d
