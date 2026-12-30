"""V6.6 evidence evaluation: local, account-scoped, no model training or website writes."""
from collections import Counter
import json
import time

from fastapi import Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict, Field
from typing import Literal

from .browser_sessions import local_only
from .seo_diagnostics import RULES, TERMINAL, digest
from .seo_monitoring import STATIC, CSP

NOTE = ("Historical static observations, not verified production repairs or causal SEO gains. "
        "Evidence grades describe comparability, not predicted success. Feedback is owner opinion. "
        "Local and AI drafts are evaluated separately; no model training, external requests or execution.")


class Feedback(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_hash: str = Field(pattern="^[a-f0-9]{64}$")
    rating: Literal["helpful", "needs_revision", "not_helpful"]


SOURCE = """SELECT p.id,p.hash,p.payload,p.state,p.created,p.reviewed,p.reviewed_by,
 f.id finding_id,f.job_id,f.path,f.code,f.result,f.evidence,
 j.site_id,j.url,j.policy_version,j.finished,s.name,r.rule_version
 FROM seo_repair_proposals p JOIN seo_diagnostic_findings f ON f.id=p.finding_id
 JOIN seo_crawl_jobs j ON j.id=f.job_id JOIN sites s ON s.id=j.site_id
 JOIN seo_diagnostic_runs r ON r.job_id=j.id
 WHERE p.account_id=? AND j.account_id=? AND s.account_id=? AND s.demo=0 AND s.url=j.url"""


def validated(row):
    try:
        doc = json.loads(row["payload"])
        if digest(row["payload"]) != row["hash"] or row["result"] != "flagged":
            return None
        expected = {"finding_id": row["finding_id"], "job_id": row["job_id"],
                    "site_id": row["site_id"], "url": row["url"], "path": row["path"],
                    "rule": row["code"], "policy_version": row["policy_version"],
                    "rule_version": row["rule_version"], "evidence": json.loads(row["evidence"])}
        if any(doc.get(k) != v for k, v in expected.items()) or doc.get("mode") not in ("ai", "local") or row["code"] not in RULES:
            return None
        return doc
    except (ValueError, TypeError, AttributeError):
        return None


def followups(c, row, uid):
    # Do not skip a more recent incomplete/mismatched observation in favor of an older favorable one.
    # A job must start strictly after review; same-second or missing start is not proof of order.
    return c.execute("""SELECT j.id job_id,j.started,j.finished,j.state,r.rule_version,j.policy_version,
        f.id finding_id,f.result,f.evidence
        FROM seo_crawl_jobs j LEFT JOIN seo_diagnostic_runs r ON r.job_id=j.id
        LEFT JOIN seo_diagnostic_findings f ON f.job_id=j.id AND f.path=? AND f.code=?
        WHERE j.site_id=? AND j.account_id=? AND j.url=? AND j.id>? AND j.created>? 
        AND j.state IN ('completed','partial','robots_blocked','failed','interrupted','blocked','error')
        ORDER BY j.created DESC,j.id DESC LIMIT 2""",
        (row["path"], row["code"], row["site_id"], uid, row["url"], row["job_id"], row["reviewed"])).fetchall()


def comparable(row, sample):
    return bool(sample and sample["started"] is not None and sample["started"] > row["reviewed"]
                and sample["finished"] is not None and sample["finished"] >= sample["started"]
                and sample["state"] in TERMINAL and sample["rule_version"] == row["rule_version"]
                and sample["policy_version"] == row["policy_version"] and sample["result"] in ("clear", "flagged"))


def evaluate(c, row, uid):
    doc = validated(row)
    out = {k: row[k] for k in ("id","hash","state","created","reviewed","site_id","name","url","path","code","job_id","rule_version")}
    out.update(mode=doc["mode"] if doc else "unknown", outcome="invalid_source" if not doc else "not_reviewed",
               grade="insufficient", before="flagged" if doc else None, after=None, latest_job_id=None,
               regression=False, feedback=None, rehearsal=None)
    if not doc:
        return out
    out["recommendation"] = RULES[row["code"]][2]
    feedback = c.execute("SELECT rating,created FROM seo_learning_feedback WHERE proposal_id=? AND account_id=? AND proposal_hash=?",
                         (row["id"], uid, row["hash"])).fetchone()
    out["feedback"] = dict(feedback) if feedback else None
    plan = c.execute("SELECT state FROM seo_remediation_plans WHERE proposal_id=? AND account_id=? AND site_id=?",
                     (row["id"],uid,row["site_id"])).fetchone()
    # This is a recorded rehearsal state, explicitly NOT verified live repair evidence.
    out["rehearsal"] = plan["state"] if plan else None
    if row["reviewed_by"] != uid or row["reviewed"] is None or row["finished"] is None or row["reviewed"] < row["finished"]:
        return out
    if row["state"] == "rejected":
        out["outcome"] = "rejected"
        return out
    if row["state"] != "approved":
        return out
    samples = followups(c,row,uid)
    if not samples:
        out["outcome"] = "awaiting_followup"
        return out
    latest = samples[0]
    out["latest_job_id"] = latest["job_id"]
    if not comparable(row, latest):
        out["outcome"] = "inconclusive"
        return out
    out["grade"] = "comparable_sample"
    out["after"] = latest["result"]
    out["outcome"] = "reobserved_clear" if latest["result"] == "clear" else "still_flagged"
    out["regression"] = bool(latest["result"] == "flagged" and len(samples)>1 and comparable(row,samples[1])
                             and samples[1]["result"] == "clear" and samples[1]["finished"] <= latest["started"])
    return out


def install(app, db, log, require_user):
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS seo_learning_feedback(
            proposal_id INTEGER PRIMARY KEY REFERENCES seo_repair_proposals(id),
            account_id INTEGER NOT NULL REFERENCES accounts(id),proposal_hash TEXT NOT NULL,
            rating TEXT NOT NULL CHECK(rating IN ('helpful','needs_revision','not_helpful')),created INTEGER NOT NULL);
        CREATE INDEX IF NOT EXISTS seo_learning_scope ON seo_learning_feedback(account_id,proposal_id);
        CREATE INDEX IF NOT EXISTS seo_learning_followup ON seo_crawl_jobs(account_id,site_id,url,created);
        """)

    @app.get("/seo-learning", include_in_schema=False)
    async def seo_learning_page(request: Request):
        local_only(request)
        try:
            await require_user(request)
        except HTTPException as exc:
            if exc.status_code != 401:
                raise
            return RedirectResponse("/login?next=seo-learning",303,headers={"Cache-Control":"no-store"})
        return HTMLResponse((STATIC/"seo-learning.html").read_text(encoding="utf8"),
                            headers={"Cache-Control":"no-store","Content-Security-Policy":CSP})

    @app.get("/api/seo-learning")
    async def seo_learning_report(request: Request, user_id: int=Depends(require_user),
                                  site_id: int|None=Query(None,gt=0), before: int=Query(2**63-1,gt=0,le=2**63-1),
                                  limit: int=Query(50,ge=1,le=100)):
        local_only(request)
        with db() as c:
            c.execute("BEGIN")
            sites = [dict(r) for r in c.execute("SELECT id,name,url FROM sites WHERE account_id=? AND demo=0 ORDER BY name,id",(user_id,))]
            if site_id is not None and not any(s["id"] == site_id for s in sites):
                raise HTTPException(404,"Website not found")
            rows = c.execute(SOURCE+" AND (? IS NULL OR j.site_id=?) AND p.id<? ORDER BY p.id DESC LIMIT ?",
                             (user_id,user_id,user_id,site_id,site_id,before,limit+1)).fetchall()
            cases = [evaluate(c,r,user_id) for r in rows[:limit]]
        groups = []
        for mode in ("local","ai","unknown"):
            selected = [x for x in cases if x["mode"] == mode]
            groups.append({"mode":mode,"cases":len(selected),"outcomes":dict(Counter(x["outcome"] for x in selected)),
                           "reviewed":sum(x["state"] in ("approved","rejected") and x["outcome"]!="invalid_source" for x in selected),
                           "feedback":dict(Counter(x["feedback"]["rating"] for x in selected if x["feedback"])),
                           "regressions":sum(x["regression"] for x in selected)})
        return {"sites":sites,"cases":cases,"groups":groups,"next_before":cases[-1]["id"] if len(rows)>limit else None,
                "knowledge":[{"code":k,"severity":v[0],"hypothesis":v[1],"recommendation":v[2],"validation":v[3]} for k,v in RULES.items()],
                "note":NOTE,"aggregation_scope":"displayed proposal page only; not unique issues","training_enabled":False,"production_enabled":False}

    @app.post("/api/seo-learning/proposals/{proposal_id}/feedback",status_code=201)
    async def seo_learning_feedback(proposal_id: int,item: Feedback,request: Request,user_id: int=Depends(require_user)):
        local_only(request)
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            r=c.execute(SOURCE+" AND p.id=?",(user_id,user_id,user_id,proposal_id)).fetchone()
            if not r:
                raise HTTPException(404,"Proposal not found in current site scope")
            if not validated(r) or r["hash"]!=item.expected_hash or r["reviewed_by"]!=user_id or r["reviewed"] is None or r["state"] not in ("approved","rejected"):
                raise HTTPException(409,"Exact owner-reviewed proposal required")
            if c.execute("SELECT 1 FROM seo_learning_feedback WHERE proposal_id=?",(proposal_id,)).fetchone():
                raise HTTPException(409,"Feedback already recorded")
            c.execute("INSERT INTO seo_learning_feedback VALUES(?,?,?,?,?)",(proposal_id,user_id,item.expected_hash,item.rating,int(time.time())))
            log(c,user_id,"seo.learning.feedback",f"{proposal_id}:{item.rating}")
        return {"rating":item.rating,"training_enabled":False}
